"""Check credentials locally without printing credentials or journey details."""
import asyncio
import getpass
import importlib.util
from pathlib import Path
import sys
import types

root = Path(__file__).resolve().parent / "custom_components" / "zsd"
package = types.ModuleType("zsd_check")
package.__path__ = [str(root)]
sys.modules["zsd_check"] = package
spec = importlib.util.spec_from_file_location("zsd_check.api", root / "api.py")
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)


async def main():
    username = input("Логин ЗСД: ")
    password = getpass.getpass("Пароль ЗСД (не отображается): ")
    client = api.ZsdClient(username, password)
    try:
        data = await client.update()
        print("Вход выполнен, баланс получен.")
        if data["trips"] is None:
            print("Историю получить не удалось. Потребуется исследовать ответы кабинета.")
            print(f"Причина: {data['history_error']}")
        else:
            print(f"История получена: {len(data['trips'])} поездок.")
        print("Диагностика истории:")
        for line in client.history_trace:
            print(f"  {line}")
    except api.ZsdError as err:
        print(f"Ошибка: {err}")
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
