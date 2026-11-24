import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import process_news as p


def article(id="1", time="2026-11-10T09:00:00+08:00"):
    return dict(id=id, title_zh="测试标题", body_zh="文章正文", published_at=time,
                url=f"https://www.ithome.com/{id}.htm")


def answer(id="1", category="신차 출시"):
    return dict(article_id=id, category=category, title_ko="테스트 제목", reason="정식 출시 소식이다.")


class Tests(unittest.TestCase):
    def test_strict_validation(self):
        p.validate_result(answer(), "1")
        for invalid in [answer("2"), answer(category="기타"), {**answer(), "title_ko": ""},
                        {**answer(), "title_ko": "여러\n줄"}, {**answer(), "url": "invented"}]:
            with self.assertRaises(ValueError):
                p.validate_result(invalid, "1")

    def test_cache_invalidation(self):
        values = [article(), "prompt", "schema", "gpt-6.1-sol", "xhigh", "cli-v1"]
        original = p.cache_key(*values)
        for index in range(1, 6):
            changed = values[:]
            changed[index] += "changed"
            self.assertNotEqual(original, p.cache_key(*changed))
        changed = values[:]
        changed[0] = {**article(), "body_zh": "new text"}
        self.assertNotEqual(original, p.cache_key(*changed))
        changed[0] = {**article(), "fetched_at": "new crawl time"}
        self.assertEqual(original, p.cache_key(*changed))

    def test_order_format_and_timezones(self):
        rows = [{**article("late", "2026-11-10T09:00:00+08:00"), **answer("late")},
                {**article("early", "2026-11-10T09:30:00+09:00"), **answer("early")},
                {**article("industry"), **answer("industry", "업계 동향")}]
        template = p.read_template(p.ROOT / "templates/news_format.json")
        template["item"] = "{number}. {title_ko}\n{title_zh}\n{url}"
        text = p.render_news(rows, template)
        self.assertLess(text.index("early.htm"), text.index("late.htm"))
        expected = (template["category_header"].format(category="출시 예정") + template["section_separator"] +
                    template["category_header"].format(category="업계 동향") + template["header_separator"])
        self.assertIn(expected, text)
        self.assertEqual(text.count("1. 테스트 제목"), 2)
        self.assertNotIn("정식 출시 소식이다", text)

    def test_conflicting_duplicate_and_invalid_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "articles.jsonl"
            f.write_text("\n".join(json.dumps(a) for a in [article(), article()]))
            self.assertEqual(len(p.read_articles(f)), 1)
            f.write_text("\n".join(json.dumps(a) for a in [article(), {**article(), "body_zh": "different"}]))
            with self.assertRaises(ValueError):
                p.read_articles(f)
        with self.assertRaises(ValueError):
            p.input_article(article(time="2026-11-10T09:00:00"))

    def test_partial_resume_and_prompt_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, prompt = root / "articles.jsonl", root / "prompt.md"
            src.write_text("\n".join(json.dumps(article(str(i))) for i in range(1, 4)))
            prompt.write_text("rules")
            args = [str(src), "--prompt", str(prompt), "--output", str(root / "out"),
                    "--cache", str(root / "cache"), "--no-xlsx", "--batch-size", "1"]
            with patch.object(p.shutil, "which", return_value="codex"), \
                    patch.object(p.Codex, "preflight", return_value="cli-v1"), contextlib.redirect_stdout(io.StringIO()):
                responses = [answer("1"), RuntimeError("Codex timeout after 300s"), answer("3")]
                with patch.object(p.Codex, "call", side_effect=responses) as call:
                    self.assertEqual(p.main(args), 2)
                    self.assertEqual([attempt.args[0]["id"] for attempt in call.call_args_list], ["1", "2", "3"])
                partial = next((root / "out").glob("*/news.partial.txt"))
                self.assertIn("3.htm", partial.read_text())
                self.assertNotIn("2.htm", partial.read_text())
                manifest = json.loads((partial.parent / "manifest.json").read_text())
                self.assertEqual(manifest["unprocessed_ids"], ["2"])
                self.assertEqual(manifest["actual_calls"], 3)
                self.assertFalse(manifest["full_input_processed"])
                errors = json.loads((partial.parent / "errors.json").read_text())
                self.assertEqual([error["article_ids"] for error in errors], [["2"]])
                with patch.object(p.Codex, "call", return_value=answer("2")) as call:
                    self.assertEqual(p.main(args), 0)
                    self.assertEqual([attempt.args[0]["id"] for attempt in call.call_args_list], ["2"])
                self.assertEqual(len(list((root / "out").glob("*/news.txt"))), 1)
                prompt.write_text("new rules")
                with patch.object(p.Codex, "call", side_effect=[answer(str(i)) for i in range(1, 4)]) as call:
                    self.assertEqual(p.main(args), 0)
                    self.assertEqual(call.call_count, 3)

    def test_real_subprocess_transport_with_fake_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = root / "codex-fake"
            fake.write_text(f"#!{sys.executable}\n" + '''import sys, json
from pathlib import Path
args=sys.argv[1:]
if args==['login','status']:
    print('Logged in using ChatGPT',file=sys.stderr)
elif args==['--version']:
    print('codex-test')
else:
    assert args[args.index('--model')+1]=='gpt-6.1-sol'
    assert 'model_reasoning_effort="xhigh"' in args
    assert args[-1]=='-'
    assert '文章正文' in sys.stdin.read()
    schema=json.loads(Path(args[args.index('--output-schema')+1]).read_text())
    assert 'category' in schema['required']
    out=Path(args[args.index('--output-last-message')+1])
    out.write_text(json.dumps(dict(article_id='1',category='신차 출시',title_ko='번역 제목',reason='근거')))
''')
            fake.chmod(0o755)
            client = p.Codex(str(fake), "gpt-6.1-sol", "xhigh", 10)
            self.assertEqual(client.preflight(), "codex-test")
            result = client.call(article(), "rules", (p.ROOT / "schemas/article_result.json").read_text(), root / "log.txt")
            self.assertEqual(result["title_ko"], "번역 제목")

    def test_excel_utf16_and_formula_safety(self):
        from openpyxl import load_workbook
        body = "🚗" * 20000 + "原文" * 20000
        a = {**article(), "body_zh": body, **answer(), "title_ko": "=1+1", "classification_reason": "근거"}
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "out.xlsx"
            p.export_xlsx(file, [a])
            wb = load_workbook(file)
            ws = wb["Articles"]
            self.assertEqual(ws["C2"].data_type, "s")
            parts = [ws.cell(2, c).value for c in range(8, ws.max_column + 1)]
            self.assertEqual("".join(parts), body)
            self.assertTrue(all(len(s.encode("utf-16-le")) // 2 <= 30000 for s in parts))
            wb.close()
            self.assertEqual(p.read_articles(file)[0]["body_zh"], body)

    def test_batch_limits_and_full_body(self):
        rows = [article(str(i)) for i in range(9)]
        self.assertEqual([len(b) for b in p.make_batches(rows, 4, 24000)], [4, 4, 1])
        rows[0]["body_zh"] = "文" * 25000
        batches = p.make_batches(rows, 4, 24000)
        self.assertEqual(len(batches[0]), 1)
        self.assertEqual(batches[0][0]["body_zh"], rows[0]["body_zh"])

    def test_batch_ids_validated_before_caching(self):
        client = p.Codex("unused", "gpt-6.1-sol", "xhigh", 30)
        schema = (p.ROOT / "schemas/article_result.json").read_text()
        with patch.object(client, "execute", return_value={"articles": [answer("2"), answer("1")]}) as call:
            result = client.call_many([article("1"), article("2")], "rules", schema, Path("unused"))
            self.assertEqual([r["article_id"] for r in result], ["1", "2"])
            self.assertEqual(call.call_count, 1)
        for answers in [[answer("1")], [answer("1"), answer("1")], [answer("1"), answer("3")]]:
            with patch.object(client, "execute", return_value={"articles": answers}), self.assertRaises(ValueError):
                client.call_many([article("1"), article("2")], "rules", schema, Path("unused"))

    def test_template_and_recovery_only_one_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "articles.jsonl"
            src.write_text("\n".join(json.dumps(article(str(i))) for i in range(1, 4)))
            previous = root / "previous"
            previous.mkdir()
            (previous / "manifest.json").write_text(json.dumps(dict(model="gpt-6.1-sol", effort="xhigh", cli_version="old-cli")))
            (previous / "prompt_used.md").write_text(p.with_brands((p.ROOT / "prompts/classify_translate.md").read_text(), p.load_brands()))
            (previous / "schema_used.json").write_text((p.ROOT / "schemas/article_result.json").read_text())
            saved = [{**article(str(i)), "category": "신차 출시", "title_ko": f"저장 {i}", "classification_reason": "기존"} for i in (1, 2)]
            (previous / "classified.jsonl").write_text("\n".join(json.dumps(a) for a in saved))
            template = p.read_template(p.ROOT / "templates/news_format.json")
            template["item"] = "[{number}] {title_ko} | {url}"
            template_path = root / "template.json"
            template_path.write_text(json.dumps(template))
            args = [str(src), "--resume-from", str(previous), "--cache", str(root / "cache"),
                    "--output", str(root / "out"), "--template", str(template_path), "--no-xlsx",
                    "--model", "gpt-6.1-sol", "--effort", "xhigh"]
            with patch.object(p, "run_process", side_effect=AssertionError("CLI must not run")), contextlib.redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(p.main(args + ["--dry-run"]), 0)
                self.assertEqual(json.loads(stdout.getvalue())["pending_ids"], ["3"])
                self.assertEqual(p.main(args + ["--offline"]), 2)
            with patch.object(p.shutil, "which", return_value="codex"), patch.object(p.Codex, "preflight", return_value="new-cli"), \
                    patch.object(p.Codex, "call", return_value=answer("3")) as call, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(p.main(args), 0)
                self.assertEqual(call.call_count, 1)
                self.assertEqual(call.call_args.args[0]["id"], "3")
            final = next((root / "out").glob("*/news.txt"))
            self.assertIn("[1] 저장 1 |", final.read_text())
            merged = [json.loads(l) for l in (final.parent / "classified.jsonl").read_text().splitlines()]
            self.assertEqual([a["title_ko"] for a in merged[:2]], ["저장 1", "저장 2"])
            (previous / "prompt_used.md").write_text("different")
            with self.assertRaises(ValueError):
                p.resume_results(previous, [article("1"), article("2")], "rules", "{}", "gpt-6.1-sol", "xhigh")

    def test_template_rejects_attribute_access(self):
        template = p.read_template(p.ROOT / "templates/news_format.json")
        template["item"] = "{title_ko.__class__}"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text(json.dumps(template))
            with self.assertRaises(ValueError):
                p.read_template(path)


if __name__ == "__main__":
    unittest.main()
