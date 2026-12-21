"""Bank / UPI statement import.

CSV files are read here, in code (bank exports vary, so columns are detected by name), then every row is
categorised in ONE batched Gemini call. PDF statements and screenshots are sent to Gemini as file input,
which reads the rows and categorises them in the same call. Without a Gemini key CSV still works with the
rule-based categoriser; PDFs and images need Gemini.
"""
import base64
import csv
import io
import os
import random
import re
from datetime import date, datetime, timedelta

import ai
import db

MAX_ROWS = 1000
# Vercel refuses request bodies over 4.5 MB, so uploads stop at 4 MB there; elsewhere (Render, desktop) 8 MB.
MAX_MB = 4 if os.getenv("VERCEL") else 8
MAX_BYTES = MAX_MB * 1024 * 1024
FILE_TYPES = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp",
              "heic": "image/heic"}


class StatementError(ValueError):
    """A problem the user can fix (shown to them as-is)."""


# ---------------- small parsers ----------------
_DATE_FORMATS = ["%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y", "%Y-%m-%d", "%Y/%m/%d",
                 "%d %b %Y", "%d-%b-%Y", "%d %b %y", "%d-%b-%y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d %b, %Y"]


_MONTH_FIRST = ["%m/%d/%Y", "%m-%d-%Y", "%m.%d.%Y", "%m/%d/%y", "%m-%d-%y"]
_NUMERIC_DATE = re.compile(r"^\s*(\d{1,2})[/.-](\d{1,2})[/.-]\d{2,4}\b")


def month_first(samples):
    """True when a column of dates is written month-first (US style, 11/20/2026).

    One date with a first number above 12 proves day-first; one with a second number above 12 proves
    month-first. When every date is ambiguous (05/11/2026) we assume day-first, the Indian convention."""
    first_big = second_big = False
    for s in samples:
        m = _NUMERIC_DATE.match(str(s or ""))
        if m:
            first_big |= int(m.group(1)) > 12
            second_big |= int(m.group(2)) > 12
    return second_big and not first_big


def parse_date(s, monthfirst=False):
    s = re.sub(r"\s+", " ", str(s or "")).strip().strip(",")
    if not s:
        return None
    candidates = [s, re.split(r"[ T]\d{1,2}:\d{2}", s)[0].strip().strip(",")]  # drop a time part
    formats = _MONTH_FIRST + _DATE_FORMATS if monthfirst else _DATE_FORMATS
    for c in candidates:
        for f in formats:
            try:
                return datetime.strptime(c, f).date()
            except ValueError:
                continue
    return None


def parse_amount(s):
    """'₹1,234.50', 'Rs. 99', '(450.00)', '-120', '1,000 Dr' -> signed float, or None."""
    s = str(s or "").strip()
    if not s or s in ("-", "--"):
        return None
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-") or re.search(r"\bdr\.?$", s, re.I) is not None
    num = re.sub(r"[^\d.]", "", re.sub(r"(?i)\b(rs|inr|dr|cr)\b\.?", "", s))
    if not num or num.count(".") > 1:
        return None
    try:
        v = float(num)
    except ValueError:
        return None
    return -v if neg else v


_NOISE = re.compile(r"^(upi|dr|cr|p2m|p2a|imps|neft|rtgs|pos|atm|mb|ib|ach|nach|txn|payment|paid|pay|to|from|via|ref|"
                    r"collect|request|sent|received|\d+|[a-z]{4}0[a-z0-9]{6}|"  # IFSC codes
                    r"yesb|hdfc|icic|sbin|axis|utib|pytm|kkbk|airp|barb|punb|cnrb|idfb|indb|ubin|ioba|fdrl|aubl|ybl)$", re.I)
_NOTE = re.compile(r"(?i)\b(fee|charge|subscription|membership|recharge|electricity|rent|salary|refund|cashback)\b")


def clean_description(raw):
    """'UPI/DR/412345678901/SWIGGY/YESB/swiggy@ybl/Payment' -> 'Swiggy'. Ordinary text is left alone."""
    raw = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not raw:
        return "Statement entry"
    if not re.search(r"(?i)\b(upi|imps|neft|pos|p2m|p2a)\b|@[a-z]", raw):
        return raw[:120]
    tokens = [t.strip(" -:") for t in re.split(r"[/|]| - |-(?=[A-Za-z])", raw)]
    words = [t for t in tokens if t and "@" not in t and not _NOISE.match(t.replace(" ", "")) and re.search(r"[A-Za-z]{3}", t)]
    if not words:
        vpa = re.search(r"([a-z0-9.\-_]+)@", raw, re.I)
        words = [vpa.group(1)] if vpa else [raw]
    name = words[0]
    name = name.title() if name.isupper() or name.islower() else name
    note = next((w for w in words[1:] if _NOTE.search(w)), None)  # keep useful notes: "Swiggy delivery fee"
    return (f"{name} {note.lower()}" if note and note.lower() not in name.lower() else name)[:120]


# ---------------- CSV ----------------
def _decode(data: bytes):
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise StatementError("Couldn't read this file's text encoding.")


_COLS = {
    "date": re.compile(r"(?i)^(txn |transaction |tran |posting |value )?date|^date|date$"),
    "cat": re.compile(r"(?i)^(category|categories|cat|expense type|spend type|head)$"),
    "desc": re.compile(r"(?i)narration|description|particulars|remarks|details|merchant|payee|paid to|to/from|^name$|note|"
                       r"^(item|items|expense|product|purpose|title|transaction|spent on|shop|store|vendor)$"),
    "debit": re.compile(r"(?i)withdrawal|debit|^dr\b|paid out|money out|amount \(dr\)|spent"),
    "credit": re.compile(r"(?i)deposit|credit|^cr\b|received|money in|amount \(cr\)"),
    "amount": re.compile(r"(?i)^amount|amount$|^amt|(inr|₹|rs)\)?$|^(price|cost|value|total|sum|spend)$"),
    "type": re.compile(r"(?i)^(type|dr ?/ ?cr|cr ?/ ?dr|debit ?/ ?credit|txn type|transaction type)$"),
}


def _map_header(cells):
    low = [c.strip().lower() for c in cells]
    m = {}
    for i, c in enumerate(low):
        if not c:
            continue
        for key in ("type", "cat", "debit", "credit", "date", "desc", "amount"):  # specific names first
            if key not in m and _COLS[key].search(c) and i not in m.values():
                if key == "date" and "value" in c and any("date" in x and "value" not in x for x in low):
                    continue  # prefer the transaction date over the value date
                if key in ("debit", "credit") and "date" in c:
                    continue
                m[key] = i
                break
    return m


def read_csv(data: bytes):
    text = _decode(data)
    lines = text.splitlines()
    sample = "\n".join(lines[:40])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    table = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    head_i, cols = None, None
    for i, r in enumerate(table[:40]):  # banks put account details above the real header
        m = _map_header(r)
        if "date" in m and ("amount" in m or "debit" in m or "credit" in m):
            head_i, cols = i, m
            break
    if cols is None:
        return None  # let Gemini try to make sense of it
    if "desc" not in cols:  # fall back to the widest text column
        widths = {}
        for r in table[head_i + 1: head_i + 30]:
            for j, c in enumerate(r):
                if j not in cols.values() and parse_amount(c) is None and not parse_date(c):
                    widths[j] = widths.get(j, 0) + len(c)
        if widths:
            cols["desc"] = max(widths, key=widths.get)

    def cell(r, k):
        j = cols.get(k)
        return r[j] if j is not None and j < len(r) else ""

    body = table[head_i + 1:]
    mf = month_first(cell(r, "date") for r in body)
    cats = db.user_categories()
    raw = []
    for r in body:
        d = parse_date(cell(r, "date"), mf)
        if not d:
            continue
        desc = cell(r, "desc")
        debit, credit = parse_amount(cell(r, "debit")), parse_amount(cell(r, "credit"))
        if debit or credit:
            kind, amount = ("debit", abs(debit)) if debit else ("credit", abs(credit))
        else:
            a = parse_amount(cell(r, "amount"))
            if not a:
                continue
            t = cell(r, "type").strip().lower()
            if t:
                kind = "credit" if t.startswith(("cr", "credit", "in", "rec", "dep")) else "debit"
            else:
                kind = "neg" if a < 0 else "pos"
            amount = abs(a)
        item = {"date": d, "raw": desc, "amount": amount, "kind": kind}
        given = match_category(cell(r, "cat"), cats)
        if given:
            item["category"] = given  # the file already says what it was for
        raw.append(item)
        if len(raw) >= MAX_ROWS:
            break
    # No type column: if signs are mixed, negatives are money out; if all one sign, they're all spending
    signs = {r["kind"] for r in raw if r["kind"] in ("neg", "pos")}
    for r in raw:
        if r["kind"] == "neg":
            r["kind"] = "debit"
        elif r["kind"] == "pos":
            r["kind"] = "credit" if signs == {"neg", "pos"} else "debit"
    return raw


def match_category(label, cats):
    """Map a category written in the user's own file ("Food", "travel", "Bills") to one of their categories, or None."""
    label = (label or "").strip().lower()
    if len(label) < 3:
        return None
    for c in cats:
        if c.lower() == label:
            return c
    for c in cats:
        words = re.split(r"\W+", c.lower())
        if label in words or c.lower().startswith(label) or label.startswith(words[0]):
            return c
    guess = ai.categorize_rules(label)
    return guess if guess != "Other" else None


# ---------------- Gemini ----------------
def _gemini_categories(rows):
    """One batched call: a category for every row. Returns a list (same order) or None.

    A statement repeats the same merchants many times (Swiggy, Uber...), so each distinct merchant is sent
    once and the answer is applied to all of its rows: hundreds of rows become a few dozen lines, one fast call."""
    if not rows or not ai.gemini_enabled():
        return None
    cats = db.user_categories()

    def merchant(r):
        vpa = re.search(r"[a-z0-9.\-_]+@[a-z]+", r["raw"], re.I)
        return f"{clean_description(r['raw'])} {vpa.group(0) if vpa else ''}".strip().lower()

    keys = list(dict.fromkeys(merchant(r) for r in rows))
    answers = {}
    for start in range(0, len(keys), 250):
        part = keys[start:start + 250]
        listing = "\n".join(f"{i}\t{k[:90]}" for i, k in enumerate(part))
        data = ai._json(ai._gemini(
            "These are merchants / payees from an Indian bank or UPI statement (index, name and UPI ID). "
            f"Categorise each spend into exactly one of: {', '.join(cats)}. "
            "UPI IDs often name the merchant (swiggy@ybl is food delivery, bescom is electricity); "
            "payments to a person's name with no other clue are Other.\n"
            f"{listing}\n\nReply as JSON: {{\"c\": [\"<category for index 0>\", \"<index 1>\", ...]}} with exactly {len(part)} items.",
            json_mode=True, timeout=30))
        got = data.get("c") if isinstance(data, dict) else None
        if not isinstance(got, list) or len(got) != len(part):
            return None
        answers.update({k: c for k, c in zip(part, got) if c in cats})
    return [answers.get(merchant(r)) for r in rows]


def _gemini_extract(data: bytes, mime: str):
    """PDF / image / unrecognised text: Gemini reads the document and returns rows."""
    if not ai.gemini_enabled():
        raise StatementError("Reading PDFs and screenshots needs Gemini (set GEMINI_API_KEY). CSV files work without it.")
    cats = db.user_categories()
    prompt = (f"Today is {db.today().isoformat()}. This is a bank statement, UPI app history or payment screenshot from India. "
              "Extract EVERY transaction row. Ignore opening/closing balances, totals and headers. "
              "Dates may be DD/MM/YYYY (Indian order); if the year is missing, use the most recent past date. "
              f"For spends (money going out) pick a category from: {', '.join(cats)}. "
              'Reply as JSON: {"rows": [{"date": "YYYY-MM-DD", "description": "<merchant or payee, short>", '
              '"amount": <positive number in rupees>, "type": "debit" or "credit", "category": "<one of the list>"}]}. '
              'If this is not a statement or has no transactions, reply {"rows": []}.')
    if mime.startswith("text/"):
        parts = [{"text": prompt + "\n\nStatement text:\n" + _decode(data)[:60000]}]
    else:
        parts = [{"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}}, {"text": prompt}]
    out = ai._json(ai._gemini(None, parts=parts, json_mode=True, timeout=90))
    rows = out.get("rows") if isinstance(out, dict) else None
    if rows is None:
        raise StatementError("Gemini couldn't read that file right now. Try again, or upload a CSV export instead.")
    res = []
    for r in rows[:MAX_ROWS]:
        if not isinstance(r, dict):
            continue
        d = parse_date(r.get("date"))
        amt = r.get("amount")
        if not d or isinstance(amt, bool) or not isinstance(amt, (int, float)) or not 0 < abs(amt) <= 10_000_000:
            continue
        res.append({"date": d, "raw": str(r.get("description") or "Statement entry"), "amount": abs(float(amt)),
                    "kind": "credit" if str(r.get("type", "")).lower().startswith("c") else "debit",
                    "category": r.get("category") if r.get("category") in cats else None, "clean": True})
    return res


# ---------------- entry point ----------------
def _kind_of(filename, mime):
    ext = (filename or "").rsplit(".", 1)[-1].lower() if "." in (filename or "") else ""
    if ext in ("csv", "txt", "tsv") or mime in ("text/csv", "text/plain", "application/vnd.ms-excel"):
        return "csv", "text/csv"
    if ext in FILE_TYPES:
        return ext, FILE_TYPES[ext]
    if mime in FILE_TYPES.values():
        return mime.split("/")[-1], mime
    raise StatementError("Upload a CSV, a PDF statement, or a screenshot (PNG/JPG).")


def parse_statement(data: bytes, filename="", mime=""):
    """Return {"rows": [...], "engine": "gemini"|"rules", "source": "csv"|"pdf"|"image", "skipped_credits": n}."""
    if not data:
        raise StatementError("That file is empty.")
    if len(data) > MAX_BYTES:
        raise StatementError(f"That file is over {MAX_MB} MB. Export a shorter date range, or crop the screenshot.")
    kind, mime = _kind_of(filename, mime)
    engine = "rules"
    if kind == "csv":
        raw = read_csv(data)
        if raw is None:  # columns not recognised: let Gemini read it as text
            if not ai.gemini_enabled():
                raise StatementError("Couldn't find date and amount columns in that CSV. Check it is a bank or UPI "
                                     "statement export, or try the sample statement to see the expected layout.")
            raw, engine = _gemini_extract(data, "text/plain"), "gemini"
        source = "csv"
    else:
        raw, engine, source = _gemini_extract(data, mime), "gemini", "pdf" if kind == "pdf" else "image"
    if not raw:
        raise StatementError("No transactions found in that file.")

    t = db.today()
    spends = [r for r in raw if r["kind"] == "debit"]
    if any(r.get("category") is None for r in spends) or engine == "rules":
        todo = [r for r in spends if not r.get("category")]
        got = _gemini_categories(todo)
        if got:
            engine = "gemini"
            for r, c in zip(todo, got):
                r["category"] = c
    existing = {(e["date"], round(e["amount"], 2)) for e in
                db.rows_between(min(r["date"] for r in raw).isoformat(), max(r["date"] for r in raw).isoformat())}
    rows = []
    for i, r in enumerate(sorted(raw, key=lambda r: r["date"])):
        desc = r["raw"].strip()[:120] if r.get("clean") else clean_description(r["raw"])
        cat = r.get("category") or ai.categorize_rules(f"{desc} {r['raw']}")
        iso = r["date"].isoformat()
        note = ("Money in (not an expense)" if r["kind"] == "credit" else
                "Future date" if r["date"] > t else
                "Already in your expenses" if (iso, round(r["amount"], 2)) in existing else "")
        rows.append({"i": i, "date": iso, "description": desc, "raw": r["raw"][:200], "amount": round(r["amount"], 2),
                     "category": cat, "type": r["kind"], "note": note, "include": not note})
    return {"rows": rows, "engine": engine, "source": source,
            "count": len(rows), "spend_count": sum(1 for r in rows if r["type"] == "debit")}


# ---------------- sample statement to try the import ----------------
_SAMPLE_MERCHANTS = [  # (narration, min, max, weight)
    ("UPI/DR/{ref}/SWIGGY/YESB/swiggy@ybl/Order", 180, 620, 9),
    ("UPI/DR/{ref}/ZOMATO/HDFC/zomato@hdfcbank/Food", 220, 680, 7),
    ("UPI/DR/{ref}/BLINKIT/ICIC/blinkit@icici/Groceries", 150, 900, 6),
    ("UPI/DR/{ref}/ZEPTO/YESB/zepto@ybl/Groceries", 120, 700, 4),
    ("UPI/DR/{ref}/UBER INDIA/AXIS/uber@axisbank/Ride", 120, 420, 5),
    ("UPI/DR/{ref}/RAPIDO/YESB/rapido@ybl/Ride", 45, 160, 5),
    ("UPI/DR/{ref}/DELHI METRO RAIL/SBIN/dmrc@sbi/Recharge", 200, 500, 2),
    ("UPI/DR/{ref}/CHAAYOS/PYTM/chaayos@paytm/Chai", 60, 140, 8),
    ("UPI/DR/{ref}/AMAZON PAY/YESB/amazon@apl/Shopping", 300, 1500, 3),
    ("UPI/DR/{ref}/APOLLO PHARMACY/HDFC/apollo@hdfcbank/Medicine", 120, 600, 2),
    ("UPI/DR/{ref}/BOOKMYSHOW/ICIC/bookmyshow@icici/Movie", 300, 800, 1),
    ("UPI/DR/{ref}/RAHUL SHARMA/SBIN/rahul.s@oksbi/Paid via GPay", 100, 800, 2),
]


def sample_csv():
    """A realistic Indian UPI-style statement covering the last ~60 days (dates move with today),
    with a few things worth flagging: a big one-off, a double charge, small daily fees and subscriptions."""
    rng = random.Random(7)
    t = db.today()
    start = t - timedelta(days=60)
    rows, ref = [], 412000000000

    def add(d, narr, out=0.0, inn=0.0):
        nonlocal ref
        ref += rng.randint(1000, 90000)
        rows.append([d, narr.format(ref=ref), f"{ref}", f"{out:.2f}" if out else "", f"{inn:.2f}" if inn else ""])

    d = start
    while d <= t:
        for _ in range(rng.choice([1, 1, 2, 2, 3])):
            narr, lo, hi, _w = rng.choices(_SAMPLE_MERCHANTS, weights=[m[3] for m in _SAMPLE_MERCHANTS])[0]
            add(d, narr, out=rng.randint(lo, hi))
        if rng.random() < 0.45:
            add(d, "UPI/DR/{ref}/SWIGGY/YESB/swiggy@ybl/Delivery fee", out=rng.choice([25, 29, 35, 39]))
        if d.day == 1:
            add(d, "NEFT/CR/{ref}/ACME TECHNOLOGIES PVT LTD/SALARY", inn=45000)
            add(d, "IMPS/DR/{ref}/RENT/MR K VERMA", out=12000)
        if d.day == 4:
            add(d, "UPI/DR/{ref}/AIRTEL/AIRP/airtelpaymentsbank@airtel/Recharge", out=299)
        if d.day == 6:
            add(d, "UPI/DR/{ref}/NETFLIX/HDFC/netflix@hdfcbank/Subscription", out=199)
            add(d, "UPI/DR/{ref}/DISNEY HOTSTAR/ICIC/hotstar@icici/Subscription", out=299)
        if d.day == 8:
            add(d, "UPI/DR/{ref}/BESCOM/SBIN/bescom@sbi/Electricity", out=rng.randint(780, 1100))
        if d.day == 12:
            add(d, "UPI/DR/{ref}/CULTFIT/YESB/cultfit@ybl/Membership", out=499)
        d += timedelta(days=1)
    big = t - timedelta(days=5)
    add(big, "UPI/DR/{ref}/MYNTRA/ICIC/myntra@icici/Shopping", out=4200)
    dup = t - timedelta(days=3)
    for _ in range(2):
        add(dup, "UPI/DR/{ref}/ZOMATO/HDFC/zomato@hdfcbank/Food", out=548)
    add(t - timedelta(days=9), "UPI/CR/{ref}/PRIYA NAIR/SBIN/priya.n@oksbi/Dinner split", inn=650)
    rows.sort(key=lambda r: r[0])

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Sample Bank — UPI account statement (dummy data)"])
    w.writerow([f"Period: {start.strftime('%d/%m/%Y')} to {t.strftime('%d/%m/%Y')}"])
    w.writerow([])
    w.writerow(["Txn Date", "Narration", "Ref No", "Withdrawal Amt", "Deposit Amt", "Balance"])
    bal = 52000.0
    for r in rows:
        bal += (float(r[4]) if r[4] else 0) - (float(r[3]) if r[3] else 0)
        w.writerow([r[0].strftime("%d/%m/%Y"), r[1], r[2], r[3], r[4], f"{bal:.2f}"])
    return buf.getvalue()
