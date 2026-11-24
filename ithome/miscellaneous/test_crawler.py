import tempfile
import unittest
import contextlib
import io
from datetime import datetime
from unittest.mock import Mock, patch
import crawler
from pathlib import Path
from openpyxl import load_workbook
from crawler import boundary, parse_list, parse_article, write_xlsx, discover

CARD = '''<li><div class="c" data-ot="2026-11-10T23:34:55.5670000+08:00">
<h2><a href="https://www.ithome.com/1/025/192.htm">测试标题</a></h2></div></li>'''
DETAIL = '''<h1>=测试标题</h1><span id="pubtime_baidu">2026/11/10 23:34:55</span>
<div id="paragraph"><p>正文<strong>粗体</strong>结束。</p><p>第二段</p>
<img src="//img.ithome.com/images/v2/t.png" data-original="//img.ithome.com/a.jpg">
<script>bad()</script></div>'''


class Tests(unittest.TestCase):
    def test_open_interval_is_success_but_actual_error_is_failure(self):
        date = datetime.now(crawler.TZ).date().isoformat()
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            with patch.object(crawler, "discover", return_value=([], "crossed_start_boundary", 1)):
                self.assertEqual(crawler.main(["--date", date, "--output", tmp]), 0)
            with patch.object(crawler, "discover", return_value=([], "list_error", 1)):
                self.assertEqual(crawler.main(["--date", date, "--output", tmp]), 2)

    def test_crawler_utf16_emoji_roundtrip(self):
        a = parse_article(DETAIL, parse_list(CARD)[0])
        a["body_zh"] = "🚗" * 20000 + "中" * 20000
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "emoji.xlsx"
            write_xlsx(path, [a], [], [], {})
            wb = load_workbook(path)
            ws = wb["Articles"]
            chunks = [ws.cell(2, c).value for c in range(8, ws.max_column + 1)]
            self.assertEqual("".join(chunks), a["body_zh"])
            self.assertTrue(all(len(s.encode("utf-16-le")) // 2 <= 30000 for s in chunks))
            wb.close()

    def test_date_and_time_boundaries(self):
        self.assertEqual(boundary("2026-11-08", True).isoformat(), "2026-11-09T00:00:00+08:00")
        self.assertEqual(boundary("2026-11-08T12:00:00", True).hour, 12)
        self.assertEqual(boundary("2026-11-08T09:00:00+09:00").hour, 8)
        self.assertLess(boundary("2026-11-10T23:59:59"), boundary("2026-11-10", True))
        self.assertEqual(boundary("2026-11-10", True), boundary("2026-11-11"))

    def test_parse(self):
        item = parse_list(CARD)[0]
        self.assertEqual(item["id"], "1025192")
        a = parse_article(DETAIL, item)
        self.assertEqual(a["body_zh"], "正文粗体结束。\n第二段")
        self.assertEqual(a["image_urls"], ["https://img.ithome.com/a.jpg"])
        self.assertEqual(a["published_at"], "2026-11-10T23:34:55+08:00")

    def test_blocked_detail(self):
        with self.assertRaises(ValueError):
            parse_article("<html>Access denied</html>", parse_list(CARD)[0])

    def test_live_cards_advance_cursor_without_becoming_candidates(self):
        live = CARD.replace("www.ithome.com/1/025/192", "live.ithome.com/item/1029430")
        first_live = live.replace("23:34", "22:34")
        second_live = live.replace("23:34", "21:34")
        older = CARD.replace("2026-11-10", "2026-11-09")
        client = Mock()
        client.request.side_effect = [
            Mock(text=CARD + first_live),
            Mock(**{"json.return_value": {"success": True, "content": {"count": 1, "html": second_live}}}),
            Mock(**{"json.return_value": {"success": True, "content": {"count": 1, "html": older}}}),
        ]
        errors = []
        with tempfile.TemporaryDirectory() as tmp:
            rows, reason, pages = discover(client, boundary("2026-11-10"), boundary("2026-11-11"),
                                           3, errors, Path(tmp))
        self.assertEqual([row["id"] for row in rows], ["1025192"])
        self.assertEqual((reason, pages, errors), ("crossed_start_boundary", 3, []))
        cursors = [call.kwargs["params"]["ot"] for call in client.request.call_args_list[1:]]
        expected = [boundary(f"2026-11-10T{hour}:34:55.567") for hour in (22, 21)]
        self.assertEqual(cursors, [int(dt.timestamp() * 1000) for dt in expected])

    def test_unknown_live_url_still_raises(self):
        with self.assertRaisesRegex(ValueError, "Unexpected article URL"):
            parse_list(CARD.replace("www.ithome.com", "live.ithome.com"))

    def test_export_preserves_long_text_and_prevents_formulas(self):
        a = parse_article(DETAIL, parse_list(CARD)[0])
        a["body_zh"] = "中" * 65000
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.xlsx"
            write_xlsx(path, [a], [], [], {"complete": True})
            wb = load_workbook(path)
            ws = wb["Articles"]
            self.assertEqual(ws["B2"].data_type, "s")
            self.assertEqual("".join(ws.cell(2, c).value for c in (8, 9, 10)), a["body_zh"])
            self.assertEqual(ws["C2"].value.hour, 23)
            self.assertEqual(ws.freeze_panes, "A2")
            wb.close()

    def test_repeated_cursor_is_partial_and_deduplicated(self):
        class Response:
            text = CARD
            def json(self):
                return {"success": True, "content": {"count": 1, "html": CARD}}
        class Client:
            def request(self, *a, **kw):
                return Response()
        with tempfile.TemporaryDirectory() as tmp:
            errors = []
            rows, reason, pages = discover(Client(), boundary("2026-11-10"),
                                          boundary("2026-11-11"), 10, errors, Path(tmp))
            self.assertEqual(len(rows), 1)
            self.assertEqual(reason, "list_error")
            self.assertEqual(pages, 2)
            self.assertEqual(len(errors), 1)

    def test_page_limit_is_not_success(self):
        class Response:
            text = CARD
        class Client:
            def request(self, *a, **kw):
                return Response()
        with tempfile.TemporaryDirectory() as tmp:
            _, reason, _ = discover(Client(), boundary("2026-11-10"), boundary("2026-11-11"),
                                    1, [], Path(tmp))
            self.assertEqual(reason, "max_pages_reached")


if __name__ == "__main__":
    unittest.main()
