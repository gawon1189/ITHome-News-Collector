import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import job
import processing as p
from brand_dictionary import load_brands, with_brands, normalize_brands
from mail_view import make_message, render_email

DAY = '2026-11-22'
ARTICLE = dict(id='1', title_zh='比亚迪新车', body_zh='正文', published_at=DAY+'T09:00:00+08:00',
               url='https://www.ithome.com/1.htm')
ANSWER = dict(article_id='1', category='신차 출시', title_ko='비야디 <신차> & 공개', reason='출시')


class Store:
    def __init__(self):
        self.data = {}
    def get(self, key):
        return self.data.get(key)
    def put(self, key, value, generation=None):
        self.data[key] = value
        return 1
    def json(self, key, value, generation=None):
        return self.put(key, json.dumps(value, ensure_ascii=False).encode(), generation)
    def read_json(self, key):
        value = self.get(key)
        return None if value is None else json.loads(value)
    def delete(self, key, generation):
        del self.data[key]


def crawl(argv):
    folder = Path(argv[argv.index('--output')+1])/'run'
    folder.mkdir(parents=True)
    p.atomic_text(folder/'articles.jsonl', json.dumps(ARTICLE)+'\n')
    p.dump(folder/'manifest.json', dict(traversal_complete=True, interval_closed=True, errors=0, collected=1,
        start_inclusive=DAY+'T00:00:00+08:00', end_exclusive='2026-11-23T00:00:00+08:00'))
    return 0


class Runner:
    model, effort = 'test', 'medium'
    def call_many(self, *args):
        return [ANSWER]


def build(store, publish=True):
    with tempfile.TemporaryDirectory() as tmp, patch.object(job.crawler, 'main', side_effect=crawl), patch.object(job, 'OpenAI', return_value=Runner()):
        return job.build_report(store, DAY, Path(tmp), publish=publish)


class Tests(unittest.TestCase):
    def test_missing_link_does_not_block_daily_translation_and_email(self):
        for status in (404, 410, 500):
            with self.subTest(status=status):
                store = Store()
                good = dict(id='1', url=ARTICLE['url'], list_timestamp=ARTICLE['published_at'])
                bad = dict(id='1034019', url='https://www.ithome.com/1/034/019.htm', list_timestamp=ARTICLE['published_at'])
                response = requests.Response()
                response.status_code, response.url = status, bad['url']
                error = requests.HTTPError(f'HTTP {status}', response=response)
                env = dict(MAIL_TO='reader@example.com', MAIL_FROM='sender@example.com', SMTP_HOST='example.com',
                           SMTP_PORT='465', SMTP_USER='test', SMTP_PASSWORD='test')
                with patch.dict(os.environ, env, clear=True), patch.object(job, 'Store', return_value=store), \
                        patch.object(job.crawler, 'discover', return_value=([bad, good], 'crossed_start_boundary', 1)), \
                        patch.object(job.crawler.Client, 'request', side_effect=[error, Mock(text='detail')]), \
                        patch.object(job.crawler, 'parse_article', return_value={**ARTICLE, 'image_urls': []}), \
                        patch.object(job, 'OpenAI', return_value=Runner()) as backend, \
                        patch.object(Runner, 'call_many', return_value=[ANSWER]) as translate, \
                        patch.object(job, 'smtp_send') as send, contextlib.redirect_stdout(io.StringIO()):
                    code = job.main(['--date', DAY])
                if status == 500:
                    self.assertEqual(code, 2)
                    backend.assert_not_called()
                    send.assert_not_called()
                    self.assertIsNone(store.read_json(f'state/reports/{DAY}.json'))
                    continue
                self.assertEqual(code, 0)
                self.assertEqual([r['id'] for r in translate.call_args.args[0]], ['1'])
                self.assertEqual(send.call_count, 1)
                report = store.read_json(f'state/reports/{DAY}.json')
                manifest = store.read_json(report['prefix']+'/manifest.json')
                self.assertEqual(manifest['source_manifest']['skipped_count'], 1)
                skipped_key = next(k for k in store.data if k.startswith('raw/') and k.endswith('/skipped_articles.json'))
                self.assertEqual(store.read_json(skipped_key)[0]['url'], bad['url'])
                for name in ('email.txt', 'email.html'):
                    self.assertIn('접근 불가 링크 1건 건너뜀', send.call_args.args[2][name].decode())
                with tempfile.TemporaryDirectory() as tmp:
                    rendered = job.render_report(store, DAY, report, Path(tmp))
                self.assertIn('접근 불가 링크 1건 건너뜀', store.get(rendered['prefix']+'/email.txt').decode())

    def test_source_check_rejects_unaccounted_or_nonterminal_skips(self):
        manifest = dict(traversal_complete=True, interval_closed=True, errors=0, collected=1, candidates=2,
                        start_inclusive=DAY+'T00:00:00+08:00', end_exclusive='2026-11-23T00:00:00+08:00')
        self.assertFalse(job.check_source(manifest, [ARTICLE], DAY))
        manifest.update(skipped_count=1, skipped_articles=[dict(stage='article', http_status=404)])
        self.assertTrue(job.check_source(manifest, [ARTICLE], DAY))
        manifest['skipped_articles'][0]['http_status'] = 503
        self.assertFalse(job.check_source(manifest, [ARTICLE], DAY))

    def test_all_unavailable_links_produce_audited_empty_report(self):
        store = Store()
        response = requests.Response()
        response.status_code = 404
        item = dict(id='1034019', url='https://www.ithome.com/1/034/019.htm')
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(job.crawler, 'discover', return_value=([item], 'crossed_start_boundary', 1)), \
                patch.object(job.crawler.Client, 'request', side_effect=requests.HTTPError('missing', response=response)), \
                patch.object(job, 'OpenAI', return_value=Runner()), \
                patch.object(Runner, 'call_many', side_effect=AssertionError('No articles to translate')), \
                contextlib.redirect_stdout(io.StringIO()):
            report = job.build_report(store, DAY, Path(tmp))
        self.assertTrue(report['complete'])
        self.assertIn('링크가 모두 HTTP 404/410', store.get(report['prefix']+'/email.txt').decode())
        with patch.object(job, 'smtp_send') as send:
            self.assertEqual(job.deliver(store, DAY, report, ['reader@example.com']), 0)
            self.assertEqual(send.call_count, 1)

    def test_draft_does_not_replace_daily_and_can_be_rendered_without_model(self):
        store = Store()
        original = build(store)
        draft = build(store, publish=False)
        self.assertEqual(store.read_json(f'state/reports/{DAY}.json'), original)
        self.assertNotEqual(draft['report_id'], original['report_id'])
        brands = [dict(preferred='비야디', aliases=['BYD', '比亚迪'])]
        with tempfile.TemporaryDirectory() as tmp, patch.object(job, 'OpenAI', side_effect=AssertionError('No API')), patch.object(job.crawler, 'main', side_effect=AssertionError('No crawl')), patch.object(job, 'load_brands', return_value=brands):
            rendered = job.render_report(store, DAY, draft, Path(tmp))
        self.assertIn('비야디', store.get(rendered['prefix']+'/news.txt').decode())
        self.assertIn('比亚迪新车', store.get(rendered['prefix']+'/news.txt').decode())
        self.assertEqual(store.read_json(f'state/reports/{DAY}.json'), original)
        self.assertEqual(rendered['parent'], draft['prefix'])

    def test_rebuild_cache_and_refresh(self):
        store = Store()
        build(store)
        with tempfile.TemporaryDirectory() as tmp, patch.object(job.crawler, 'main', side_effect=crawl), patch.object(Runner, 'call_many', return_value=[ANSWER]) as call, patch.object(job, 'OpenAI', return_value=Runner()):
            job.build_report(store, DAY, Path(tmp), publish=False)
            call.assert_not_called()
        with tempfile.TemporaryDirectory() as tmp, patch.object(job.crawler, 'main', side_effect=crawl), patch.object(Runner, 'call_many', return_value=[ANSWER]) as call, patch.object(job, 'OpenAI', return_value=Runner()):
            job.build_report(store, DAY, Path(tmp), publish=False, refresh=True)
            self.assertEqual(call.call_count, 1)

    def test_failed_rebuild_keeps_original(self):
        store = Store()
        original = build(store)
        with tempfile.TemporaryDirectory() as tmp, patch.object(job.crawler, 'main', side_effect=crawl), patch.object(job, 'OpenAI', return_value=Runner()), patch.object(Runner, 'call_many', side_effect=RuntimeError('failed')):
            result = job.build_report(store, DAY, Path(tmp), publish=False, refresh=True)
        self.assertIsNone(result)
        self.assertEqual(store.read_json(f'state/reports/{DAY}.json'), original)

    def test_preview_and_render_need_no_smtp_or_api(self):
        store = Store()
        original = build(store)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True), patch.object(job, 'Store', return_value=store), patch.object(job, 'smtp_send', side_effect=AssertionError('No send')), patch.object(job, 'OpenAI', side_effect=AssertionError('No API')), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(job.main(['--mode','preview','--date',DAY,'--output',tmp]), 0)
            self.assertTrue((Path(tmp)/DAY/original['report_id']/'email.html').exists())
            self.assertEqual(job.main(['--mode','render','--date',DAY]), 0)

    def test_rebuild_mode_never_sends_or_replaces_daily(self):
        store = Store()
        original = build(store)
        with patch.dict(os.environ, {}, clear=True), patch.object(job, 'Store', return_value=store), patch.object(job.crawler,'main',side_effect=crawl), patch.object(job,'OpenAI',return_value=Runner()), patch.object(job,'smtp_send',side_effect=AssertionError('No send')), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(job.main(['--mode','rebuild','--date',DAY]),0)
        self.assertFalse(json.loads(out.getvalue())['sent'])
        self.assertEqual(store.read_json(f'state/reports/{DAY}.json'), original)

    def test_corrupt_saved_rows_block_render(self):
        store = Store()
        original = build(store)
        store.put(original['prefix']+'/classified.jsonl', b'')
        with tempfile.TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError,'checksum'):
            job.render_report(store, DAY, original, Path(tmp))

    def test_legacy_report_render_and_resend(self):
        store = Store()
        original = build(store)
        legacy = {k:v for k,v in original.items() if k != 'report_id'}
        legacy['hashes'] = {k:v for k,v in legacy['hashes'].items() if k in ('news.txt','classified.xlsx')}
        with tempfile.TemporaryDirectory() as tmp:
            rendered = job.render_report(store, DAY, legacy, Path(tmp))
        self.assertIn('email.html',rendered['hashes'])
        with patch.object(job,'smtp_send') as send:
            self.assertEqual(job.deliver(store,DAY,legacy,['a@example.com']),0)
            self.assertEqual(send.call_count,1)

    def test_revision_send_id_is_idempotent_and_bound_to_report(self):
        store = Store()
        first = build(store,False)
        second = build(store,False)
        with patch.object(job,'smtp_send') as send:
            self.assertEqual(job.deliver(store,DAY,first,['a@example.com'],'fix-1',True),0)
            self.assertEqual(job.deliver(store,DAY,first,['a@example.com'],'fix-1',True),0)
            self.assertEqual(send.call_count,1)
            self.assertTrue(send.call_args.kwargs['revised'])
            with self.assertRaisesRegex(ValueError,'another report'):
                job.deliver(store,DAY,second,['a@example.com'],'fix-1',True)

    def test_revision_requires_explicit_send_id(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            job.main(['--mode','resend','--date',DAY,'--report-id','a'*32])

    def test_email_content_and_attachments(self):
        row = {**ARTICLE, **ANSWER, 'classification_reason':'출시'}
        text,html = render_email(DAY,[row])
        self.assertIn('신차 출시 1건',text)
        self.assertIn('수집 1건 · 포함 1건 · 제외 0건',text)
        self.assertIn('&lt;신차&gt; &amp;',html)
        self.assertIn('href="https://www.ithome.com/1.htm"',html)
        files={'news.txt':b'news','classified.xlsx':b'xlsx','email.txt':text.encode(),'email.html':html.encode()}
        msg=make_message('a@example.com','b@example.com',DAY,files,'<test>',True)
        self.assertIn('[수정본]',msg['Subject'])
        self.assertIsNotNone(msg.get_body(preferencelist=('html',)))
        self.assertIsNotNone(msg.get_body(preferencelist=('plain',)))
        self.assertEqual([a.get_filename() for a in msg.iter_attachments()],[f'ithome_{DAY}_news.txt',f'ithome_{DAY}_classified.xlsx'])
        self.assertEqual(list(msg.iter_attachments())[1].get_payload(decode=True),b'xlsx')

    def test_empty_and_excluded_only_mail(self):
        self.assertIn('수집된 기사가 없습니다',render_email(DAY,[])[0])
        row={**ARTICLE,'category':'제외','title_ko':''}
        self.assertIn('포함할 기사가 없습니다',render_email(DAY,[row])[0])
        self.assertNotIn(ARTICLE['url'],render_email(DAY,[row])[1])

    def test_brand_assets_match_and_aliases_are_safe(self):
        local=p.ROOT/'ithome' if (p.ROOT/'ithome').is_dir() else p.ROOT.parent/'ithome'
        self.assertEqual((local/'config/brands.json').read_bytes(),(p.ROOT/'config/brands.json').read_bytes())
        self.assertEqual((local/'brand_dictionary.py').read_bytes(),(p.ROOT/'brand_dictionary.py').read_bytes())
        brands=load_brands()
        self.assertEqual(normalize_brands('비야디와 GWM, 홍멍즈싱',brands),'BYD와 창청, 훙멍즈싱')
        self.assertEqual(normalize_brands('BYDSEAL 광치 트럼치',brands),'BYDSEAL 광치 트럼치')
        self.assertEqual(with_brands(with_brands('rules',brands),brands),with_brands('rules',brands))


if __name__ == '__main__':
    unittest.main()
