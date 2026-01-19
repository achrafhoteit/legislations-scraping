# biblio.py
from __future__ import annotations

import re
from typing import Optional, List, Dict, Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from http_file import get_with_retry
from utils.parsing import clean, to_int
from related import extract_last_page_from_pager  # reuse pager logic


def build_paged_url(base_href: str, page: int) -> str:
    """
    Produces:
      ...&&&pageNumber=X&language=ar
    """
    if "pageNumber=" in base_href:
        return re.sub(r"pageNumber=\d+", f"pageNumber={page}", base_href)
    sep = "&" if "?" in base_href else "?"
    return f"{base_href}{sep}&&&pageNumber={page}&language=ar"


def scrape_one_biblio_decision(decision_url: str) -> Optional[Dict[str, Any]]:
    r = get_with_retry(decision_url)
    if r is None:
        return None

    soup = BeautifulSoup(r.text, "html.parser")

    title_el = soup.select_one("#MainContent_lblTitle")
    title = clean(title_el.get_text(" ", strip=True)) if title_el else None

    text_el = soup.select_one("#MainContent_RulingText")
    text = None
    if text_el:
        for br in text_el.find_all("br"):
            br.replace_with("\n")
        text = text_el.get_text("\n", strip=True)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()

    court = clean(soup.select_one("#MainContent_lblcourtName").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblcourtName") else None
    number = to_int(soup.select_one("#MainContent_lblNumber").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblNumber") else None
    year = to_int(soup.select_one("#MainContent_lblyear").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblyear") else None
    session_date = clean(soup.select_one("#MainContent_lblDate").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblDate") else None

    referee_card = {
        "court": court,
        "number": number,
        "year": year,
        "session_date": session_date,
    }

    seq_title = clean(soup.select_one("#MainContent_lblseqtitle").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqtitle") else None
    seq_num = to_int(soup.select_one("#MainContent_lblseqnum").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqnum") else None
    seq_year = to_int(soup.select_one("#MainContent_lblseqyear").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqyear") else None
    seq_page = clean(soup.select_one("#MainContent_lbl_Pages").get_text(" ", strip=True)) if soup.select_one("#MainContent_lbl_Pages") else None

    serial_card = {
        "title": seq_title,
        "number": seq_num,
        "year": seq_year,
        "page": seq_page,
    }

    return {
        "title": title,
        "link": decision_url,
        "text": text,
        "referee_card": referee_card,
        "serial_card": serial_card,
    }


def scrape_one_biblio_article(article_url: str) -> Optional[Dict[str, Any]]:
    r = get_with_retry(article_url)
    if r is None:
        return None

    soup = BeautifulSoup(r.text, "html.parser")

    title_el = soup.select_one("#MainContent_lblTitle")
    title = clean(title_el.get_text(" ", strip=True)) if title_el else None

    text_el = soup.select_one("#MainContent_RulingText")
    text = None
    if text_el:
        for br in text_el.find_all("br"):
            br.replace_with("\n")
        text = text_el.get_text("\n", strip=True)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()

    ref_title = clean(soup.select_one("#MainContent_lblcourtName").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblcourtName") else None
    author = clean(soup.select_one("#MainContent_lblNumber").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblNumber") else None

    referee_card = {"title": ref_title or "", "author": author or ""}

    seq_title = clean(soup.select_one("#MainContent_lblseqtitle").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqtitle") else None
    seq_num = to_int(soup.select_one("#MainContent_lblseqnum").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqnum") else None
    seq_year = to_int(soup.select_one("#MainContent_lblseqyear").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqyear") else None
    seq_page = clean(soup.select_one("#MainContent_Label1").get_text(" ", strip=True)) if soup.select_one("#MainContent_Label1") else None

    serial_card = {"title": seq_title or "", "number": seq_num, "year": seq_year, "page": seq_page or ""}

    return {
        "title": title,
        "link": article_url,
        "text": text,
        "referee_card": referee_card,
        "serial_card": serial_card,
    }


def scrape_bibliographic_related_decisions(main_law_url: str, main_soup: BeautifulSoup) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []

    a = main_soup.find("a", {"id": "MainContent_relrulref_relrulings"})
    if not a or not a.get("href"):
        return out

    base_href = urljoin(main_law_url, a["href"].strip())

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


def scrape_bibliographic_related_articles(main_law_url: str, main_soup: BeautifulSoup) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []

    a = main_soup.find("a", {"id": "MainContent_refref_relrulings"})
    if not a or not a.get("href"):
        return out

    base_href = urljoin(main_law_url, a["href"].strip())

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
