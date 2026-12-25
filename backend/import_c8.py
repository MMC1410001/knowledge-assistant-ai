"""Convert the C8 EOS extract and write the customers to MongoDB (eosDB.customers).

Run from the backend folder:  python import_c8.py "../c8_customers (1).json"
Customer names are replaced by the dummy names in data/reference/dummy_names.json.
Illustrative values are added where the extract has gaps (enrich.py; listed in each record's
data_quality). Add --no-illustrative to import the converted data only, --dry-run to report
without writing. Safe to run again: each customer is replaced by its customer id. The source
file is not changed.
"""
import json
import sys
from pathlib import Path

from app import config, convert_c8, db, enrich


def _bad_keys(o, path=""):
    """MongoDB does not allow '.' in keys or keys starting with '$'."""
    out = []
    if isinstance(o, dict):
        for k, v in o.items():
            if "." in k or k.startswith("$"):
                out.append(path + "/" + k)
            out += _bad_keys(v, path + "/" + k)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            out += _bad_keys(v, f"{path}[{i}]")
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    src = Path(args[0])
    d = json.loads(src.read_text(encoding="utf-8"))
    docs = convert_c8.convert_file(d, src.name)
    names = json.loads((config.DATA_DIR / "reference" / "dummy_names.json").read_text(encoding="utf-8")).get("names", {}) if (config.DATA_DIR / "reference" / "dummy_names.json").exists() else {}
    for x in docs:                       # test customers get dummy names, in the record and in the stored extract
        if x["_id"] in names:
            real = x["source_record"]["name"]
            x["meta"]["name"] = names[x["_id"]]
            x["source_record"]["name"] = names[x["_id"]].upper()
            for holder in (x["meta"], x["source_record"]):       # the name also appears in a note on one record
                if isinstance(holder.get("note"), str):
                    holder["note"] = holder["note"].replace(convert_c8._title(real), names[x["_id"]]).replace(real, names[x["_id"]])
    if "--no-illustrative" not in sys.argv:
        docs = [enrich.enrich(x, i) for i, x in enumerate(docs)]
    for doc in docs:
        bad = _bad_keys(doc)
        if bad:
            sys.exit(f"{doc['_id']}: keys MongoDB cannot store: {bad[:5]}")
        print(f"{doc['_id']}  {doc['meta']['name']:<28} {len(doc['flags'])} flags, {len(doc['data_quality']['approximate'])} approximate, {len(doc['data_quality'].get('illustrative', []))} illustrative, {len(doc['data_quality'].get('adjusted', []))} adjusted")
    if "--dry-run" in sys.argv:
        print("dry run: nothing written")
        return
    if not db.enabled():
        sys.exit("MongoDB is not configured (MONGO_HOST in .env, VED_STORAGE not 'files')")
    coll = db.customers()
    for doc in docs:
        coll.replace_one({"_id": doc["_id"]}, doc, upsert=True)
    print(f"{len(docs)} customers written to {config.MONGO_DB}.customers")


if __name__ == "__main__":
    main()
