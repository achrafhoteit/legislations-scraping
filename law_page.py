# law_page.py
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from http_file import get_with_retry, get_with_retry_ctx
from utils.parsing import clean, parse_subdetails, parse_pages, extract_law_id

from toc_articles import build_articles_from_law_soup
from amended import scrape_articles_modified
from related import scrape_related_provisions, scrape_related_provisions_parallel
from biblio import scrape_bibliographic_related_decisions, scrape_bibliographic_related_articles


def scrape_related_advisory_opinions(main_law_url: str, main_soup: BeautifulSoup, *, law_id: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []

    a = main_soup.find("a", {"id": "MainContent_relop_relrulings"})
    if not a or not a.get("href"):
        return out

    opinions_url = urljoin(main_law_url, a["href"].strip())

    r = get_with_retry_ctx(
        # opinions_url,
        law_id=law_id,
        section="advisory_opinions.list_page",
        url=opinions_url,
    )
    if r is None:
        return out

    soup = BeautifulSoup(r.text, "html.parser")

    acc = soup.select_one("div#accordion-2")
    if not acc:
        return out

    for link in acc.select("div.extra-wrap a[href]"):
        href = (link.get("href") or "").strip()
        title = clean(link.get_text(" ", strip=True))
        if href:
            out.append({"title": title or None, "link": urljoin(main_law_url, href)})

    return out


def scrape_tables_appendencis(main_law_url: str, main_soup: BeautifulSoup, *, law_id: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []

    a = main_soup.find("a", {"id": "MainContent_rellawatt_attachmebntLink"})
    if not a or not a.get("href"):
        return out

    attachments_url = urljoin(main_law_url, a["href"].strip())

    r = get_with_retry_ctx(
        # attachments_url,
        law_id=law_id,
        section="tables_appendices.list_page",
        url=attachments_url,
    )
    if r is None:
        return out

    soup = BeautifulSoup(r.text, "html.parser")

    for link in soup.select("div.box-1 div.extra-wrap a[href]"):
        href = (link.get("href") or "").strip()
        title = clean(link.get_text(" ", strip=True))
        if href:
            out.append({"title": title or None, "link": urljoin(main_law_url, href)})

    return out


def scrape_associated_studies(main_law_url: str, main_soup: BeautifulSoup, *, law_id: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []

    a = main_soup.find("a", {"id": "MainContent_RelAttach1_relrulings"})
    if not a or not a.get("href"):
        return out

    studies_url = urljoin(main_law_url, a["href"].strip())

    r = get_with_retry_ctx(
        # studies_url,
        law_id=law_id,
        section="associated_studies.list_page",
        url=studies_url,
    )
    if r is None:
        return out

    soup = BeautifulSoup(r.text, "html.parser")

    for link in soup.select("div.box-1 div.extra-wrap a[href]"):
        href = (link.get("href") or "").strip()
        title = clean(link.get_text(" ", strip=True))
        if href:
            out.append({"title": title or None, "link": urljoin(main_law_url, href)})

    return out


def scrape_law_page(url: str, *, base_url: str) -> Optional[Dict[str, Any]]:
    law_id = extract_law_id(url) or "unknown"

    response = get_with_retry(url)
    if response is None:
        return None

    soup = BeautifulSoup(response.text, "html.parser")

    def safe_div(id_: str) -> Optional[str]:
        tag = soup.find("div", {"id": id_})
        return tag.get_text(strip=True) if tag else None

    title_el = soup.find("span", {"id": "MainContent_spanTitle"})
    details_el = soup.find("h4", {"id": "MainContent_subdetails"})

    cleaned_details = details_el.get_text(" ", strip=True) if details_el else None
    pattern = re.compile(
        r"نوع\s+النص:\s*(?P<type>[^|]+)\|\s*رقم\s*(?P<number>\d+)\s*تاريخ:\s*(?P<date>\d{2}/\d{2}/\d{4})"
    )
    m = pattern.search(cleaned_details or "")
    if m:
        law_type = m.group("type").strip()
        number = m.group("number")
        date = m.group("date")
    else:
        law_type = number = date = None

    # notes (intro)
    notes1 = soup.find("div", {"id": "MainContent_divNotes"})
    notes2 = soup.find("div", {"id": "MainContent_divNotes2"})
    notes_parts = []
    if notes2:
        notes_parts.append(notes2.get_text("\n", strip=True))
    if notes1:
        notes_parts.append(notes1.get_text("\n", strip=True))
    notes = "\n\n".join([x for x in notes_parts if x.strip()]) if notes_parts else None

    # Articles via TOC
    articles_section = build_articles_from_law_soup(soup, base_url=base_url, law_id=law_id)

    # Related legislations
    related_legislations: List[Dict[str, Any]] = []
    accordion = soup.select_one("div#accordion-1")
    if accordion:
        hrefs = []
        for a in accordion.select("div.extra-wrap a[href]"):
            href = (a.get("href") or "").strip()
            if href:
                hrefs.append(href)

        for href in hrefs:
            related_url = urljoin(url, href)

            rr = get_with_retry(related_url)
            if rr is None:
                related_legislations.append({"title": None, "link": href, "number": None, "date": None, "type": None})
                continue

            rsoup = BeautifulSoup(rr.text, "html.parser")
            rel_title_el = rsoup.find("span", {"id": "MainContent_spanTitle"})
            rel_title = clean(rel_title_el.get_text(" ", strip=True)) if rel_title_el else None

            rel_sub_el = rsoup.find("h4", {"id": "MainContent_subdetails"})
            rel_sub_text = rel_sub_el.get_text(" ", strip=True) if rel_sub_el else None
            parsed = parse_subdetails(rel_sub_text)

            related_legislations.append(
                {
                    "title": rel_title,
                    "link": href,
                    "number": parsed["number"] or None,
                    "date": parsed["date"] or None,
                    "type": parsed["type"] or None,
                }
            )

    articles_modified = scrape_articles_modified(url, soup, law_id=law_id)
    related_provisions = scrape_related_provisions(url, soup, law_id=law_id)
    biblio_related_decisions = scrape_bibliographic_related_decisions(url, soup, law_id=law_id)
    biblio_related_articles = scrape_bibliographic_related_articles(url, soup, law_id=law_id)
    related_advisory_opinions = scrape_related_advisory_opinions(url, soup, law_id=law_id)
    tables_appendencis = scrape_tables_appendencis(url, soup, law_id=law_id)
    associated_studies = scrape_associated_studies(url, soup, law_id=law_id)

    data: Dict[str, Any] = {
        "title": title_el.get_text(strip=True) if title_el else None,
        "type": law_type,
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
        "tables_appendencis": tables_appendencis,
        "associated_studies": associated_studies,
        "official_gazette": {
            "number": safe_div("MainContent_divOJNumber"),
            "publish_date": safe_div("MainContent_divOJPublishDate"),
            "pages": parse_pages(safe_div("MainContent_divOJPage")),
        },
    }

    return data

def scrape_law_page_parallel(url: str, *, base_url: str) -> Optional[Dict[str, Any]]:
    law_id = extract_law_id(url) or "unknown"

    response = get_with_retry(url)
    if response is None:
        return None

    soup = BeautifulSoup(response.text, "html.parser")

    def safe_div(id_: str) -> Optional[str]:
        tag = soup.find("div", {"id": id_})
        return tag.get_text(strip=True) if tag else None

    title_el = soup.find("span", {"id": "MainContent_spanTitle"})
    details_el = soup.find("h4", {"id": "MainContent_subdetails"})

    cleaned_details = details_el.get_text(" ", strip=True) if details_el else None
    pattern = re.compile(
        r"نوع\s+النص:\s*(?P<type>[^|]+)\|\s*رقم\s*(?P<number>\d+)\s*تاريخ:\s*(?P<date>\d{2}/\d{2}/\d{4})"
    )
    m = pattern.search(cleaned_details or "")
    if m:
        law_type = m.group("type").strip()
        number = m.group("number")
        date = m.group("date")
    else:
        law_type = number = date = None

    # notes (intro)
    notes1 = soup.find("div", {"id": "MainContent_divNotes"})
    notes2 = soup.find("div", {"id": "MainContent_divNotes2"})
    notes_parts = []
    if notes2:
        notes_parts.append(notes2.get_text("\n", strip=True))
    if notes1:
        notes_parts.append(notes1.get_text("\n", strip=True))
    notes = "\n\n".join([x for x in notes_parts if x.strip()]) if notes_parts else None

    # Articles via TOC
    articles_section = build_articles_from_law_soup(soup, base_url=base_url, law_id=law_id)

    # Related legislations
    related_legislations: List[Dict[str, Any]] = []
    accordion = soup.select_one("div#accordion-1")
    if accordion:
        hrefs = []
        for a in accordion.select("div.extra-wrap a[href]"):
            href = (a.get("href") or "").strip()
            if href:
                hrefs.append(href)

        for href in hrefs:
            related_url = urljoin(url, href)

            rr = get_with_retry(related_url)
            if rr is None:
                related_legislations.append({"title": None, "link": href, "number": None, "date": None, "type": None})
                continue

            rsoup = BeautifulSoup(rr.text, "html.parser")
            rel_title_el = rsoup.find("span", {"id": "MainContent_spanTitle"})
            rel_title = clean(rel_title_el.get_text(" ", strip=True)) if rel_title_el else None

            rel_sub_el = rsoup.find("h4", {"id": "MainContent_subdetails"})
            rel_sub_text = rel_sub_el.get_text(" ", strip=True) if rel_sub_el else None
            parsed = parse_subdetails(rel_sub_text)

            related_legislations.append(
                {
                    "title": rel_title,
                    "link": href,
                    "number": parsed["number"] or None,
                    "date": parsed["date"] or None,
                    "type": parsed["type"] or None,
                }
            )

    articles_modified = scrape_articles_modified(url, soup, law_id=law_id)
    related_provisions = scrape_related_provisions_parallel(url, soup, law_id=law_id)
    biblio_related_decisions = scrape_bibliographic_related_decisions(url, soup, law_id=law_id)
    biblio_related_articles = scrape_bibliographic_related_articles(url, soup, law_id=law_id)
    related_advisory_opinions = scrape_related_advisory_opinions(url, soup, law_id=law_id)
    tables_appendencis = scrape_tables_appendencis(url, soup, law_id=law_id)
    associated_studies = scrape_associated_studies(url, soup, law_id=law_id)

    data: Dict[str, Any] = {
        "title": title_el.get_text(strip=True) if title_el else None,
        "type": law_type,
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
        "tables_appendencis": tables_appendencis,
        "associated_studies": associated_studies,
        "official_gazette": {
            "number": safe_div("MainContent_divOJNumber"),
            "publish_date": safe_div("MainContent_divOJPublishDate"),
            "pages": parse_pages(safe_div("MainContent_divOJPage")),
        },
    }

    return data