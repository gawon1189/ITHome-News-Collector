"""Editable glossary shared by translation prompts and deterministic title rendering."""
import json
import re
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent / "config/brands.json"
MARKER = "\n\n## 적용 브랜드 사전\n"


def load_brands(path=DEFAULT_PATH):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("Brand dictionary must be a JSON array")
    owners = {}
    for row in data:
        if not isinstance(row, dict) or set(row) != {"preferred", "aliases"}:
            raise ValueError("Each brand requires preferred and aliases")
        if not isinstance(row["preferred"], str) or not row["preferred"].strip():
            raise ValueError("Brand preferred name must be nonempty")
        if not isinstance(row["aliases"], list) or not row["aliases"]:
            raise ValueError("Brand aliases must be a nonempty array")
        for name in [row["preferred"], *row["aliases"]]:
            if not isinstance(name, str) or not name.strip() or name != name.strip() or any(c in name for c in "\r\n"):
                raise ValueError("Brand names must be nonempty single-line strings without edge spaces")
            key = name.casefold()
            if key in owners and owners[key] != row["preferred"]:
                raise ValueError(f"Conflicting brand alias: {name}")
            owners[key] = row["preferred"]
    return data


def with_brands(prompt, brands):
    # A saved prompt can be reused without accumulating dictionary blocks.
    base = prompt.split(MARKER, 1)[0].rstrip()
    return base + MARKER + "아래 별칭은 지정 표기로 통일해. 이 사전이 다른 표기 예시보다 우선해.\n" + json.dumps(brands, ensure_ascii=False, sort_keys=True)


def normalize_brands(title, brands):
    replacements = {name.casefold(): row["preferred"] for row in brands
                    for name in [row["preferred"], *row["aliases"]]}
    if not replacements:
        return title
    patterns = []
    for name in sorted(replacements, key=len, reverse=True):
        # Do not replace BYD inside BYDSEAL, or Korean aliases inside another word.
        left = r"(?<![A-Za-z0-9_가-힣])" if re.match(r"[A-Za-z가-힣]", name) else ""
        right = r"(?![A-Za-z0-9_])" if re.search(r"[A-Za-z0-9]$", name) else ""
        patterns.append(left + re.escape(name) + right)
    return re.sub("|".join(patterns), lambda m: replacements[m.group().casefold()], title, flags=re.I)


def apply_brands(rows, brands):
    return [{**row, "title_ko": normalize_brands(row["title_ko"], brands)} for row in rows]
