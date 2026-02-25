# related.py
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import re
from typing import Optional, List, Dict, Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from http_file import get_with_retry_ctx, get_with_retry, reset_session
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


# def scrape_related_provisions_parallel(main_law_url: str, main_soup: BeautifulSoup, law_id: str = None) -> list[dict]:
#     out: list[dict] = []
#     seen = set()
#     SUB_WORKERS = 8 

#     # 1) find link from main page
#     a = main_soup.find("a", {"id": "MainContent_relRulings_relrulings"})
#     if not a or not a.get("href"):
#         return out

#     base_href = urljoin(main_law_url, a["href"].strip())
    
#     # Use the law_id in your logs!
#     print(f"    [Provisions] Law {law_id} - Found base link: {base_href}")

#     cache_file = f"cache_provisions_{law_id}.json"
    
#     # Check if we already have partial data from a previous crash
#     if os.path.exists(cache_file):
#         with open(cache_file, "r") as f:
#             out = json.load(f)
#             print(f"    🔄 Resuming from cache: {len(out)} items already found.")
#             # Logic to skip already scraped pages would go here

#     # Load page 1
#     page1_url = build_related_rulings_page_url(base_href, 1)
#     r1 = get_with_retry(page1_url)
#     if r1 is None:
#         return out

#     soup1 = BeautifulSoup(r1.text, "html.parser")
#     last_page = extract_last_page_from_pager(soup1)

#     # 4) Iterate through index pages
#     # Temporary limit for testing
#     for page in range(1, min(last_page + 1, 3)): # Only do first 2 pages

#     # for page in range(1, last_page + 1):
#         print(f"    [Provisions] Processing index page {page}/{last_page}...")
        
#         if page == 1:
#             sp = soup1
#         else:
#             page_url = build_related_rulings_page_url(base_href, page)
#             rp = get_with_retry(page_url)
#             if rp is None: 
#                 continue
#             sp = BeautifulSoup(rp.text, "html.parser")

#         # Collect unique ruling links from this specific index page
#         current_page_links = []
#         for wrap_a in sp.select(".panel-body .box-1 .extra-wrap a[href]"):
#             href = (wrap_a.get("href") or "").strip()
#             if not href: continue
#             full = urljoin(main_law_url, href)
#             if full not in seen:
#                 current_page_links.append(full)
#                 seen.add(full)

#         if not current_page_links:
#             continue

#         # --- MULTITHREADED SECTION ---
#         print(f"      🚀 Parallel fetching {len(current_page_links)} rulings from page {page}...")

#         with ThreadPoolExecutor(max_workers=SUB_WORKERS) as executor:
#             # Pass law_id as a keyword argument in the submit call
#             future_to_url = {
#                 executor.submit(scrape_one_ruling, url, law_id=law_id): url 
#                 for url in current_page_links
#             }
            
#             for future in as_completed(future_to_url):
#                 url = future_to_url[future]
#                 try:
#                     ruling_obj = future.result()
#                     if ruling_obj:
#                         out.append(ruling_obj)
#                         # print(f"        ✅ {url.split('id=')[-1]} done.") # Keep logs clean if you prefer
#                 except Exception as e:
#                     print(f"        💥 Exception for {url}: {e}")

#         # After fetching a page of rulings:
#         with open(cache_file, "w") as f:
#             json.dump(out, f)

#     print(f"    [Provisions] Finished. Collected {len(out)} total items.")
#     return out

def scrape_related_provisions_parallel(main_law_url: str, main_soup: BeautifulSoup, law_id: str = None) -> list[dict]:
    out: list[dict] = []
    seen = set()
    SUB_WORKERS = 8  # Lowered slightly to be "stealthier" after the block
    ITEMS_PER_PAGE = 10 

    # 1) find link from main page
    a = main_soup.find("a", {"id": "MainContent_relRulings_relrulings"})
    if not a or not a.get("href"):
        return out

    base_href = urljoin(main_law_url, a["href"].strip())
    cache_file = f"cache_provisions_{law_id}.json"

    # 🚨 FORCE A FRESH START FOR CONNECTIONS
    reset_session()
    
    # --- RESUME LOGIC ---
    start_page = 1
    if os.path.exists(cache_file):
        with open(cache_file, "r") as f:
            out = json.load(f)
            # Calculate where we left off. If we have 50 items, we start at page 6.
            start_page = (len(out) // ITEMS_PER_PAGE) + 1
            # Mark existing items as 'seen' so we don't duplicate if a page was partially scraped
            for item in out:
                if 'source_url' in item: seen.add(item['source_url'])
                
            print(f"    🔄 Cache found: {len(out)} items. Resuming from Page {start_page}...")

    # Get total pages
    page1_url = build_related_rulings_page_url(base_href, 1)
    r1 = get_with_retry(page1_url)
    if r1 is None: return out
    soup1 = BeautifulSoup(r1.text, "html.parser")
    last_page = extract_last_page_from_pager(soup1)

    # 4) Iterate through index pages
    # Use 'start_page' instead of 1
    # Temporary limit for testing
    for page in range(start_page, min(last_page + 1, 3)): # Only do first 2 pages
    # for page in range(start_page, last_page + 1): 
        # Optional: Keep your min(last_page + 1, 3) here ONLY for the first test run
        print(f"    [Provisions] Processing index page {page}/{last_page}...")
        
        page_url = build_related_rulings_page_url(base_href, page)
        # Use existing soup if it's page 1, otherwise fetch
        sp = soup1 if page == 1 else BeautifulSoup(get_with_retry(page_url).text, "html.parser")

        current_page_links = []
        for wrap_a in sp.select(".panel-body .box-1 .extra-wrap a[href]"):
            full = urljoin(main_law_url, wrap_a.get("href").strip())
            if full not in seen:
                current_page_links.append(full)
                seen.add(full)

        if current_page_links:
            # --- MULTITHREADED SECTION ---
            print(f"      🚀 Parallel fetching {len(current_page_links)} rulings from page {page}...")

            with ThreadPoolExecutor(max_workers=SUB_WORKERS) as executor:
                future_to_url = {
                    executor.submit(scrape_one_ruling, url, law_id=law_id): url 
                    for url in current_page_links
                }
                
                try:
                    # Add a timeout to as_completed. If 10 rulings take > 300s, something is wrong.
                    for future in as_completed(future_to_url, timeout=300): 
                        url = future_to_url[future]
                        try:
                            ruling_obj = future.result()
                            if ruling_obj:
                                out.append(ruling_obj)
                                print(f"        ✅ {url.split('id=')[-1]}", end=" ", flush=True)
                        except Exception as e:
                            print(f"\n        💥 Exception for {url}: {e}")
                except TimeoutError:
                    print("\n      🚨 PAGE TIMEOUT: Threads took too long. Moving to next page.")
                    # Optional: cancel pending futures if your python version supports it
                    executor.shutdown(wait=False, cancel_futures=True) 

            print("") # New line after the ticks

        # --- SAVE CHECKPOINT ---
        with open(cache_file, "w") as f:
            json.dump(out, f, ensure_ascii=False)

    # Clean up cache file after successful full completion
    if len(out) >= (last_page * ITEMS_PER_PAGE * 0.9): # 90% threshold to be safe
         print(f"    🏁 Full scrape complete for {law_id}. Cleaning up cache.")
         # os.remove(cache_file) # Uncomment this if you want to auto-delete the cache

    return out