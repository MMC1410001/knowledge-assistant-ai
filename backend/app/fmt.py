"""Number formatting in the Indian style used across the EOS screens."""


def _group(n: int) -> str:
    s = str(abs(n))
    if len(s) <= 3:
        out = s
    else:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        out = ",".join(parts + [tail])
    return ("-" if n < 0 else "") + out


def inr(n) -> str:
    """₹1,25,00,000"""
    if n is None:
        return "–"
    if isinstance(n, float) and not n.is_integer():
        whole = int(n)
        frac = f"{abs(n) - abs(whole):.2f}"[1:]
        return "₹" + _group(whole) + frac
    return "₹" + _group(int(round(n)))


def short(n) -> str:
    """₹1.25 Cr, ₹4.11 L, ₹44,087"""
    if n is None:
        return "–"
    a = abs(n)
    sign = "-" if n < 0 else ""
    if a >= 1e7:
        return f"{sign}₹{a / 1e7:.2f} Cr"
    if a >= 1e5:
        return f"{sign}₹{a / 1e5:.2f} L"
    return inr(n)


def pct(n, d=1) -> str:
    if n is None:
        return "–"
    s = f"{n:.{d}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s + "%"


def rng(r) -> str:
    return f"{inr(r[0])} to {inr(r[1])}"
