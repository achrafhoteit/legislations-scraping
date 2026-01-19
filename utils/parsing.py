# utils/parsing.py
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import parse_qs, urlparse

NBSP = "\xa0"

# ============================================================
# BASIC CLEANING / NORMALIZATION
# ============================================================
def clean(s: Optional[str]) -> str:
    """
    Your original _clean():
    - replace NBSP with space
    - collapse whitespace
    - strip
    """
    if not s:
        return ""
    s = s.replace(NBSP, " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def norm_spaces(s: str) -> str:
    """
    Your original _norm_spaces().
    """
    return re.sub(r"\s+", " ", (s or "").replace(NBSP, " ")).strip()


def normalize_hamza(s: str) -> str:
    """
    Your original normalize_hamza().
    """
    return (s or "").replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")


# ============================================================
# DIGITS / INTS
# ============================================================
ARABIC_DIGITS_TRANSLATION = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def arabic_digits_to_int(s: str) -> int:
    """
    Supports Arabic-Indic digits: ٠١٢٣٤٥٦٧٨٩
    """
    return int((s or "").translate(ARABIC_DIGITS_TRANSLATION))


def to_int(s: Optional[str]) -> Optional[int]:
    """
    Your original _to_int() but without depending on _clean().
    """
    t = clean(s)
    return int(t) if t.isdigit() else None


def extract_law_number(raw: Optional[str]) -> Optional[int]:
    """
    Your original extract_law_number().
    Extracts the first integer from a string (supports Arabic-Indic digits too).
    """
    if not raw:
        return None

    s = raw.replace(NBSP, " ").strip()
    s = s.translate(ARABIC_DIGITS_TRANSLATION)

    m = re.search(r"\d+", s)
    if not m:
        return None

    try:
        return int(m.group())
    except ValueError:
        return None


# ============================================================
# URL PARSING
# ============================================================
def extract_law_id(full_url: str) -> Optional[str]:
    """
    Your original extract_law_id().
    """
    if not full_url:
        return None
    try:
        q = parse_qs(urlparse(full_url).query)
        if "lawId" in q and q["lawId"]:
            return q["lawId"][0]
    except Exception:
        pass
    m = re.search(r"lawId=(\d+)", full_url)
    return m.group(1) if m else None


# ============================================================
# PAGES (gazette pages)
# ============================================================
def parse_pages(pages_str: Optional[str]) -> Optional[list[int]]:
    """
    Your original parse_pages().
    - "1-62" -> [1, 62] (or [1] if same)
    - "15" -> [15]
    """
    if not pages_str:
        return None

    pages_str = pages_str.strip()

    if "-" in pages_str:
        start, end = pages_str.split("-", 1)
        try:
            start_i = int(start.strip())
            end_i = int(end.strip())
            return [start_i] if start_i == end_i else [start_i, end_i]
        except ValueError:
            return None

    try:
        return [int(pages_str)]
    except ValueError:
        return None


# ============================================================
# SUBDETAILS PARSING
# ============================================================
def parse_subdetails(subdetails_text: Optional[str]) -> dict:
    """
    Your original parse_subdetails().
    Example:
      'نوع النص: مرسوم إشتراعى | رقم 11 تاريخ: 11/07/1967'
    """
    text = clean(subdetails_text)

    m_type = re.search(r"نوع\s+النص\s*:\s*(.+?)(?:\s*\|\s*|$)", text)
    law_type = clean(m_type.group(1)) if m_type else ""

    m_num = re.search(r"(?:\|\s*)?رقم\s*([0-9]+)", text)
    number = int(m_num.group(1)) if m_num else None

    m_date = re.search(r"تاريخ\s*:\s*([0-9]{2}/[0-9]{2}/[0-9]{4})", text)
    date = m_date.group(1) if m_date else ""

    return {"type": law_type, "number": number, "date": date}


def parse_source_legislation(header_text: str) -> dict:
    """
    Your original parse_source_legislation().
    Example header_text: 'قانون 126 / 2019' (sometimes ' 0 / 0')
    Return: {"type": "قانون", "number": 126, "year": 2019} or None fields.
    """
    t = clean(header_text)

    m = re.search(r"^(?P<type>.+?)\s+(?P<number>\d+)\s*/\s*(?P<year>\d+)$", t)
    if not m:
        return {"type": None, "number": None, "year": None}

    return {
        "type": clean(m.group("type")),
        "number": int(m.group("number")),
        "year": int(m.group("year")),
    }


# ============================================================
# RELATED LEGISLATION TITLE PARSING (for ruling page)
# ============================================================
def parse_related_legislation_title(title: str) -> dict:
    """
    Your original parse_related_legislation_title().
    Example: "مادة رقم 689 قانون العقوبات"
    Return: {"source": "قانون العقوبات", "article": 689}
    """
    t = clean(title)
    m = re.search(r"مادة\s+رقم\s+(\d+)\s+(.+)$", t)
    if not m:
        return {"source": None, "article": None}
    return {"article": int(m.group(1)), "source": clean(m.group(2))}


# ============================================================
# ARTICLE NUMBER / MODIFIED FLAG
# ============================================================
ARTICLE_NUM_RE = re.compile(r"(?:المادة|مادة)\s*([0-9٠-٩]+)")


def extract_article_number(article_title: str) -> Optional[int]:
    """
    From: 'المادة 12' or 'مادة  ١٢' -> 12
    """
    t = norm_spaces(article_title)
    m = ARTICLE_NUM_RE.search(t)
    if not m:
        return None
    return arabic_digits_to_int(m.group(1))


def is_modified_article(article_title: str) -> bool:
    """
    Your original is_modified_article():
    True if title indicates modification, e.g. 'المادة 42 - معدلة'
    """
    if not article_title:
        return False
    return "معدلة" in article_title


# ============================================================
# HEADING CLASSIFICATION + PARSING
# ============================================================
def classify_level(title: str) -> Optional[str]:
    """
    Your exact mapping:
      book    -> "الكتاب"
      tab     -> "الباب"
      chapter -> "الفصل"
      section -> "الجزء"
    """
    t = norm_spaces(title)
    if t.startswith("الكتاب"):
        return "book"
    if t.startswith("الباب"):
        return "tab"
    if t.startswith("الفصل"):
        return "chapter"
    if t.startswith("الجزء"):
        return "section"
    return None


AR_ORDINALS: dict[str, int] = {
    "الاول": 1,
    "الثاني": 2,
    "الثالث": 3,
    "الرابع": 4,
    "الخامس": 5,
    "السادس": 6,
    "السابع": 7,
    "الثامن": 8,
    "التاسع": 9,
    "العاشر": 10,
    "الحادي عشر": 11,
    "الثاني عشر": 12,
    "الثالث عشر": 13,
    "الرابع عشر": 14,
    "الخامس عشر": 15,
    "السادس عشر": 16,
    "السابع عشر": 17,
    "الثامن عشر": 18,
    "التاسع عشر": 19,
    "العشرون": 20,
}

RANGE_RE = re.compile(r"\(\s*([0-9٠-٩]+)\s*-\s*([0-9٠-٩]+)\s*\)\s*$")

# This regex captures "الحادي عشر", "الثاني عشر", ... as one token (not just "الحادي")
ORD_TOKEN_RE = re.compile(
    r"^(الحادي\s+عشر|الثاني\s+عشر|الثالث\s+عشر|الرابع\s+عشر|الخامس\s+عشر|"
    r"السادس\s+عشر|السابع\s+عشر|الثامن\s+عشر|التاسع\s+عشر|"
    r"الاول|الثاني|الثالث|الرابع|الخامس|السادس|السابع|الثامن|الثاسع|التاسع|العاشر|العشرون|"
    r"[0-9٠-٩]+)$"
)


def parse_heading_value(text: str) -> dict:
    """
    Your original parse_heading_value() logic, but as a pure helper.
    Produces: {"number": int|None, "title": str|None, "range": [a,b]|None}
    """
    t = norm_spaces(text)
    t = normalize_hamza(t)

    rng = None
    m = RANGE_RE.search(t)
    if m:
        a, b = m.group(1), m.group(2)
        rng = [arabic_digits_to_int(a), arabic_digits_to_int(b)]
        t = RANGE_RE.sub("", t).strip()

    number = None
    title = None

    m2 = re.match(r"^(الكتاب|الباب|الفصل|الجزء)\s+(.+)$", t)
    if m2:
        rest = norm_spaces(m2.group(2))

        parts = re.split(r"\s*[:：]\s*[:：]?\s*", rest, maxsplit=1)
        token = norm_spaces(parts[0])
        token = normalize_hamza(token)

        title = norm_spaces(parts[1]) if len(parts) > 1 and parts[1].strip() else None

        token = norm_spaces(token)

        if ORD_TOKEN_RE.match(token):
            if re.fullmatch(r"[0-9٠-٩]+", token):
                number = arabic_digits_to_int(token)
            else:
                number = AR_ORDINALS.get(token)
    else:
        title = t or None

    return {"number": number, "title": title, "range": rng}
