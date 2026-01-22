# main.py
from __future__ import annotations

import os
import json
import re
import argparse
import shutil
import subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List
from urllib.parse import urlparse, parse_qs

from utils.parsing import extract_law_number, extract_law_id

from law_page import scrape_law_page

from failed_requests import failed_law_ids, write_remaining
from repair_failed import repair_law_json

BASE_URL = "http://77.42.251.205/"
INPUT_DIR = "./scraped_legislation"
OUTPUT_DIR = "legislation_details"

DEFAULT_WORKERS = 6

S3_BUCKET = "dev-colawyer-data-v1"
S3_PREFIX = "legislation_details"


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

def find_saved_law_json_path(year_folder: str, law_id: str) -> str | None:
    for root, _, files in os.walk(year_folder):
        for fn in files:
            if fn.endswith(f"_{law_id}.json"):
                return os.path.join(root, fn)
    return None


def upload_year_to_s3_and_delete_local(year: int) -> bool:
    local_dir = Path(OUTPUT_DIR) / str(year)
    if not local_dir.exists():
        print(f"[S3] Local year folder not found: {local_dir}")
        return False

    s3_uri = f"s3://{S3_BUCKET}/{S3_PREFIX}/{year}/"

    cmd = ["aws", "s3", "sync", str(local_dir) + "/", s3_uri, "--only-show-errors"]

    print(f"[S3] Uploading {local_dir} → {s3_uri}")
    try:
        subprocess.run(cmd, check=True)
    except FileNotFoundError:
        print("[S3][ERROR] aws CLI not found. Install awscli on the instance.")
        return False
    except subprocess.CalledProcessError:
        print(f"[S3][ERROR] Upload failed for year {year}. Not deleting local folder.")
        return False

    try:
        subprocess.run(["aws", "s3", "ls", s3_uri, "--recursive"], check=True, stdout=subprocess.DEVNULL)
    except Exception:
        pass

    print(f"[S3] Upload complete. Deleting local folder: {local_dir}")
    shutil.rmtree(local_dir, ignore_errors=False)
    return True


def list_processed_law_ids(year_folder: str) -> set[str]:
    processed = set()
    if not os.path.isdir(year_folder):
        return processed

    for root, _, files in os.walk(year_folder):
        for fn in files:
            if not fn.endswith(".json"):
                continue
            base = fn[:-5]
            if "_" not in base:
                continue
            law_id = base.split("_")[-1]
            if law_id.isdigit():
                processed.add(law_id)
    return processed


def build_failed_path(year_folder: str, law: dict) -> str:
    type_ar = (law.get("law_type") or "").strip()
    type_slug = TYPE_SLUG.get(type_ar, "unknown_type")

    url = law.get("law_page") or ""
    law_id = extract_law_id(url) or "no-lawId"

    num = extract_law_number(law.get("law_number"))
    num_part = str(num) if num is not None else "no-number"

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

    return os.path.join(subdir, f"{num_part}_{law_id}.json")


def process_year(year: int, max_workers: int = 20):
    remaining_all: List[dict] = []
    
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

    processed_ids = list_processed_law_ids(year_folder)
    failed_ids = failed_law_ids()

    def get_law_id_from_law(law: dict) -> str | None:
        return extract_law_id(law.get("law_page") or "")

    # pending_laws = []
    # skipped = 0
    # for law in laws:
    #     law_id = get_law_id_from_law(law)
    #     if law_id and law_id in processed_ids:
    #         skipped += 1
    #         continue
    #     pending_laws.append(law)

    pending_laws = []
    skipped = 0

    for law in laws:
        law_id = get_law_id_from_law(law)

        if law_id and law_id in processed_ids:
            if args.repair_failed and law_id in failed_ids:
                pending_laws.append(law)  # include for repair
            else:
                skipped += 1
            continue

        pending_laws.append(law)

    print(f" Total laws: {len(laws)} | Already saved: {skipped} | Pending: {len(pending_laws)}")

    def job(law: dict):
        url = law.get("law_page")
        if not url:
            return law, {"error": "Missing law_page URL"}

        law_id = extract_law_id(url) or ""
        if args.repair_failed and law_id:
            existing_path = find_saved_law_json_path(year_folder, law_id)
            if not existing_path:
                # If it was "processed" but we can't find it, treat as normal scrape fallback
                pass
            else:
                try:
                    with open(existing_path, "r", encoding="utf-8") as f:
                        existing = json.load(f)

                    updated, remaining = repair_law_json(existing, law_id=law_id)

                    with open(existing_path, "w", encoding="utf-8") as f:
                        json.dump(updated, f, ensure_ascii=False, indent=2)

                    return law, {"_repaired": True, "_remaining_failed": remaining, "_path": existing_path}
                except Exception as e:
                    return law, {"error": f"Repair failed: {type(e).__name__}: {e}"}

        # normal scrape mode
        try:
            data = scrape_law_page(url, base_url=BASE_URL)
        except Exception as e:
            return law, {"error": f"Exception in scrape_law_page: {type(e).__name__}: {e}"}

        if data is None:
            return law, {"error": "Failed to scrape"}

        return law, data

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(job, law) for law in pending_laws]

        for future in as_completed(futures):
            try:
                law, data = future.result()
                # if this was a repair result, collect remaining failed
                if isinstance(data, dict) and data.get("_repaired") and isinstance(data.get("_remaining_failed"), list):
                    remaining_all.extend(data["_remaining_failed"])
            except Exception as e:
                law = {"law_page": None}
                data = {"error": f"Future crashed: {type(e).__name__}: {e}"}

            # save_path = build_failed_path(year_folder, law) if "error" in data else build_save_path(year_folder, law)
            # with open(save_path, "w", encoding="utf-8") as out:
            #     json.dump(data, out, ensure_ascii=False, indent=2)
            # If repair mode and job returned a repair result, skip saving a new JSON
            if args.repair_failed and isinstance(data, dict) and data.get("_repaired"):
                continue

            save_path = build_failed_path(year_folder, law) if "error" in data else build_save_path(year_folder, law)
            with open(save_path, "w", encoding="utf-8") as out:
                json.dump(data, out, ensure_ascii=False, indent=2)

    print(f" Done year {year} → processed now: {len(pending_laws)} | previously saved: {skipped}")

    # if args.repair_failed:
    #     print("[REPAIR] Skipping upload/delete in repair mode.")
    #     return

    # if args.repair_failed:
    #     write_remaining(remaining_all)
    #     print(f"[REPAIR] Remaining failed URLs: {len(remaining_all)} -> failed_requests_remaining.jsonl")

    if args.repair_failed:
        write_remaining(remaining_all)
        print(f"[REPAIR] Remaining failed URLs: {len(remaining_all)} -> failed_requests_remaining.jsonl")
        print("[REPAIR] Skipping upload/delete in repair mode.")
        return

    now_processed_ids = list_processed_law_ids(year_folder)
    if len(now_processed_ids) < len(laws):
        print(f" [CLEANUP] Not uploading/deleting: year folder incomplete ({len(now_processed_ids)}/{len(laws)}).")
        return

    uploaded = upload_year_to_s3_and_delete_local(year)
    if uploaded:
        print(f" [CLEANUP] Year {year} uploaded to S3 and deleted locally.")
    else:
        print(f" [CLEANUP] Year {year} NOT deleted (upload failed or skipped).")


def run_range(start_year: int, end_year: int, max_workers: int = DEFAULT_WORKERS):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    for year in range(start_year, end_year + 1):
        process_year(year, max_workers=max_workers)


def test_single_law(url: str = "http://77.42.251.205/Law.aspx?lawId=244586"):
# def test_single_law(url: str = "http://77.42.251.205/Law.aspx?lawId=7828"):
    print(f" Testing single law: {url}")
    data = scrape_law_page(url, base_url=BASE_URL)
    if data is None:
        print(" FAILED to scrape the law page.")
        return

    with open("test_single_law_test.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print("Saved -> test_single_law_v3.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", action="store_true", help="Test single law scrape (lawId=244586)")
    parser.add_argument("--start", type=int, default=1900, help="Start year (inclusive)")
    parser.add_argument("--end", type=int, default=2010, help="End year (inclusive)")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="Thread workers for details scraping")
    parser.add_argument("--repair-failed", action="store_true", help="Retry and patch sub-failed URLs for already-saved laws")
    args = parser.parse_args()

    if args.test:
        test_single_law()
    else:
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