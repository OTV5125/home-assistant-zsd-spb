"""Read-only client for the ZSD Onyma cabinet."""
from __future__ import annotations

import asyncio
import json
from urllib.parse import urljoin, urlsplit

import aiohttp
from bs4 import BeautifulSoup

from .const import BASE_URL


class ZsdError(Exception):
    """Cabinet protocol or connection error."""


class ZsdAuthError(ZsdError):
    """Login failed or a captcha is required."""


def soup(html):
    return BeautifulSoup(html, "html.parser")


def parse_response(body):
    """Onyma returns full pages as HTML and AJAX views as JSON-wrapped HTML."""
    stripped = body.lstrip()
    if stripped.startswith("{"):
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as err:
            raise ZsdError("Не удалось прочитать ответ кабинета") from err
        if not isinstance(payload, dict) or not isinstance(payload.get("simple"), str):
            allowed = ("simple", "notification", "error", "html", "data", "result", "redirect", "url")
            keys = ", ".join(key for key in allowed if isinstance(payload, dict) and key in payload) or "нет известных полей"
            raise ZsdError(f"Неожиданный формат ответа кабинета (поля: {keys})")
        return soup(payload["simple"])
    return soup(body)


def number(value):
    return float(value.replace("\xa0", "").replace(" ", "").replace(",", "."))


def link_named(doc, name, contains=None):
    for link in doc.select("a[href]"):
        href = link.get("href", "")
        if link.get_text(" ", strip=True).strip() == name and (not contains or contains in href):
            return href
    raise ZsdError(f"Не найден раздел: {name}")


def parse_balance(doc):
    value = doc.select_one(".balance-value")
    if value is None:
        raise ZsdError("Баланс отсутствует в ответе кабинета")
    try:
        return number(value.get_text(strip=True))
    except ValueError as err:
        raise ZsdError("Не удалось прочитать баланс") from err


def rows(doc, required):
    # Some Onyma views add the "simple" class in JavaScript. Identify data
    # rows by their direct named cells so server-rendered rows also work.
    for row in doc.select("tr"):
        if "inline-filter" in row.get("class", []):
            continue
        cells = {cell.get("data-name"): cell.get_text(" ", strip=True)
                 for cell in row.select(":scope > td[data-name]")}
        if required.issubset(cells):
            yield row, cells


def row_url(row):
    """Use the server's row template; Onyma may add the visible link in JS."""
    link = row.select_one("a.xxx-maximizer")
    if link and link.get("href"):
        return link["href"]
    table = row.find_parent("table")
    try:
        template = json.loads(table.get("data-params", "{}"))["form_url_tpl"]
        object_id = row["data-obj-id"]
        if template.count("%s") != 1:
            raise ValueError("Invalid row template")
        return template.replace("%s", object_id)
    except (AttributeError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


class ZsdClient:
    def __init__(self, username, password):
        self.username = username
        self.password = password
        self.session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(), timeout=aiohttp.ClientTimeout(total=30))
        self.logged_in = False
        self.auth_failed = False
        self.history_trace = []

    async def close(self):
        await self.session.close()

    async def request(self, path, *, data=None, ajax=False):
        url = urljoin(BASE_URL, path)
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.hostname != "cabinet.nch-spb.com":
            raise ZsdError("Недопустимый адрес кабинета")
        headers = {"X-Requested-With": "XMLHttpRequest"} if ajax else None
        params = {"simple": "1"} if ajax else None
        async with self.session.request("POST" if data is not None else "GET", url, data=data, headers=headers, params=params, allow_redirects=data is None) as response:
            if data is not None and 300 <= response.status < 400:
                location = response.headers.get("Location")
                if not location:
                    raise ZsdError("В ответе кабинета отсутствует адрес перенаправления")
                return await self.request(urljoin(url, location))
            if response.url.scheme != "https" or response.url.host != "cabinet.nch-spb.com":
                raise ZsdError("Недопустимое перенаправление кабинета")
            response.raise_for_status()
            return parse_response(await response.text())

    async def login(self):
        if self.auth_failed:
            raise ZsdAuthError("Вход не выполнен; проверьте данные или капчу")
        try:
            await self.request("/onyma/")
            doc = await self.request("/onyma/", data={"login": self.username, "password": self.password, "submit": "Вход"})
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise ZsdError("Не удалось подключиться к кабинету") from err
        if doc.select_one('input[name="password"]') or doc.select_one(".balance-value") is None:
            self.auth_failed = True
            raise ZsdAuthError("Вход не выполнен; проверьте данные или капчу")
        self.logged_in = True
        return doc

    async def get_page(self, path, *, ajax=False):
        doc = await self.request(path, ajax=ajax)
        if doc.select_one('input[name="password"]'):
            self.logged_in = False
            await self.login()
            doc = await self.request(path, ajax=ajax)
            if doc.select_one('input[name="password"]'):
                self.auth_failed = True
                raise ZsdAuthError("Сессия истекла; требуется повторный вход")
        return doc

    async def history(self, landing):
        self.history_trace = []
        self.history_trace.append("Получение списка договоров")
        accounts = await self.get_page(link_named(landing, "Лицевой счет", "/lk/account/"))
        contract = next((url for r, _ in rows(accounts, {"contract_num"}) if (url := row_url(r))), None)
        if not contract:
            raise ZsdError("Не найден договор")
        self.history_trace.append("Получение страницы договора")
        contract_page = await self.get_page(contract)
        self.history_trace.append("Получение периодов счёта")
        summary = await self.get_page(link_named(contract_page, "Лицевой счет", "bills_summary2"), ajax=True)
        months = list(rows(summary, {"mdate", "exp_amount"}))[:3]
        self.history_trace.append(f"Периоды: {len(months)}")
        if not months:
            fields = sorted({cell.get("data-name") for cell in summary.select("tr.simple td[data-name]") if cell.get("data-name")})
            self.history_trace.append("Поля строк таблицы периодов: " + (", ".join(fields) or "не найдены"))
            raise ZsdError("Не удалось прочитать периоды истории; кабинет вернул пустую таблицу или другую разметку")
        trips = []
        for month, _ in months:
            month_link = row_url(month)
            if not month_link:
                raise ZsdError("Не найдена детализация месяца")
            month_doc = await self.get_page(month_link)
            self.history_trace.append("Получение статистики периода")
            stats = await self.get_page(link_named(month_doc, "Статистика", "month_bills2"), ajax=True)
            items = list(rows(stats, {"mdate", "serv_id", "amount_tax"}))
            self.history_trace.append(f"Строки статистики: {len(items)}")
            if not items:
                fields = sorted({cell.get("data-name") for cell in stats.select("tr.simple td[data-name]") if cell.get("data-name")})
                self.history_trace.append("Поля строк статистики: " + (", ".join(fields) or "не найдены"))
            for item, _ in items:
                item_link = row_url(item)
                if not item_link:
                    continue
                item_doc = await self.get_page(item_link)
                try:
                    detail_url = link_named(item_doc, "Детализация", "mdb_traf_d2")
                except ZsdError:
                    self.history_trace.append("Вкладка детализации отсутствует")
                    continue
                self.history_trace.append("Получение списка поездок")
                detail = await self.get_page(detail_url, ajax=True)
                detail_rows = list(rows(detail, {"mdate", "s$plaza_in", "s$plaza_exit", "amount_tax"}))
                self.history_trace.append(f"Строки поездок: {len(detail_rows)}")
                if not detail_rows:
                    fields = sorted({cell.get("data-name") for cell in detail.select("tr.simple td[data-name]") if cell.get("data-name")})
                    self.history_trace.append("Поля строк поездок: " + (", ".join(fields) or "не найдены"))
                for row, fields in detail_rows:
                    try:
                        trips.append({"id": row.get("data-obj-id"), "date": fields["mdate"],
                                      "entry": fields["s$plaza_in"], "exit": fields["s$plaza_exit"],
                                      "amount": number(fields["amount_tax"]), "vehicle_class": fields.get("tdid")})
                    except ValueError as err:
                        raise ZsdError("Не удалось прочитать стоимость поездки") from err
        return sorted(trips, key=lambda x: x["date"], reverse=True)[:30]

    async def update(self):
        try:
            landing = await self.login() if not self.logged_in else await self.get_page("/onyma/")
            balance = parse_balance(landing)
            try:
                trips = await self.history(landing)
                history_error = None
            except ZsdAuthError:
                raise
            except ZsdError as err:
                trips, history_error = None, str(err)
            except (aiohttp.ClientError, asyncio.TimeoutError):
                trips, history_error = None, "Ошибка соединения при чтении истории"
            return {"balance": balance, "trips": trips, "history_error": history_error}
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise ZsdError("Не удалось подключиться к кабинету") from err
