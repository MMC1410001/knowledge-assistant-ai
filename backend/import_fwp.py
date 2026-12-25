"""Convert the customers in FWP Json.json (FWP snapshots and action steps) and write them to MongoDB.

Run from the backend folder:  python import_fwp.py "../FWP Json.json"
Each customer's latest FWP fills the record; every FWP date is kept under fwp_history for the
"what changed" comparison, and the raw snapshots go to <MONGO_DB>.fwp_snapshots. Illustrative
values are added where the FWP has gaps (convert_fwp.profile_defaults and enrich.py; listed in each
record's data_quality). Add --dry-run to report without writing. Safe to run again: documents are
replaced by id. The source file is not changed.
"""
import json
import sys
from pathlib import Path

from app import config, convert_fwp, db, enrich
from import_c8 import _bad_keys


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    src = Path(args[0])
    d = json.loads(src.read_text(encoding="utf-8"))
    docs = []
    for i, cust in enumerate(d["customers"]):
        doc = convert_fwp.profile_defaults(convert_fwp.convert(cust, src.name))
        doc = enrich.enrich(doc, 20 + i)
        bad = _bad_keys(doc)
        if bad:
            sys.exit(f"{doc['_id']}: keys MongoDB cannot store: {bad[:5]}")
        docs.append(doc)
        h = doc["fwp_history"]
        print(f"{doc['_id']:<26} {doc['meta']['name']:<26} FBS {doc['fbs']['score']}, {len(h)} plan dates ({h[0]['date']} to {h[-1]['date']}), "
              f"{len(doc['meeting_history'])} action meetings, {len(doc['data_quality'].get('illustrative', []))} illustrative, {len(doc['data_quality'].get('adjusted', []))} adjusted")
    if "--dry-run" in sys.argv:
        print("dry run: nothing written")
        return
    if not db.enabled():
        sys.exit("MongoDB is not configured (MONGO_HOST in .env, VED_STORAGE not 'files')")
    coll = db.customers()
    for doc in docs:
        coll.replace_one({"_id": doc["_id"]}, doc, upsert=True)
    snaps = db.database()["fwp_snapshots"]
    n = 0
    for cust, doc in zip(d["customers"], docs):
        for s in cust["fwp_snapshots"]:
            snaps.replace_one({"_id": s["id"]}, {**s, "_id": s["id"], "customer": doc["_id"]}, upsert=True)
            n += 1
    snaps.create_index("customer")
    print(f"{len(docs)} customers written to {config.MONGO_DB}.customers; {n} FWP snapshots to {config.MONGO_DB}.fwp_snapshots")


if __name__ == "__main__":
    main()
