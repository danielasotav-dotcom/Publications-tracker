"""
store.py — JSON-backed publication store.
"""
import json
import re
from datetime import datetime
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
STORE_FILE = DATA_DIR / "publications.json"
PDF_DIR = DATA_DIR / "publications"


def _load() -> dict:
    DATA_DIR.mkdir(exist_ok=True)
    PDF_DIR.mkdir(exist_ok=True)
    if not STORE_FILE.exists():
        return {"seen_ids": [], "publications": {}, "last_checked": None}
    with open(STORE_FILE, encoding="utf-8") as f:
        return json.load(f)


def _save(store: dict):
    with open(STORE_FILE, "w", encoding="utf-8") as f:
        json.dump(store, f, indent=2, ensure_ascii=False)


def get_all() -> list[dict]:
    store = _load()
    pubs = list(store["publications"].values())
    return sorted(pubs, key=lambda p: str(p.get("year") or ""), reverse=True)


def get_one(pub_id: str) -> dict | None:
    return _load()["publications"].get(pub_id)


def get_seen_ids() -> set:
    return set(_load()["seen_ids"])


def upsert(pub: dict):
    store = _load()
    pid = pub["id"]
    store["publications"][pid] = pub
    if pid not in store["seen_ids"]:
        store["seen_ids"].append(pid)
    _save(store)


def upsert_many(pubs: list[dict]):
    store = _load()
    for pub in pubs:
        pid = pub["id"]
        store["publications"][pid] = pub
        if pid not in store["seen_ids"]:
            store["seen_ids"].append(pid)
    store["last_checked"] = datetime.utcnow().isoformat()
    _save(store)


def mark_new(pub_ids: list[str]):
    store = _load()
    for pid in pub_ids:
        if pid in store["publications"]:
            store["publications"][pid]["is_new"] = True
    _save(store)


def clear_new_flags():
    store = _load()
    for pub in store["publications"].values():
        pub.pop("is_new", None)
    _save(store)


def get_last_checked() -> str | None:
    return _load().get("last_checked")


def save_pdf(pub_id: str, content: bytes) -> Path:
    safe = re.sub(r"[^\w\-]", "_", pub_id)[:80]
    path = PDF_DIR / f"{safe}.pdf"
    path.write_bytes(content)
    return path


def count() -> int:
    return len(_load()["publications"])
