# biblio.py
from __future__ import annotations

import os
import re
from typing import Optional, List, Dict, Any
from urllib.parse import urljoin, urlparse, parse_qs

from bs4 import BeautifulSoup

from http_file import get_with_retry_ctx
from utils.parsing import clean, to_int
from related import extract_last_page_from_pager  # reuse pager logic


# ============================================================
# DEBUG SETTINGS
# ============================================================
_DEBUG_BIBLIO = os.getenv("DEBUG_BIBLIO", "").strip().lower() in {"1", "true", "yes", "y", "on"}


def _dbg(law_id: str, *parts: object) -> None:
    if not _DEBUG_BIBLIO:
        return
    msg = " ".join(str(p) for p in parts)
    print(f"[BIBLIO][lawId={law_id}] {msg}")


def _status_code(resp: object) -> Optional[int]:
    return getattr(resp, "status_code", None)


def _dump_on_error(law_id: str, resp: object, *, label: str) -> None:
    """
    Print a small snippet of the response if server errors occur.
    """
    if not _DEBUG_BIBLIO or resp is None:
        return
    sc = _status_code(resp)
    if sc and sc >= 500:
        text = (getattr(resp, "text", "") or "").strip()
        snippet = text[:400].replace("\n", "\\n")
        _dbg(law_id, f"!! {label} returned {sc}. body_snippet:", snippet)


def _extract_pager_page_hrefs(soup: BeautifulSoup) -> List[str]:
    """
    Try to extract actual pager links from the HTML.
    We keep it permissive because the site can vary.
    """
    candidates: List[str] = []

    # common patterns: paging controls with <a href="...pageNumber=2...">
    for a in soup.select("a[href*='pageNumber='], a[href*='PageNumber='], a[href*='page='], a[href*='Page=']"):
        href = (a.get("href") or "").strip()
        if href:
            candidates.append(href)

    # Deduplicate while preserving order
    seen = set()
    out = []
    for h in candidates:
        if h in seen:
            continue
        seen.add(h)
        out.append(h)
    return out


def _guess_page_number_from_href(href: str) -> Optional[int]:
    """
    Extract page number from a pager href.
    """
    try:
        q = parse_qs(urlparse(href).query)
    except Exception:
        return None

    for key in ("pageNumber", "PageNumber", "page", "Page"):
        if key in q and q[key]:
            try:
                return int(str(q[key][0]))
            except Exception:
                return None
    return None


def _fetch_list_page(url: str, *, law_id: str, section: str, index: Optional[int] = None) -> Optional[BeautifulSoup]:
    _dbg(law_id, "GET list:", url)
    r = get_with_retry_ctx(law_id=law_id, section=section, url=url, index=index)
    if r is None:
        _dbg(law_id, "!! list fetch failed (None response)")
        return None

    sc = _status_code(r)
    _dbg(law_id, "list status:", sc, "len:", len(getattr(r, "text", "") or ""))
    _dump_on_error(law_id, r, label=section)

    # If 500, just return soup anyway (sometimes server sends a friendly error page)
    return BeautifulSoup(r.text, "html.parser")


def scrape_one_biblio_decision(decision_url: str, *, law_id: str) -> Optional[Dict[str, Any]]:
    _dbg(law_id, "GET decision:", decision_url)

    r = get_with_retry_ctx(law_id=law_id, section="biblio.decision", url=decision_url)
    if r is None:
        _dbg(law_id, "!! decision fetch failed (None response)")
        return None

    sc = _status_code(r)
    _dbg(law_id, "decision status:", sc, "len:", len(getattr(r, "text", "") or ""))
    _dump_on_error(law_id, r, label="biblio.decision")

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

    referee_card = {"court": court, "number": number, "year": year, "session_date": session_date}

    seq_title = clean(soup.select_one("#MainContent_lblseqtitle").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqtitle") else None
    seq_num = to_int(soup.select_one("#MainContent_lblseqnum").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqnum") else None
    seq_year = to_int(soup.select_one("#MainContent_lblseqyear").get_text(" ", strip=True)) if soup.select_one("#MainContent_lblseqyear") else None
    seq_page = clean(soup.select_one("#MainContent_lbl_Pages").get_text(" ", strip=True)) if soup.select_one("#MainContent_lbl_Pages") else None

    serial_card = {"title": seq_title, "number": seq_num, "year": seq_year, "page": seq_page}

    _dbg(law_id, "decision parsed:", {"title": title, "has_text": bool(text)})

    return {"title": title, "link": decision_url, "text": text, "referee_card": referee_card, "serial_card": serial_card}


def scrape_one_biblio_article(article_url: str, *, law_id: str) -> Optional[Dict[str, Any]]:
    _dbg(law_id, "GET article:", article_url)

    r = get_with_retry_ctx(law_id=law_id, section="biblio.article", url=article_url)
    if r is None:
        _dbg(law_id, "!! article fetch failed (None response)")
        return None

    sc = _status_code(r)
    _dbg(law_id, "article status:", sc, "len:", len(getattr(r, "text", "") or ""))
    _dump_on_error(law_id, r, label="biblio.article")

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

    _dbg(law_id, "article parsed:", {"title": title, "has_text": bool(text)})

    return {"title": title, "link": article_url, "text": text, "referee_card": referee_card, "serial_card": serial_card}


def _collect_item_links_from_list_soup(soup: BeautifulSoup) -> List[str]:
    """
    Extract item links on the list pages.
    Kept broad because markup sometimes changes.
    """
    links = []

    # your original pattern (works in other sections)
    for a in soup.select("div.box-1 div.extra-wrap a[href]"):
        href = (a.get("href") or "").strip()
        if href:
            links.append(href)

    # fallback: any list-style links inside accordion/panel areas
    if not links:
        for a in soup.select(".box-1 a[href]"):
            href = (a.get("href") or "").strip()
            if href:
                links.append(href)

    # dedupe
    seen = set()
    out = []
    for h in links:
        if h in seen:
            continue
        seen.add(h)
        out.append(h)
    return out


# def scrape_bibliographic_related_decisions(main_law_url: str, main_soup: BeautifulSoup, *, law_id: str) -> List[Dict[str, Any]]:
#     out: List[Dict[str, Any]] = []
#     _dbg(law_id, "== related decisions start ==")

#     a = main_soup.find("a", {"id": "MainContent_relrulref_relrulings"})
#     if not a or not a.get("href"):
#         _dbg(law_id, "No anchor found for related decisions (id=MainContent_relrulref_relrulings)")
#         return out

#     base_href = urljoin(main_law_url, a["href"].strip())
#     _dbg(law_id, "base_href:", base_href)

#     # IMPORTANT: fetch base_href as-is (no invented query params)
#     soup1 = _fetch_list_page(base_href, law_id=law_id, section="biblio.related_decisions.list_page", index=1)
#     if soup1 is None:
#         return out

#     # Extract last_page from pager if present (your existing helper)
#     last_page = extract_last_page_from_pager(soup1)
#     _dbg(law_id, "pager last_page (helper):", last_page)

#     # Prefer actual pager hrefs from HTML, because the server 500s on invented query params
#     pager_hrefs = _extract_pager_page_hrefs(soup1)
#     _dbg(law_id, "pager href candidates:", len(pager_hrefs))

#     # Map page_number -> absolute_url
#     page_map: Dict[int, str] = {}
#     for href in pager_hrefs:
#         pn = _guess_page_number_from_href(href)
#         if pn is None:
#             continue
#         page_map[pn] = urljoin(main_law_url, href)

#     # If we couldn't detect pager hrefs, fall back to just page 1
#     pages_to_fetch: List[int] = sorted(page_map.keys()) if page_map else [1]
#     _dbg(law_id, "pages_to_fetch:", pages_to_fetch[:20], "..." if len(pages_to_fetch) > 20 else "")

#     seen_items = set()

#     def process_list_soup(list_soup: BeautifulSoup) -> None:
#         nonlocal out
#         hrefs = _collect_item_links_from_list_soup(list_soup)
#         _dbg(law_id, "list item link candidates:", len(hrefs))

#         for href in hrefs:
#             decision_url = urljoin(main_law_url, href)
#             if decision_url in seen_items:
#                 continue
#             seen_items.add(decision_url)

#             item = scrape_one_biblio_decision(decision_url, law_id=law_id)
#             if item:
#                 out.append(item)

#     # Process page 1 soup (already fetched)
#     process_list_soup(soup1)

#     # Fetch remaining pages (using real pager URLs)
#     for pn in pages_to_fetch:
#         if pn == 1:
#             continue
#         page_url = page_map.get(pn)
#         if not page_url:
#             continue

#         sp = _fetch_list_page(page_url, law_id=law_id, section="biblio.related_decisions.list_page", index=pn)
#         if sp is None:
#             continue
#         process_list_soup(sp)
#         _dbg(law_id, f"after page {pn}: collected decisions:", len(out))

#     _dbg(law_id, "== related decisions done ==", "total:", len(out))
#     return out

def _replace_page_number(href: str, page: int) -> str:
    if re.search(r"(pageNumber|PageNumber|page|Page)=\d+", href):
        return re.sub(r"(pageNumber|PageNumber|page|Page)=\d+", rf"\1={page}", href)
    return href

def scrape_bibliographic_related_decisions(
    main_law_url: str,
    main_soup: BeautifulSoup,
    *,
    law_id: str,
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    _dbg(law_id, "== related decisions start ==")

    a = main_soup.find("a", {"id": "MainContent_relrulref_relrulings"})
    if not a or not a.get("href"):
        _dbg(law_id, "No anchor found for related decisions (id=MainContent_relrulref_relrulings)")
        return out

    base_href = urljoin(main_law_url, a["href"].strip())
    _dbg(law_id, "base_href:", base_href)

    # IMPORTANT: fetch base_href as-is (no invented query params)
    soup1 = _fetch_list_page(
        base_href,
        law_id=law_id,
        section="biblio.related_decisions.list_page",
        index=1,
    )
    if soup1 is None:
        return out

    # Extract last_page from pager if present (your existing helper)
    last_page = extract_last_page_from_pager(soup1)
    _dbg(law_id, "pager last_page (helper):", last_page)

    # Prefer actual pager hrefs from HTML, because the server 500s on invented query params
    pager_hrefs = _extract_pager_page_hrefs(soup1)
    _dbg(law_id, "pager href candidates:", len(pager_hrefs))

    # We trust the pager helper for the true upper bound
    if last_page and last_page > 1:
        pages_to_fetch = list(range(1, last_page + 1))
    else:
        pages_to_fetch = [1]

    _dbg(law_id, "pages_to_fetch range:", pages_to_fetch[:10], "...", pages_to_fetch[-3:])

    # Use a REAL pager href as a URL template (never invent page params from scratch)
    template_href = pager_hrefs[0] if pager_hrefs else base_href
    _dbg(law_id, "template_href:", template_href)

    seen_items: set[str] = set()

    def process_list_soup(list_soup: BeautifulSoup) -> None:
        hrefs = _collect_item_links_from_list_soup(list_soup)
        _dbg(law_id, "list item link candidates:", len(hrefs))

        for href in hrefs:
            decision_url = urljoin(main_law_url, href)
            if decision_url in seen_items:
                continue
            seen_items.add(decision_url)

            item = scrape_one_biblio_decision(decision_url, law_id=law_id)
            if item:
                out.append(item)

    # Process page 1 soup (already fetched)
    process_list_soup(soup1)

    # Fetch remaining pages by replacing the page number inside a REAL pager URL
    for pn in pages_to_fetch:
        if pn == 1:
            continue

        # _replace_page_number() must exist in your module (added earlier)
        # It should replace (pageNumber|PageNumber|page|Page)=<num> with the new pn.
        page_url = urljoin(main_law_url, _replace_page_number(template_href, pn))

        sp = _fetch_list_page(
            page_url,
            law_id=law_id,
            section="biblio.related_decisions.list_page",
            index=pn,
        )
        if sp is None:
            continue

        process_list_soup(sp)
        _dbg(law_id, f"after page {pn}: collected decisions:", len(out))

    _dbg(law_id, "== related decisions done ==", "total:", len(out))
    return out


# def scrape_bibliographic_related_articles(main_law_url: str, main_soup: BeautifulSoup, *, law_id: str) -> List[Dict[str, Any]]:
#     out: List[Dict[str, Any]] = []
#     _dbg(law_id, "== related articles start ==")

#     a = main_soup.find("a", {"id": "MainContent_refref_relrulings"})
#     if not a or not a.get("href"):
#         _dbg(law_id, "No anchor found for related articles (id=MainContent_refref_relrulings)")
#         return out

#     base_href = urljoin(main_law_url, a["href"].strip())
#     _dbg(law_id, "base_href:", base_href)

#     # IMPORTANT: fetch base_href as-is (no invented query params)
#     soup1 = _fetch_list_page(base_href, law_id=law_id, section="biblio.related_articles.list_page", index=1)
#     if soup1 is None:
#         return out

#     last_page = extract_last_page_from_pager(soup1)
#     _dbg(law_id, "pager last_page (helper):", last_page)

#     pager_hrefs = _extract_pager_page_hrefs(soup1)
#     _dbg(law_id, "pager href candidates:", len(pager_hrefs))

#     page_map: Dict[int, str] = {}
#     for href in pager_hrefs:
#         pn = _guess_page_number_from_href(href)
#         if pn is None:
#             continue
#         page_map[pn] = urljoin(main_law_url, href)

#     pages_to_fetch: List[int] = sorted(page_map.keys()) if page_map else [1]
#     _dbg(law_id, "pages_to_fetch:", pages_to_fetch[:20], "..." if len(pages_to_fetch) > 20 else "")

#     seen_items = set()

#     def process_list_soup(list_soup: BeautifulSoup) -> None:
#         nonlocal out
#         hrefs = _collect_item_links_from_list_soup(list_soup)
#         _dbg(law_id, "list item link candidates:", len(hrefs))

#         for href in hrefs:
#             article_url = urljoin(main_law_url, href)
#             if article_url in seen_items:
#                 continue
#             seen_items.add(article_url)

#             item = scrape_one_biblio_article(article_url, law_id=law_id)
#             if item:
#                 out.append(item)

#     process_list_soup(soup1)

#     for pn in pages_to_fetch:
#         if pn == 1:
#             continue
#         page_url = page_map.get(pn)
#         if not page_url:
#             continue

#         sp = _fetch_list_page(page_url, law_id=law_id, section="biblio.related_articles.list_page", index=pn)
#         if sp is None:
#             continue
#         process_list_soup(sp)
#         _dbg(law_id, f"after page {pn}: collected articles:", len(out))

#     _dbg(law_id, "== related articles done ==", "total:", len(out))
#     return out

def scrape_bibliographic_related_articles(
    main_law_url: str,
    main_soup: BeautifulSoup,
    *,
    law_id: str,
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    _dbg(law_id, "== related articles start ==")

    a = main_soup.find("a", {"id": "MainContent_refref_relrulings"})
    if not a or not a.get("href"):
        _dbg(law_id, "No anchor found for related articles (id=MainContent_refref_relrulings)")
        return out

    base_href = urljoin(main_law_url, a["href"].strip())
    _dbg(law_id, "base_href:", base_href)

    # IMPORTANT: fetch base_href as-is (no invented query params)
    soup1 = _fetch_list_page(
        base_href,
        law_id=law_id,
        section="biblio.related_articles.list_page",
        index=1,
    )
    if soup1 is None:
        return out

    last_page = extract_last_page_from_pager(soup1)
    _dbg(law_id, "pager last_page (helper):", last_page)

    pager_hrefs = _extract_pager_page_hrefs(soup1)
    _dbg(law_id, "pager href candidates:", len(pager_hrefs))

    # We trust the pager helper for the true upper bound
    if last_page and last_page > 1:
        pages_to_fetch = list(range(1, last_page + 1))
    else:
        pages_to_fetch = [1]

    _dbg(law_id, "pages_to_fetch range:", pages_to_fetch[:10], "...", pages_to_fetch[-3:])

    # Use a REAL pager href as a URL template (never invent page params from scratch)
    template_href = pager_hrefs[0] if pager_hrefs else base_href
    _dbg(law_id, "template_href:", template_href)

    seen_items: set[str] = set()

    def process_list_soup(list_soup: BeautifulSoup) -> None:
        hrefs = _collect_item_links_from_list_soup(list_soup)
        _dbg(law_id, "list item link candidates:", len(hrefs))

        for href in hrefs:
            article_url = urljoin(main_law_url, href)
            if article_url in seen_items:
                continue
            seen_items.add(article_url)

            item = scrape_one_biblio_article(article_url, law_id=law_id)
            if item:
                out.append(item)

    # Process page 1 soup (already fetched)
    process_list_soup(soup1)

    # Fetch remaining pages by replacing the page number inside a REAL pager URL
    for pn in pages_to_fetch:
        if pn == 1:
            continue

        # _replace_page_number() must exist in your module
        page_url = urljoin(main_law_url, _replace_page_number(template_href, pn))

        sp = _fetch_list_page(
            page_url,
            law_id=law_id,
            section="biblio.related_articles.list_page",
            index=pn,
        )
        if sp is None:
            continue

        process_list_soup(sp)
        _dbg(law_id, f"after page {pn}: collected articles:", len(out))

    _dbg(law_id, "== related articles done ==", "total:", len(out))
    return out