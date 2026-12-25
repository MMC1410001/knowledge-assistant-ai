"""Bring the illustrative FBS history in MongoDB in line with enrich.py. Run once where the database is reachable:

    python -m app.backfill_fbs_history

- Six C8 customers show an improvement: their illustrative previous quarter is set below today's score
  (by the same number of points it was above).
- CUST000000 and Customer keep the illustrative fall; Customer keeps the trend from his workbook.
- Every customer gets fbs.history (before advisory, by group and parameter), rebuilt from the trend.
"""
from . import db
from .analysis import fbs_history

KEEP_FALL = {"CUST000000", "customer-c"}
WHY = "earlier group and parameter scores not captured: split so the weighted groups give the earlier FBS"


def main():
    col = db.customers()
    for doc in col.find({}):
        cid, f = doc["meta"]["id"], doc["fbs"]
        tr, now = f.get("trend") or {}, f["score"]
        sets = {}
        if (tr.get("note") or "").startswith("Illustrative") and cid not in KEEP_FALL and tr.get("values") and tr["values"][0] > now:
            prev = max(0, now - (tr["values"][0] - now))
            tr.update(values=[prev, now], best=now, lowest=prev, page_says_vs_last_quarter=now - prev)
            sets["fbs.trend"] = tr
        doc["fbs"]["trend"] = tr
        doc["fbs"].pop("history", None)
        h = fbs_history(doc)
        sets["fbs.history"] = h
        ill = [x for x in (doc.get("data_quality") or {}).get("illustrative", []) if x["field"] not in ("fbs.history", "fbs.trend")]
        if "fbs.trend" in sets or any(x["field"] == "fbs.trend" for x in (doc.get("data_quality") or {}).get("illustrative", [])):
            ill.append({"field": "fbs.trend", "value": tr["values"], "why": "score history not captured"})
        ill.append({"field": "fbs.history", "value": h["before"]["score"], "why": WHY})
        sets["data_quality.illustrative"] = ill
        col.update_one({"_id": doc["_id"]}, {"$set": sets})
        b = h["before"]["score"]
        print(f"{cid}: FBS {b} -> {now} ({'rose' if now > b else 'fell' if now < b else 'same'} {now - b:+})")


if __name__ == "__main__":
    main()
