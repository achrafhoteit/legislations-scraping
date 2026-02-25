from __future__ import annotations

import random
import time
import threading

from typing import Optional, Dict, Any
import requests

from failed_requests import log_failed

# ----------------------------
# Defaults (can be overridden)
# ----------------------------
DEFAULT_RETRIES = 8
DEFAULT_TIMEOUT = 45
DEFAULT_BASE_DELAY = 2.0
DEFAULT_MAX_DELAY = 30.0

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; law-details-scraper/1.0)"
}

# ----------------------------
# Thread-local session
# ----------------------------
_THREAD_LOCAL = threading.local()


def _new_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(DEFAULT_HEADERS)
    return s


def get_session() -> requests.Session:
    """
    Return a per-thread requests.Session().
    requests.Session is NOT guaranteed thread-safe, so we keep one per thread.
    """
    s = getattr(_THREAD_LOCAL, "session", None)
    if s is None:
        s = _new_session()
        _THREAD_LOCAL.session = s
    return s


def reset_session() -> None:
    """
    Drop the current thread's session (useful if you suspect a bad connection pool).
    """
    if hasattr(_THREAD_LOCAL, "session"):
        try:
            _THREAD_LOCAL.session.close()
        except Exception:
            pass
        delattr(_THREAD_LOCAL, "session")


# ----------------------------
# Retry logic
# ----------------------------
def _sleep_with_backoff(
    *,
    attempt: int,
    base_delay: float,
    max_delay: float,
) -> float:
    """
    Exponential backoff with jitter.
    delay = min(max_delay, base_delay * 2^attempt) * random(0.7..1.3)
    Returns the delay applied (seconds).
    """
    delay = min(max_delay, base_delay * (2 ** attempt))
    delay *= random.uniform(0.7, 1.3)
    time.sleep(delay)
    return delay


# def get_with_retry(
#     url: str,
#     *,
#     retries: int = DEFAULT_RETRIES,
#     timeout: float = DEFAULT_TIMEOUT,
#     base_delay: float = DEFAULT_BASE_DELAY,
#     max_delay: float = DEFAULT_MAX_DELAY,
#     session: Optional[requests.Session] = None,
#     allow_empty_body_retry: bool = True,
#     set_encoding_utf8: bool = True,
#     verbose: bool = True,
# ) -> Optional[requests.Response]:
#     """
#     GET with retries + exponential backoff + jitter.

#     - retries: total attempts (e.g. 8 means attempt 1..8)
#     - timeout: per attempt
#     - session: optional session override; if None uses per-thread session
#     - allow_empty_body_retry: if True, empty/blank response body triggers retry
#       (matches your current behavior)
#     - set_encoding_utf8: if True, sets r.encoding='utf-8' (matches your code)
#     """
#     s = session or get_session()

#     last_exc: Optional[BaseException] = None

#     for attempt in range(retries):
#         try:
#             r = s.get(url, timeout=timeout)

#             if set_encoding_utf8:
#                 r.encoding = "utf-8"

#             if not allow_empty_body_retry:
#                 return r

#             # Treat empty body as retryable (your current behavior)
#             if r.text and r.text.strip():
#                 return r

#         except Exception as e:
#             last_exc = e

#         # no sleep after last attempt
#         if attempt < retries - 1:
#             delay = _sleep_with_backoff(attempt=attempt, base_delay=base_delay, max_delay=max_delay)
#             if verbose:
#                 print(f" Retry {attempt+1}/{retries} for {url} (sleep {delay:.1f}s)")

#     if verbose:
#         print(f" FAILED permanently: {url} ({last_exc})")
#     return None

def get_with_retry(
    url: str,
    *,
    retries: int = 10,              # Increased retries
    timeout: float = 90,             # INCREASED to 90s for this slow server
    base_delay: float = 3.0,         # Increased base delay
    max_delay: float = 40.0,
    session: Optional[requests.Session] = None,
    allow_empty_body_retry: bool = True,
    set_encoding_utf8: bool = True,
    verbose: bool = True,
) -> Optional[requests.Response]:
    
    s = session or get_session()
    last_exc: Optional[BaseException] = None

    for attempt in range(retries):
        try:
            # Clearer logging for the start of the attempt
            if verbose and attempt > 0:
                print(f"    🔄 Attempt {attempt+1}/{retries} for {url}...")

            r = s.get(url, timeout=timeout)

            if set_encoding_utf8:
                r.encoding = "utf-8"

            # Check for 200 OK and non-empty body
            if r.status_code == 200:
                if not allow_empty_body_retry or (r.text and r.text.strip()):
                    return r
                else:
                    last_exc = Exception("Empty response body")
            else:
                last_exc = Exception(f"HTTP Status {r.status_code}")

        except requests.exceptions.Timeout:
            last_exc = Exception("Request Timeout")
            if verbose: print(f"    ⏳ Timeout on attempt {attempt+1} for {url}")
            
        except Exception as e:
            last_exc = e
            if verbose: print(f"    ❌ Error on attempt {attempt+1}: {type(e).__name__}")

        # No sleep after the very last attempt
        if attempt < retries - 1:
            delay = _sleep_with_backoff(attempt=attempt, base_delay=base_delay, max_delay=max_delay)
            # The backoff function already has a print statement, so no need for an extra one here.

    if verbose:
        print(f"  💀 FAILED permanently after {retries} attempts: {url} ({last_exc})")
    return None


def get_with_retry_ctx(
    url: str,
    *,
    law_id: str,
    section: str,
    index: int | None = None,
    meta: dict | None = None,
    session: requests.Session | None = None,
    retries: int = 8,
    timeout: int = 45,
    base_delay: float = 2.0,
    max_delay: float = 30.0,
):
    """
    Same as get_with_retry, but if it fails permanently, it logs to failed_requests.jsonl
    with enough info to repair later.
    """

    try:
        r = get_with_retry(
            url,
            retries=retries,
            timeout=timeout,
            base_delay=base_delay,
            max_delay=max_delay,
            session=session,
        )
    except Exception as e:
        log_failed(law_id=law_id, section=section, index=index, url=url, meta=meta, error=f"{type(e).__name__}: {e}")
        return None

    if r is None:
        log_failed(law_id=law_id, section=section, index=index, url=url, meta=meta, error="permanent_fail")
        return None

    return r