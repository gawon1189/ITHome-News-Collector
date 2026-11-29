"""智车之家最新 -> original Chinese articles, JSONL and XLSX. Python 3.11+."""
from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo
from excel_utils import excel_chunks

import requests
from bs4 import BeautifulSoup
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

BASE = "https://auto.ithome.com/"
TZ = ZoneInfo("Asia/Shanghai")
ARTICLE_PATH = re.compile(r"/([0-9]+)/(\d{3})/(\d{3})\.htm$")
BAD_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
LOG = logging.getLogger("ithome")


def boundary(value: str, end: bool = False) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    if end and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        dt += timedelta(days=1)
    return dt.astimezone(TZ)


def article_id(url: str) -> str:
    m = ARTICLE_PATH.search(urlparse(url).path)
    if not m or urlparse(url).hostname not in {"www.ithome.com", "auto.ithome.com"}:
        raise ValueError(f"Unexpected article URL: {url}")
    return "".join(m.groups())


def parse_list(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    root = soup.select_one("#list .bl") or soup
    result = []
    cards = root.select(".c[data-ot]")
    for card in cards:
        link = card.select_one("h2 a")
        if not link:
            raise ValueError("List card missing title link")
        url = urljoin(BASE, link["href"])
        raw = card["data-ot"]
        published = datetime.fromisoformat(raw).astimezone(TZ)
        parsed = urlparse(url)
        if parsed.hostname == "live.ithome.com" and re.fullmatch(r"/item/[0-9]+\.htm", parsed.path):
            LOG.info("Skipping live broadcast: %s", url)
            item_id = None  # Keep its timestamp for pagination.
        else:
            item_id = article_id(url)
        result.append(dict(id=item_id, url=url, list_title=link.get_text(strip=True),
                           list_timestamp=raw, published=published))
    return result


def parse_article(html: str, item: dict) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    title, stamp, body = (soup.select_one(s) for s in ("h1", "#pubtime_baidu", "#paragraph"))
    if title is None or stamp is None or body is None:
        raise ValueError("Missing h1 / #pubtime_baidu / #paragraph; blocked page or changed HTML")
    published = datetime.strptime(stamp.get_text(strip=True), "%Y/%m/%d %H:%M:%S").replace(tzinfo=TZ)
    images = []
    for img in body.select("img"):
        src = img.get("data-original") or img.get("data-src") or img.get("src")
        if not src:
            continue
        src = urljoin(item["url"], src)
        if urlparse(src).scheme in {"http", "https"} and "/images/v2/t.png" not in src and src not in images:
            images.append(src)
    for node in body.select("script, style, noscript"):
        node.decompose()
    # Keep paragraph/table boundaries without splitting every inline <strong>.
    for node in body.select("br"):
        node.replace_with("\n")
    for node in body.select("p, div, li, tr, h2, h3, h4, blockquote"):
        node.append("\n")
    for node in body.select("td, th"):
        node.append("\t")
    text = "\n".join(line.strip() for line in body.get_text().splitlines() if line.strip())
    if not text:
        raise ValueError("Empty article body")
    return dict(id=item["id"], title_zh=title.get_text(strip=True), url=item["url"],
                published_at=published.isoformat(), list_timestamp=item["list_timestamp"],
                body_zh=text, image_urls=images,
                fetched_at=datetime.now(TZ).isoformat(), title_ko="", category="")


class Client:
    def __init__(self, delay: float, retries: int):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "IThomeResearchCollector/1.0 (personal research)",
                                     "Referer": BASE})
        self.delay, self.retries, self.last = delay, retries, 0.0

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        for attempt in range(self.retries + 1):
            time.sleep(max(0, self.delay - (time.monotonic() - self.last)))
            try:
                response = self.session.request(method, url, timeout=(10, 45), **kwargs)
                self.last = time.monotonic()
                response.raise_for_status()
                response.encoding = "utf-8"
                return response
            except requests.RequestException as exc:
                self.last = time.monotonic()
                # Missing/gone resources will not recover through immediate retries.
                status = exc.response.status_code if exc.response is not None else None
                if status in (404, 410) or attempt == self.retries:
                    raise
                time.sleep(min(30, 2 ** (attempt + 1)))
        raise RuntimeError("unreachable")


def discover(client: Client, start: datetime, end: datetime, max_pages: int,
             errors: list, cache: Path) -> tuple[list[dict], str, int]:
    """Walk the site's exact latest-panel cursor sequence, never search snippets."""
    candidates, seen, cursors = [], set(), set()
    cursor = None
    for page in range(1, max_pages + 1):
        try:
            if cursor is None:
                html = client.request("GET", BASE).text
            else:
                response = client.request("POST", urljoin(BASE, "category/domainpage"),
                                          params={"domain": "auto", "subdomain": "", "ot": cursor}, data="")
                payload = response.json()
                if payload.get("success") is not True:
                    raise ValueError(f"List API failed: {str(payload)[:200]}")
                content = payload["content"]
                if content["count"] == 0:
                    return candidates, "source_exhausted", page
                html = content["html"]
            (cache / f"list_{page:05}.html").write_text(html, encoding="utf-8")
            items = parse_list(html)
            if not items:
                raise ValueError("Nonempty page has no recognizable article cards")
            LOG.info("List page %s: %s cards, %s .. %s", page, len(items),
                     items[0]["published"], items[-1]["published"])
            for item in items:
                if item["id"] is None or item["id"] in seen:
                    continue
                seen.add(item["id"])
                # Article pages expose seconds; list timestamps also have fractional seconds.
                if start <= item["published"].replace(microsecond=0) < end:
                    candidates.append(item)
            # A whole older batch avoids stopping at a single out-of-order card.
            if all(item["published"] < start for item in items):
                return candidates, "crossed_start_boundary", page
            next_cursor = int(items[-1]["published"].timestamp() * 1000)
            if next_cursor in cursors or (cursor is not None and next_cursor >= cursor):
                raise ValueError("Pagination cursor repeated or did not move backwards")
            cursors.add(next_cursor)
            cursor = next_cursor
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            errors.append(dict(stage="list", url=BASE, error=str(exc), page=page))
            return candidates, "list_error", page
    return candidates, "max_pages_reached", max_pages


def write_xlsx(path: Path, articles: list, images: list, errors: list, manifest: dict, skipped=None):
    wb = Workbook()
    wb.remove(wb.active)
    split_bodies = [excel_chunks(a["body_zh"]) for a in articles]
    parts = max([1] + [len(chunks) for chunks in split_bodies])
    headers = ["article_id", "title_zh", "published_at_China", "url", "image_count", "title_ko", "category"]
    headers += [f"body_zh_{n + 1}" for n in range(parts)]
    rows = []
    for a, chunks in zip(articles, split_bodies):
        rows.append([a["id"], a["title_zh"], datetime.fromisoformat(a["published_at"]).replace(tzinfo=None),
                     a["url"], len(a["image_urls"]), "", ""] +
                    chunks + [""] * (parts - len(chunks)))
    tables = [("Articles", headers, rows),
              ("Images", ["article_id", "sequence", "image_url", "local_path", "status"],
               [[i.get(k, "") for k in ("article_id", "sequence", "image_url", "local_path", "status")] for i in images]),
              ("Errors", ["stage", "url", "error"], [[e.get(k, "") for k in ("stage", "url", "error")] for e in errors]),
              ("Run", ["key", "value"], [[k, json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v]
                                          for k, v in manifest.items()])]
    if skipped:
        tables.append(("Skipped", ["article_id", "url", "http_status", "reason"],
                       [[s[k] for k in ("article_id", "url", "http_status", "reason")] for s in skipped]))
    for name, columns, records in tables:
        ws = wb.create_sheet(name)
        ws.append(columns)
        for row in records:
            ws.append([BAD_XML.sub("", v) if isinstance(v, str) else v for v in row])
            for cell in ws[ws.max_row]:
                if isinstance(cell.value, str):
                    cell.data_type = "s"  # Remote text must never become an Excel formula.
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if isinstance(cell.value, datetime):
                    cell.number_format = "yyyy-mm-dd hh:mm:ss"
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="244761")
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for n, col in enumerate(columns, 1):
            width = 80 if col.startswith("body_") else 60 if col in {"title_zh", "url", "image_url", "value", "error"} else 24
            ws.column_dimensions[get_column_letter(n)].width = width
        for row in range(2, ws.max_row + 1):
            ws.row_dimensions[row].height = 60
    wb.save(path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", help="One China calendar date, YYYY-MM-DD")
    parser.add_argument("--start", help="Inclusive China date or ISO timestamp")
    parser.add_argument("--end", help="Inclusive calendar date OR exclusive ISO timestamp")
    parser.add_argument("--output", type=Path, default=Path("runs"))
    parser.add_argument("--download-images", action="store_true")
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--max-pages", type=int, default=1000)
    args = parser.parse_args(argv)
    if args.delay < 0 or args.retries < 0 or args.max_pages < 1:
        parser.error("delay/retries must be nonnegative; max-pages must be positive")
    if args.date and (args.start or args.end):
        parser.error("Use either --date or --start with --end")
    if bool(args.start) != bool(args.end):
        parser.error("--start and --end are required together")
    try:
        if args.date:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
                raise ValueError("--date must be YYYY-MM-DD")
            start, end = boundary(args.date), boundary(args.date, True)
        elif args.start:
            start, end = boundary(args.start), boundary(args.end, True)
        else:
            yesterday = (datetime.now(TZ) - timedelta(days=1)).date().isoformat()
            start, end = boundary(yesterday), boundary(yesterday, True)
        if start >= end:
            raise ValueError("Start must precede end")
    except ValueError as exc:
        parser.error(str(exc))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    out = args.output / datetime.now(TZ).strftime("%Y%m%d_%H%M%S_%f")
    cache = out / "html"
    cache.mkdir(parents=True)
    errors, articles, images, skipped = [], [], [], []
    client = Client(args.delay, args.retries)
    items, reason, pages = discover(client, start, end, args.max_pages, errors, cache)
    for index, item in enumerate(items, 1):
        LOG.info("Article %s/%s: %s", index, len(items), item["id"])
        try:
            html = client.request("GET", item["url"]).text
            (cache / f"{item['id']}.html").write_text(html, encoding="utf-8")
            article = parse_article(html, item)
            published = datetime.fromisoformat(article["published_at"])
            if not start <= published < end:
                raise ValueError("Article timestamp outside requested range; list/detail mismatch")
            articles.append(article)
        except (requests.RequestException, ValueError, KeyError) as exc:
            status = (exc.response.status_code if isinstance(exc, requests.HTTPError)
                      and exc.response is not None else None)
            if status in (404, 410):
                skipped.append(dict(stage="article", article_id=item["id"], url=item["url"],
                                    http_status=status, reason="Article unavailable (HTTP 404/410)"))
                LOG.warning("Skipping unavailable article: HTTP %s %s", status, item["url"])
                continue
            errors.append(dict(stage="article", url=item["url"], error=str(exc)))
            continue
        for seq, url in enumerate(article["image_urls"], 1):
            record = dict(article_id=item["id"], sequence=seq, image_url=url, local_path="", status="url_only")
            if args.download_images:
                try:
                    response = client.request("GET", url)
                    content_type = response.headers.get("Content-Type", "").split(";")[0].strip()
                    if not content_type.startswith("image/"):
                        raise ValueError(f"Not an image: {content_type}")
                    suffix = mimetypes.guess_extension(content_type) or ".img"
                    target = out / "images" / item["id"] / f"{seq:03}{suffix}"
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(response.content)
                    record.update(local_path=target.relative_to(out).as_posix(), status="downloaded")
                except (requests.RequestException, ValueError) as exc:
                    record["status"] = "failed"
                    errors.append(dict(stage="image", url=url, error=str(exc)))
            images.append(record)
    articles.sort(key=lambda a: (a["published_at"], a["id"]))
    complete = reason in {"crossed_start_boundary", "source_exhausted"} and not any(e["stage"] != "image" for e in errors)
    manifest = dict(source=BASE, panel="智车之家最新", timezone="Asia/Shanghai",
                    start_inclusive=start.isoformat(), end_exclusive=end.isoformat(),
                    generated_at=datetime.now(TZ).isoformat(), stop_reason=reason, list_pages=pages,
                    candidates=len(items), collected=len(articles), errors=len(errors),
                    skipped_count=len(skipped), skipped_articles=skipped,
                    traversal_complete=complete, interval_closed=end <= datetime.now(TZ),
                    coverage_note="Latest-panel cursor traversal; deleted/hidden articles and server omissions cannot be verified.")
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "errors.json").write_text(json.dumps(errors, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "skipped_articles.json").write_text(json.dumps(skipped, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "articles.jsonl").write_text("".join(json.dumps(a, ensure_ascii=False) + "\n" for a in articles), encoding="utf-8")
    write_xlsx(out / "articles.xlsx", articles, images, errors, manifest, skipped)
    print(json.dumps({"output": str(out.resolve()), **manifest}, ensure_ascii=False, indent=2))
    if not manifest["interval_closed"]:
        LOG.warning("Requested interval is still open; results reflect articles available at collection time.")
    return 0 if complete and not errors else 2


if __name__ == "__main__":
    sys.exit(main())
