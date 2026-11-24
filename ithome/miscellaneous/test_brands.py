import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import process_news as p
from brand_dictionary import load_brands, with_brands, normalize_brands


class Tests(unittest.TestCase):
    def test_dictionary_changes_invalidate_translation_cache(self):
        row = dict(id='1', title_zh='比亚迪', body_zh='正文', published_at='2026-11-22T09:00:00+08:00', url='https://www.ithome.com/1.htm')
        first = [dict(preferred='BYD', aliases=['比亚迪'])]
        second = [dict(preferred='비야디', aliases=['比亚迪', 'BYD'])]
        self.assertNotEqual(p.cache_key(row, with_brands('rules',first),'{}','test','medium','v1'),
                            p.cache_key(row, with_brands('rules',second),'{}','test','medium','v1'))

    def test_conflicting_alias_fails_before_translation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'brands.json'
            path.write_text(json.dumps([dict(preferred='BYD',aliases=['比亚迪']), dict(preferred='비야디',aliases=['比亚迪'])]))
            with self.assertRaisesRegex(ValueError,'Conflicting'):
                load_brands(path)

    def test_legacy_offline_render_uses_current_dictionary_without_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/'articles.jsonl'
            row=dict(id='1',title_zh='比亚迪新车',body_zh='正文',published_at='2026-11-22T09:00:00+08:00',
                     url='https://www.ithome.com/1.htm',category='신차 출시',title_ko='비야디 신차',classification_reason='출시')
            source.write_text(json.dumps(row))
            history=root/'history'; history.mkdir()
            p.dump(history/'manifest.json',dict(model='old-model',effort='medium',cli_version='old-cli'))
            p.atomic_text(history/'prompt_used.md','legacy prompt without dictionary')
            p.atomic_text(history/'schema_used.json',(p.ROOT/'schemas/article_result.json').read_text())
            p.atomic_text(history/'classified.jsonl',json.dumps(row))
            with patch.object(p,'run_process',side_effect=AssertionError('No CLI')),contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(p.main([str(source),'--resume-from',str(history),'--offline','--no-xlsx',
                                        '--output',str(root/'out'),'--cache',str(root/'cache')]),0)
            output=next((root/'out').iterdir())
            result=json.loads((output/'classified.jsonl').read_text())
            self.assertEqual(result['title_ko'],'BYD 신차')
            self.assertEqual(result['title_zh'],row['title_zh'])
            self.assertEqual(json.loads((output/'manifest.json').read_text())['actual_calls'],0)
            self.assertEqual((history/'classified.jsonl').read_text(),json.dumps(row))

    def test_title_is_stable_after_repeated_render(self):
        brands=load_brands()
        first=normalize_brands('홍멍즈싱, 비야디, 广汽传祺, GWM',brands)
        self.assertEqual(first,'훙멍즈싱, BYD, 광치 트럼치, 창청')
        self.assertEqual(normalize_brands(first,brands),first)


if __name__ == '__main__':
    unittest.main()
