import asyncio
import aiohttp
import aiofiles
from bs4 import BeautifulSoup
import json
import os
import random

BASE_URL = "http://77.42.251.205/LegisltaionSearch.aspx"

# Concurrency limits
MAX_CONCURRENT_YEARS = 5
MAX_CONCURRENT_PAGES = 10

semaphore_years = asyncio.Semaphore(MAX_CONCURRENT_YEARS)
semaphore_pages = asyncio.Semaphore(MAX_CONCURRENT_PAGES)

OUTPUT_FOLDER = "scraped_legislation"


# ============================================================
#  SAFE REQUEST WITH RETRIES
# ============================================================
async def safe_get(session: aiohttp.ClientSession, url: str, retries: int = 20) -> str:
    delay = 1
    for attempt in range(retries):
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                text = await resp.text(errors="ignore")
                if text and text.strip():
                    return text
        except Exception:
            pass

        print(f"[RETRY] {url} (attempt {attempt + 1}/{retries})")
        await asyncio.sleep(delay + random.random())
        delay = min(delay * 2, 10)

    print(f"[ERROR] FAILED after {retries} retries: {url}")
    return ""


def extract_last_page(html: str) -> int:
    soup = BeautifulSoup(html, "html.parser")
    pager = soup.find("ul", {"id": "MainContent_Pager1_ulPager"})
    if not pager:
        return 1

    last_page = 1
    for a in pager.find_all("a"):
        href = a.get("href", "")
        if "pageNumber=" in href:
            try:
                page_num = int(href.split("pageNumber=")[1].split("&")[0])
                last_page = max(last_page, page_num)
            except Exception:
                pass
    return last_page


# ============================================================
#  PARSE PAGE WITHOUT LOSING ANY LAW
# ============================================================
def extract_entries(html: str):
    soup = BeautifulSoup(html, "html.parser")
    container = soup.find("div", {"id": "MainContent_mainLegTr"})
    if not container:
        return []

    base = "http://77.42.251.205/"
    children = container.find_all(recursive=False)

    entries = []
    current_title = None
    current_url = None

    for child in children:
        # ---- TITLE + LINK ----
        if child.name == "div" and "extra-wrap" in child.get("class", []):
            a_tag = child.find("a")
            current_title = a_tag.get_text(strip=True) if a_tag else None

            if a_tag and a_tag.get("href"):
                current_url = base + a_tag["href"].lstrip("/")
            else:
                current_url = None

        # ---- DATE BLOCK ----
        elif child.name == "div" and "newspaper" in child.get("class", []):
            date_div = child.find("div", class_="date")
            if not date_div:
                continue

            spans = date_div.find_all("span")
            if len(spans) >= 3:
                law_type = spans[0].get_text(strip=True)
                law_number = spans[1].get_text(strip=True)
                law_date = spans[2].get_text(strip=True)
            else:
                law_type = law_number = law_date = None

            oj_tag = child.find("a")
            oj_url = base + oj_tag["href"].lstrip("/") if oj_tag and oj_tag.get("href") else None

            # Combine into full entry
            if current_title:
                entries.append(
                    {
                        "title": current_title,
                        "law_page": current_url,
                        "law_type": law_type,
                        "law_number": law_number,
                        "law_date": law_date,
                        "official_journal_link": oj_url,
                    }
                )

                current_title = None
                current_url = None

    return entries


# ============================================================
#  FETCH PAGE (WITH RETRY)
# ============================================================
async def fetch_page(session: aiohttp.ClientSession, year: int, page: int) -> str:
    async with semaphore_pages:
        url = (
            f"{BASE_URL}"
            f"?searchText=&AndOr=AND&optionID=-1&status=-1&classification=0"
            f"&lawNumber=0&lawYear={year}&articleNumber=0&pageNumber={page}&language="
        )
        return await safe_get(session, url)


# ============================================================
#  SCRAPE A FULL YEAR
# ============================================================
async def scrape_year(session: aiohttp.ClientSession, year: int) -> None:
    async with semaphore_years:
        print(f"\n=== START YEAR {year} ===")

        # Step 1: page 1 to detect last page
        first_page_html = await fetch_page(session, year, 1)
        if not first_page_html.strip():
            # still create output file to keep pipeline deterministic
            os.makedirs(OUTPUT_FOLDER, exist_ok=True)
            filename = f"{OUTPUT_FOLDER}/{year}.json"
            async with aiofiles.open(filename, "w", encoding="utf8") as f:
                await f.write("[]")
            print(f"YEAR {year} COMPLETE → 0 laws (empty fetch) → {filename}")
            return

        last_page = extract_last_page(first_page_html)
        print(f"Year {year}: detected last page = {last_page}")

        all_entries = []
        for page in range(1, last_page + 1):
            html = await fetch_page(session, year, page)
            entries = extract_entries(html)
            all_entries.extend(entries)

        # Save
        os.makedirs(OUTPUT_FOLDER, exist_ok=True)
        filename = f"{OUTPUT_FOLDER}/{year}.json"
        async with aiofiles.open(filename, "w", encoding="utf8") as f:
            await f.write(json.dumps(all_entries, ensure_ascii=False, indent=2))

        print(f"YEAR {year} COMPLETE → {len(all_entries)} laws → {filename}")


# ============================================================
#  MAIN
# ============================================================
async def main():
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; law-scraper/1.0)"
    }

    async with aiohttp.ClientSession(headers=headers) as session:
        tasks = []
        # for year in range(2010, 1899, -1):  # 2010 down to 1900 inclusive
        for year in range(1900, 2010):
            tasks.append(asyncio.create_task(scrape_year(session, year)))
        await asyncio.gather(*tasks)


if __name__ == "__main__":
    asyncio.run(main())
