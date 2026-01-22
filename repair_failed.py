# repair_failed.py
from __future__ import annotations

from typing import Any, Dict, List, Optional

from failed_requests import failed_for_law
from related import scrape_one_ruling
from biblio import scrape_one_biblio_decision, scrape_one_biblio_article
from amended import extract_article_text
from toc_articles import extract_full_text_from_article


def _find_article_by_src(articles: List[dict], src_link: str) -> Optional[dict]:
    for a in articles:
        if (a.get("src_link") or "") == src_link:
            return a
    return None


def _find_amended_by_link(items: List[dict], link: str) -> Optional[dict]:
    for it in items:
        if (it.get("link") or "") == link:
            return it
    return None


def repair_law_json(law_json: Dict[str, Any], *, law_id: str) -> tuple[Dict[str, Any], List[dict]]:
    """
    Returns: (updated_json, remaining_failed_records)
    """
    remaining: List[dict] = []
    recs = failed_for_law(law_id)

    for rec in recs:
        section = rec.get("section")
        url = rec.get("url")
        if not section or not url:
            continue

        # ---------- related provisions ruling ----------
        if section == "related_provisions.ruling":
            obj = scrape_one_ruling(url, law_id=law_id)
            if obj:
                arr = law_json.get("related_provisions") or []
                if all((x.get("link") != obj.get("link")) for x in arr):
                    arr.append(obj)
                    law_json["related_provisions"] = arr
            else:
                remaining.append(rec)
            continue

        # ---------- biblio ----------
        if section == "biblio.decision":
            obj = scrape_one_biblio_decision(url, law_id=law_id)
            if obj:
                bib = law_json.get("bibliographic") or {}
                arr = bib.get("related_decisions") or []
                if all((x.get("link") != obj.get("link")) for x in arr):
                    arr.append(obj)
                bib["related_decisions"] = arr
                law_json["bibliographic"] = bib
            else:
                remaining.append(rec)
            continue

        if section == "biblio.article":
            obj = scrape_one_biblio_article(url, law_id=law_id)
            if obj:
                bib = law_json.get("bibliographic") or {}
                arr = bib.get("related_articles") or []
                if all((x.get("link") != obj.get("link")) for x in arr):
                    arr.append(obj)
                bib["related_articles"] = arr
                law_json["bibliographic"] = bib
            else:
                remaining.append(rec)
            continue

        # ---------- amended article text ----------
        if section == "amended.article_text":
            txt = extract_article_text(url, law_id=law_id)
            if txt:
                items = law_json.get("articles_modified") or []
                target = _find_amended_by_link(items, url)
                if target is not None:
                    target["text"] = txt
                    law_json["articles_modified"] = items
                else:
                    # if not found, still okay; keep failure to review
                    remaining.append(rec)
            else:
                remaining.append(rec)
            continue

        # ---------- toc article text ----------
        if section == "toc.article_text":
            txt = extract_full_text_from_article(url, law_id=law_id)
            if txt:
                items = law_json.get("articles") or []
                target = _find_article_by_src(items, url)
                if target is not None:
                    target["text"] = txt
                    law_json["articles"] = items
                else:
                    remaining.append(rec)
            else:
                remaining.append(rec)
            continue

        # unknown section -> keep
        remaining.append(rec)

    return law_json, remaining
