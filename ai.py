"""AI layer: Gemini (Google AI Studio) with a rule-based offline fallback.

Every public function returns (result, source) where source is "gemini" or "rules",
so the UI can show which engine produced the answer. If the Gemini key is missing
or a call fails, the app still works using the rule-based path.
"""
import base64
import calendar
import math
import json
import logging
import os
import re
import time
from datetime import date, timedelta

import requests

import analytics
import db
from money import inr as _inr

log = logging.getLogger("ai")
# Flash-Lite answers in about 2 s; full Flash took about 30 s for a one-word reply (Dec 2026), which is longer
# than any page should wait. If the first model is busy, gone or slow, the backup is tried once.
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_BACKUP = os.getenv("GEMINI_BACKUP_MODEL", "gemini-3.1-flash-lite")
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
                      "pizza", "burger", "restaurant", "canteen", "biryani", "chai", "meal", "food", "ice cream",
                      "chaayos", "starbucks", "dominos", "mcdonald", "kfc", "eatsure", "haldiram"],
    "Groceries": ["grocery", "groceries", "vegetable", "vegetables", "fruit", "fruits", "kirana", "milk",
                  "bigbasket", "blinkit", "zepto", "dmart", "supermarket", "instamart", "jiomart", "more retail"],
    "Transport": ["uber", "ola", "rapido", "auto", "metro", "bus", "cab", "taxi", "petrol", "fuel", "train",
                  "flight", "parking", "toll", "ticket to", "irctc", "redbus", "indigo", "fastag", "dmrc", "namma yatri"],
    "Shopping": ["amazon", "flipkart", "myntra", "shirt", "t-shirt", "shoes", "clothes", "jeans", "dress",
                 "headphones", "gadget", "shopping", "watch", "bag", "ajio", "nykaa", "meesho", "croma", "sneakers"],
    "Bills & Utilities": ["bill", "recharge", "wifi", "internet", "electricity", "water", "gas", "rent",
                          "broadband", "dth", "emi", "insurance premium", "airtel", "jio", "bescom", "tata power", "adani electricity",
                          "act fibernet", "postpaid", "prepaid"],
    "Entertainment": ["movie", "netflix", "spotify", "prime", "hotstar", "game", "concert", "party",
                      "subscription", "outing", "bowling", "bookmyshow", "pvr", "inox", "jiocinema", "youtube premium", "sonyliv"],
    "Education": ["course", "udemy", "coursera", "book", "books", "notebook", "stationery", "tuition",
                  "exam", "fees", "class", "printout", "unacademy", "byjus"],
    "Health": ["pharmacy", "medicine", "doctor", "gym", "clinic", "hospital", "dentist", "vitamins", "checkup",
               "cultfit", "cult.fit", "apollo", "medplus", "netmeds", "1mg", "practo"],
}


# ---------------- Guardrail + financial literacy ----------------
# Concepts are explained (what is an emergency fund, how compound interest works, credit scores, safe UPI use),
# but personalised recommendations ("which stock should I buy", "how should I invest my salary") are declined.
_REGULATED = re.compile(
    r"\b(invest\w*|stocks?|shares|mutual funds?|crypto\w*|bitcoin|btc|ethereum|sip|tax(?:es)?|loans?|"
    r"trading|forex|ipo|demat|etf|nifty|sensex|portfolio|fixed deposits?|fds?|ppf|nps|elss|gold|insurance|"
    r"credit cards?|personal loan|home loan|returns?)\b", re.I)
_PERSONAL = re.compile(
    r"\b(should i|shall i|do i|can i|could i|would you|will (?:it|the|this)|help me|for me|i have|i've got|i earn|"
    r"my (?:money|savings|salary|income|portfolio|bonus|\d)|which (?:\w+ )?(?:stocks?|shares?|funds?|coins?|crypto|"
    r"policy|policies|scheme|bank|card|plan|sip|ipo|etf)|best (?:\w+ )?(?:stocks?|shares?|funds?|sip|crypto|coins?|"
    r"policy|card|plan|bank|investments?|returns?|time to)|recommend|suggest|tips?|buy|sell|hold|target price|"
    r"good time|right time|good (?:stock|fund|investment)|where (?:should|can|do) i (?:put|invest|park)|how much (?:should|to) invest)\b",
    re.I)
_CONCEPT = re.compile(
    r"^\s*(?:(?:can you |please |pls )?(?:explain|define|describe)|what(?:'s| is| are| does| do)|whats|"
    r"how (?:does|do|is|are)|how to (?:use|stay|keep|spot|avoid|build|improve|read|check|calculate)|how can i (?:stay|keep|spot|avoid|build|improve|protect)|"
    r"why (?:is|are|do|does|should)|meaning of|difference between|tell me about|teach me|is it safe|is upi|eli5)\b", re.I)
_LITERACY_TOPICS = re.compile(
    r"\b(emergency fund|compound(?:ing)? interest|compounding|credit score|cibil|credit report|upi|phishing|scam|fraud|"
    r"inflation|interest rate|simple interest|emi|budget(?:ing)? rule|50/30/20|net worth|diversif\w*|liquidity|"
    r"savings account|rule of 72|kyc|otp|vpa|collect request|qr code|financial literacy)\b", re.I)

DECLINE = ("I can explain how money things work, but I can't recommend what you personally should invest in, buy or borrow. "
           "This app does not give investment, tax or loan advice; for that, a licensed financial advisor is the right person. "
           "Try asking “what is a SIP?” or “how does compound interest work?”.")
DISCLAIMER = "Educational information only, not personalised financial advice."

LITERACY_PROMPT = (
    "You are a patient financial-literacy teacher for young adults in India. Explain the concept in plain language "
    "in at most 5 short sentences, with one simple rupee (₹) example where it helps. Be neutral and factual. "
    "Do NOT recommend specific stocks, funds, coins, banks, cards, policies or products, and do NOT tell the user what "
    "they personally should do with their money. Reply in plain text: no markdown, no asterisks, no greeting, no disclaimer "
    "(the app adds one).")

GLOSSARY = {  # offline answers for the most common questions (used without a Gemini key)
    "emergency fund": ("An emergency fund is money kept aside only for surprises such as a job loss, a medical bill or an urgent repair. "
                       "The usual aim is 3 to 6 months of essential expenses, kept somewhere safe and easy to withdraw, like a savings account. "
                       "Example: if your essentials cost ₹20,000 a month, a 3-month fund is ₹60,000. Build it bit by bit, even ₹1,000 a month helps."),
    "compound": ("Compound interest means you earn interest on your interest, not just on the money you put in. "
                 "Example: ₹10,000 growing at 8% a year becomes ₹10,800 after one year, then ₹11,664 after two, because the second year's "
                 "interest is on ₹10,800. Over 10 years it is about ₹21,600. Time matters most, so starting early makes a big difference. "
                 "The rule of 72 is a quick check: 72 ÷ the yearly rate ≈ years to double (72 ÷ 8 = 9 years)."),
    "rule of 72": ("The rule of 72 is a quick way to estimate how long money takes to double: divide 72 by the yearly growth rate. "
                   "At 6% it takes about 12 years; at 9% about 8 years. It works the other way for inflation too: at 6% inflation, prices double in about 12 years."),
    "credit score": ("A credit score (in India often the CIBIL score, from 300 to 900) shows lenders how reliably you repay borrowed money. "
                     "Above about 750 is generally seen as good. It goes up when you pay credit card bills and EMIs on time and keep card use well below the limit "
                     "(under about 30%). Late payments, many loan applications close together and maxed-out cards bring it down. "
                     "You can check it free once a year from the credit bureaus."),
    "cibil": None,
    "upi": ("Safe UPI use in a few rules: your UPI PIN is only for SENDING money, never for receiving it, so anyone asking for your PIN "
            "to 'send you money' is a scam. Check the payee name before you pay, never approve a 'collect request' you weren't expecting, "
            "never share OTPs, and don't scan QR codes from strangers to receive money. If something goes wrong, report it in the app and call 1930 "
            "(the national cyber-fraud helpline) as soon as possible."),
    "inflation": ("Inflation is prices rising over time, so the same ₹100 buys less next year. At 6% inflation, something that costs ₹1,000 today "
                  "costs about ₹1,060 in a year. It's why money left idle slowly loses value, and why savings goals should allow for rising prices."),
    "emi": ("An EMI (equated monthly instalment) is the fixed amount you pay each month to repay a loan, covering both interest and principal. "
            "Early EMIs are mostly interest. A common guide is to keep all EMIs under about 30 to 40% of take-home pay. "
            "'No-cost EMI' offers often hide the interest in the price or in processing fees, so compare the total you pay."),
    "sip": ("A SIP (systematic investment plan) is a way of investing a fixed amount regularly, for example ₹1,000 every month, into a mutual fund. "
            "Because you buy every month, you buy more units when prices are low and fewer when they are high, which smooths out timing. "
            "Its value can go down as well as up. Which fund suits someone depends on their goals and risk, which is a question for a licensed advisor."),
    "mutual fund": ("A mutual fund pools money from many people and a professional manager invests it in shares, bonds or both. "
                    "You own units, whose value (the NAV) rises and falls with the investments. Funds charge a yearly fee called the expense ratio. "
                    "Equity funds can grow more but swing more; debt funds are usually steadier. Returns are not guaranteed."),
    "stock": ("A share (stock) is a small piece of ownership in a company. Its price moves with how the company does and with market mood, "
              "so it can rise or fall a lot in the short term. Spreading money across many companies (diversification) lowers the risk of one going badly."),
    "budget rule": ("The 50/30/20 rule is a simple starting budget: about 50% of take-home pay for needs (rent, groceries, bills), 30% for wants "
                    "(eating out, shopping, entertainment) and 20% for savings. PanNex's Insights page shows your own needs-vs-wants split."),
    "50/30/20": None,
    "interest": ("Interest is the price of money: you earn it when you save (a savings account or FD pays you) and you pay it when you borrow. "
                 "Simple interest is paid only on the original amount; compound interest is paid on the growing total, so it adds up faster."),
    "fixed deposit": ("A fixed deposit (FD) locks your money with a bank for a set time at a fixed interest rate. Returns are predictable, "
                      "but withdrawing early usually costs a penalty. Bank deposits are insured up to ₹5 lakh per bank by DICGC."),
    "insurance": ("Insurance protects you from big costs you couldn't cover yourself: health insurance for hospital bills, term insurance to "
                  "support dependants. You pay a premium; the insurer pays when a covered event happens. It's protection, not an investment."),
    "tax": ("Income tax in India is charged on income above a basic exemption limit, in slabs: higher slices of income are taxed at higher rates. "
            "There are two regimes (old, with deductions; new, with lower rates and fewer deductions). For your own situation, a tax professional can help."),
    "diversif": ("Diversification means not putting all your eggs in one basket: spreading money across different kinds of savings and investments "
                 "so one going badly doesn't sink everything."),
    "net worth": ("Net worth is everything you own (savings, investments, property) minus everything you owe (loans, card balances). "
                  "Tracking it once or twice a year shows whether you're moving forward."),
}
GLOSSARY["cibil"] = GLOSSARY["credit score"]
GLOSSARY["50/30/20"] = GLOSSARY["budget rule"]
_GLOSSARY_ORDER = ["emergency fund", "rule of 72", "compound", "credit score", "cibil", "upi", "inflation", "emi", "sip",
                   "mutual fund", "fixed deposit", "insurance", "50/30/20", "budget rule", "net worth", "diversif", "stock",
                   "tax", "interest"]


def classify_question(q: str, learn_mode=False) -> str:
    """'decline' (personalised regulated advice), 'learn' (explain a concept) or 'budget' (the user's own data)."""
    regulated = bool(_REGULATED.search(q))
    personal = bool(_PERSONAL.search(q))
    concept = bool(_CONCEPT.search(q))
    if regulated and personal:
        return "decline"
    if regulated:
        return "learn" if (concept or learn_mode) else "decline"
    if learn_mode or (_LITERACY_TOPICS.search(q) and concept):
        return "learn"
    return "budget"


def is_regulated(q: str) -> bool:
    """True when the question asks for personalised investment, tax or loan advice (declined)."""
    return classify_question(q) == "decline"


def explain_rules(q: str):
    low = q.lower()
    for k in _GLOSSARY_ORDER:
        if k in low or (k == "stock" and "share" in low):
            return GLOSSARY[k]
    return ("I can explain money basics in plain language: emergency funds, compound interest, credit scores, safe UPI use, inflation, "
            "EMIs, SIPs and mutual funds, fixed deposits, insurance and the 50/30/20 budget rule. Ask “what is …?” about any of them.")


def explain(q: str):
    """Financial-literacy answer: (text with disclaimer, source)."""
    out = _gemini(f'Question: "{q}"', system=LITERACY_PROMPT, timeout=20)
    if out:
        return f"{out}\n\n{DISCLAIMER}", "gemini"
    return f"{explain_rules(q)}\n\n{DISCLAIMER}", "rules"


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


def _gemini(prompt, system=SYSTEM_PROMPT, json_mode=False, timeout=8, parts=None):
    """One generateContent call. `parts` lets callers send files (PDF, images) as inline data alongside text."""
    global _blocked_until
    key = os.getenv("GEMINI_API_KEY")
    if not key or time.monotonic() < _blocked_until:
        return None
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": parts or [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3},
    }
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    timeout = max(timeout, 12)
    models = [GEMINI_MODEL] + ([GEMINI_BACKUP] if GEMINI_BACKUP and GEMINI_BACKUP != GEMINI_MODEL else [])
    try:
        r = None
        for i, model in enumerate(models):
            last = i == len(models) - 1
            try:
                r = requests.post(GEMINI_URL.format(model=model), json=body, timeout=timeout,
                                  headers={"x-goog-api-key": key, "Content-Type": "application/json"})
            except requests.Timeout:
                if last:
                    raise
                log.warning("Gemini %s timed out, trying %s", model, models[i + 1])
                continue
            if r.status_code == 429:  # quota used up: stop calling for a while so the app stays fast
                _blocked_until = time.monotonic() + min(_retry_seconds(r), 3600)
                break
            if r.status_code in (404, 500, 503) and not last:  # retired, broken or busy: try the backup model
                log.warning("Gemini %s returned %s, trying %s", model, r.status_code, models[i + 1])
                continue
            break
        r.raise_for_status()
        # Gemini can split one answer across several parts; keep all of them (but not thought summaries).
        parts_out = r.json()["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts_out if not p.get("thought")).strip()
        if not text:
            raise ValueError("empty reply")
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
    name = purpose.group(1).strip().capitalize() if purpose else f"Save ₹{_inr(round(target))}"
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
    tail = (f"That keeps you within your ₹{_inr(r['budget_total'])} budget." if r["new_projected"] <= r["budget_total"]
            else f"You'd still be about ₹{_inr(r['new_projected'] - r['budget_total'])} over your ₹{_inr(r['budget_total'])} budget.")
    return (f"If you cut {cat} by {r['pct']:g}%, you'd save about ₹{_inr(r['monthly_saving'])} a month at your current pace "
            f"(₹{_inr(r['rest_of_month_saving'])} for the rest of this month). Projected month-end drops from "
            f"₹{_inr(r['projected'])} to ₹{_inr(r['new_projected'])}. {tail}")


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
    d = w.get("diff_vs_last_week", 0)
    if ch is not None:
        cmp_ = f", {'up' if ch > 0 else 'down'} {abs(ch)}% on the same days last week"
    elif w["prev_week_total"] and d:
        cmp_ = f", ₹{_inr(abs(d))} {'more' if d > 0 else 'less'} than the same days last week"
    else:
        cmp_ = ""
    big = w["biggest"]
    return (f"This week you've spent ₹{_inr(w['week_total'])} across {w['txn_count']} expense{'' if w['txn_count'] == 1 else 's'}{cmp_}. "
            f"{w['top_category']} led at ₹{_inr(w['top_amount'])}; your biggest single expense was {big['description']} (₹{_inr(round(big['amount']))}).")


# ---------------- Insights & savings tips ----------------
def _compact(s):
    if s["is_current"] and s["days_elapsed"] < 7:   # too early to project: don't give the model a number to repeat
        s = {**s, "projected": None, "remaining": s["remaining"]}
    return {k: s[k] for k in ("month", "days_elapsed", "days_in_month", "total_spent", "budget_total",
                              "remaining", "projected", "prev_month_total", "change_vs_last_month_pct",
                              "week_total", "today_total", "cap", "fixed_spent", "fixed_due", "variable_spent")} | {
        "categories": s["categories"],
        "note": "fixed_* are rent, bills and other fixed costs: counted once a month, never projected from the daily pace"}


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
        ins.append(f"{top['category']} is your biggest category at ₹{_inr(top['spent'])} ({share}% of this month's spending).")
    if s["change_vs_last_month_pct"] is not None:
        ch = s["change_vs_last_month_pct"]
        word = "up" if ch > 0 else "down"
        ins.append(f"Spending is {word} {abs(ch)}% compared with the same point last month.")
    if s["is_current"] and s["budget_total"] and s["days_elapsed"] < 7:
        ins.append(f"₹{_inr(s['total_spent'])} spent in the first {s['days_elapsed']} day{'s' if s['days_elapsed'] > 1 else ''}; "
                   "a month-end projection appears after the first week.")
    elif s["is_current"] and s["budget_total"]:
        if s["projected"] > s["budget_total"]:
            ins.append(f"At the current pace you'll reach about ₹{_inr(s['projected'])}, "
                       f"₹{_inr(s['projected'] - s['budget_total'])} above your ₹{_inr(s['budget_total'])} budget.")
        else:
            ins.append(f"You're on track: projected ₹{_inr(s['projected'])} against a ₹{_inr(s['budget_total'])} budget.")
    over = [c for c in cats if c["status"] == "over"]
    for c in over[:2]:
        extra = c["spent"] - c["budget"]
        tips.append(f"{c['category']} is ₹{_inr(extra)} over budget. Setting a weekly cap of about "
                    f"₹{_inr(round(c['budget'] / 4))} can help you stay within ₹{_inr(c['budget'])}.")
    flex = [c for c in cats if analytics.need_or_want(c["category"]) == "want"]
    if flex:
        f = max(flex, key=lambda c: c["spent"])
        tips.append(f"Trimming {f['category']} by 10% would save about ₹{_inr(round(f['spent'] * 0.1))} this month.")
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
    if "goal" in low:
        goals = db.list_goals()
        if not goals:
            return "You have no savings goals yet. Add one on the Plan page, or type “save 10000 by March” on the Add page."
        parts = [f"{g['name']}: ₹{_inr(round(g['saved']))} of ₹{_inr(round(g['target']))}"
                 + (f" by {date.fromisoformat(g['deadline']).strftime('%-d %b %Y')}" if g.get("deadline") else "") for g in goals]
        return ("Your savings goal" + ("s are " if len(goals) > 1 else " is ") + "; ".join(parts) + ".")
    if any(w in low for w in ("my savings", "saved", "savings this month", "how much will i save", "how much am i saving")):
        income = db.get_income()
        if not income:
            return "Add your monthly income on the Plan page and I can work out your savings."
        v = analytics.savings(income)
        return (f"At month end you should have about ₹{_inr(abs(v['this_month']))} {'left over' if v['this_month'] >= 0 else 'more spent than earned'} "
                f"({v['rate']}% of your ₹{_inr(round(income))} income). Your plan sets aside ₹{_inr(v['allocation']['planned'])} a month.")
    if any(w in low for w in ("left", "remaining", "remain")):
        if cat:
            c = next(x for x in s["categories"] if x["category"] == cat)
            return f"You have ₹{_inr(c['budget'] - c['spent'])} left in {cat} this month (₹{_inr(c['spent'])} of ₹{_inr(c['budget'])} used)."
        return f"You have ₹{_inr(s['remaining'])} left of your ₹{_inr(s['budget_total'])} budget this month."
    if any(w in low for w in ("most", "biggest", "highest", "top")):
        top = next((c for c in s["categories"] if c["spent"] > 0), None)
        return f"Your top category this month is {top['category']} at ₹{_inr(top['spent'])}." if top else "No spending logged yet."
    if "over budget" in low or "overspend" in low or "exceed" in low:
        over = [c for c in s["categories"] if c["status"] == "over"]
        return ("Over budget: " + "; ".join(f"{c['category']} (₹{_inr(c['spent'])} of ₹{_inr(c['budget'])})" for c in over) + "."
                if over else "Nothing is over budget right now.")
    if any(w in low for w in ("spent", "spend", "spending", "total", "how much")):
        total = _period_total(period, cat)
        label = {"today": "today", "week": "this week", "last_month": "last month", "month": "this month"}[period]
        return f"You've spent ₹{_inr(total)}{' on ' + cat if cat else ''} {label}."
    if any(w in low for w in ("save", "saving", "tip", "reduce", "cut")):
        r = insights_rules(s)
        return " ".join(r["tips"][:2])
    return ("I can answer things like “how much did I spend this week?”, “how much is left in Food?”, "
            "“which category is highest?” or “how can I save more?”.")


def chat(question: str, mode="auto"):
    """Returns (answer, source, kind) where kind is 'budget', 'learn' or 'declined'."""
    kind = classify_question(question, learn_mode=(mode == "learn"))
    if kind == "decline":  # decline before any model call
        return DECLINE, "rules", "declined"
    if kind == "learn":
        return (*explain(question), "learn")
    return (*_budget_chat(question), "budget")


def _budget_chat(question: str):
    calc = what_if_answer(question)  # numbers computed in code, not by the model
    if calc:
        return calc, "rules"
    s = analytics.summary()
    recent = db.list_expenses(analytics.month_key(db.today()), limit=25)
    income = db.get_income()
    sv = analytics.savings(income)
    ctx = {"summary": _compact(s),
           "monthly_income": income, "spending_cap": s["cap"] or None,
           "savings": {k: sv.get(k) for k in ("this_month", "rate", "target", "last_month", "average")} if income else None,
           "savings_goals": [{"name": g["name"], "target": round(g["target"]), "saved": round(g["saved"]),
                              "deadline": g.get("deadline")} for g in db.list_goals()],
           "savings_shares_per_month": sv["allocation"],
           "recent_expenses": [{k: r[k] for k in ("date", "amount", "category", "description")} for r in recent]}
    out = _gemini(
        "User spending data (₹):\n" + json.dumps(ctx) + f'\n\nUser question: "{question}"\n'
        "Answer in at most 3 short sentences, using only this data. If the data can't answer it, say so.",
        timeout=20,
    )
    if out:
        return out, "gemini"
    return answer_rules(question), "rules"


# ---------------- Suggested budget ----------------
def _up100(x):
    return int(math.ceil(x / 100.0) * 100) if x > 0 else 0


# Share of each half that a typical student or young earner spends per category (weights, normalised below).
_NEED_WEIGHTS = {"Bills & Utilities": 40, "Groceries": 25, "Transport": 15, "Education": 10, "Health": 10}
_WANT_WEIGHTS = {"Food & Dining": 40, "Shopping": 25, "Entertainment": 20, "Other": 15}
NEEDS_SHARE, WANTS_SHARE = 0.50, 0.30  # the remaining 20% is savings


def split_income(income, needs_share=None, wants_share=None, limits=None):
    """Divide a monthly income into a limit per category with the 50/30/20 guide: 50% needs, 30% wants, 20% savings.
    Custom categories get a small share of their half. Limits round down to ₹100 so the total never exceeds the plan.
    `needs_share`/`wants_share` (0..1) replace 50/30 when the user drags the plan; `limits` ({category: ₹}) replaces
    individual category limits the user typed, and the totals follow from them."""
    income = float(income or 0)
    if income <= 0:
        return None
    needs_share = NEEDS_SHARE if needs_share is None else needs_share
    wants_share = WANTS_SHARE if wants_share is None else wants_share
    groups = {"need": {}, "want": {}}
    for c in db.user_categories():
        kind = analytics.need_or_want(c)
        weights = _NEED_WEIGHTS if kind == "need" else _WANT_WEIGHTS
        groups[kind][c] = weights.get(c, 8)
    rows = []
    for kind, share in (("need", needs_share), ("want", wants_share)):
        pot, total_w = income * share, sum(groups[kind].values())
        for c, w in groups[kind].items():
            limit = int(pot * w / total_w // 100 * 100)
            if limits and c in limits:
                limit = int(limits[c])
            rows.append({"category": c, "kind": kind, "limit": limit, "pct": round(limit / income * 100, 1)})
    needs = sum(r["limit"] for r in rows if r["kind"] == "need")
    wants = sum(r["limit"] for r in rows if r["kind"] == "want")
    return {"income": round(income), "needs": needs, "wants": wants, "savings": round(income - needs - wants),
            "needs_pct": round(needs_share * 100), "wants_pct": round(wants_share * 100), "categories": rows}


def budget_baseline(income=None):
    """Deterministic proposal from up to 3 months of history: needs kept at their average (+5% headroom),
    wants trimmed 10%, and if income is known, wants trimmed further so about 20% of income is saved."""
    hist = analytics.monthly_history(3)
    avgs = analytics.category_averages(hist)
    cats = db.user_categories()
    out = {}
    for c in cats:
        avg = avgs.get(c, 0)
        kind = analytics.need_or_want(c)
        limit = _up100(avg * (1.05 if kind == "need" else 0.9))
        out[c] = {"limit": limit, "avg": round(avg), "kind": kind}
    total = sum(v["limit"] for v in out.values())
    if income and total > income * 0.8:  # aim to keep 20% of income
        wants = {c: v for c, v in out.items() if v["kind"] == "want" and v["limit"]}
        excess = total - income * 0.8
        wants_total = sum(v["limit"] for v in wants.values())
        if wants_total:
            cut_share = min(excess / wants_total, 0.4)  # never cut a want by more than 40% in one go
            for c, v in wants.items():
                v["limit"] = _up100(v["limit"] * (1 - cut_share))
    for c, v in out.items():
        v["change_pct"] = round((v["limit"] - v["avg"]) / v["avg"] * 100) if v["avg"] else None
    return out, hist


def _baseline_reason(c, v, months):
    span = "month" if months == 1 else f"{months} months"
    if not v["avg"]:
        return f"No {c} spending in the last {span}, so no limit is needed. Add one if you expect a cost."
    if v["kind"] == "need":
        return (f"A need. You averaged ₹{_inr(v['avg'])} over the last {span}; ₹{_inr(v['limit'])} covers that with a little headroom "
                "so a normal month doesn't trigger alerts.")
    cut = -v["change_pct"] if v["change_pct"] is not None else 0
    return (f"A want. You averaged ₹{_inr(v['avg'])} over the last {span}; ₹{_inr(v['limit'])} is about {cut}% less, "
            f"which frees about ₹{_inr(max(v['avg'] - v['limit'], 0))} a month without cutting it out.")


def suggest_budget(income=None):
    """Returns ({"categories": [...], "total", "income", "savings", "savings_pct", "summary", "months"}, source)."""
    base, hist = budget_baseline(income)
    months = len(hist)
    if not months:  # nothing logged yet: divide the income instead of reading history
        split = split_income(income)
        if not split:
            return None, None
        cats = [{"category": r["category"], "kind": r["kind"], "limit": r["limit"], "avg": 0, "change_pct": None,
                 "reason": (f"A {r['kind']}: about {round(r['pct'])}% of your income, from the "
                            f"{'50% for needs' if r['kind'] == 'need' else '30% for wants'} in the 50/30/20 guide.")}
                for r in split["categories"]]
        total = split["needs"] + split["wants"]
        return {"categories": cats, "total": total, "avg_total": 0, "income": split["income"], "months": [],
                "savings": split["savings"], "savings_pct": round(split["savings"] / split["income"] * 100),
                "summary": (f"No spending history yet, so this divides your ₹{_inr(split['income'])} income with the 50/30/20 guide: "
                            f"₹{_inr(split['needs'])} for needs, ₹{_inr(split['wants'])} for wants and ₹{_inr(split['savings'])} to save. "
                            "Once you log a few weeks, suggestions will use your real spending.")}, "rules"
    rows = {c: {**v, "reason": _baseline_reason(c, v, months)} for c, v in base.items()}
    source = "rules"
    summary = None
    ctx = {"monthly_income": income, "history": hist,
           "draft_limits": {c: {"limit": v["limit"], "average": v["avg"], "type": v["kind"]} for c, v in base.items()}}
    data = _json(_gemini(
        "Propose a monthly budget per category for this user from their spending history (₹). A draft computed by the app is "
        "included: you may adjust a limit by up to 25% of the draft if you have a good reason from the data. Needs should cover "
        "the usual spend; wants can be trimmed. " + ("Keep the total at or below 80% of income so about 20% is saved. " if income else "")
        + "Explain each limit in one plain sentence that cites the user's average.\n" + json.dumps(ctx)
        + '\n\nReply as JSON: {"limits": {"<category>": {"limit": <number>, "reason": "<one sentence>"}}, '
          '"summary": "<two sentences on the overall plan>"}',
        json_mode=True, timeout=25))
    if isinstance(data, dict) and isinstance(data.get("limits"), dict):
        ok, proposed = True, {}
        for c, v in base.items():
            g = data["limits"].get(c)
            if not isinstance(g, dict) or isinstance(g.get("limit"), bool) or not isinstance(g.get("limit"), (int, float)):
                ok = False
                break
            lo, hi = v["limit"] * 0.75 - 100, v["limit"] * 1.25 + 100
            if not lo <= g["limit"] <= hi:
                ok = False
                break
            proposed[c] = (_up100(g["limit"]), str(g.get("reason") or rows[c]["reason"])[:300])
        if ok and (not income or sum(l for l, _ in proposed.values()) <= income):
            for c, (limit, reason) in proposed.items():
                avg = rows[c]["avg"]
                rows[c].update(limit=limit, reason=reason,
                               change_pct=round((limit - avg) / avg * 100) if avg else None)
            summary, source = str(data.get("summary") or "")[:400] or None, "gemini"
    total = sum(v["limit"] for v in rows.values())
    avg_total = sum(v["avg"] for v in rows.values())
    res = {"categories": [{"category": c, **v} for c, v in rows.items()], "total": total, "avg_total": avg_total,
           "income": income, "months": [h["month"] for h in hist],
           "savings": round(income - total) if income else None,
           "savings_pct": round((income - total) / income * 100) if income else None}
    if not summary:
        summary = (f"Based on {'last month' if months == 1 else f'the last {months} months'} (about ₹{_inr(avg_total)} spent a month), this plan sets ₹{_inr(total)} "
                   "a month in total, covering your needs and trimming wants.")
        if income:
            summary += (f" With ₹{_inr(round(income))} income that leaves about ₹{_inr(res['savings'])} ({res['savings_pct']}%) to save."
                        if res["savings"] >= 0 else f" That is still ₹{_inr(-res['savings'])} more than your income, so wants need a deeper cut.")
        else:
            summary += " Add your monthly income to aim for a 20% savings rate."
    res["summary"] = summary
    return res, source


# ---------------- Savings plan toward a goal ----------------
_CUT_CAP = {"Shopping": 0.4, "Entertainment": 0.4, "Food & Dining": 0.3}


def savings_plan(goal, income=None):
    """How to reach a goal: monthly amount needed and which (up to three) want categories to cut, by how much.
    Numbers are computed here; Gemini only writes the friendly paragraph. Returns (plan, source)."""
    t = db.today()
    remaining = max(goal["target"] - goal["saved"], 0)
    if goal.get("deadline"):  # same arithmetic as the goal card (days / 30.4), so the numbers match
        dl = date.fromisoformat(goal["deadline"])
        months_left = max((dl - t).days / 30.4, 1)
    else:
        dl, months_left = None, 6
    needed = round(remaining / months_left) if remaining else 0
    months_left = max(round(months_left), 1)
    hist = analytics.monthly_history(3)
    avgs = analytics.category_averages(hist)
    avg_spend = sum(avgs.values())
    free = round(income - avg_spend) if income else None
    gap = needed if free is None else max(needed - max(free, 0), 0)
    # Cut from the biggest wants first, up to a sensible cap each; always suggest a buffer if there is no gap
    target_cut = gap if gap else round(needed * 0.5)
    wants = sorted(((c, a) for c, a in avgs.items() if analytics.need_or_want(c) == "want" and a >= 300), key=lambda x: -x[1])[:3]
    cuts, left = [], target_cut
    capacity = sum(a * _CUT_CAP.get(c, 0.3) for c, a in wants)
    for c, a in wants:
        if left <= 0:
            break
        share = a * _CUT_CAP.get(c, 0.3) / capacity if capacity else 0
        amt = min(_up100(target_cut * share) if target_cut else 0, int(a * _CUT_CAP.get(c, 0.3) // 100 * 100))
        if amt <= 0:
            continue
        cuts.append({"category": c, "avg": round(a), "cut": amt, "new_limit": _up100(a - amt), "pct": round(amt / a * 100)})
        left -= amt
    covered = sum(x["cut"] for x in cuts)
    short = max(gap - covered, 0)
    when = dl.strftime("%B %Y") if dl else f"in {months_left} months"
    plan = {"goal": goal["name"], "target": round(goal["target"]), "saved": round(goal["saved"]), "remaining": round(remaining),
            "deadline": goal.get("deadline"), "months_left": months_left, "monthly_needed": needed, "income": income,
            "avg_spend": round(avg_spend), "free_cash": free, "gap": round(gap), "cuts": cuts, "covered": covered, "short": round(short)}
    if not remaining:
        plan["text"] = f"You've already reached {goal['name']}. Nice work!"
        return plan, "rules"
    purpose = "" if goal["name"].lower().startswith("save") else f" for {goal['name']}"
    lines = [f"To save ₹{_inr(round(remaining))}{purpose} by {when}, put aside about ₹{_inr(needed)} a month."]
    if free is not None and free >= needed:
        lines.append(f"You usually have about ₹{_inr(free)} left after spending, so this fits already: move ₹{_inr(needed)} to savings on payday, before you spend.")
    if cuts:
        lines.append(("To make room, " if gap else "For a safety margin, ") + "cut "
                     + ", ".join(f"{x['category']} by ₹{_inr(x['cut'])} a month (₹{_inr(x['avg'])} → ₹{_inr(x['new_limit'])})" for x in cuts) + ".")
    if short:
        lines.append(f"Even with these cuts you'd be about ₹{_inr(round(short))} a month short: consider a later date or a smaller target.")
    plan["text"] = " ".join(lines)
    out = _gemini("Rewrite this savings plan as a friendly, motivating 3-4 sentence message. Keep EVERY number exactly as given and "
                  "do not add new numbers or investment advice.\n" + json.dumps({k: plan[k] for k in plan if k != "text"}) +
                  "\nPlan: " + plan["text"], timeout=15)
    if out and all(f"{x['cut']:,}" in out for x in cuts) and f"{needed:,}" in out:
        plan["text"] = out
        return plan, "gemini"
    return plan, "rules"


# ---------------- Voice (recorded audio) ----------------
AUDIO_TYPES = {"audio/webm", "audio/ogg", "audio/wav", "audio/mp4", "audio/mpeg", "audio/aac", "audio/flac"}


def transcribe(audio: bytes, mime: str):
    """Speech to text with Gemini, for browsers and the desktop app where built-in speech recognition is missing.
    Returns the transcript, or None when Gemini is unavailable or heard nothing."""
    mime = (mime or "").split(";")[0].strip().lower()
    if mime not in AUDIO_TYPES or not audio:
        return None
    parts = [{"inline_data": {"mime_type": mime, "data": base64.b64encode(audio).decode()}},
             {"text": "Transcribe this short voice note exactly as spoken (Indian English, amounts may be in rupees). "
                      "Reply with the transcript only. If you cannot clearly hear human words (silence, noise, music, "
                      "a tone), reply exactly NO_SPEECH. Never guess or invent words."}]
    out = _gemini("", system="You are a careful speech-to-text engine. Output only words that were actually spoken, "
                             "or NO_SPEECH.", parts=parts, timeout=20)
    out = (out or "").strip().strip('"').strip()
    return None if not out or "NO_SPEECH" in out.upper() else out
