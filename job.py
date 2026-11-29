"""Cloud Run entry point. Configuration comes from environment variables."""
import argparse
import hashlib
import json
import logging
import os
import re
import smtplib
import ssl
import tempfile
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

import requests
import crawler
import processing as p
from brand_dictionary import load_brands, with_brands, apply_brands
from mail_view import render_email, make_message

# 선택 사항: 환경변수 대신 직접 지정하려면 버킷 이름만 입력하세요(gs:// 제외).
GCS_BUCKET = ""
# 선택 사항: 버킷 내부 공통 경로. 빈 문자열이면 버킷 루트 아래에 저장합니다.
GCS_PREFIX = ""
LOG = logging.getLogger("news_job")


def required(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"Missing environment variable: {name}")
    return value


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Store:
    def __init__(self):
        from google.cloud import storage
        self.bucket = storage.Client().bucket(os.environ.get("GCS_BUCKET") or GCS_BUCKET or required("GCS_BUCKET"))
        self.prefix = os.environ.get("GCS_PREFIX", GCS_PREFIX).strip("/")

    def blob(self, key):
        return self.bucket.blob("/".join(filter(None, [self.prefix, key])))

    def get(self, key):
        from google.api_core.exceptions import NotFound
        try:
            return self.blob(key).download_as_bytes()
        except NotFound:
            return None

    def put(self, key, data, generation=None):
        blob = self.blob(key)
        kwargs = {} if generation is None else {"if_generation_match": generation}
        blob.upload_from_string(data, **kwargs)
        return int(blob.generation)

    def json(self, key, value, generation=None):
        return self.put(key, json.dumps(value, ensure_ascii=False).encode(), generation)

    def read_json(self, key):
        raw = self.get(key)
        return None if raw is None else json.loads(raw)

    def delete(self, key, generation):
        self.blob(key).delete(if_generation_match=generation)


def is_conflict(exc):
    return getattr(exc, "code", None) in (409, 412)


class OpenAI(p.ArticleTranslator):
    def __init__(self):
        self.key = required("OPENAI_API_KEY")
        self.model = os.environ.get("OPENAI_MODEL", "gpt-6-astra")
        self.effort = os.environ.get("OPENAI_REASONING_EFFORT", "medium")

    def execute(self, articles, prompt, schema_text, log_path):
        payload = dict(model=self.model, reasoning={"effort": self.effort},
                       instructions=prompt, input=p.article_request(articles), store=False,
                       text={"format": {"type": "json_schema", "name": "article_result",
                                        "strict": True, "schema": json.loads(schema_text)}})
        # MD 지침과 브랜드 사전을 사용합니다. 웹 검색 도구는 연결하지 않습니다.
        try:
            response = requests.post("https://api.openai.com/v1/responses",
                headers={"Authorization": f"Bearer {self.key}"}, json=payload,
                timeout=(15, int(os.environ.get("OPENAI_TIMEOUT", "300"))), allow_redirects=False)
        except requests.RequestException as exc:
            raise RuntimeError(f"OpenAI transport error: {type(exc).__name__}") from None
        if response.status_code != 200:
            raise RuntimeError(f"OpenAI HTTP {response.status_code}")
        result = response.json()
        p.dump(log_path, {k: result.get(k) for k in ("id", "model", "status", "usage")})
        LOG.info("OpenAI status=%s usage=%s", result.get("status"), result.get("usage"))
        if result.get("status") != "completed":
            raise ValueError("OpenAI response not completed")
        text = "".join(part["text"] for item in result.get("output", [])
                       if item.get("type") == "message" for part in item.get("content", [])
                       if part.get("type") == "output_text")
        return json.loads(text)


def upload_tree(store, local, prefix):
    for file in sorted(local.rglob("*")):
        if file.is_file():
            store.put(f"{prefix}/{file.relative_to(local).as_posix()}", file.read_bytes())


def check_source(manifest, rows, day):
    start = crawler.boundary(day)
    end = start + timedelta(days=1)
    skipped = manifest.get("skipped_articles", [])
    if not isinstance(skipped, list) or any(not isinstance(s, dict) or s.get("stage") != "article"
                                           or s.get("http_status") not in (404, 410) for s in skipped):
        return False
    return (manifest.get("traversal_complete") is True and manifest.get("interval_closed") is True
            and manifest.get("errors") == 0 and manifest.get("collected") == len(rows)
            and manifest.get("skipped_count", 0) == len(skipped)
            and manifest.get("candidates", len(rows) + len(skipped)) == len(rows) + len(skipped)
            and manifest.get("start_inclusive") == start.isoformat()
            and manifest.get("end_exclusive") == end.isoformat()
            and all(start <= datetime.fromisoformat(a["published_at"]) < end for a in rows))


def build_report(store, day, workspace, *, publish=True, refresh=False):
    run = uuid.uuid4().hex
    raw = workspace / "raw"
    rc = crawler.main(["--date", day, "--output", str(raw)])
    folder, = raw.iterdir()
    upload_tree(store, folder, f"raw/{day}/{run}")
    manifest = json.loads((folder / "manifest.json").read_text())
    rows = p.read_articles(folder / "articles.jsonl")
    if rc != 0 or not check_source(manifest, rows, day):
        LOG.error("Incomplete collection: no daily email")
        return None
    if manifest.get("skipped_count", 0):
        LOG.warning("Continuing with %s collected articles; skipped %s unavailable links (HTTP 404/410)",
                    len(rows), manifest["skipped_count"])
    output = workspace / "result"
    output.mkdir()
    brands = load_brands()
    prompt = with_brands((p.ROOT / "prompts/classify_translate.md").read_text(), brands)
    schema = (p.ROOT / "schemas/article_result.json").read_text()
    template = p.read_template(p.ROOT / "templates/news_format.json")
    runner = OpenAI()
    answers, pending, errors = {}, [], []
    keys = {a['id']: p.cache_key(a, prompt, schema, runner.model, runner.effort, 'openai-responses-v1') for a in rows}
    for article in rows:
        try:
            cached = None if refresh else store.read_json(f"cache/{keys[article['id']]}.json")
            if cached is not None:
                answers[article['id']] = p.validate_result(cached, article['id'])
                continue
        except (ValueError, TypeError, KeyError):
            LOG.warning("Invalid cache id=%s", article['id'])
        pending.append(article)
    size = int(os.environ.get("BATCH_SIZE", "4"))
    if size < 1:
        raise ValueError("BATCH_SIZE must be positive")
    for index, batch in enumerate(p.make_batches(pending, size, 24000), 1):
        try:
            results = runner.call_many(batch, prompt, schema, output / "logs" / f"{index}.json")
        except Exception as exc:
            # 외부 API/응답 실패는 다음 배치를 중단시키지 않습니다.
            errors.append({"ids": [a['id'] for a in batch], "error_type": type(exc).__name__})
            LOG.error("Batch %s failed (%s); continuing", index, type(exc).__name__)
            continue
        for a, result in zip(batch, results):
            store.json(f"cache/{keys[a['id']]}.json", result)
            answers[a['id']] = result
    translated = [{**a, "category": answers[a['id']]['category'],
                   "title_ko": answers[a['id']]['title_ko'],
                   "classification_reason": answers[a['id']]['reason'],
                   "processing_cache_key": keys[a['id']]} for a in rows if a['id'] in answers]
    translated = p.ordered(apply_brands(translated, brands))
    complete = len(translated) == len(rows) and not errors
    prefix = f"results/{day}/{run}"
    p.dump(output / "manifest.json", dict(date=day, complete=complete, source_manifest=manifest,
        input_count=len(rows), completed_count=len(translated), errors=errors,
        model=runner.model, effort=runner.effort))
    p.atomic_text(output / "prompt_used.md", prompt)
    p.atomic_text(output / "schema_used.json", schema)
    p.dump(output / "template_used.json", template)
    p.dump(output / "brands_used.json", brands)
    p.atomic_text(output / "classified.jsonl", ''.join(json.dumps(a, ensure_ascii=False)+'\n' for a in translated))
    suffix = '' if complete else '.partial'
    p.atomic_text(output / f"news{suffix}.txt", p.render_news(translated, template))
    p.export_xlsx(output / f"classified{suffix}.xlsx", translated)
    if complete:
        write_mail_views(output, day, translated, manifest.get("skipped_count", 0))
    upload_tree(store, output, prefix)
    if not complete:
        LOG.error("Incomplete translation: %s/%s; no daily email", len(translated), len(rows))
        return None
    return save_report(store, day, run, prefix, output, publish=publish)


def write_mail_views(output, day, rows, skipped_count=0):
    text, html = render_email(day, rows, skipped_count=skipped_count)
    p.atomic_text(output / "email.txt", text)
    p.atomic_text(output / "email.html", html)


def save_report(store, day, run, prefix, output, *, publish=False, parent=None):
    names = ("news.txt", "classified.xlsx", "classified.jsonl", "email.txt", "email.html", "manifest.json")
    report = dict(date=day, report_id=run, prefix=prefix, complete=True, parent=parent,
                  created_at=datetime.now(p.CHINA).isoformat(),
                  hashes={name: digest_bytes((output / name).read_bytes()) for name in names})
    store.json(f"state/revisions/{day}/{run}.json", report, 0)
    if publish:
        store.json(f"state/reports/{day}.json", report)
    LOG.info("Report ready: report_id=%s preview=%s/email.html (email not sent by generation)", run, prefix)
    return report


def report_file(store, report, name):
    data = store.get(f"{report['prefix']}/{name}")
    expected = report.get("hashes", {}).get(name)
    if data is None or (expected is not None and digest_bytes(data) != expected):
        raise ValueError(f"Saved report missing or checksum mismatch: {name}")
    return data


def render_report(store, day, report, workspace):
    """Reformat saved classifications without crawling or invoking a model."""
    if not report or report.get("complete") is not True or report.get("date") != day:
        raise ValueError("No complete saved report for date")
    output = workspace / "result"
    output.mkdir()
    p.atomic_text(output / "classified.jsonl", report_file(store, report, "classified.jsonl").decode("utf-8"))
    rows = p.read_articles(output / "classified.jsonl")
    for row in rows:
        result = p.validate_result(dict(article_id=row["id"], category=row["category"],
            title_ko=row["title_ko"], reason=row["classification_reason"]), row["id"])
        row["title_ko"] = result["title_ko"]
    manifest = json.loads(report_file(store, report, "manifest.json"))
    if (manifest.get("completed_count") != len(rows) or manifest.get("input_count") != len(rows)
            or not check_source(manifest.get("source_manifest", {}), rows, day)):
        raise ValueError("Saved classification is incomplete")
    brands = load_brands()
    rows = p.ordered(apply_brands(rows, brands))
    template = p.read_template(p.ROOT / "templates/news_format.json")
    run = uuid.uuid4().hex
    prefix = f"results/{day}/{run}"
    p.dump(output / "manifest.json", {**manifest, "rendered_from": report["prefix"], "render_only": True})
    for name in ("prompt_used.md", "schema_used.json"):
        p.atomic_text(output / name, report_file(store, report, name).decode("utf-8"))
    p.dump(output / "template_used.json", template)
    p.dump(output / "brands_used.json", brands)
    p.atomic_text(output / "classified.jsonl", ''.join(json.dumps(a, ensure_ascii=False)+'\n' for a in rows))
    p.atomic_text(output / "news.txt", p.render_news(rows, template))
    p.export_xlsx(output / "classified.xlsx", rows)
    write_mail_views(output, day, rows, manifest.get("source_manifest", {}).get("skipped_count", 0))
    upload_tree(store, output, prefix)
    return save_report(store, day, run, prefix, output, parent=report["prefix"])


def digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


def recipients():
    values = sorted(set(v.strip() for v in required("MAIL_TO").split(",") if v.strip()))
    for value in values + [required("MAIL_FROM")]:
        if not re.fullmatch(r"[^\s<>@,;]+@[^\s<>@,;]+", value):
            raise ValueError("MAIL_TO/MAIL_FROM must contain plain email addresses")
    return values


def smtp_send(recipient, day, files, message_id, revised=False):
    msg = make_message(required('MAIL_FROM'), recipient, day, files, message_id, revised)
    host, port = required('SMTP_HOST'), int(required('SMTP_PORT'))
    mode = os.environ.get('SMTP_SECURITY', 'ssl')
    context = ssl.create_default_context()
    connection = (smtplib.SMTP_SSL(host, port, timeout=60, context=context) if mode == 'ssl'
                  else smtplib.SMTP(host, port, timeout=60))
    try:
        if mode == 'starttls':
            connection.starttls(context=context)
        connection.login(required('SMTP_USER'), required('SMTP_PASSWORD'))
        refused = connection.send_message(msg, from_addr=required('MAIL_FROM'), to_addrs=[recipient])
        if refused:
            raise RuntimeError('SMTP recipient refused')
    finally:
        # QUIT 실패가 이미 수락된 메시지를 실패로 바꾸지 않게 합니다.
        connection.close()


def deliver(store, day, report, targets, edition='daily', revised=False):
    if not report or report.get('complete') is not True or report.get('date') != day:
        raise ValueError('No complete saved report for date')
    files = {}
    for name in ('news.txt', 'classified.xlsx'):
        data = store.get(f"{report['prefix']}/{name}")
        if data is None or digest_bytes(data) != report['hashes'][name]:
            raise ValueError('Saved report missing or checksum mismatch')
        files[name] = data
    for name in ('email.txt', 'email.html'):
        if name in report['hashes']:
            files[name] = report_file(store, report, name)
    uncertain = False
    for recipient in targets:
        key = f"state/mail/{day}/{digest(edition)}/{digest(recipient)}.json"
        existing = store.read_json(key)
        if existing:
            if existing.get('report') != report['prefix']:
                raise ValueError('This send ID belongs to another report; use a new --resend-id')
            if existing.get('status') == 'sent':
                LOG.info('Already sent recipient_hash=%s', digest(recipient)[:12])
            else:
                uncertain = True
                LOG.error('Uncertain send; manual review required: %s', key)
            continue
        message_id = f"<{digest(day+edition+recipient)}@ithome-news.invalid>"
        state = dict(status='sending', date=day, report=report['prefix'], message_id=message_id,
                     started_at=datetime.now(p.CHINA).isoformat())
        try:
            generation = store.json(key, state, 0)
        except Exception as exc:
            if is_conflict(exc):
                uncertain = True
                continue
            raise
        try:
            smtp_send(recipient, day, files, message_id, revised=revised)
            store.json(key, {**state, 'status': 'sent', 'sent_at': datetime.now(p.CHINA).isoformat()}, generation)
            LOG.info('SMTP accepted recipient_hash=%s', digest(recipient)[:12])
        except Exception as exc:
            # sending 상태를 그대로 유지: 수락 여부를 모르면 자동 재전송하지 않습니다.
            uncertain = True
            LOG.error('Send uncertain (%s): %s', type(exc).__name__, key)
    return 3 if uncertain else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', help='China calendar date; default yesterday')
    parser.add_argument('--mode', choices=['daily', 'resend', 'rebuild', 'render', 'preview'], default='daily')
    parser.add_argument('--resend-id', help='Explicit new send edition, e.g. approved-20261123-1')
    parser.add_argument('--report-id', help='Saved revision ID printed by rebuild/render')
    parser.add_argument('--refresh', action='store_true', help='Rebuild: bypass translation cache')
    parser.add_argument('--output', type=Path, help='Preview: local output directory')
    args = parser.parse_args(argv)
    if args.mode != 'daily' and not args.date:
        parser.error('This mode requires --date')
    if args.report_id and (args.mode not in ('resend', 'render', 'preview') or not re.fullmatch(r'[0-9a-f]{32}', args.report_id)):
        parser.error('--report-id requires resend/render/preview and a 32-character revision ID')
    if args.mode == 'resend' and args.report_id and not args.resend_id:
        parser.error('Sending a revision requires an explicit --resend-id')
    if args.refresh and args.mode != 'rebuild':
        parser.error('--refresh requires --mode rebuild')
    if args.output and args.mode != 'preview':
        parser.error('--output requires --mode preview')
    if args.resend_id and args.mode != 'resend':
        parser.error('--resend-id requires --mode resend')
    day = args.date or (datetime.now(p.CHINA).date()-timedelta(days=1)).isoformat()
    if date.fromisoformat(day).isoformat() != day or date.fromisoformat(day) >= datetime.now(p.CHINA).date():
        raise ValueError('Date must be a completed China calendar day')
    targets = []
    if args.mode in ('daily', 'resend'):
        targets = recipients()
        if not targets:
            raise ValueError('MAIL_TO requires at least one recipient')
        for name in ('SMTP_HOST', 'SMTP_PORT', 'SMTP_USER', 'SMTP_PASSWORD'):
            required(name)
        if os.environ.get('SMTP_SECURITY', 'ssl') not in ('ssl', 'starttls'):
            raise ValueError('SMTP_SECURITY must be ssl or starttls')
        if not 1 <= int(required('SMTP_PORT')) <= 65535:
            raise ValueError('Invalid SMTP_PORT')
    store = Store()
    lock = f'state/locks/{day}.json'
    try:
        generation = store.json(lock, dict(started_at=datetime.now(p.CHINA).isoformat(),
            execution=os.environ.get('CLOUD_RUN_EXECUTION', 'local'), owner=uuid.uuid4().hex), 0)
    except Exception as exc:
        if is_conflict(exc):
            LOG.error('Date locked; inspect existing execution before clearing %s', lock)
            return 4
        raise
    try:
        key = f'state/revisions/{day}/{args.report_id}.json' if args.report_id else f'state/reports/{day}.json'
        report = store.read_json(key)
        if args.mode == 'rebuild' or (report is None and args.mode == 'daily'):
            with tempfile.TemporaryDirectory() as tmp:
                report = build_report(store, day, Path(tmp), publish=args.mode == 'daily', refresh=args.refresh)
        if report is None:
            LOG.error('No complete report; email not sent')
            return 2
        if report.get('complete') is not True or report.get('date') != day:
            raise ValueError('Invalid saved report')
        if args.mode == 'render':
            with tempfile.TemporaryDirectory() as tmp:
                report = render_report(store, day, report, Path(tmp))
        if args.mode in ('rebuild', 'render'):
            print(json.dumps(dict(report_id=report['report_id'], prefix=report['prefix'],
                                 preview=report['prefix']+'/email.html', sent=False), ensure_ascii=False, indent=2))
            return 0
        if args.mode == 'preview':
            output = (args.output or Path('previews')) / day / (report.get('report_id') or 'original')
            output.mkdir(parents=True, exist_ok=True)
            for name in ('news.txt', 'classified.xlsx', 'email.txt', 'email.html'):
                if name in report['hashes']:
                    (output / name).write_bytes(report_file(store, report, name))
            if 'email.html' not in report['hashes']:
                files = {name: (output/name).read_bytes() for name in ('news.txt', 'classified.xlsx')}
                msg = make_message('preview@example.invalid', 'preview@example.invalid', day, files, '<preview>')
                p.atomic_text(output / 'email.html', msg.get_body(preferencelist=('html',)).get_content())
            print(f"Preview saved: {output.resolve() / 'email.html'} (no email sent)")
            return 0
        return deliver(store, day, report, targets, args.resend_id or 'daily', revised=bool(args.report_id))
    finally:
        store.delete(lock, generation)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    try:
        code = main()
    except Exception as exc:
        # 인증 정보를 담을 수 있는 외부 예외 본문은 출력하지 않습니다.
        LOG.error('Job failed: %s', type(exc).__name__)
        code = 1
    LOG.info('Job finished exit_code=%s', code)
    raise SystemExit(code)
