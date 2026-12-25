"""Blocks are what the front end renders. The model never writes them."""


def kpis(items):
    return {"type": "kpis", "items": [{"label": a, "value": b, "sub": c if len(i) > 2 else ""}
                                      for i in items for a, b, c in [(i + ("",))[:3]]]}


def table(title, cols, rows, note=""):
    return {"type": "table", "title": title, "cols": cols, "rows": [[str(c) for c in r] for r in rows], "note": note}


def bars(title, items, note=""):
    """items: (label, value, max, text, tone) tone in good|warn|bad|neutral"""
    out = []
    for it in items:
        label, value, mx, text = it[:4]
        tone = it[4] if len(it) > 4 else "neutral"
        out.append({"label": label, "value": value, "max": mx, "text": text, "tone": tone})
    return {"type": "bars", "title": title, "items": out, "note": note}


def lst(title, items, note=""):
    return {"type": "list", "title": title, "items": [str(i) for i in items], "note": note}


def note(kind, title, text):
    """kind: info | gap | flag | calc"""
    return {"type": "note", "kind": kind, "title": title, "text": text}


def delta(title, before, after, rows, note=""):
    """Figures on two dates. rows: dicts with label, before, after, change, tone (good|bad|neutral)."""
    return {"type": "delta", "title": title, "before": before, "after": after,
            "rows": [{k: r[k] for k in ("label", "before", "after", "change", "tone")} for r in rows], "note": note}


def params(title, before, after, groups, summary=None, note=""):
    """The FBS parameters on two dates, each placed against its ideal range. summary: (label, value, tone) chips."""
    return {"type": "params", "title": title, "before": before, "after": after, "groups": groups,
            "summary": [{"label": a, "value": b, "tone": c} for a, b, c in summary or []], "note": note}


def timeline(title, items, note=""):
    """Dated points in order. items: dicts with date, label, sub, kind (plan|meeting|next), on (highlighted)."""
    return {"type": "timeline", "title": title, "items": items, "note": note}


def document(title, name, sub, url, pdf=True):
    """A document to preview and download. url serves the PDF (and &format=html the printable pages); pdf False when the server cannot print."""
    return {"type": "doc", "title": title, "name": name, "sub": sub, "url": url, "pdf": pdf}


def pick_form(pid, title, submit, fields, note=""):
    """A form of drop-downs. fields: (key, label, [(value, text)], selected value)."""
    return {"type": "form", "pid": pid, "title": title, "submit": submit, "note": note,
            "fields": [{"key": k, "label": l, "kind": "sel", "group": "scenario", "value": v, "req": True, "options": [{"v": a, "l": b} for a, b in opts]}
                       for k, l, opts, v in fields]}
