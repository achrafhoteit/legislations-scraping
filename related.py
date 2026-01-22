# related.py
from __future__ import annotations

import re
from typing import Optional, List, Dict, Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from http_file import get_with_retry_ctx
from utils.parsing import clean, to_int, parse_related_legislation_title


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
    """
    if "pageNumber=" in base_href:
        return re.sub(r"pageNumber=\d+", f"pageNumber={page}", base_href)

    sep = "&" if "?" in base_href else "?"
    return f"{base_href}{sep}&&&pageNumber={page}&language=ar"


def scrape_one_ruling(ruling_url: str, *, law_id: str) -> Optional[Dict[str, Any]]:
    r = get_with_retry_ctx(law_id=law_id, section="related_provisions.ruling", url=ruling_url)
    if r is None:
        return None

    soup = BeautifulSoup(r.text, "html.parser")

    # title
    title_el = soup.select_one("#MainContent_lblTitle")
    title = clean(title_el.get_text(" ", strip=True)) if title_el else None

    # subtitle keywords
    subtitle_parts = [
        clean(li.get_text(" ", strip=True))
        for li in soup.select("div > ul > li")
        if clean(li.get_text(" ", strip=True))
    ]
    subtitle = " / ".join([p for p in subtitle_parts if p != "/"])
    subtitle = subtitle if subtitle else None

    # text
    text_el = soup.select_one("#MainContent_RulingText")
    text = None
    if text_el:
        for br in text_el.find_all("br"):
            br.replace_with("\n")
        text = text_el.get_text("\n", strip=True)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()

    # referee card
    court = clean(soup.select_one("#MainContent_lblcourtName").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblcourtName") else None
    number = to_int(soup.select_one("#MainContent_lblNumber").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblNumber") else None
    year = to_int(soup.select_one("#MainContent_lblyear").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblyear") else None
    session_date = clean(soup.select_one("#MainContent_lblDate").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblDate") else None

    judgement_file_a = soup.select_one("#MainContent_tdlinka[href]")
    judgement_file = judgement_file_a.get("href").strip() if judgement_file_a else None

    referee_card = {
        "court": court,
        "number": number,
        "year": year,
        "session_date": session_date,
        "judgement_file": judgement_file,
    }

    # related legislations inside ruling page
    related_legislations: List[Dict[str, Any]] = []
    for a in soup.select("#MainContent_RelatedLaws_related_rl a[href]"):
        rel_title = clean(a.get_text(" ", strip=True))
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
        "link": ruling_url,
        "text": text,
        "referee_card": referee_card,
        "related_legislations": related_legislations,
    }


def scrape_related_provisions(main_law_url: str, main_soup: BeautifulSoup, *, law_id: str) -> List[Dict[str, Any]]:
    """
    Returns related_provisions array (rulings + details).
    """
    out: List[Dict[str, Any]] = []

    a = main_soup.find("a", {"id": "MainContent_relRulings_relrulings"})
    if not a or not a.get("href"):
        return out

    base_href = urljoin(main_law_url, a["href"].strip())

    page1_url = build_related_rulings_page_url(base_href, 1)
    r1 = get_with_retry_ctx(
        # page1_url,
        law_id=law_id,
        section="related_provisions.list_page",
        url=page1_url,
    )
    if r1 is None:
        return out

    soup1 = BeautifulSoup(r1.text, "html.parser")
    last_page = extract_last_page_from_pager(soup1)

    seen = set()
    for page in range(1, last_page + 1):
        page_url = build_related_rulings_page_url(base_href, page)
        rp = get_with_retry_ctx(
            # page_url,
            law_id=law_id,
            section="related_provisions.list_page",
            url=page_url,
        )
        if rp is None:
            return out
        # rp = get_with_retry(page_url)
        # if rp is None:
        #     continue

        sp = BeautifulSoup(rp.text, "html.parser")

        for wrap_a in sp.select(".panel-body .box-1 .extra-wrap a[href]"):
            href = (wrap_a.get("href") or "").strip()
            if not href:
                continue

            full = urljoin(main_law_url, href)
            if full in seen:
                continue
            seen.add(full)

            ruling_obj = scrape_one_ruling(full, law_id=law_id)
            if ruling_obj:
                out.append(ruling_obj)

    return out
