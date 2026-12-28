"""ZSD balance and recent journeys."""
from homeassistant.components.sensor import SensorEntity, SensorDeviceClass
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([ZsdBalance(coordinator, entry), ZsdTrips(coordinator, entry)])


class ZsdBalance(CoordinatorEntity, SensorEntity):
    _attr_name = "ЗСД Баланс"
    _attr_native_unit_of_measurement = "RUB"
    _attr_device_class = SensorDeviceClass.MONETARY

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_balance"

    @property
    def native_value(self):
        return self.coordinator.data["balance"]


class ZsdTrips(CoordinatorEntity, SensorEntity):
    _attr_name = "ЗСД Последние поездки"
    _attr_icon = "mdi:car"

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_trips"

    @property
    def available(self):
        return super().available and self.coordinator.data["trips"] is not None

    @property
    def native_value(self):
        trips = self.coordinator.data["trips"]
        return len(trips) if trips is not None else None

    @property
    def extra_state_attributes(self):
        return {"trips": self.coordinator.data["trips"] or []}
