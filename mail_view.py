"""Render saved report rows for email clients and browser previews."""
from html import escape
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
from email.utils import formatdate
from urllib.parse import urlparse

CATEGORIES = ("신차 출시", "출시 예정", "업계 동향")


def render_email(day, rows, skipped_count=0):
    included = [r for r in rows if r["category"] in CATEGORIES]
    counts = {category: sum(r["category"] == category for r in included) for category in CATEGORIES}
    summary = " · ".join(f"{category} {count}건" for category, count in counts.items())
    status = f"수집 {len(rows)}건 · 포함 {len(included)}건 · 제외 {len(rows)-len(included)}건"
    if skipped_count:
        status += f" · 접근 불가 링크 {skipped_count}건 건너뜀 (HTTP 404/410)"
    plain = [f"{day} 자동차 뉴스 (중국 시간)", status, summary, ""]
    html = ['<!doctype html><html lang="ko"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1"></head>'
            '<body style="margin:0;background:#f3f5f8;color:#182337;font-family:Arial,sans-serif">'
            '<div style="max-width:720px;margin:auto;padding:24px 16px">',
            f'<h1 style="font-size:24px;margin:0 0 12px">{escape(day)} 자동차 뉴스</h1>',
            f'<p style="color:#526176;line-height:1.7">중국 시간 기준<br>{escape(status)}<br>{escape(summary)}</p>']
    if not included:
        empty = "수집된 기사가 없습니다." if not rows else "수집 기사 중 자동차 뉴스에 포함할 기사가 없습니다."
        if not rows and skipped_count:
            empty = "목록에 기사가 있었지만 링크가 모두 HTTP 404/410을 반환해 수집할 수 없었습니다."
        plain.append(empty)
        html.append(f'<p style="padding:20px;background:white">{empty}</p>')
    for category in CATEGORIES:
        articles = sorted((r for r in included if r["category"] == category),
                          key=lambda r: (datetime.fromisoformat(r["published_at"]), r["id"]))
        plain.extend([f"\n{category} ({len(articles)}건)", ""])
        html.append(f'<h2 style="font-size:19px;margin-top:28px">{category} <span style="color:#526176">{len(articles)}건</span></h2>')
        if not articles:
            plain.append("해당 기사 없음")
            html.append('<p style="color:#526176">해당 기사 없음</p>')
        for index, row in enumerate(articles, 1):
            url = row["url"]
            if urlparse(url).scheme not in {"https", "http"}:
                raise ValueError("Invalid article link")
            stamp = datetime.fromisoformat(row["published_at"]).astimezone(timezone(timedelta(hours=8))).strftime("%m-%d %H:%M")
            plain.extend([f'{index}. {row["title_ko"]}', row["title_zh"], url, ""])
            html.append('<div style="background:white;border:1px solid #dfe5ed;border-radius:8px;padding:18px;margin:12px 0">'
                        f'<a href="{escape(url, quote=True)}" style="color:#174ea6;font-size:17px;font-weight:bold;line-height:1.6;text-decoration:none">{escape(row["title_ko"])}</a>'
                        f'<p style="color:#526176;font-size:14px;line-height:1.6;margin:10px 0">{escape(row["title_zh"])}</p>'
                        f'<span style="font-size:12px;color:#526176">{stamp} · IT之家</span></div>')
    plain.append("\n첨부: 뉴스 TXT / 전체 기사와 제외 사유 Excel")
    html.append('<p style="font-size:12px;color:#526176;margin-top:28px">첨부: 뉴스 TXT / 전체 기사와 제외 사유 Excel</p></div></body></html>')
    return "\n".join(plain) + "\n", "\n".join(html)


def make_message(sender, recipient, day, files, message_id, revised=False):
    msg = EmailMessage()
    msg["From"], msg["To"] = sender, recipient
    msg["Subject"] = f"[ITHome]{' [수정본]' if revised else ''} {day} 자동차 뉴스"
    msg["Date"], msg["Message-ID"] = formatdate(localtime=False), message_id
    text = files.get("email.txt", files["news.txt"]).decode("utf-8")
    html = files.get("email.html")
    if html is None:  # Reports saved by the original version remain resendable.
        html = (f'<!doctype html><html lang="ko"><meta charset="utf-8"><body><h1>{escape(day)} 자동차 뉴스</h1>'
                f'<pre style="white-space:pre-wrap;font-family:sans-serif;line-height:1.7">{escape(text)}</pre></body></html>').encode()
    if revised:
        text = "수정된 보고서입니다.\n\n" + text
    msg.set_content(text)
    msg.add_alternative(html.decode("utf-8"), subtype="html")
    msg.add_attachment(files["news.txt"].decode("utf-8"), subtype="plain", filename=f"ithome_{day}_news.txt")
    msg.add_attachment(files["classified.xlsx"], maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       filename=f"ithome_{day}_classified.xlsx")
    return msg
