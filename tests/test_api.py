"""Protocol parser tests; no account or Home Assistant installation required."""
import importlib.util
import json
import sys
import types
import unittest
from unittest.mock import AsyncMock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "zsd"
package = types.ModuleType("zsd_test")
package.__path__ = [str(ROOT)]
sys.modules["zsd_test"] = package
spec = importlib.util.spec_from_file_location("zsd_test.api", ROOT / "api.py")
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)


class ParserTests(unittest.TestCase):
    def test_balance_and_rows(self):
        doc = api.soup('<td class="balance-value">1 234,56</td><table><tr class="simple" data-obj-id="x"><td data-name="mdate">2025.01.02 12:34:56</td><td data-name="s$plaza_in">Въезд</td><td data-name="s$plaza_exit">Выезд</td><td data-name="amount_tax">42.00</td></tr></table>')
        self.assertEqual(api.parse_balance(doc), 1234.56)
        row, values = next(api.rows(doc, {"mdate", "s$plaza_in", "amount_tax"}))
        self.assertEqual((row["data-obj-id"], values["s$plaza_in"]), ("x", "Въезд"))

    def test_missing_balance_fails(self):
        with self.assertRaises(api.ZsdError):
            api.parse_balance(api.soup("<p>ошибка</p>"))

    def test_rows_do_not_require_browser_added_class(self):
        doc = api.soup('<table><tr class="inline-filter"><td data-name="mdate"></td><td data-name="exp_amount"></td></tr><tr><td data-name="mdate">2025.01</td><td data-name="exp_amount">42.00</td></tr></table>')
        self.assertEqual(len(list(api.rows(doc, {"mdate", "exp_amount"}))), 1)

    def test_json_wrapped_html(self):
        body = json.dumps({"simple": '<table><tr class="simple"><td data-name="mdate">2025.01</td><td data-name="exp_amount">42.00</td></tr></table>', "notification": {"message": ""}})
        doc = api.parse_response(body)
        self.assertEqual(len(list(api.rows(doc, {"mdate", "exp_amount"}))), 1)

    def test_unexpected_json_does_not_appear_as_empty_history(self):
        with self.assertRaises(api.ZsdError):
            api.parse_response('{"error":"not available"}')

    def test_row_url_uses_server_template_before_javascript(self):
        doc = api.soup('''<table data-params='{"form_url_tpl":"/onyma/account/%s/?q=1"}'><tr class="simple" data-obj-id="abc"><td data-name="contract_num">123</td></tr></table>''')
        row, _ = next(api.rows(doc, {"contract_num"}))
        self.assertEqual(api.row_url(row), "/onyma/account/abc/?q=1")


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_login_does_not_retry(self):
        client = object.__new__(api.ZsdClient)
        client.username = "example"
        client.password = "not-a-real-password"
        client.auth_failed = False
        client.logged_in = False
        client.request = AsyncMock(side_effect=[api.soup("<p>login</p>"), api.soup('<input name="password">')])
        with self.assertRaises(api.ZsdAuthError):
            await client.login()
        with self.assertRaises(api.ZsdAuthError):
            await client.login()
        self.assertEqual(client.request.await_count, 2)

    async def test_expired_session_logs_in_and_retries(self):
        client = object.__new__(api.ZsdClient)
        client.logged_in = True
        client.auth_failed = False
        client.request = AsyncMock(side_effect=[api.soup('<input name="password">'), api.soup('<p>data</p>')])
        client.login = AsyncMock()
        doc = await client.get_page('/example')
        self.assertEqual(doc.get_text(), 'data')
        client.login.assert_awaited_once()

    async def test_empty_summary_is_unavailable_not_zero(self):
        client = object.__new__(api.ZsdClient)
        landing = api.soup('<a href="/lk/account/">Лицевой счет</a>')
        client.get_page = AsyncMock(side_effect=[
            api.soup('<table><tr data-obj-id="x"><td data-name="contract_num">example</td><td><a class="xxx-maximizer" href="/contract"></a></td></tr></table>'),
            api.soup('<a href="/bills_summary2">Лицевой счет</a>'),
            api.soup('<table></table>'),
        ])
        with self.assertRaises(api.ZsdError):
            await client.history(landing)

    async def test_ajax_request_includes_onyma_simple_parameter(self):
        class Response:
            status = 200
            url = types.SimpleNamespace(scheme="https", host="cabinet.nch-spb.com")
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return None
            def raise_for_status(self):
                return None
            async def text(self):
                return json.dumps({"simple": "<table></table>"})
        class Session:
            def request(self, method, url, **kwargs):
                self.options = kwargs
                return Response()
        client = object.__new__(api.ZsdClient)
        client.session = Session()
        await client.request('/onyma/example/?parent=123', ajax=True)
        self.assertEqual(client.session.options['params'], {'simple': '1'})
        self.assertEqual(client.session.options['headers']['X-Requested-With'], 'XMLHttpRequest')

    async def test_history_follows_cabinet_links(self):
        def link(name, url):
            return f'<a href="{url}">{name}</a>'
        def row(cells, url=None):
            values = ''.join(f'<td data-name="{k}">{v}</td>' for k, v in cells.items())
            return f'<table><tr class="simple" data-obj-id="trip">{values}' + (f'<td><a class="xxx-maximizer" href="{url}"></a></td>' if url else '') + '</tr></table>'
        pages = {
            '/lk/account/': row({'contract_num': 'x'}, '/contract'),
            '/contract': link('Лицевой счет', '/bills_summary2'),
            '/bills_summary2': row({'mdate': '2025.01', 'exp_amount': '42'}, '/month'),
            '/month': link('Статистика', '/month_bills2'),
            '/month_bills2': row({'mdate': '2025.01', 'serv_id': 'Проезд', 'amount_tax': '42'}, '/item'),
            '/item': link('Детализация', '/mdb_traf_d2'),
            '/mdb_traf_d2': row({'mdate': '2025.01.02 12:34:56', 's$plaza_in': 'А', 's$plaza_exit': 'Б', 'amount_tax': '42.00'}),
        }
        client = object.__new__(api.ZsdClient)
        calls = []
        async def get_page(path, *, ajax=False):
            calls.append((path, ajax))
            return api.soup(pages[path])
        client.get_page = get_page
        result = await client.history(api.soup(link('Лицевой счет', '/lk/account/')))
        self.assertEqual(result[0]['amount'], 42.0)
        self.assertEqual(result[0]['exit'], 'Б')
        self.assertIn(('/bills_summary2', True), calls)
        self.assertIn(('/month_bills2', True), calls)
        self.assertIn(('/mdb_traf_d2', True), calls)


if __name__ == '__main__':
    unittest.main()
