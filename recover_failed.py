import os
import json
import re
import boto3
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed

# Assuming these are imported from your existing file
# Make sure scrape_law_page is using the parallel function internally
from law_page import scrape_law_page_parallel

# --- CONFIGURATION ---
S3_BUCKET = "dev-colawyer-lu-processed-data-v3"
YEAR = "1932"
FAILED_PREFIX = f"legislation_details/{YEAR}/_failed/"
OUTPUT_DIR = f"./recovered_legislation/{YEAR}"

# Ensure local output directory exists
os.makedirs(OUTPUT_DIR, exist_ok=True)
s3 = boto3.client('s3')

def get_failed_ids():
    """Fetches the IDs from the filenames in the S3 _failed folder."""
    failed_ids = []
    paginator = s3.get_paginator('list_objects_v2')
    
    print(f"🔍 Fetching failed IDs from S3: {FAILED_PREFIX}")
    for page in paginator.paginate(Bucket=S3_BUCKET, Prefix=FAILED_PREFIX):
        if 'Contents' in page:
            for obj in page['Contents']:
                key = obj['Key']
                if key.endswith('.json'):
                    filename = key.split('/')[-1]
                    match = re.search(r'_(\d+)\.json', filename)
                    if match:
                        failed_ids.append((filename, match.group(1)))
    return failed_ids

def process_recovery(file_info):
    original_filename, law_id = file_info
    
    # Define your base URL here
    BASE_URL = "http://77.42.251.205/" 
    url = f"{BASE_URL}Law.aspx?lawId={law_id}"
    
    print(f"\n" + "="*50)
    print(f"🚀 STARTING FULL RECOVERY: ID {law_id}")
    print(f"URL: {url}")
    print("="*50)
    
    try:
        # Pass the required base_url keyword argument
        data = scrape_law_page_parallel(url, base_url=BASE_URL)
        
        if data is None:
            return f"❌ ID {law_id}: Scrape returned None (check timeouts)."

        # Save locally
        save_path = os.path.join(OUTPUT_DIR, original_filename)
        with open(save_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            
        return f"\n✨ SUCCESSFULLY SAVED: {save_path}"
    
    except Exception as e:
        return f"\n💥 CRITICAL ERROR on {law_id}: {str(e)}"

def run():
    # 1. Get the actual list from S3
    failed_items = get_failed_ids()
    
    if not failed_items:
        print("No failed items found to process.")
        return

    print(f"Found {len(failed_items)} items. Processing one law at a time...")
    print("Note: Each law will use internal parallelism for its sub-links.")

    # 2. Sequential Outer Loop (Safe for the server)
    # 3. Internal Parallelism (Fast for the rulings)
    for item in failed_items:
        result = process_recovery(item)
        print(result)

if __name__ == "__main__":
    run()