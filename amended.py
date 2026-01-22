# amended.py
from __future__ import annotations

import re
from typing import Optional, List, Dict, Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from http_file import get_with_retry_ctx
from utils.parsing import clean, parse_source_legislation


def extract_article_text(article_url: str, *, law_id: str) -> Optional[str]:
    r = get_with_retry_ctx(law_id=law_id, section="amended.article_text", url=article_url)
    if r is None:
        return None

    soup = BeautifulSoup(r.text, "html.parser")
    root = soup.find("div", {"id": "MainContent_divarticles"})
    if not root:
        return None

    lines: List[str] = []

    def handle_node(node):
        if isinstance(node, str):
            txt = node.strip()
            if txt:
                lines.append(txt)
            return

        if getattr(node, "name", None) == "br":
            lines.append("\n")
            return

        if getattr(node, "name", None) == "p":
            txt = node.get_text(" ", strip=True)
            if txt:
                lines.append(txt)
            lines.append("\n")
            return

        if getattr(node, "name", None) == "font":
            for child in node.children:
                handle_node(child)
            lines.append("\n")
            return

        for child in getattr(node, "children", []):
            handle_node(child)

    for child in root.children:
        handle_node(child)

    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def scrape_articles_modified(main_law_url: str, main_soup: BeautifulSoup, *, law_id: str) -> List[Dict[str, Any]]:
    """
    Finds AmendedArticles.aspx link from main law page and parses the table groups.
    """
    articles_modified: List[Dict[str, Any]] = []

    amended_a = main_soup.find("a", {"id": "MainContent_amdarticles_amendedarticles"})
    if not amended_a or not amended_a.get("href"):
        return articles_modified

    amended_url = urljoin(main_law_url, amended_a["href"].strip())

    r = get_with_retry_ctx(
        law_id=law_id,
        section="amended.list_page",
        url=amended_url,
    )
    if r is None:
        return articles_modified

    soup = BeautifulSoup(r.text, "html.parser")

    tables = soup.find_all("table")
    if not tables:
        return articles_modified

    table = tables[0]
    current_source = {"type": None, "number": None, "year": None}

    for tr in table.find_all("tr"):
        tds = tr.find_all("td")
        if not tds:
            continue

        # Group header row
        if len(tds) == 1 and (tds[0].get("colspan") == "4" or tds[0].get("colspan") == 4):
            name_span = tr.find("span", id=re.compile(r"MainContent_rptLawCats_lblName_"))
            if name_span:
                current_source = parse_source_legislation(name_span.get_text(" ", strip=True))
            continue

        # Data row
        if len(tds) >= 4:
            link_a = tr.find("a", class_="refLink")
            status_span = tr.find("span", id=re.compile(r"lblStatusName_"))

            if not link_a or not link_a.get("href"):
                continue

            article_number_raw = clean(tds[0].get_text(" ", strip=True))
            times_raw = clean(tds[1].get_text(" ", strip=True))

            article_number = int(article_number_raw) if article_number_raw.isdigit() else None
            number_of_times = int(times_raw) if times_raw.isdigit() else None

            status = clean(status_span.get_text(" ", strip=True)) if status_span else None

            rel_link = link_a["href"].strip()
            full_article_url = urljoin(main_law_url, rel_link)

            text = extract_article_text(full_article_url, law_id=law_id)

            articles_modified.append(
                {
                    "article_number": article_number,
                    "number_of_times": number_of_times,
                    "status": status,
                    "link": urljoin(main_law_url, rel_link),
                    "text": text,
                    "source_legislation": current_source,
                }
            )

    return articles_modified
