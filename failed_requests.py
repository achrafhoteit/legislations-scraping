# failed_requests.py
from __future__ import annotations

import json
import time
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

FAILED_LOG_PATH = Path("failed_requests.jsonl")
_FAILED_LOCK = threading.Lock()


def log_failed(
    *,
    law_id: str,
    section: str,
    url: str,
    index: int | None = None,
    meta: dict | None = None,
    error: str | None = None,
):
    rec = {
        "ts": int(time.time()),
        "law_id": str(law_id or ""),
        "section": section,
        "index": index,
        "url": url,
        "meta": meta or {},
        "error": error,
    }
    with _FAILED_LOCK:
        FAILED_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with FAILED_LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def iter_failed(path: Path = FAILED_LOG_PATH) -> Iterable[dict]:
    if not path.exists():
        return []
    def _gen():
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except Exception:
                    continue
    return _gen()


def failed_law_ids(path: Path = FAILED_LOG_PATH) -> set[str]:
    ids: set[str] = set()
    for rec in iter_failed(path):
        lid = str(rec.get("law_id") or "").strip()
        if lid:
            ids.add(lid)
    return ids


def failed_for_law(law_id: str, path: Path = FAILED_LOG_PATH) -> List[dict]:
    out: List[dict] = []
    for rec in iter_failed(path):
        if str(rec.get("law_id") or "") == str(law_id):
            out.append(rec)
    return out


def write_remaining(remaining: List[dict], out_path: Path = Path("failed_requests_remaining.jsonl")) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        for rec in remaining:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
