import contextlib
import io
import json
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest.mock import patch

import process_news as p


def article(id, category="신차 출시", body="자동차 소식"):
    return dict(id=id, title_zh="原文，标题", body_zh=body, published_at="2026-11-11T09:00:00+08:00",
                url=f"https://www.ithome.com/{id}.htm", category=category,
                title_ko="" if category == p.EXCLUDED else "기존 제목", classification_reason="근거")


def make_history(root, rows):
    history = root / "history"
    history.mkdir()
    p.dump(history / "manifest.json", dict(model="gpt-6.1-sol", effort="xhigh", cli_version="old"))
    (history / "prompt_used.md").write_text(p.with_brands((p.ROOT / "prompts/classify_translate.md").read_text(), p.load_brands()))
    (history / "schema_used.json").write_text((p.ROOT / "schemas/article_result.json").read_text())
    (history / "classified.jsonl").write_text("\n".join(json.dumps(a) for a in rows))
    return history


class Tests(unittest.TestCase):
    def test_currency_and_punctuation(self):
        original = '“신차”：12.59만 위안，100元；RMB 200, 1亿元。‘공개’·예정…'
        result = p.normalize_title(original)
        for piece in ['"신차":', '12.59만R,', '100R;', '200R', '1억R.', "'공개',", '예정...']:
            self.assertIn(piece, result)
        self.assertFalse(any(ord(c) > 127 and unicodedata.category(c).startswith("P") for c in result))
        self.assertEqual(p.normalize_title("100엔, 100원, 100달러, 100R"), "100엔, 100원, 100달러, 100R")

    def test_excluded_validation_and_text(self):
        response = dict(article_id="2", category=p.EXCLUDED, title_ko="", reason="드론 기사")
        self.assertEqual(p.validate_result(response, "2"), response)
        rows = [article("1"), article("2", p.EXCLUDED)]
        text = p.render_news(p.ordered(rows))
        self.assertIn("1.htm", text)
        self.assertNotIn("2.htm", text)
        self.assertNotIn("제외", text)
        self.assertEqual(rows[0]["title_zh"], "原文，标题")

    def test_update_only_new_and_remember_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history = make_history(root, [article("1"), article("2", p.EXCLUDED)])
            src = root / "new.jsonl"
            src.write_text("\n".join(json.dumps(article(str(i))) for i in (1, 2, 3)))
            args = [str(src), "--update-from", str(history), "--cache", str(root / "cache"),
                    "--output", str(root / "out"), "--no-xlsx", "--model", "gpt-6.1-sol", "--effort", "xhigh"]
            with patch.object(p, "run_process", side_effect=AssertionError("No CLI in dry run")), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(p.main(args + ["--dry-run"]), 0)
                plan = json.loads(out.getvalue())
                self.assertEqual(plan["pending_ids"], ["3"])
                self.assertEqual(plan["resumed_count"], 2)
            answer = dict(article_id="3", category="출시 예정", title_ko="‘콘셉트카’，10만 위안", reason="콘셉트카")
            with patch.object(p.shutil, "which", return_value="codex"), patch.object(p.Codex, "preflight", return_value="new"), \
                    patch.object(p.Codex, "call", return_value=answer) as call, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(p.main(args), 0)
                self.assertEqual(call.call_count, 1)
                self.assertEqual(call.call_args.args[0]["id"], "3")
            report = next((root / "out").glob("*/manifest.json"))
            manifest = json.loads(report.read_text())
            self.assertEqual(manifest["included_count"], 2)
            self.assertEqual(manifest["excluded_count"], 1)
            self.assertEqual(manifest["actual_calls"], 1)
            text = (report.parent / "news.txt").read_text()
            self.assertIn("'콘셉트카',10만R", text)
            self.assertNotIn("2.htm", text)
            # Next update reuses both included and excluded records without LLM calls.
            next_args = args[:]
            next_args[next_args.index("--update-from") + 1] = str(report.parent)
            with patch.object(p, "run_process", side_effect=AssertionError("No calls")), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(p.main(next_args + ["--dry-run"]), 0)
                self.assertEqual(json.loads(out.getvalue())["planned_calls"], 0)

    def test_update_retains_history_and_reprocesses_changed_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history = make_history(root, [article("1"), article("2")])
            src = root / "new.jsonl"
            src.write_text("\n".join(json.dumps(a) for a in [article("2", body="수정된 본문"), article("3")]))
            args = [str(src), "--update-from", str(history), "--cache", str(root / "cache"),
                    "--model", "gpt-6.1-sol", "--effort", "xhigh", "--dry-run"]
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(p.main(args), 0)
            plan = json.loads(out.getvalue())
            self.assertEqual(plan["pending_ids"], ["2", "3"])
            self.assertEqual(plan["selected_count"], 3)
            self.assertEqual(plan["resumed_count"], 1)

    def test_old_rules_not_silently_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = make_history(Path(tmp), [article("1")])
            (history / "prompt_used.md").write_text("old rules")
            with self.assertRaisesRegex(ValueError, "분류 기준"):
                p.resume_results(history, [article("1")], "new rules", "{}", "gpt-6.1-sol", "xhigh", True)

    def test_excluded_excel_audit(self):
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "output.xlsx"
            p.export_xlsx(path, [article("1"), article("2", p.EXCLUDED)])
            wb = load_workbook(path)
            self.assertEqual(wb["Articles"].max_row, 3)
            self.assertEqual(wb["Articles"]["A3"].value, "2")
            self.assertEqual(wb["Articles"]["B3"].value, p.EXCLUDED)
            self.assertEqual(wb["Articles"]["G3"].value, "근거")
            self.assertEqual(wb["Excluded"]["A2"].value, "2")
            wb.close()


if __name__ == "__main__":
    unittest.main()
