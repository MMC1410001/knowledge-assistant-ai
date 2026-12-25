"""Copy the local customer JSON files (and any saved chats) into MongoDB.

Run from the backend folder:  python seed_mongo.py           customers and chats
                              python seed_mongo.py --no-chats customers only
Illustrative values are added where a record has gaps (app/enrich.py, listed in each record's
data_quality); add --no-illustrative to copy the files as they are. Safe to run again: each document
is replaced by its id (customer meta.id, chat id). Local files are not changed.
"""
import json
import sys

from app import config, db, enrich


def main():
    if not config.MONGO_HOST:
        sys.exit("MONGO_HOST is not set in .env")
    cust = db.customers()
    n = 0
    for p in sorted(config.CUSTOMER_DIR.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if "--no-illustrative" not in sys.argv:
            d = enrich.enrich(d, n + 7)
        cid = d["meta"]["id"]
        cust.replace_one({"_id": cid}, {**d, "_id": cid}, upsert=True)
        n += 1
    print(f"customers: {n} written to {config.MONGO_DB}.customers")
    if "--no-chats" not in sys.argv:
        ch, k = db.chats(), 0
        for p in sorted((config.DATA_DIR / "chats").glob("*.json")):
            d = json.loads(p.read_text(encoding="utf-8"))
            ch.replace_one({"_id": d["id"]}, {**d, "_id": d["id"]}, upsert=True)
            k += 1
        ch.create_index("updated")
        print(f"chats: {k} written to {config.MONGO_DB}.chats")


if __name__ == "__main__":
    main()
