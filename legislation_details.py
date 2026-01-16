import os
import json
import re
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse, parse_qs
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import argparse
import random
from pathlib import Path
import threading

BASE_URL = "http://77.42.251.205/"
INPUT_DIR = "./scraped_legislation"
OUTPUT_DIR = "legislation_details"

DEFAULT_TIMEOUT = 15
DEFAULT_WORKERS = 6

import shutil
import subprocess
from pathlib import Path

S3_BUCKET = "dev-colawyer-data-v1"
S3_PREFIX = "legislation_details"


NBSP = "\xa0"


def scrape_tables_appendencis(main_law_url: str, main_soup: BeautifulSoup) -> list[dict]:
    out: list[dict] = []

    # link on main page: جداول / ملاحق
    a = main_soup.find("a", {"id": "MainContent_rellawatt_attachmebntLink"})
    if not a or not a.get("href"):
        return out

    attachments_url = urljoin(main_law_url, a["href"].strip())

    r = get_with_retry(attachments_url)
    if r is None:
        return out

    soup = BeautifulSoup(r.text, "html.parser")

    # items are in .box-1 .extra-wrap a
    for link in soup.select("div.box-1 div.extra-wrap a[href]"):
        href = (link.get("href") or "").strip()
        title = _clean(link.get_text(" ", strip=True))

        if href:
            out.append(
                {
                    "title": title or None,
                    "link": urljoin(main_law_url, href),  # absolute
                }
            )

    return out


def scrape_associated_studies(main_law_url: str, main_soup: BeautifulSoup) -> list[dict]:
    out: list[dict] = []

    # link on main law page: الدراسات المرتبطة
    a = main_soup.find("a", {"id": "MainContent_RelAttach1_relrulings"})
    if not a or not a.get("href"):
        return out

    studies_url = urljoin(main_law_url, a["href"].strip())

    r = get_with_retry(studies_url)
    if r is None:
        return out

    soup = BeautifulSoup(r.text, "html.parser")

    # items are in .box-1 .extra-wrap a
    for link in soup.select("div.box-1 div.extra-wrap a[href]"):
        href = (link.get("href") or "").strip()
        title = _clean(link.get_text(" ", strip=True))
        if href:
            out.append(
                {
                    "title": title or None,
                    "link": urljoin(main_law_url, href),  # absolute
                }
            )

    return out



def build_paged_url(base_href: str, page: int) -> str:
    """
    Works for:
      LawRelatedRulingsReference.aspx?lawId=...
    Produces:
      ...&&&pageNumber=X&language=ar
    """
    if "pageNumber=" in base_href:
        return re.sub(r"pageNumber=\d+", f"pageNumber={page}", base_href)
    sep = "&" if "?" in base_href else "?"
    return f"{base_href}{sep}&&&pageNumber={page}&language=ar"

def scrape_one_biblio_decision(decision_url: str) -> dict | None:
    r = get_with_retry(decision_url)
    if r is None:
        return None

    soup = BeautifulSoup(r.text, "html.parser")

    title_el = soup.select_one("#MainContent_lblTitle")
    title = _clean(title_el.get_text(" ", strip=True)) if title_el else None

    # main text
    text_el = soup.select_one("#MainContent_RulingText")
    text = None
    if text_el:
        for br in text_el.find_all("br"):
            br.replace_with("\n")
        text = text_el.get_text("\n", strip=True)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()

    # referee card
    court = _clean(soup.select_one("#MainContent_lblcourtName").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblcourtName") else None
    number = _to_int(soup.select_one("#MainContent_lblNumber").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblNumber") else None
    year = _to_int(soup.select_one("#MainContent_lblyear").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblyear") else None
    session_date = _clean(soup.select_one("#MainContent_lblDate").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblDate") else None

    referee_card = {
        "court": court,
        "number": number,
        "year": year,
        "session_date": session_date,
        # "metadata": {},  # keep for future expansion
    }

    # serial card
    seq_title = _clean(soup.select_one("#MainContent_lblseqtitle").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqtitle") else None
    seq_num = _to_int(soup.select_one("#MainContent_lblseqnum").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqnum") else None
    seq_year = _to_int(soup.select_one("#MainContent_lblseqyear").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqyear") else None
    seq_page = _clean(soup.select_one("#MainContent_lbl_Pages").get_text(" ", strip=True)) if soup.select_one("#MainContent_lbl_Pages") else None

    serial_card = {
        "title": seq_title,
        "number": seq_num,
        "year": seq_year,
        "page": seq_page,
        # "metadata": {},  # keep for future expansion
    }

    return {
        "title": title,
        "link": decision_url,  # absolute
        "text": text,
        "referee_card": referee_card,
        "serial_card": serial_card,
    }


def scrape_one_biblio_article(article_url: str) -> dict | None:
    r = get_with_retry(article_url)
    if r is None:
        return None

    soup = BeautifulSoup(r.text, "html.parser")

    # title
    title_el = soup.select_one("#MainContent_lblTitle")
    title = _clean(title_el.get_text(" ", strip=True)) if title_el else None

    # text
    text_el = soup.select_one("#MainContent_RulingText")
    text = None
    if text_el:
        for br in text_el.find_all("br"):
            br.replace_with("\n")
        text = text_el.get_text("\n", strip=True)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()

    # referee card (article card)
    # "العنوان" -> lblcourtName (often empty)
    ref_title = _clean(soup.select_one("#MainContent_lblcourtName").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblcourtName") else None
    # "المؤلف" -> lblNumber
    author = _clean(soup.select_one("#MainContent_lblNumber").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblNumber") else None

    referee_card = {
        "title": ref_title or "",
        "author": author or "",
    }

    # serial card
    seq_title = _clean(soup.select_one("#MainContent_lblseqtitle").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqtitle") else None
    seq_num = _to_int(soup.select_one("#MainContent_lblseqnum").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqnum") else None
    seq_year = _to_int(soup.select_one("#MainContent_lblseqyear").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqyear") else None
    # page field differs here: Label1
    seq_page = _clean(soup.select_one("#MainContent_Label1").get_text(" ", strip=True)) if soup.select_one("#MainContent_Label1") else None

    serial_card = {
        "title": seq_title or "",
        "number": seq_num,
        "year": seq_year,
        "page": seq_page or "",
    }

    return {
        "title": title,
        "link": article_url,  # absolute
        "text": text,
        "referee_card": referee_card,
        "serial_card": serial_card,
    }


def scrape_bibliographic_related_decisions(main_law_url: str, main_soup: BeautifulSoup) -> list[dict]:
    out: list[dict] = []

    # link on main page: القاعدة البيبليوغرافية - قرارات مرتبطة
    a = main_soup.find("a", {"id": "MainContent_relrulref_relrulings"})
    if not a or not a.get("href"):
        return out

    base_href = urljoin(main_law_url, a["href"].strip())

    # page 1
    page1_url = build_paged_url(base_href, 1)
    r1 = get_with_retry(page1_url)
    if r1 is None:
        return out

    soup1 = BeautifulSoup(r1.text, "html.parser")
    last_page = extract_last_page_from_pager(soup1)

    seen = set()

    for page in range(1, last_page + 1):
        page_url = build_paged_url(base_href, page)
        rp = get_with_retry(page_url)
        if rp is None:
            continue

        sp = BeautifulSoup(rp.text, "html.parser")

        # listing links: RulingRefPage.aspx?id=...&language=ar&SeqID=...
        for link in sp.select(".panel-body .box-1 .extra-wrap a[href]"):
            href = (link.get("href") or "").strip()
            if not href:
                continue

            decision_url = urljoin(main_law_url, href)
            if decision_url in seen:
                continue
            seen.add(decision_url)

            item = scrape_one_biblio_decision(decision_url)
            if item:
                out.append(item)

    return out


def scrape_bibliographic_related_articles(main_law_url: str, main_soup: BeautifulSoup) -> list[dict]:
    out: list[dict] = []

    # link on main page: القاعدة البيبليوغرافية - مقالات مرتبطة
    a = main_soup.find("a", {"id": "MainContent_refref_relrulings"})
    if not a or not a.get("href"):
        return out

    base_href = urljoin(main_law_url, a["href"].strip())

    # page 1
    page1_url = build_paged_url(base_href, 1)
    r1 = get_with_retry(page1_url)
    if r1 is None:
        return out

    soup1 = BeautifulSoup(r1.text, "html.parser")
    last_page = extract_last_page_from_pager(soup1)

    seen = set()

    for page in range(1, last_page + 1):
        page_url = build_paged_url(base_href, page)
        rp = get_with_retry(page_url)
        if rp is None:
            continue

        sp = BeautifulSoup(rp.text, "html.parser")

        # listing links: RefPageDetails.aspx?id=...&language=ar&SeqID=...
        for link in sp.select(".panel-body .box-1 .extra-wrap a[href]"):
            href = (link.get("href") or "").strip()
            if not href:
                continue

            article_url = urljoin(main_law_url, href)
            if article_url in seen:
                continue
            seen.add(article_url)

            item = scrape_one_biblio_article(article_url)
            if item:
                out.append(item)

    return out



def scrape_related_advisory_opinions(main_law_url: str, main_soup: BeautifulSoup) -> list[dict]:
    out: list[dict] = []

    # link on main page
    a = main_soup.find("a", {"id": "MainContent_relop_relrulings"})
    if not a or not a.get("href"):
        return out

    opinions_url = urljoin(main_law_url, a["href"].strip())

    r = get_with_retry(opinions_url)
    if r is None:
        return out

    soup = BeautifulSoup(r.text, "html.parser")

    # content is inside accordion-2
    acc = soup.select_one("div#accordion-2")
    if not acc:
        return out

    for link in acc.select("div.extra-wrap a[href]"):
        href = (link.get("href") or "").strip()
        title = _clean(link.get_text(" ", strip=True))
        if href:
            out.append(
                {
                    "title": title or None,
                    "link": urljoin(main_law_url, href),  # keep relative; keep &amp; as-is from HTML attribute
                }
            )

    return out





def _to_int(s: str | None) -> int | None:
    s = _clean(s)
    return int(s) if s.isdigit() else None

def extract_last_page_from_pager(soup: BeautifulSoup) -> int:
    """
    Looks in #MainContent_pager1_divPager .pagination and extracts max pageNumber=...
    Defaults to 1 if pager not found.
    """
    pager = soup.select_one("#MainContent_pager1_divPager ul.pagination")
    if not pager:
        return 1

    max_page = 1
    for a in pager.select("a[href]"):
        href = a.get("href", "")
        m = re.search(r"pageNumber=(\d+)", href)
        if m:
            max_page = max(max_page, int(m.group(1)))
    return max_page

def build_related_rulings_page_url(base_href: str, page: int) -> str:
    """
    base_href might be: LawRelatedRulings.aspx?lawId=244586
    final needs: ...&&&pageNumber=X&language=ar
    We'll just append if not present.
    """
    # If pageNumber exists, replace it
    if "pageNumber=" in base_href:
        return re.sub(r"pageNumber=\d+", f"pageNumber={page}", base_href)

    sep = "&" if "?" in base_href else "?"
    return f"{base_href}{sep}&&&pageNumber={page}&language=ar"

def parse_related_legislation_title(title: str) -> dict:
    """
    Example: "مادة رقم 689 قانون العقوبات"
    Return: {"source": "قانون العقوبات", "article": 689}
    If not matched, returns None fields.
    """
    t = _clean(title)
    m = re.search(r"مادة\s+رقم\s+(\d+)\s+(.+)$", t)
    if not m:
        return {"source": None, "article": None}
    return {"article": int(m.group(1)), "source": _clean(m.group(2))}


def scrape_one_ruling(ruling_url: str) -> dict | None:
    r = get_with_retry(ruling_url)
    if r is None:
        return None

    soup = BeautifulSoup(r.text, "html.parser")

    # title
    title_el = soup.select_one("#MainContent_lblTitle")
    title = _clean(title_el.get_text(" ", strip=True)) if title_el else None

    # subtitle keywords (the <ul> below title)
    # We'll collect all li that are bold (your HTML)
    subtitle_parts = [
        _clean(li.get_text(" ", strip=True))
        for li in soup.select("div > ul > li")
        if _clean(li.get_text(" ", strip=True))
    ]
    # Keep it like: "اثبات / دفع شكلي / ..."
    subtitle = " / ".join([p for p in subtitle_parts if p != "/"])
    subtitle = subtitle if subtitle else None

    # ruling text
    text_el = soup.select_one("#MainContent_RulingText")
    text = None
    if text_el:
        # preserve line breaks
        for br in text_el.find_all("br"):
            br.replace_with("\n")
        text = text_el.get_text("\n", strip=True)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()

    # referee card
    court = _clean(soup.select_one("#MainContent_lblcourtName").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblcourtName") else None
    number = _to_int(soup.select_one("#MainContent_lblNumber").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblNumber") else None
    year = _to_int(soup.select_one("#MainContent_lblyear").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblyear") else None
    session_date = _clean(soup.select_one("#MainContent_lblDate").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblDate") else None

    judgement_file_a = soup.select_one("#MainContent_tdlinka[href]")
    judgement_file = judgement_file_a.get("href").strip() if judgement_file_a else None

    referee_card = {
        "court": court,
        "number": number,
        "year": year,
        "session_date": session_date,
        "judgement_file": judgement_file,
    }

    # related legislations inside ruling page (right panel)
    related_legislations = []
    for a in soup.select("#MainContent_RelatedLaws_related_rl a[href]"):
        rel_title = _clean(a.get_text(" ", strip=True))
        # rel_link = (a.get("href") or "").strip() # relative
        rel_link = urljoin(ruling_url, (a.get("href") or "").strip())
        extra = parse_related_legislation_title(rel_title)

        related_legislations.append(
            {
                "title": rel_title,
                "link": rel_link,
                "source": extra["source"],
                "article": extra["article"],
            }
        )

    return {
        "title": title,
        "subtitle": subtitle,
        # Keep relative like you want (not full url)
        # "link": re.sub(r"^https?://[^/]+/", "", ruling_url),
        "link": ruling_url,
        "text": text,
        "referee_card": referee_card,
        "related_legislations": related_legislations,
    }

def scrape_related_provisions(main_law_url: str, main_soup: BeautifulSoup) -> list[dict]:
    """
    Returns your related_provisions array (rulings + details).
    """
    out: list[dict] = []

    # 1) find link from main page
    a = main_soup.find("a", {"id": "MainContent_relRulings_relrulings"})
    if not a or not a.get("href"):
        return out

    base_href = urljoin(main_law_url, a["href"].strip())

    # 2) load page 1
    page1_url = build_related_rulings_page_url(base_href, 1)
    r1 = get_with_retry(page1_url)
    if r1 is None:
        return out

    soup1 = BeautifulSoup(r1.text, "html.parser")

    # 3) detect last page
    last_page = extract_last_page_from_pager(soup1)

    # 4) iterate pages
    seen = set()  # avoid duplicates across pages
    for page in range(1, last_page + 1):
        page_url = build_related_rulings_page_url(base_href, page)
        rp = get_with_retry(page_url)
        if rp is None:
            continue

        sp = BeautifulSoup(rp.text, "html.parser")

        # Collect ruling links from listing
        for wrap_a in sp.select(".panel-body .box-1 .extra-wrap a[href]"):
            href = (wrap_a.get("href") or "").strip()
            if not href:
                continue

            # make absolute to fetch
            full = urljoin(main_law_url, href)

            if full in seen:
                continue
            seen.add(full)

            ruling_obj = scrape_one_ruling(full)
            if ruling_obj:
                out.append(ruling_obj)

    return out


def _clean(s: str | None) -> str:
    if not s:
        return ""
    s = s.replace(NBSP, " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s

def parse_subdetails(subdetails_text: str | None) -> dict:
    """
    Example:
    'نوع النص: مرسوم إشتراعى | رقم 11 تاريخ: 11/07/1967'
    """
    text = _clean(subdetails_text)

    m_type = re.search(r"نوع\s+النص\s*:\s*(.+?)(?:\s*\|\s*|$)", text)
    law_type = _clean(m_type.group(1)) if m_type else ""

    m_num = re.search(r"(?:\|\s*)?رقم\s*([0-9]+)", text)
    number = int(m_num.group(1)) if m_num else None

    m_date = re.search(r"تاريخ\s*:\s*([0-9]{2}/[0-9]{2}/[0-9]{4})", text)
    date = m_date.group(1) if m_date else ""

    return {"type": law_type, "number": number, "date": date}


# ============================================================
# ORDINALS
# ============================================================
_AR_ORDINALS = {
     "الاول" : 1,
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


# ============================================================
# NORMALIZATION HELPERS
# ============================================================
def _norm_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def _arabic_digits_to_int(s: str) -> int:
    # supports Arabic-Indic digits: ٠١٢٣٤٥٦٧٨٩
    trans = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
    return int(s.translate(trans))

def normalize_hamza(s: str) -> str:
    return (s or "").replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")


_RANGE_RE = re.compile(r"\(\s*([0-9٠-٩]+)\s*-\s*([0-9٠-٩]+)\s*\)\s*$")


# ===========================================================

def parse_source_legislation(header_text: str) -> dict:
    """
    Example header_text: 'قانون 126 / 2019' (sometimes ' 0 / 0')
    Return: {"type": "قانون", "number": 126, "year": 2019} or None fields.
    """
    t = _clean(header_text)

    m = re.search(r"^(?P<type>.+?)\s+(?P<number>\d+)\s*/\s*(?P<year>\d+)$", t)
    if not m:
        return {"type": None, "number": None, "year": None}

    return {
        "type": _clean(m.group("type")),
        "number": int(m.group("number")),
        "year": int(m.group("year")),
    }


def extract_article_text(article_url: str) -> str | None:
    r = get_with_retry(article_url)
    if r is None:
        return None

    soup = BeautifulSoup(r.text, "html.parser")
    root = soup.find("div", {"id": "MainContent_divarticles"})
    if not root:
        return None

    lines: list[str] = []

    def handle_node(node):
        # Text node
        if isinstance(node, str):
            txt = node.strip()
            if txt:
                lines.append(txt)
            return

        # Explicit line break
        if node.name == "br":
            lines.append("\n")
            return

        # Paragraph
        if node.name == "p":
            txt = node.get_text(" ", strip=True)
            if txt:
                lines.append(txt)
            lines.append("\n")
            return

        # Font blocks (contain historical texts)
        if node.name == "font":
            for child in node.children:
                handle_node(child)
            lines.append("\n")
            return

        # Default: recurse
        for child in node.children:
            handle_node(child)

    for child in root.children:
        handle_node(child)

    # Join + normalize spacing
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()



def scrape_articles_modified(main_law_url: str, main_soup: BeautifulSoup) -> list[dict]:
    """
    Finds AmendedArticles.aspx link from main law page and parses the table groups.
    """
    articles_modified: list[dict] = []

    # 1) find the amended articles link on the main page
    amended_a = main_soup.find("a", {"id": "MainContent_amdarticles_amendedarticles"})
    if not amended_a or not amended_a.get("href"):
        return articles_modified

    amended_url = urljoin(main_law_url, amended_a["href"].strip())

    # 2) fetch amended page
    r = get_with_retry(amended_url)
    if r is None:
        return articles_modified

    soup = BeautifulSoup(r.text, "html.parser")

    # 3) the big table (there may be more than one; this is safe)
    tables = soup.find_all("table")
    if not tables:
        return articles_modified

    # Usually the first matching table is the one you want
    table = tables[0]

    current_source = {"type": None, "number": None, "year": None}

    for tr in table.find_all("tr"):
        tds = tr.find_all("td")
        if not tds:
            continue

        # Group header row: colspan=4 includes "عدلت بموجب" and "قانون 126 / 2019"
        if len(tds) == 1 and (tds[0].get("colspan") == "4" or tds[0].get("colspan") == 4):
            name_span = tr.find("span", id=re.compile(r"MainContent_rptLawCats_lblName_"))
            if name_span:
                current_source = parse_source_legislation(name_span.get_text(" ", strip=True))
            continue

        # Data rows have 4 tds, with last td containing <a class="refLink">نص المادة</a>
        if len(tds) >= 4:
            link_a = tr.find("a", class_="refLink")
            status_span = tr.find("span", id=re.compile(r"lblStatusName_"))

            # Must have a "نص المادة" link to be a data row
            if not link_a or not link_a.get("href"):
                continue

            article_number_raw = _clean(tds[0].get_text(" ", strip=True))
            times_raw = _clean(tds[1].get_text(" ", strip=True))

            # Convert to int when possible
            article_number = int(article_number_raw) if article_number_raw.isdigit() else None
            number_of_times = int(times_raw) if times_raw.isdigit() else None

            status = _clean(status_span.get_text(" ", strip=True)) if status_span else None

            rel_link = link_a["href"].strip()
            full_article_url = urljoin(main_law_url, rel_link)

            text = extract_article_text(full_article_url)

            articles_modified.append(
                {
                    "article_number": article_number,
                    "number_of_times": number_of_times,
                    "status": status,
                    "link": urljoin(main_law_url, rel_link), # full link
                    # "link": rel_link,   # keep relative like you want
                    "text": text,
                    "source_legislation": current_source,
                }
            )

    return articles_modified



# ============================================================
# CLASSIFY HEADING LEVEL
# ============================================================
def classify_level(title: str):
    """
    Your exact mapping:
      book    -> "الكتاب"
      tab     -> "الباب"
      chapter -> "الفصل"
      section -> "الجزء"
    """
    t = _norm_spaces(title)
    if t.startswith("الكتاب"):
        return "book"
    if t.startswith("الباب"):
        return "tab"
    if t.startswith("الفصل"):
        return "chapter"
    if t.startswith("الجزء"):
        return "section"
    return None


# ============================================================
# PARSE A HEADING INTO {number, title, range}
# Example:
# "الكتاب الثالث : : في ... (254 - 314)"
# -> {number:3, title:"في ...", range:[254,314]}
# ============================================================
# def parse_heading_value(text: str):
#     t = _norm_spaces(text)

#     # 1) Extract trailing range if present
#     rng = None
#     m = _RANGE_RE.search(t)
#     if m:
#         a, b = m.group(1), m.group(2)
#         rng = [_arabic_digits_to_int(a), _arabic_digits_to_int(b)]
#         t = _RANGE_RE.sub("", t).strip()

#     # 2) Try to parse leading label + ordinal/digits + title
#     number = None
#     title = None

#     # Matches:
#     #   (الكتاب|الباب|الفصل|الجزء) + token + separators + rest
#     # token can be: "الثالث" or "3" or "٣" or "الحادي عشر"
#     m2 = re.match(
#         r"^(الكتاب|الباب|الفصل|الجزء)\s+(.+?)(?:\s*[:：]\s*[:：]\s*|\s*[:：]\s*|\s+)(.*)$",
#         t,
#     )
#     if m2:
#         _label = m2.group(1)
#         token = _norm_spaces(m2.group(2))
#         token_norm = normalize_hamza(token)
#         rest = _norm_spaces(m2.group(3))

#         if token_norm in _AR_ORDINALS:
#             number = _AR_ORDINALS[token_norm]
#         else:
#             dm = re.fullmatch(r"[0-9٠-٩]+", token_norm)
#             if dm:
#                 number = _arabic_digits_to_int(token_norm)
#             else:
#                 # sometimes token has spaces like "الحادي عشر"
#                 if token in _AR_ORDINALS:
#                     number = _AR_ORDINALS[token_norm]

#         title = rest if rest else None
#     else:
#         # Fallback: unknown style heading, keep it as title
#         title = t if t else None

#     return {
#         "number": number,
#         "title": title,
#         "range": rng,
#     }

# This regex captures "الحادي عشر", "الثاني عشر", ... as one token (not just "الحادي")
_ORD_TOKEN_RE = re.compile(
    r"^(الحادي\s+عشر|الثاني\s+عشر|الثالث\s+عشر|الرابع\s+عشر|الخامس\s+عشر|"
    r"السادس\s+عشر|السابع\s+عشر|الثامن\s+عشر|التاسع\s+عشر|"
    r"الاول|الثاني|الثالث|الرابع|الخامس|السادس|السابع|الثامن|التاسع|العاشر|العشرون|"
    r"[0-9٠-٩]+)$"
)

def parse_heading_value(text: str):
    t = _norm_spaces(text)
    t = normalize_hamza(t)  # so "الأول" becomes "الاول"

    # 1) Extract trailing range if present
    rng = None
    m = _RANGE_RE.search(t)
    if m:
        a, b = m.group(1), m.group(2)
        rng = [_arabic_digits_to_int(a), _arabic_digits_to_int(b)]
        t = _RANGE_RE.sub("", t).strip()

    number = None
    title = None

    # 2) Capture label + ordinal token + title
    m2 = re.match(r"^(الكتاب|الباب|الفصل|الجزء)\s+(.+)$", t)
    if m2:
        rest = _norm_spaces(m2.group(2))

        # Split "token + title" using the first ":" or " : :" if present
        # If no ":" at all, the whole rest is token or title depending on match.
        parts = re.split(r"\s*[:：]\s*[:：]?\s*", rest, maxsplit=1)
        token = _norm_spaces(parts[0])
        token = normalize_hamza(token)

        # If we have remainder after ":" it's the title
        title = _norm_spaces(parts[1]) if len(parts) > 1 and parts[1].strip() else None

        # 3) Parse token into number
        token = _norm_spaces(token)

        if _ORD_TOKEN_RE.match(token):
            if re.fullmatch(r"[0-9٠-٩]+", token):
                number = _arabic_digits_to_int(token)
            else:
                number = _AR_ORDINALS.get(token)

    else:
        # fallback
        title = t or None

    return {
        "number": number,
        "title": title,
        "range": rng,
    }


# def build_articles_section(final_tree: list):
#     out = []

#     def walk(node, ctx):
#         node_title = _norm_spaces(node.get("title") or "")
#         children = node.get("children", []) or []
#         leaf_articles = node.get("articles", []) or []

#         new_ctx = {
#             "book": ctx["book"],
#             "tab": ctx["tab"],
#             "chapter": ctx["chapter"],
#             "section": ctx["section"],
#             "other": ctx["other"],
#         }

#         level = classify_level(node_title)
#         if level:
#             new_ctx[level] = parse_heading_value(node_title)
#             if level == "book":
#                 new_ctx["tab"] = None
#                 new_ctx["chapter"] = None
#                 new_ctx["section"] = None
#             elif level == "tab":
#                 new_ctx["chapter"] = None
#                 new_ctx["section"] = None
#             elif level == "chapter":
#                 new_ctx["section"] = None
#         else:
#             if node_title:
#                 new_ctx["other"].append(parse_heading_value(node_title))

#         if children:
#             for ch in children:
#                 walk(ch, new_ctx)
#             return

#         for a in leaf_articles:
#             out.append(
#                 {
#                     "title": _norm_spaces(a.get("article_title") or ""),
#                     "text": a.get("text_arabic") or "",
#                     "src_link": a.get("article_url") or "",
#                     "metadata": [],
#                     "index": [
#                         {
#                             "book": new_ctx["book"],
#                             "tab": new_ctx["tab"],
#                             "chapter": new_ctx["chapter"],
#                             "section": new_ctx["section"],
#                             "other": new_ctx["other"],  # remove if you don't want it
#                         }
#                     ],
#                 }
#             )

#     base_ctx = {"book": None, "tab": None, "chapter": None, "section": None, "other": []}
#     for n in final_tree:
#         walk(n, base_ctx)

#     return out


# ============================================================
# FLATTEN TREE -> ARTICLES[]
# Input nodes are what your build_hierarchy returns:
#   { "title": ..., "url": ..., "children": [...] }
#   OR
#   { "title": ..., "url": ..., "articles": [ {article_title, article_url, text_arabic}, ... ] }
#
# Output is your desired articles list with index objects.
# Unknown headings are kept in index[0]["other"] as a list.
# ============================================================
_ARTICLE_NUM_RE = re.compile(r"(?:المادة|مادة)\s*([0-9٠-٩]+)")

def extract_article_number(article_title: str):
    """
    From: 'المادة 12' or 'مادة  ١٢' -> 12
    Returns int or None.
    """
    t = _norm_spaces(article_title)
    m = _ARTICLE_NUM_RE.search(t)
    if not m:
        return None
    return _arabic_digits_to_int(m.group(1))

def is_modified_article(article_title: str) -> bool:
    """
    Returns True if article title indicates modification.
    Example: 'المادة 42 - معدلة'
    """
    if not article_title:
        return False
    return "معدلة" in article_title


def build_articles_section(final_tree):
    """
    Returns 'articles' in the schema:
    {
      "number": int|None,
      "text": str,
      "src_link": str,
      "metadata": [],
      "modified": None,
      "index": {
        "book": {number,title,range} | None,
        "tab": {number,title,range} | None,
        "chapter": {number,title,range} | None,
        "section": {number,title,range} | None,
        "other": {title,range}  # optional
      }
    }
    """

    out = []

    def walk(node, ctx):
        node_title = _norm_spaces(node.get("title") or "")
        children = node.get("children", []) or []
        leaf_articles = node.get("articles", []) or []

        # Copy context (avoid sibling mutation)
        new_ctx = {
            "book": ctx["book"],
            "tab": ctx["tab"],
            "chapter": ctx["chapter"],
            "section": ctx["section"],
            "other": ctx["other"],  # single object (or None)
        }

        level = classify_level(node_title)

        if level:
            # structured {number,title,range}
            new_ctx[level] = parse_heading_value(node_title)

            # reset deeper levels
            if level == "book":
                new_ctx["tab"] = None
                new_ctx["chapter"] = None
                new_ctx["section"] = None
            elif level == "tab":
                new_ctx["chapter"] = None
                new_ctx["section"] = None
            elif level == "chapter":
                new_ctx["section"] = None

        else:
            # Unknown heading -> set/overwrite "other" (single object)
            # If you want to keep only the *closest* unknown heading, this is perfect.
            # If you'd rather keep the *first* unknown heading, wrap with: if not new_ctx["other"] ...
            if node_title:
                parsed = parse_heading_value(node_title)
                new_ctx["other"] = {
                    "title": parsed.get("title") or node_title,
                    "range": parsed.get("range") or [],
                }

        # recurse
        if children:
            for ch in children:
                walk(ch, new_ctx)
            return

        # leaf: emit articles
        for a in leaf_articles:
            article_title = _norm_spaces(a.get("article_title") or "")
            article_number = extract_article_number(article_title)

            modified_flag = is_modified_article(article_title)

            index_obj = {
                "book": new_ctx["book"],
                "tab": new_ctx["tab"],
                "chapter": new_ctx["chapter"],
                "section": new_ctx["section"],
            }

            # include other only if present and meaningful
            if new_ctx["other"] and (new_ctx["other"].get("title") or new_ctx["other"].get("range")):
                index_obj["other"] = new_ctx["other"]

            out.append(
                {
                    "number": article_number,
                    "text": a.get("text_arabic") or "",
                    "src_link": a.get("article_url") or "",
                    # "metadata": [],
                    "modified": modified_flag,
                    "index": index_obj,
                }
            )

    base_ctx = {"book": None, "tab": None, "chapter": None, "section": None, "other": None}
    for n in final_tree:
        walk(n, base_ctx)

    return out

# ============================================================
# FETCH (retry)
# ============================================================
# def fetch(url: str):
#     for _ in range(5):
#         try:
#             r = requests.get(url, timeout=10)
#             r.encoding = "utf-8"
#             return BeautifulSoup(r.text, "html.parser")
#         except:
#             continue
#     return None

def fetch(url: str):
    r = get_with_retry(url)
    if r is None:
        return None
    return BeautifulSoup(r.text, "html.parser")

# ============================================================
# 2) Scrape all articles listed under a section page
# ============================================================
def _normalize_bad_br(tag) -> None:
    for br in tag.find_all("br"):
        br.insert_before("\n")
        br.insert_after("\n")
        br.unwrap()


def extract_full_text_from_article(article_url: str) -> str:
    soup = fetch(article_url)
    if soup is None:
        return ""

    div = soup.select_one("#MainContent_divarticles")
    if not div:
        return ""

    # Prefer nested body <p> if present
    body_p = div.select_one("p p")

    # Fallback: longest <p>
    if not body_p:
        ps = div.find_all("p")
        if not ps:
            return div.get_text("\n", strip=True)
        body_p = max(ps, key=lambda p: len(p.get_text(" ", strip=True)))

    _normalize_bad_br(body_p)
    return body_p.get_text("\n", strip=True).strip()


def extract_articles_from_section(section_url: str):
    soup = fetch(section_url)
    if soup is None:
        return []

    articles = []
    for a in soup.select("a[href*='LawArticleID=']"):
        article_title = " ".join(a.get_text(" ", strip=True).split())
        if article_title == "طباعة":
            continue

        article_url = urljoin(BASE_URL, a.get("href", ""))

        # ✅ get FULL text from the article page, not the section page
        text_ar = extract_full_text_from_article(article_url)

        articles.append(
            {
                "article_title": article_title,
                "article_url": article_url,
                "text_arabic": text_ar,
            }
        )

    return articles


# def extract_articles_from_section(section_url: str):
#     soup = fetch(section_url)
#     if soup is None:
#         return []

#     articles = []
#     for a in soup.select("a[href*='LawArticleID=']"):
#         article_title = " ".join(a.get_text(" ", strip=True).split())
#         if article_title == "طباعة":
#             continue

#         article_url = urljoin(BASE_URL, a.get("href", ""))

#         # Heuristic: first <p> after the link
#         p = a.find_next("p")
#         if p and not p.get_text(strip=True):
#             p = p.find_next("p")

#         if p:
#             for br in p.find_all("br"):
#                 br.replace_with("\n")
#             text_ar = p.get_text("\n", strip=True)
#         else:
#             text_ar = None

#         articles.append(
#             {
#                 "article_title": article_title,
#                 "article_url": article_url,
#                 "text_arabic": text_ar,
#             }
#         )

#     return articles

# ============================================================
# 3) TOC tree -> final_tree (keep only LawTreeSectionID nodes)
#    Leaves get {"articles": [...]}
# ============================================================
# def build_hierarchy1(node: dict):
#     name = node.get("name", "")
#     link = node.get("link", "")
#     children = node.get("children", [])

#     # Ignore nodes without LawTreeSectionID
#     if "LawTreeSectionID=" not in link:
#         return None

#     # recursive
#     valid_children = []
#     for child in children:
#         result = build_hierarchy1(child)
#         if result:
#             valid_children.append(result)

#     # Always return the node; children may be empty
#     return {
#         "title": name,
#         "url": link,
#         "children": valid_children
#     }


def build_hierarchy(node: dict):
    name = node.get("name", "")
    link = node.get("link", "")
    children = node.get("children", [])

    # Ignore nodes without LawTreeSectionID
    if "LawTreeSectionID=" not in link:
        return None

    # recursive
    valid_children = []
    for child in children:
        result = build_hierarchy(child)
        if result:
            valid_children.append(result)

    # If there are valid child sections, keep nesting
    if valid_children:
        return {
            "title": name,
            "url": link,
            "children": valid_children
        }

    # Leaf section -> scrape articles
    articles = extract_articles_from_section(link)
    return {
        "title": name,
        "url": link,
        "articles": articles
    }

# def build_final_tree_from_toc1(toc_tree: list):
#     final_tree = []
#     for top in toc_tree:
#         res = build_hierarchy1(top)
#         if res:
#             final_tree.append(res)
#     return final_tree

def build_final_tree_from_toc(toc_tree: list):
    final_tree = []
    for top in toc_tree:
        res = build_hierarchy(top)
        if res:
            final_tree.append(res)
    return final_tree

# ============================================================
# 5) final_tree -> articles_section (flattened)
#    Unknown headings stored in index[0]["other"]
# ============================================================


# ============================
#  REQUEST WITH RETRIES
# ============================
# def get_with_retry(url, retries=8, delay=2):
#     s = requests.Session()
#     s.headers.update({"User-Agent": "Mozilla/5.0 (compatible; law-details-scraper/1.0)"})

#     last_exc = None
#     for attempt in range(retries):
#         try:
#             r = s.get(url, timeout=DEFAULT_TIMEOUT)
#             r.encoding = "utf-8"
#             if r.text and r.text.strip():
#                 return r
#         except Exception as e:
#             last_exc = e

#         print(f" Retry {attempt+1}/{retries} for {url}")
#         time.sleep(delay)

#     print(f" FAILED permanently: {url} ({last_exc})")
#     return None

def get_with_retry(url, retries=8, timeout=45, base_delay=2.0, max_delay=30.0, session=None):
    """
    Exponential backoff with jitter:
      delay = min(max_delay, base_delay * 2^attempt) * random(0.7..1.3)

    - retries=8 means up to 8 attempts total
    - timeout is per attempt
    """
    s = session or requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0 (compatible; law-details-scraper/1.0)"})

    last_exc = None
    for attempt in range(retries):
        try:
            r = s.get(url, timeout=timeout)
            r.encoding = "utf-8"

            # If server responds but content is empty, treat as retryable
            if r.text and r.text.strip():
                return r

        except Exception as e:
            last_exc = e

        # no sleep after last attempt
        if attempt < retries - 1:
            # exponential delay + jitter
            delay = min(max_delay, base_delay * (2 ** attempt))
            delay *= random.uniform(0.7, 1.3)

            print(f" Retry {attempt+1}/{retries} for {url} (sleep {delay:.1f}s)")
            time.sleep(delay)

    print(f" FAILED permanently: {url} ({last_exc})")
    return None


# ============================
#  PARSE TOC RECURSIVELY
# ============================
def parse_toc_ul(ul):
    if not ul:
        return []

    items = []
    for li in ul.find_all("li", recursive=False):
        a = li.find("a", class_="MenuLink")
        if not a:
            continue

        child_ul = li.find("ul", class_="rtUL", recursive=False)

        items.append(
            {
                "name": a.get_text(" ", strip=True),
                "link": urljoin(BASE_URL, a.get("href", "")),
                "children": parse_toc_ul(child_ul) if child_ul else [],
            }
        )
    return items

def parse_pages(pages_str: str | None) -> list[int] | None:
    if not pages_str:
        return None

    pages_str = pages_str.strip()

    # range like "1-62"
    if "-" in pages_str:
        start, end = pages_str.split("-", 1)
        try:
            start_i = int(start.strip())
            end_i = int(end.strip())
            return [start_i] if start_i == end_i else [start_i, end_i]
        except ValueError:
            return None

    # single page like "15"
    try:
        return [int(pages_str)]
    except ValueError:
        return None
    


















# ============================
#  SCRAPE LAW PAGE
# ============================
def scrape_law_page(url):
    response = get_with_retry(url)
    if response is None:
        return None

    soup = BeautifulSoup(response.text, "html.parser")

    # for the gazette
    def safe_div(id_):
        tag = soup.find("div", {"id": id_})
        return tag.get_text(strip=True) if tag else None

    title = soup.find("span", {"id": "MainContent_spanTitle"})
    details = soup.find("h4", {"id": "MainContent_subdetails"}) # details of the legislation

    cleaned_details = details.get_text(" ", strip=True) if details else None
    pattern = re.compile(
        r"نوع\s+النص:\s*(?P<type>[^|]+)\|\s*رقم\s*(?P<number>\d+)\s*تاريخ:\s*(?P<date>\d{2}/\d{2}/\d{4})"
    )

    m = pattern.search(cleaned_details or "")

    if m:
        type = m.group("type").strip()

        number = m.group("number") # string
        # try:
        #     number = int(number)
        # except ValueError:
        #     number = number
        # try:
        #     number = int(m.group("number"))
        # except ValueError:
        #     number = m.group("number")

        date = m.group("date")
    else:
        type = number = date = None

    # intro (the text of the legislation: before the articles) can be in divNotes and/or divNotes2
    # there is no text after the white separator on the website (so no additional notes just introduction)
    notes1 = soup.find("div", {"id": "MainContent_divNotes"})
    notes2 = soup.find("div", {"id": "MainContent_divNotes2"})

    notes_parts = []
    if notes2:
        notes_parts.append(notes2.get_text("\n", strip=True))
    if notes1:
        notes_parts.append(notes1.get_text("\n", strip=True))
    notes = "\n\n".join([x for x in notes_parts if x.strip()]) if notes_parts else None

    # # TOC root (mawed == articles)
    toc_root = soup.select_one("ul.rtUL")
    toc_tree = parse_toc_ul(toc_root)
    # final_tree_without_articles = build_final_tree_from_toc1(toc_tree)
    final_tree_with_articles = build_final_tree_from_toc(toc_tree)
    articles_section = build_articles_section(final_tree_with_articles)

    # ============================
    #  RELATED LEGISLATIONS (تشريعات مرتبطة)
    # ============================
    related_legislations = []

    accordion = soup.select_one("div#accordion-1")
    if accordion:
        links = []
        for a in accordion.select("div.extra-wrap a[href]"):
            href = (a.get("href") or "").strip()
            if href:
                links.append(href)

        # Visit each related legislation page and extract fields
        for href in links:
            related_url = urljoin(url, href)

            rr = get_with_retry(related_url)
            if rr is None:
                # keep the link but mark details missing (optional)
                related_legislations.append(
                    {"title": None, "link": href, "number": None, "date": None, "type": None}
                )
                continue

            rsoup = BeautifulSoup(rr.text, "html.parser")

            rel_title_el = rsoup.find("span", {"id": "MainContent_spanTitle"})
            rel_title = _clean(rel_title_el.get_text(" ", strip=True)) if rel_title_el else None

            rel_sub_el = rsoup.find("h4", {"id": "MainContent_subdetails"})
            rel_sub_text = rel_sub_el.get_text(" ", strip=True) if rel_sub_el else None
            parsed = parse_subdetails(rel_sub_text)

            related_legislations.append(
                {
                    "title": rel_title,
                    "link": href,  # keep relative exactly as you want
                    "number": parsed["number"] or None,
                    "date": parsed["date"] or None,
                    "type": parsed["type"] or None,
                }
            )


    articles_modified = scrape_articles_modified(url, soup)

    related_provisions = scrape_related_provisions(url, soup)

    related_advisory_opinions = scrape_related_advisory_opinions(url, soup)

    biblio_related_decisions = scrape_bibliographic_related_decisions(url, soup)

    biblio_related_articles = scrape_bibliographic_related_articles(url, soup)

    tables_appendencis = scrape_tables_appendencis(url, soup)

    associated_studies = scrape_associated_studies(url, soup)


    data = {
        "title": title.get_text(strip=True) if title else None,
        # "law_details": details.get_text(" ", strip=True) if details else None,
        "type": type,
        "number": number,
        "date": date,

        "notes": notes,

        "source_url": url,

        "articles": articles_section,

        "related_legislations": related_legislations,

        "articles_modified": articles_modified,

        "related_provisions": related_provisions,

        "related_advisory_opinions": related_advisory_opinions,

        "bibliographic": {
            "related_decisions": biblio_related_decisions,
            "related_articles": biblio_related_articles,
        },

        "tables_appendencis" : tables_appendencis,

        "associated_studies" : associated_studies,


        "official_gazette": {
            "number": safe_div("MainContent_divOJNumber"),
            "publish_date": safe_div("MainContent_divOJPublishDate"),
            "pages": parse_pages(safe_div("MainContent_divOJPage")),
        },
    }

    return data










TYPE_SLUG = {
    "قانون": "kanoun",
    "مرسوم": "marsoum",
    "مرسوم إشتراعى": "marsoum_ishtirai",
    "قرار": "qarar",
    "نظام": "nizam",
    "اتفاقية": "ittifaqiya",
    "اتفاقية دولية": "ittifaqiya_dawliya",
    "الدستور": "dustour",
    "دستور": "dustour",
    "تعميم": "ta3mim",
    "تعليمات": "ta3limat",
    "بلاغ": "balagh",
    "بيان": "bayan",
    "تقرير": "taqrir",
    "مختلف": "mokhtalif",
    "أمر": "amr",
    "اعلام": "i3lam",
    "اعلان": "i3lan",
    "افادة": "ifada",
    "انذار": "inzar",
    "براءة سلطانية": "baraa_sultaniya",
    "خط همايوني": "khatt_homayouni",
    "دعوة": "da3wa",
    "دفتر شروط": "daftar_shorout",
    "رأي": "ra2y",
    "عقد": "3aqd",
    "عقد جماعي": "3aqd_jama3i",
    "علم وخبر": "3ilm_w_khabar",
    "قانون عثماني": "kanoun_othmani",
    "قانون منفذ بمرسوم": "kanoun_mounafath_b_marsoum",
    "قانون نافذ حكما": "kanoun_nafez_hokman",
    "قرار اداري": "qarar_idari",
    "قرار اساسي": "qarar_asasi",
    "قرار المفوض السامي": "qarar_mofawad_sami",
    "قرار بلدي": "qarar_baladi",
    "قرار مبدئي": "qarar_mabda2i",
    "قرار نافذ حكما": "qarar_nafez_hokman",
    "قرار وسيط": "qarar_wasit",
    "كتاب": "kitab",
    "لائحة": "la2i7a",
    "محضر": "mahdar",
    "محضر جلسة": "mahdar_jalsa",
    "مذكرة": "mothakkara",
    "مذكرة خدمة": "mothakkarat_khidma",
    "مرسوم منفذ بقانون": "marsoum_mounafath_b_kanoun",
    "مرسوم نافذ حكما": "marsoum_nafez_hokman",
    "ملحق": "mulhaq",
    "نظام داخلي": "nizam_dakhili",
    "نموذج": "namouthaj",
}









# ============================
#  PROCESS A YEAR
# ============================
# def process_year(year, max_workers=DEFAULT_WORKERS):
#     print(f"\n==============================")
#     print(f" Starting year {year}")
#     print(f"==============================")

#     year_file = os.path.join(INPUT_DIR, f"{year}.json")
#     if not os.path.exists(year_file):
#         print(f" No list file for year {year}: {year_file}")
#         return

#     with open(year_file, "r", encoding="utf-8") as f:
#         laws = json.load(f)

#     year_folder = os.path.join(OUTPUT_DIR, str(year))
#     os.makedirs(year_folder, exist_ok=True)

#     # Submit jobs
#     with ThreadPoolExecutor(max_workers=max_workers) as executor:
#         futures = {}
#         law_id = 1

#         for law in laws:
#             url = law.get("law_page")
#             if not url:
#                 # still reserve an id, write error file
#                 save_path = os.path.join(year_folder, f"law_{law_id}.json")
#                 with open(save_path, "w", encoding="utf-8") as out:
#                     json.dump({"error": "Missing law_page URL", "law_number": law_id}, out, ensure_ascii=False, indent=2)
#                 law_id += 1
#                 continue

#             futures[executor.submit(scrape_law_page, url)] = law_id
#             law_id += 1

#         # Collect
#         for future in as_completed(futures):
#             law_number = futures[future]
#             try:
#                 data = future.result()
#             except Exception as e:
#                 data = {"error": f"Exception: {e}", "law_number": law_number}

#             if data is None:
#                 data = {"error": "Failed to scrape", "law_number": law_number}

#             save_path = os.path.join(year_folder, f"law_{law_number}.json")
#             with open(save_path, "w", encoding="utf-8") as out:
#                 json.dump(data, out, ensure_ascii=False, indent=2)

#     print(f"✅ Done year {year}")

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

def extract_law_number(raw: str | None) -> int | None:
    if not raw:
        return None

    # clean NBSP / whitespace
    s = raw.replace("\xa0", " ").strip()

    # normalize Arabic digits → Western
    s = s.translate(ARABIC_DIGITS)

    # extract first integer
    m = re.search(r"\d+", s)
    if not m:
        return None

    try:
        return int(m.group())
    except ValueError:
        return None
    

# def _to_int_func(v):
#     if v is None:
#         return None
#     s = str(v).strip()
#     if not s:
#         return None
#     try:
#         return int(s)
#     except ValueError:
#         return None

def upload_year_to_s3_and_delete_local(year: int) -> bool:
    """
    Upload OUTPUT_DIR/<year>/ to:
      s3://dev-colawyer-data-v1/legislation_details/<year>/
    Then delete the local folder if upload succeeds.

    Returns True if uploaded+deleted, False otherwise.
    """
    local_dir = Path(OUTPUT_DIR) / str(year)
    if not local_dir.exists():
        print(f"[S3] Local year folder not found: {local_dir}")
        return False

    s3_uri = f"s3://{S3_BUCKET}/{S3_PREFIX}/{year}/"

    cmd = [
        "aws", "s3", "sync",
        str(local_dir) + "/",  # ensure contents are synced
        s3_uri,
        "--only-show-errors",
    ]

    print(f"[S3] Uploading {local_dir} → {s3_uri}")
    try:
        subprocess.run(cmd, check=True)
    except FileNotFoundError:
        print("[S3][ERROR] aws CLI not found. Install awscli on the instance.")
        return False
    except subprocess.CalledProcessError as e:
        print(f"[S3][ERROR] Upload failed for year {year}. Not deleting local folder.")
        return False

    # Optional quick verification (lists a few objects)
    try:
        subprocess.run(["aws", "s3", "ls", s3_uri, "--recursive"], check=True, stdout=subprocess.DEVNULL)
    except Exception:
        pass

    print(f"[S3] Upload complete. Deleting local folder: {local_dir}")
    shutil.rmtree(local_dir, ignore_errors=False)
    return True

def list_processed_law_ids(year_folder: str) -> set[str]:
    """
    Returns a set of lawIds already saved in year_folder (including _failed).
    We infer lawId from filenames like: <num>_<lawId>.json
    """
    processed = set()
    if not os.path.isdir(year_folder):
        return processed

    for root, _, files in os.walk(year_folder):
        for fn in files:
            if not fn.endswith(".json"):
                continue
            # expected: something_like_206710.json
            base = fn[:-5]
            if "_" not in base:
                continue
            law_id = base.split("_")[-1]
            if law_id.isdigit():
                processed.add(law_id)
    return processed


def extract_law_id(full_url: str) -> str | None:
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


def build_failed_path(year_folder: str, law: dict) -> str:
    type_ar = (law.get("law_type") or "").strip()
    type_slug = TYPE_SLUG.get(type_ar, "unknown_type")

    url = law.get("law_page") or ""
    law_id = extract_law_id(url) or "no-lawId"

    num = extract_law_number(law.get("law_number"))
    num_part = str(num) if num is not None else "no-number"

    # failed_dir = os.path.join(year_folder, "_failed", type_slug)
    failed_dir = os.path.join(year_folder, "_failed")
    os.makedirs(failed_dir, exist_ok=True)

    return os.path.join(failed_dir, f"{num_part}_{law_id}.json")


def build_save_path(year_folder: str, law: dict) -> str:
    type_ar = (law.get("law_type") or "").strip()
    type_slug = TYPE_SLUG.get(type_ar, "unknown_type")

    url = law.get("law_page") or ""
    law_id = extract_law_id(url) or "no-lawId"

    num = extract_law_number(law.get("law_number"))
    num_part = str(num) if num is not None else "no-number"

    subdir = os.path.join(year_folder, type_slug)
    os.makedirs(subdir, exist_ok=True)

    # simple but safe filename
    return os.path.join(subdir, f"{num_part}_{law_id}.json")


def process_year(year: int, max_workers: int = 20):
    print(f"\n==============================")
    print(f" Starting year {year}")
    print(f"==============================")

    year_file = os.path.join(INPUT_DIR, f"{year}.json")
    if not os.path.exists(year_file):
        print(f" No list file for year {year}: {year_file}")
        return

    with open(year_file, "r", encoding="utf-8") as f:
        laws = json.load(f)

    year_folder = os.path.join(OUTPUT_DIR, str(year))
    os.makedirs(year_folder, exist_ok=True)

    # Resume logic: skip anything already saved (success or _failed)
    processed_ids = list_processed_law_ids(year_folder)

    def get_law_id_from_law(law: dict) -> str | None:
        return extract_law_id(law.get("law_page") or "")

    pending_laws = []
    skipped = 0
    for law in laws:
        law_id = get_law_id_from_law(law)
        if law_id and law_id in processed_ids:
            skipped += 1
            continue
        pending_laws.append(law)

    print(f" Total laws: {len(laws)} | Already saved: {skipped} | Pending: {len(pending_laws)}")

    def job(law: dict):
        url = law.get("law_page")
        if not url:
            return law, {"error": "Missing law_page URL"}

        try:
            data = scrape_law_page(url)
        except Exception as e:
            # Never let a single law crash the whole year
            return law, {"error": f"Exception in scrape_law_page: {type(e).__name__}: {e}"}

        if data is None:
            # return law, {"error": "Failed to scrape", "source_url": url}
            return law, {
                "error": "Failed to scrape"
            }
        

        # # attach list metadata (optional but very useful)
        # data["metadata"] = {
        #     "title": law.get("title"),
        #     "law_type": law.get("law_type"),
        #     "law_number": law.get("law_number"),
        #     "law_date": law.get("law_date"),
        #     "official_journal_link": law.get("official_journal_link"),
        # }

        return law, data

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(job, law) for law in pending_laws]

        for future in as_completed(futures):
            try:
                law, data = future.result()
            except Exception as e:
                # Extra safety: in case job itself crashed in a weird way
                law = {"law_page": None}
                data = {"error": f"Future crashed: {type(e).__name__}: {e}"}

            # save_path = build_save_path(year_folder, law)
            if "error" in data:
                save_path = build_failed_path(year_folder, law)
            else:
                save_path = build_save_path(year_folder, law)

            with open(save_path, "w", encoding="utf-8") as out:
                json.dump(data, out, ensure_ascii=False, indent=2)

    print(f" Done year {year} → processed now: {len(pending_laws)} | previously saved: {skipped}")

    # Upload/delete only if you actually finished the whole year list
    # If you want to upload even if partial, remove the condition.
    now_processed_ids = list_processed_law_ids(year_folder)
    if len(now_processed_ids) < len(laws):
        print(f" [CLEANUP] Not uploading/deleting: year folder incomplete ({len(now_processed_ids)}/{len(laws)}).")
        return

    uploaded = upload_year_to_s3_and_delete_local(year)
    
    if uploaded:
        print(f" [CLEANUP] Year {year} uploaded to S3 and deleted locally.")
    else:
        print(f" [CLEANUP] Year {year} NOT deleted (upload failed or skipped).")



# ============================
#  RUN YEAR RANGE
# ============================
def run_range(start_year, end_year, max_workers=DEFAULT_WORKERS):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    for year in range(start_year, end_year + 1):
        process_year(year, max_workers=max_workers)


# ============================
#  SINGLE LAW TEST
# ============================
def test_single_law(url="http://77.42.251.205/Law.aspx?lawId=244586"):
# def test_single_law(url="http://77.42.251.205/Law.aspx?lawId=203585"):
    print(f" Testing single law: {url}")
    data = scrape_law_page(url)
    if data is None:
        print(" FAILED to scrape the law page.")
        return

    print("Title:", data.get("law_title"))
    print("Details:", data.get("law_details"))
    print("Gazette:", data.get("gazette"))
    print("TOC items:", len(data.get("table_of_content") or []))

    with open("test_art_9.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print("Saved -> json file")


# ============================
#  CLI
# ============================
if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", action="store_true", help="Test single law scrape (lawId=244586)")
    parser.add_argument("--start", type=int, default=1900, help="Start year (inclusive)")
    parser.add_argument("--end", type=int, default=2010, help="End year (inclusive)")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="Thread workers for details scraping")
    args = parser.parse_args()

    if args.test:
        test_single_law()
    else:
        # your requested range: 1900 → 2010
        run_range(args.start, args.end, max_workers=args.workers)

    # year_folder = os.path.join(OUTPUT_DIR, "1964")

    # ids = list_processed_law_ids(year_folder)

    # print("Processed count:", len(ids))
    # print("Sample IDs:", list(ids)[:10])


# if __name__ == "__main__":
#     # input = "الكتاب الثالث : : في العقود التجارية بوجه عام وفي بعض العقود التجارية بوجه خاص (254 - 314)"
#     # input = "الباب الرابع : : أحكام مشتركة (32 - 44)"
#     input = "احكام عامة وموقتة :  (668 - 668)"

#     output = parse_heading_value(input)
#     print(output)

#     # {'number': 3, 'title': 'في العقود التجارية بوجه عام وفي بعض العقود التجارية بوجه خاص', 'range': [254, 314]}

#     # {'number': 4, 'title': 'أحكام مشتركة', 'range': [32, 44]}

#     # {'number': None, 'title': 'احكام عامة وموقتة :', 'range': [668, 668]}