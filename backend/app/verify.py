"""Number verifier: every figure in the model's text must come from the fact pack.

The model is told not to calculate. This checks it did not. A figure passes if it
matches a value in the fact pack, a table cell, or a calculator result, within the
rounding the text itself shows (₹4.1 L may stand for ₹4,11,394).
"""
import re

_MULT = {"cr": 1e7, "crore": 1e7, "crores": 1e7, "l": 1e5, "lakh": 1e5, "lakhs": 1e5, "k": 1e3}
_TOKEN = re.compile(r"(₹\s?)?(-?\d[\d,]*(?:\.\d+)?)(?:\s?(crores?|cr|lakhs?|l|k)\b|(%))?", re.I)
_TIME = re.compile(r"\b\d{1,2}:\d{2}\b")
_NUM_IN_TEXT = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _to_float(s):
    return float(s.replace(",", ""))


def collect(obj, out=None):
    """All numbers inside nested facts, including numbers written in strings."""
    if out is None:
        out = set()
    if isinstance(obj, bool) or obj is None:
        return out
    if isinstance(obj, (int, float)):
        out.add(abs(float(obj)))
    elif isinstance(obj, str):
        s = _TIME.sub(" ", obj)
        for m in _NUM_IN_TEXT.finditer(s):
            try:
                out.add(_to_float(m.group()))
            except ValueError:
                pass
        # numbers written with a unit, e.g. ₹5 Cr, 3.5 lakhs
        for m in _TOKEN.finditer(s):
            u = (m.group(3) or "").lower()
            if u in _MULT:
                out.add(_to_float(m.group(2)) * _MULT[u])
    elif isinstance(obj, dict):
        for k, v in obj.items():
            collect(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            collect(v, out)
    return out


def blocks_numbers(blocks, out=None):
    out = set() if out is None else out
    for b in blocks:
        collect(b, out)
    return out


def check(text, allowed):
    """Returns the list of figures in text that are not backed by the allowed set."""
    bad = []
    s = _TIME.sub(" ", text)
    for m in _TOKEN.finditer(s):
        rupee, num, unit, percent = m.group(1), m.group(2), (m.group(3) or "").lower(), m.group(4)
        try:
            v = _to_float(num)
        except ValueError:
            continue
        dec = len(num.split(".")[1]) if "." in num else 0
        is_plain_int = dec == 0 and not rupee and not unit and not percent
        if is_plain_int and (v <= 31 or 1990 <= v <= 2100):
            continue                      # day, count or year
        mult = _MULT.get(unit, 1)
        val = abs(v) * mult
        tol = max(0.5, 0.5 * (10 ** -dec) * mult * 1.01)
        if any(abs(val - a) <= tol for a in allowed):
            continue
        # a figure in a rupee context may also be written as a plain number elsewhere (e.g. 1.25 with Cr dropped)
        bad.append(m.group().strip())
    return bad
