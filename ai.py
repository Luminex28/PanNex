"""AI layer: Gemini (Google AI Studio) with a rule-based offline fallback.

Every public function returns (result, source) where source is "gemini" or "rules",
so the UI can show which engine produced the answer. If the Gemini key is missing
or a call fails, the app still works using the rule-based path.
"""
import calendar
import json
import logging
import os
import re
import time
from datetime import timedelta

import requests

import analytics
import db

log = logging.getLogger("ai")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

SYSTEM_PROMPT = (
    "You are a friendly personal budgeting assistant for an Indian user. Amounts are in rupees (₹). "
    "You give GENERAL budgeting help only: tracking, categorising, saving habits, spotting patterns. "
    "You never give investment, stock, mutual fund, crypto, tax or legal advice; if asked, say you only "
    "help with everyday budgeting and suggest a licensed professional. Use ONLY the numbers in the data "
    "provided; never invent figures. Keep answers short, concrete and encouraging. Reply in plain text: no markdown, no asterisks, no greeting."
)

KEYWORDS = {
    "Food & Dining": ["lunch", "dinner", "breakfast", "snack", "swiggy", "zomato", "cafe", "coffee", "tea",
                      "pizza", "burger", "restaurant", "canteen", "biryani", "chai", "meal", "food", "ice cream"],
    "Groceries": ["grocery", "groceries", "vegetable", "vegetables", "fruit", "fruits", "kirana", "milk",
                  "bigbasket", "blinkit", "zepto", "dmart", "supermarket"],
    "Transport": ["uber", "ola", "rapido", "auto", "metro", "bus", "cab", "taxi", "petrol", "fuel", "train",
                  "flight", "parking", "toll", "ticket to"],
    "Shopping": ["amazon", "flipkart", "myntra", "shirt", "t-shirt", "shoes", "clothes", "jeans", "dress",
                 "headphones", "gadget", "shopping", "watch", "bag"],
    "Bills & Utilities": ["bill", "recharge", "wifi", "internet", "electricity", "water", "gas", "rent",
                          "broadband", "dth", "emi", "insurance premium"],
    "Entertainment": ["movie", "netflix", "spotify", "prime", "hotstar", "game", "concert", "party",
                      "subscription", "outing", "bowling"],
    "Education": ["course", "udemy", "coursera", "book", "books", "notebook", "stationery", "tuition",
                  "exam", "fees", "class", "printout"],
    "Health": ["pharmacy", "medicine", "doctor", "gym", "clinic", "hospital", "dentist", "vitamins", "checkup"],
}


# ---------------- Guardrail ----------------
_REGULATED = re.compile(
    r"\b(invest\w*|stocks?|shares|mutual funds?|crypto\w*|bitcoin|btc|ethereum|sip|tax(?:es)?|loans?|"
    r"trading|forex|ipo|demat|etf|nifty|sensex)\b", re.I)
DECLINE = ("I can only help with everyday budgeting, not investment, tax or loan advice. "
           "For that, a licensed financial advisor is the right person.")


def is_regulated(q: str) -> bool:
    return bool(_REGULATED.search(q))


# ---------------- Gemini plumbing ----------------
def gemini_enabled() -> bool:
    return bool(os.getenv("GEMINI_API_KEY"))


_blocked_until = 0.0  # monotonic time until which Gemini is skipped after a quota (429) error


def _retry_seconds(resp):
    """Seconds Google asks us to wait (RetryInfo.retryDelay, e.g. '73713s'); default one minute."""
    try:
        for d in resp.json()["error"]["details"]:
            if str(d.get("@type", "")).endswith("RetryInfo"):
                return float(str(d["retryDelay"]).rstrip("s"))
    except Exception:
        pass
    return 60.0


def _gemini(prompt, system=SYSTEM_PROMPT, json_mode=False, timeout=8):
    global _blocked_until
    key = os.getenv("GEMINI_API_KEY")
    if not key or time.monotonic() < _blocked_until:
        return None
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3},
    }
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    try:
        for attempt in (0, 1):
            r = requests.post(GEMINI_URL.format(model=GEMINI_MODEL), json=body, timeout=timeout,
                              headers={"x-goog-api-key": key, "Content-Type": "application/json"})
            if r.status_code == 429:  # quota used up: stop calling for a while so the app stays fast
                _blocked_until = time.monotonic() + min(_retry_seconds(r), 3600)
            elif attempt == 0 and r.status_code == 503:  # busy: one quick retry before falling back
                time.sleep(1.0)
                continue
            break
        r.raise_for_status()
        text = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        return text if json_mode else re.sub(r"\*\*|__|`", "", text)  # the UI renders plain text
    except Exception as exc:  # network, quota, bad key, safety block...
        log.warning("Gemini call failed, using fallback: %s", exc)
        return None


def _json(text):
    if not text:
        return None
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


# ---------------- Categorisation ----------------
def categorize_rules(description: str) -> str:
    d = description.lower()
    for name in (c for c in db.user_categories() if c not in db.CATEGORIES):  # the user's own category named in the text wins
        if re.search(rf"\b{re.escape(name.lower())}(?:e?s)?\b", d):
            return name
    best, best_hits = "Other", 0
    for cat, words in KEYWORDS.items():
        hits = sum(1 for w in words if re.search(rf"\b{re.escape(w)}(?:e?s)?\b", d))
        if hits > best_hits:
            best, best_hits = cat, hits
    return best


def categorize(description: str):
    """Return (category, source)."""
    out = _gemini(
        f'Categorise this expense description into exactly one of: {", ".join(db.user_categories())}.\n'
        f'Description: "{description}"\nReply as JSON: {{"category": "<one of the list>"}}',
        json_mode=True,
    )
    data = _json(out)
    if data and data.get("category") in db.user_categories():
        return data["category"], "gemini"
    return categorize_rules(description), "rules"


# ---------------- Natural-language expense parsing ----------------
_AMOUNT = re.compile(r"(₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k\b)?\s*(rs\.?|rupees?|bucks|inr)?", re.I)
_CUE = re.compile(r"\b(for|of|spent|paid|pay|worth)\s*$", re.I)


def _pick_amount(t):
    """Choose the amount: explicit currency marker, else a number after 'for/of/spent', else the largest."""
    ms = list(_AMOUNT.finditer(t))
    if not ms:
        return None
    marked = [m for m in ms if m.group(1) or m.group(4)]
    cued = [m for m in ms if _CUE.search(t[:m.start()])]
    pool = marked or cued or ms
    return max(pool, key=lambda m: float(m.group(2).replace(",", "")) * (1000 if m.group(3) else 1))


def parse_rules(text: str):
    """'spent 250 on lunch yesterday' -> dict(amount, description, date)."""
    t = text.strip()
    m = _pick_amount(t)
    if not m:
        return None
    amount = float(m.group(2).replace(",", ""))
    if m.group(3):
        amount *= 1000
    if amount <= 0:
        return None
    rest = (t[:m.start()] + " " + t[m.end():]).strip()
    when = db.today()
    low = rest.lower()
    if "day before yesterday" in low:
        when -= timedelta(days=2)
        rest = re.sub(r"day before yesterday", "", rest, flags=re.I)
    elif "yesterday" in low:
        when -= timedelta(days=1)
        rest = re.sub(r"yesterday", "", rest, flags=re.I)
    rest = re.sub(r"\b(today|tonight|this morning|last night)\b", "", rest, flags=re.I)
    rest = re.sub(r"\b(i|just|have|had|spent|spend|paid|pay|bought|buy|add|log|expense|of|on|for|at|to|a|an|the|rupees?|rs)\b",
                  " ", rest, flags=re.I)
    desc = re.sub(r"\s+", " ", rest).strip(" .,-") or "Expense"
    return {"amount": amount, "description": desc.capitalize(), "date": when.isoformat()}


def _clean_item(data, text, t):
    """Validate one Gemini-produced expense dict; return a clean dict or None."""
    if not isinstance(data, dict) or isinstance(data.get("amount"), bool):
        return None
    amt = data.get("amount")
    if not isinstance(amt, (int, float)) or not 0 < amt <= 10_000_000:
        return None
    cat = data.get("category") if data.get("category") in db.user_categories() else categorize_rules(str(data.get("description", text)))
    d = str(data.get("date") or t.isoformat())
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) or d > t.isoformat():
        d = t.isoformat()
    return {"amount": float(amt), "description": str(data.get("description") or text)[:120], "category": cat, "date": d}


def parse_expense(text: str):
    """Return (dict(amount, description, category, date), source) or (None, None)."""
    t = db.today()
    out = _gemini(
        f"Today is {t.isoformat()}. Extract one expense from the user's message.\n"
        f'Message: "{text}"\n'
        f'Categories: {", ".join(db.user_categories())}\n'
        'Reply as JSON: {"amount": <number in rupees>, "description": "<short noun phrase>", '
        '"category": "<one of the categories>", "date": "YYYY-MM-DD"}. '
        'If there is no amount, reply {"amount": null}.',
        json_mode=True,
    )
    item = _clean_item(_json(out), text, t)
    if item:
        return item, "gemini"
    parsed = parse_rules(text)
    if not parsed:
        return None, None
    parsed["category"] = categorize_rules(parsed["description"] + " " + text)
    return parsed, "rules"


# ---------------- Several expenses in one message ----------------
_SPLIT = re.compile(r"\s*(?:(?<!\d),|,(?!\d)|;|&|\+|\band\b|\bthen\b|\balso\b)\s*", re.I)


def _message_date(text):
    low, t = text.lower(), db.today()
    if "day before yesterday" in low:
        return t - timedelta(days=2)
    return t - timedelta(days=1) if ("yesterday" in low or "last night" in low) else t


def parse_rules_multi(text: str):
    """'coffee 80 and lunch 200 yesterday' -> [expense, expense]. Falls back to a single expense."""
    parts, merged, carry = [p.strip() for p in _SPLIT.split(text) if p and p.strip()], [], ""
    for p in parts:
        p = f"{carry} {p}".strip()
        if re.search(r"\d", p):
            merged.append(p); carry = ""
        else:
            carry = p
    if carry and merged:
        merged[-1] += " " + carry  # trailing words such as "yesterday"
    items = []
    if len(merged) >= 2:
        when = _message_date(text).isoformat()
        for p in merged:
            r = parse_rules(p)
            if r and r["amount"] >= 5:  # tiny "amounts" are quantities ("2 shirts"), not a split
                r["date"] = when
                items.append(r)
    if len(items) < 2:
        one = parse_rules(text)
        items = [one] if one else []
    for r in items:
        r["category"] = categorize_rules(r["description"])
    return items


def parse_expenses(text: str):
    """Return (list of expenses, source). Handles 'coffee 80 and lunch 200'. Empty list if no amount."""
    t = db.today()
    out = _gemini(
        f"Today is {t.isoformat()}. Extract EVERY expense from the user's message (usually one, sometimes several).\n"
        f'Message: "{text}"\n'
        f'Categories: {", ".join(db.user_categories())}\n'
        'Reply as JSON: {"expenses": [{"amount": <number in rupees>, "description": "<short noun phrase>", '
        '"category": "<one of the categories>", "date": "YYYY-MM-DD"}]}. '
        'If there is no amount, reply {"expenses": []}. Quantities such as "2 shirts" are not amounts.',
        json_mode=True,
    )
    data = _json(out)
    raw = data.get("expenses") if isinstance(data, dict) else data if isinstance(data, list) else None
    if isinstance(raw, list):
        items = [x for x in (_clean_item(i, text, t) for i in raw[:10]) if x]
        if items:
            return items, "gemini"
    return parse_rules_multi(text), "rules"


# ---------------- Savings goals by sentence ----------------
_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m} | {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
_GOAL = re.compile(r"^\s*(?:i\s+)?(?:want to |need to |would like to |wanna |plan to |to )?(?:save|saving)\b", re.I)


def parse_goal(text: str):
    """'save 10000 by march' -> {name, target, deadline} or None. Deterministic; no model call."""
    if not _GOAL.search(text):
        return None
    m = _pick_amount(text)
    if not m:
        return None
    target = float(m.group(2).replace(",", "")) * (1000 if m.group(3) else 1)
    if target <= 0:
        return None
    t, deadline = db.today(), None
    for word in re.findall(r"[a-z]+", text.lower()):
        if word in _MONTHS:
            mo = _MONTHS[word]
            yr = t.year if mo >= t.month else t.year + 1
            deadline = f"{yr}-{mo:02d}-{calendar.monthrange(yr, mo)[1]:02d}"
            break
    else:
        n = re.search(r"in\s+(\d{1,2})\s+months?", text, re.I)
        if n:
            k = t.month - 1 + int(n.group(1)); yr, mo = t.year + k // 12, k % 12 + 1
            deadline = f"{yr}-{mo:02d}-{calendar.monthrange(yr, mo)[1]:02d}"
    purpose = re.search(r"\bfor\s+(?:a |an |my |the )?([a-z][a-z ]{1,30}?)(?:\s+by\b|\s+in\b|$)", text, re.I)
    name = purpose.group(1).strip().capitalize() if purpose else f"Save ₹{round(target):,}"
    return {"name": name[:60], "target": target, "deadline": deadline}


# ---------------- What-if ----------------
def what_if_answer(q: str):
    """Deterministic answer to 'what if I cut food by 15%?'. Returns text or None."""
    low = q.lower()
    pct_m = re.search(r"(\d{1,2}(?:\.\d+)?)\s*(?:%|percent)", low)
    if not ("what if" in low or (pct_m and re.search(r"\b(cut|reduce|trim|lower|less)\b", low))):
        return None
    s = analytics.summary()
    cat = _find_category(q) or next((c["category"] for c in s["categories"] if c["spent"] > 0), None)
    if not cat:
        return None
    r = analytics.what_if(cat, float(pct_m.group(1)) if pct_m else 10)
    tail = ("That keeps you within your ₹{b:,} budget." if r["new_projected"] <= r["budget_total"]
            else "You'd still be about ₹{o:,} over your ₹{b:,} budget.").format(b=r["budget_total"], o=r["new_projected"] - r["budget_total"])
    return (f"If you cut {cat} by {r['pct']:g}%, you'd save about ₹{r['monthly_saving']:,} a month at your current pace "
            f"(₹{r['rest_of_month_saving']:,} for the rest of this month). Projected month-end drops from "
            f"₹{r['projected']:,} to ₹{r['new_projected']:,}. {tail}")


# ---------------- Weekly check-in ----------------
_weekly_cache = {}


def weekly_summary(refresh=False):
    w = analytics.weekly()
    if not w["txn_count"]:
        return weekly_rules(w), "rules"
    key = json.dumps(w, sort_keys=True)
    if not refresh and key in _weekly_cache:
        return _weekly_cache[key]
    out = _gemini("Here is the user's spending for this week so far (₹), compared with the same days last week:\n"
                  + json.dumps(w) + "\n\nWrite a friendly 2-sentence weekly check-in with one concrete tip. "
                  "Use only these numbers. Plain text, no markdown.", timeout=20)
    result = (out, "gemini") if out else (weekly_rules(w), "rules")
    _weekly_cache.clear(); _weekly_cache[key] = result
    return result


def weekly_rules(w):
    if not w["txn_count"]:
        return "No expenses logged this week yet. Log as you spend and your check-in appears here."
    ch = w["change_vs_last_week_pct"]
    cmp_ = "" if ch is None else f", {'up' if ch > 0 else 'down'} {abs(ch)}% on the same days last week"
    big = w["biggest"]
    return (f"This week you've spent ₹{w['week_total']:,} across {w['txn_count']} expense{'' if w['txn_count'] == 1 else 's'}{cmp_}. "
            f"{w['top_category']} led at ₹{w['top_amount']:,}; your biggest single expense was {big['description']} (₹{round(big['amount']):,}).")


# ---------------- Insights & savings tips ----------------
def _compact(s):
    return {k: s[k] for k in ("month", "days_elapsed", "days_in_month", "total_spent", "budget_total",
                              "remaining", "projected", "prev_month_total", "change_vs_last_month_pct",
                              "week_total", "today_total")} | {"categories": s["categories"]}


_insight_cache = {}


def insights(refresh=False):
    s = analytics.summary()
    if not s["txn_count"]:  # nothing to analyse: skip the model call (the free tier allows very few)
        return insights_rules(s), "rules"
    data = _compact(s)
    key = json.dumps(data, sort_keys=True)
    if not refresh and key in _insight_cache:
        return _insight_cache[key]

    out = _gemini(
        "Here is the user's spending data for this month (₹):\n" + json.dumps(data) +
        "\n\nWrite 3 short spending-pattern insights and 3 personalised, practical savings tips "
        "grounded in these numbers. Reply as JSON: {\"insights\": [\"...\"], \"tips\": [\"...\"]}.",
        json_mode=True, timeout=20,
    )
    parsed = _json(out)
    if parsed and isinstance(parsed.get("insights"), list) and isinstance(parsed.get("tips"), list):
        result = ({"insights": [str(x) for x in parsed["insights"]][:4],
                   "tips": [str(x) for x in parsed["tips"]][:4]}, "gemini")
    else:
        result = (insights_rules(s), "rules")
    _insight_cache.clear()
    _insight_cache[key] = result
    return result


def insights_rules(s):
    cats = [c for c in s["categories"] if c["spent"] > 0]
    ins, tips = [], []
    if cats:
        top = cats[0]
        share = round(top["spent"] / s["total_spent"] * 100) if s["total_spent"] else 0
        ins.append(f"{top['category']} is your biggest category at ₹{top['spent']:,} ({share}% of this month's spending).")
    if s["change_vs_last_month_pct"] is not None:
        ch = s["change_vs_last_month_pct"]
        word = "up" if ch > 0 else "down"
        ins.append(f"Spending is {word} {abs(ch)}% compared with the same point last month.")
    if s["is_current"] and s["budget_total"]:
        if s["projected"] > s["budget_total"]:
            ins.append(f"At the current pace you'll reach about ₹{s['projected']:,}, "
                       f"₹{s['projected'] - s['budget_total']:,} above your ₹{s['budget_total']:,} budget.")
        else:
            ins.append(f"You're on track: projected ₹{s['projected']:,} against a ₹{s['budget_total']:,} budget.")
    over = [c for c in cats if c["status"] == "over"]
    for c in over[:2]:
        extra = c["spent"] - c["budget"]
        tips.append(f"{c['category']} is ₹{extra:,} over budget. Setting a weekly cap of about "
                    f"₹{round(c['budget'] / 4):,} can help you stay within ₹{c['budget']:,}.")
    flex = [c for c in cats if c["category"] in ("Food & Dining", "Shopping", "Entertainment")]
    if flex:
        f = max(flex, key=lambda c: c["spent"])
        tips.append(f"Trimming {f['category']} by 10% would save about ₹{round(f['spent'] * 0.1):,} this month.")
    tips.append("Log expenses the moment they happen (voice or quick add); small daily purchases add up fastest.")
    return {"insights": ins[:4], "tips": tips[:4]}


# ---------------- Conversational Q&A ----------------
def _period_total(period, category=None):
    t = db.today()
    rows = db.month_rows(analytics.month_key(t))
    if period == "today":
        lo = t
    elif period == "week":
        lo = t - timedelta(days=t.weekday())
        if lo.month != t.month:
            rows += db.month_rows(analytics.month_key(lo))
    elif period == "last_month":
        rows = db.month_rows(analytics.prev_month_key(t))
        lo = None
    else:
        lo = None
    if lo:
        rows = [r for r in rows if lo.isoformat() <= r["date"] <= t.isoformat()]
    if category:
        rows = [r for r in rows if r["category"] == category]
    return round(sum(r["amount"] for r in rows))


def _find_category(q):
    low = q.lower()
    for cat in db.user_categories():
        if cat.lower().split(" ")[0].rstrip("s") in low:
            return cat
    for cat, words in KEYWORDS.items():
        if any(re.search(rf"\b{re.escape(w)}\b", low) for w in words):
            return cat
    return None


def answer_rules(q):
    s = analytics.summary()
    low = q.lower()
    cat = _find_category(q)
    if is_regulated(q):
        return DECLINE
    period = ("today" if "today" in low else "week" if "week" in low else
              "last_month" if "last month" in low else "month")
    if any(w in low for w in ("left", "remaining", "remain")):
        if cat:
            c = next(x for x in s["categories"] if x["category"] == cat)
            return f"You have ₹{c['budget'] - c['spent']:,} left in {cat} this month (₹{c['spent']:,} of ₹{c['budget']:,} used)."
        return f"You have ₹{s['remaining']:,} left of your ₹{s['budget_total']:,} budget this month."
    if any(w in low for w in ("most", "biggest", "highest", "top")):
        top = next((c for c in s["categories"] if c["spent"] > 0), None)
        return f"Your top category this month is {top['category']} at ₹{top['spent']:,}." if top else "No spending logged yet."
    if "over budget" in low or "overspend" in low or "exceed" in low:
        over = [c for c in s["categories"] if c["status"] == "over"]
        return ("Over budget: " + "; ".join(f"{c['category']} (₹{c['spent']:,} of ₹{c['budget']:,})" for c in over) + "."
                if over else "Nothing is over budget right now.")
    if any(w in low for w in ("spent", "spend", "spending", "total", "how much")):
        total = _period_total(period, cat)
        label = {"today": "today", "week": "this week", "last_month": "last month", "month": "this month"}[period]
        return f"You've spent ₹{total:,}{' on ' + cat if cat else ''} {label}."
    if any(w in low for w in ("save", "saving", "tip", "reduce", "cut")):
        r = insights_rules(s)
        return " ".join(r["tips"][:2])
    return ("I can answer things like “how much did I spend this week?”, “how much is left in Food?”, "
            "“which category is highest?” or “how can I save more?”.")


def chat(question: str):
    if is_regulated(question):  # decline before any model call
        return DECLINE, "rules"
    calc = what_if_answer(question)  # numbers computed in code, not by the model
    if calc:
        return calc, "rules"
    s = analytics.summary()
    recent = db.list_expenses(analytics.month_key(db.today()), limit=25)
    ctx = {"summary": _compact(s),
           "recent_expenses": [{k: r[k] for k in ("date", "amount", "category", "description")} for r in recent]}
    out = _gemini(
        "User spending data (₹):\n" + json.dumps(ctx) + f'\n\nUser question: "{question}"\n'
        "Answer in at most 3 short sentences, using only this data. If the data can't answer it, say so.",
        timeout=20,
    )
    if out:
        return out, "gemini"
    return answer_rules(question), "rules"
