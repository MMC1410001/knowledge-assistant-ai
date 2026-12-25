"""Customer store: one structured JSON document per customer, in MongoDB (eosDB.customers)
or, with VED_STORAGE=files, one JSON file per customer in data/customers/.

Each customer is read fresh from the database when it is selected, so edits in the
database show without a restart.
"""
import hashlib
import json
from . import config, db


def _prep(d, source):
    d = {k: v for k, v in d.items() if k != "_id"}
    d["_hash"] = hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:12]
    d["_file"] = source
    return d


class Store:
    def __init__(self):
        self.customers = {}
        self.reference = {}
        self.macro = {}
        self.error = ""
        self.reload()

    def reload(self):
        rp = config.DATA_DIR / "reference" / "ved_reference.json"
        self.reference = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {"money_signs": {}, "fbs": {}}
        mp = config.DATA_DIR / "reference" / "macro.json"
        self.macro = json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else {"calendar": {"events": [], "groups": []}, "market_valuation": {"markets": []}}
        self.error = ""
        if db.enabled():
            try:
                self.customers = {d["meta"]["id"]: _prep(d, f"{config.MONGO_DB}.customers") for d in db.customers().find().sort("_id")}
            except Exception as e:  # keep running; the health check and the customer list report it
                self.error = f"Customer database not reachable: {type(e).__name__}: {str(e)[:200]}"
                self.customers = {}
            return
        self.customers = {}
        for p in sorted(config.CUSTOMER_DIR.glob("*.json")):
            d = _prep(json.loads(p.read_text(encoding="utf-8")), p.name)
            self.customers[d["meta"]["id"]] = d

    def get(self, cid):
        if db.enabled() and cid:
            try:
                d = db.customers().find_one({"_id": cid})
            except Exception:
                return self.customers.get(cid)       # database briefly unreachable: use the last copy read
            if d is None:
                self.customers.pop(cid, None)
                return None
            self.customers[cid] = _prep(d, f"{config.MONGO_DB}.customers")
        return self.customers.get(cid)

    def summary(self):
        if db.enabled():
            self.reload()
        out = []
        for c in self.customers.values():
            m = c["meta"]
            out.append({
                "id": m["id"], "name": m["name"], "first": m["name"].split()[0],
                "money_sign": m["money_sign"], "tags": c["profile"]["tags"],
                "fbs": c["fbs"]["score"], "band": c["fbs"]["band"],
                "net_worth": c["net_worth"]["net"], "updated": m["workbook_updated"],
                "snapshot": c["_hash"],
            })
        return out


store = Store()
