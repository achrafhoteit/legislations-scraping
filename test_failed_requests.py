from pathlib import Path
from failed_requests import log_failed, iter_failed, failed_law_ids, failed_for_law

# make sure we're not touching your real file
test_path = Path("tmp_failed_requests_test2.jsonl")

# overwrite global path for this test (quick + safe)
import failed_requests
failed_requests.FAILED_LOG_PATH = test_path

# write a couple records
# log_failed(law_id="244586", section="test.section", url="http://example.com/a", index=1, error="permanent_fail")
# log_failed(law_id="244586", section="test.section", url="http://example.com/b", index=2, error="permanent_fail")
# log_failed(law_id="999", section="test.other", url="http://example.com/c", error="timeout")

# print("file exists:", test_path.exists())
# print("all ids:", failed_law_ids(test_path))
# print("for 244586:", len(failed_for_law("244586", test_path)))

# # print first 2 lines
# rows = list(iter_failed(test_path))
# print("rows:", len(rows))
# print("first row keys:", rows[0].keys())

from http_file import get_with_retry_ctx

get_with_retry_ctx(
    url="http://127.0.0.1:9999/does-not-exist",
    law_id="TEST",
    section="retry.test",
    retries=8,
    timeout=2,
    base_delay=1,
    max_delay=5,
)