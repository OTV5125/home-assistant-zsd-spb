"""ZSD integration."""
from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ZsdAuthError, ZsdClient, ZsdError
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]


class ZsdCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, client, entry):
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry, update_interval=timedelta(minutes=60))
        self.client = client

    async def _async_update_data(self):
        try:
            data = await self.client.update()
            if data["history_error"]:
                _LOGGER.warning("Не удалось обновить историю поездок; баланс получен")
            return data
        except ZsdAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ZsdError as err:
            raise UpdateFailed(str(err)) from err


async def async_setup_entry(hass, entry: ConfigEntry):
    client = ZsdClient(entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD])
    coordinator = ZsdCoordinator(hass, client, entry)
    try:
        await coordinator.async_config_entry_first_refresh()
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await client.close()
        raise
    return True


async def async_unload_entry(hass, entry):
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        coordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.client.close()
        return True
    return False
