# toc_articles.py
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from bs4 import BeautifulSoup
from urllib.parse import urljoin

from http_file import get_with_retry_ctx, get_with_retry
from utils.parsing import (
    clean,
    norm_spaces,
    classify_level,
    parse_heading_value,
    extract_article_number,
    is_modified_article,
)

# If you keep BASE_URL in main.py, you can either:
# 1) import it from a config module, OR
# 2) pass base_url explicitly to functions here.
#
# To keep this module reusable, we accept base_url as a parameter where needed.


# ============================================================
# Requests -> BeautifulSoup helper (uses http.get_with_retry)
# ============================================================
def fetch_soup(url: str) -> Optional[BeautifulSoup]:
    r = get_with_retry(url)
    if r is None:
        return None
    return BeautifulSoup(r.text, "html.parser")


# ============================================================
# Article page text extraction (your extract_full_text_from_article)
# ============================================================
def _normalize_bad_br(tag) -> None:
    for br in tag.find_all("br"):
        br.insert_before("\n")
        br.insert_after("\n")
        br.unwrap()


def extract_full_text_from_article(article_url: str, *, law_id: str) -> str:

    # r = get_with_retry_ctx(article_url, law_id=law_id, section="toc.article_text", url=article_url)
    r = get_with_retry_ctx(
        article_url,
        law_id=law_id,
        section="toc.article_text",
    )
    if r is None:
        return ""
    
    soup = BeautifulSoup(r.text, "html.parser")
    # soup = fetch_soup(article_url)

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


# ============================================================
# Section page -> list of articles (your extract_articles_from_section)
# ============================================================
def extract_articles_from_section(section_url: str, base_url: str, *, law_id: str) -> List[Dict[str, Any]]:
    soup = fetch_soup(section_url)
    if soup is None:
        return []
    
    # I could do that also (log the failed section bas khallina 3al leaves)
    
    # if soup is None:
    #     # (optional) log the section page too
    #     # get_with_retry_ctx(section_url, law_id=law_id, section="toc.section_page", url=section_url)
    #     return []

    articles: List[Dict[str, Any]] = []

    for a in soup.select("a[href*='LawArticleID=']"):
        article_title = " ".join(a.get_text(" ", strip=True).split())
        if article_title == "طباعة":
            continue

        article_url = urljoin(base_url, a.get("href", ""))

        # FULL text from the article page
        text_ar = extract_full_text_from_article(article_url, law_id=law_id)

        articles.append(
            {
                "article_title": article_title,
                "article_url": article_url,
                "text_arabic": text_ar,
            }
        )

    return articles


# ============================================================
# TOC parsing (your parse_toc_ul)
# ============================================================
def parse_toc_ul(ul: Any, base_url: str) -> List[Dict[str, Any]]:
    if not ul:
        return []

    items: List[Dict[str, Any]] = []

    for li in ul.find_all("li", recursive=False):
        a = li.find("a", class_="MenuLink")
        if not a:
            continue

        child_ul = li.find("ul", class_="rtUL", recursive=False)

        items.append(
            {
                "name": a.get_text(" ", strip=True),
                "link": urljoin(base_url, a.get("href", "")),
                "children": parse_toc_ul(child_ul, base_url) if child_ul else [],
            }
        )

    return items


# ============================================================
# Build hierarchy and attach articles at leaves (your build_hierarchy)
# ============================================================
def build_hierarchy(node: Dict[str, Any], base_url: str, *, law_id: str) -> Optional[Dict[str, Any]]:
    name = node.get("name", "")
    link = node.get("link", "")
    children = node.get("children", [])

    # Ignore nodes without LawTreeSectionID
    if "LawTreeSectionID=" not in (link or ""):
        return None

    valid_children = []
    for child in children:
        result = build_hierarchy(child, base_url, law_id=law_id)
        if result:
            valid_children.append(result)

    if valid_children:
        return {"title": name, "url": link, "children": valid_children}

    # Leaf -> scrape articles
    articles = extract_articles_from_section(link, base_url, law_id=law_id)
    return {"title": name, "url": link, "articles": articles}


def build_final_tree_from_toc(toc_tree: List[Dict[str, Any]], base_url: str, *, law_id: str) -> List[Dict[str, Any]]:
    final_tree: List[Dict[str, Any]] = []
    for top in toc_tree:
        res = build_hierarchy(top, base_url, law_id=law_id)
        if res:
            final_tree.append(res)
    return final_tree


# ============================================================
# Flatten tree -> your articles section schema (your build_articles_section)
# ============================================================
def build_articles_section(final_tree: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Output schema:
    {
      "number": int|None,
      "text": str,
      "src_link": str,
      "modified": bool,
      "index": {
        "book": {number,title,range} | None,
        "tab": {number,title,range} | None,
        "chapter": {number,title,range} | None,
        "section": {number,title,range} | None,
        "other": {title,range}  # optional
      }
    }
    """
    out: List[Dict[str, Any]] = []

    def walk(node: Dict[str, Any], ctx: Dict[str, Any]):
        node_title = norm_spaces(node.get("title") or "")
        children = node.get("children", []) or []
        leaf_articles = node.get("articles", []) or []

        new_ctx = {
            "book": ctx["book"],
            "tab": ctx["tab"],
            "chapter": ctx["chapter"],
            "section": ctx["section"],
            "other": ctx["other"],  # single object (or None)
        }

        level = classify_level(node_title)

        if level:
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
            # unknown heading -> store as "other"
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
            article_title = norm_spaces(a.get("article_title") or "")
            article_number = extract_article_number(article_title)
            modified_flag = is_modified_article(article_title)

            index_obj = {
                "book": new_ctx["book"],
                "tab": new_ctx["tab"],
                "chapter": new_ctx["chapter"],
                "section": new_ctx["section"],
            }

            if new_ctx["other"] and (new_ctx["other"].get("title") or new_ctx["other"].get("range")):
                index_obj["other"] = new_ctx["other"]

            out.append(
                {
                    "number": article_number,
                    "text": a.get("text_arabic") or "",
                    "src_link": a.get("article_url") or "",
                    "modified": modified_flag,
                    "index": index_obj,
                }
            )

    base_ctx = {"book": None, "tab": None, "chapter": None, "section": None, "other": None}
    for n in final_tree:
        walk(n, base_ctx)

    return out


# ============================================================
# Convenience: given a law page soup, build articles_section
# (so law_page.py stays clean)
# ============================================================
def build_articles_from_law_soup(law_soup: BeautifulSoup, *, base_url: str, law_id: str) -> List[Dict[str, Any]]:
    toc_root = law_soup.select_one("ul.rtUL")
    toc_tree = parse_toc_ul(toc_root, base_url=base_url)
    final_tree = build_final_tree_from_toc(toc_tree, base_url=base_url, law_id=law_id)
    return build_articles_section(final_tree)
