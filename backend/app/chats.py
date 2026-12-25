"""Chat history: one document per chat in MongoDB (eosDB.chats), or with
VED_STORAGE=files one JSON file per chat in data/chats/."""
import json
import re
import time

from . import config, db

DIR = config.DATA_DIR / "chats"
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_LIST = ("id", "title", "customer_id", "customer_name", "updated")


def _check(cid):
    if not _ID.match(cid):
        raise ValueError("bad chat id")


def _path(cid):
    _check(cid)
    DIR.mkdir(parents=True, exist_ok=True)
    return DIR / f"{cid}.json"


def list_chats():
    if db.enabled():
        rows = db.chats().find({}, {k: 1 for k in _LIST}).sort("updated", -1)
        return [{k: d.get(k) for k in _LIST} for d in rows]
    DIR.mkdir(parents=True, exist_ok=True)
    out = []
    for p in DIR.glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out.append({k: d.get(k) for k in _LIST})
        except Exception:
            pass
    return sorted(out, key=lambda x: x.get("updated") or 0, reverse=True)


def get(cid):
    if db.enabled():
        _check(cid)
        d = db.chats().find_one({"_id": cid})
        if d:
            d.pop("_id", None)
        return d
    p = _path(cid)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def put(cid, data):
    data["id"] = cid
    data["updated"] = int(time.time() * 1000)
    if db.enabled():
        _check(cid)
        db.chats().replace_one({"_id": cid}, {**data, "_id": cid}, upsert=True)
        return data
    _path(cid).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def delete(cid):
    if db.enabled():
        _check(cid)
        db.chats().delete_one({"_id": cid})
        return
    p = _path(cid)
    if p.exists():
        p.unlink()
