"""Rupee amounts written the Indian way: ₹1,22,849 rather than ₹122,849."""


def inr(n):
    """Whole rupees with Indian digit grouping, e.g. 122849 -> '1,22,849' (no ₹ sign; callers add it)."""
    v = round(float(n))
    sign, s = ("-" if v < 0 else ""), str(abs(v))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:]); head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups) + "," + tail
    return sign + s
