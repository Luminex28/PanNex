"""Spending analysis: totals, budget status, alerts, projections."""
import calendar
from datetime import date, datetime, timedelta

import db
from money import inr as _inr

WARN_AT = 0.8  # alert when 80% of a category budget is used


def month_key(d: date) -> str:
    return d.strftime("%Y-%m")


def prev_month_key(d: date) -> str:
    return month_key(d.replace(day=1) - timedelta(days=1))


def forecast(rows, budgets, settings, month, days_elapsed, days_in_month, is_current, prev_rows=(), tracked_days=None):
    """Month-end spending, with fixed costs kept apart from day-to-day spending.

    Fixed costs (recurring bills, and categories marked Fixed on the Plan page) are counted once: what has
    gone out, plus recurring bills still due this month, plus the rest of a fixed category's limit. Only
    day-to-day spending is projected from the pace, so rent on the 1st no longer multiplies by 30.
    In the first week the pace says little, so day-to-day spending is assumed to follow its limits."""
    fixed_cats = set(settings.get("fixed") or [])
    is_fixed = lambda r: r.get("source") == "recurring" or r["category"] in fixed_cats
    fixed_spent = sum(r["amount"] for r in rows if is_fixed(r))
    total = sum(r["amount"] for r in rows)
    variable_spent = total - fixed_spent
    due = {}
    if is_current:
        for b in db.list_recurring():
            if b.get("active", 1) and b.get("last_applied") != month:
                due[b["category"]] = due.get(b["category"], 0) + b["amount"]
    fixed_due = sum(due.values())
    # a fixed category (say Electricity) with no bill posted yet still costs its limit this month
    spent_in = {}
    for r in rows:
        spent_in[r["category"]] = spent_in.get(r["category"], 0) + r["amount"]
    fixed_rest = sum(max(budgets.get(c, 0) - spent_in.get(c, 0) - due.get(c, 0), 0) for c in fixed_cats) if is_current else 0
    fixed_expected = fixed_spent + fixed_due + fixed_rest
    # what the limits leave for day-to-day spending once fixed costs are covered
    cap = settings.get("cap") or sum(budgets.values())
    variable_budget = max(cap - fixed_expected, 0) if cap else 0
    # an account opened partway through the month has only been recording since then (welcome flow, 1.7.0)
    days = min(days_elapsed, tracked_days) if tracked_days else days_elapsed
    if not is_current or not days_elapsed:
        variable_expected, basis = variable_spent, "actual"
    elif days < 7 and not prev_rows and variable_budget:   # new here: the plan says more than a few days of records
        variable_expected, basis = max(variable_spent, variable_budget), "plan"
    elif days >= 7:
        variable_expected, basis = variable_spent / days * days_in_month, "pace"
    elif variable_budget:
        pace = variable_spent / days * days_in_month
        variable_expected, basis = max(variable_spent, min(pace, variable_budget)), "plan"
    elif prev_rows:  # no room left in the limits: a usual month says more than two days do
        prev_var = sum(r["amount"] for r in prev_rows if not is_fixed(r))
        variable_expected, basis = max(variable_spent, prev_var), "usual"
    else:
        variable_expected, basis = variable_spent / days * days_in_month, "pace"
    return {"fixed_spent": fixed_spent, "fixed_due": fixed_due, "fixed_expected": fixed_expected,
            "variable_spent": variable_spent, "variable_expected": variable_expected, "variable_budget": variable_budget,
            "expected": fixed_expected + variable_expected, "basis": basis, "is_fixed": is_fixed}


def summary(month=None):
    t = db.today()
    month = month or month_key(t)
    y, m = map(int, month.split("-"))
    days_in_month = calendar.monthrange(y, m)[1]
    is_current = month == month_key(t)
    days_elapsed = t.day if is_current else days_in_month

    rows = db.month_rows(month)
    budgets = db.get_budgets()
    total = sum(r["amount"] for r in rows)

    spent = {c: 0.0 for c in db.user_categories()}
    for r in rows:
        spent[r["category"]] = spent.get(r["category"], 0.0) + r["amount"]

    cats = []
    for cat in sorted(spent, key=lambda c: -spent[c]):
        limit = budgets.get(cat, 0)
        pct = (spent[cat] / limit * 100) if limit else None
        status = "none" if pct is None else "over" if pct > 100 else "warn" if pct >= WARN_AT * 100 else "ok"
        cats.append({"category": cat, "spent": round(spent[cat]), "budget": round(limit),
                     "pct": None if pct is None else round(pct), "status": status})

    budget_total = sum(budgets.values())
    settings = db.get_settings()
    cap = settings["cap"] or budget_total
    prev_rows = db.month_rows(prev_month_key(date(y, m, 1)))
    tracked = None
    if is_current:   # days since the account was opened, when that was this month
        u = db.get_user(db.uid()) or {}
        try:
            opened = datetime.fromisoformat(str(u.get("created_at") or "")[:19]).date()
            first = min((date.fromisoformat(r["date"][:10]) for r in rows), default=opened)   # demo data predates the account
            opened = min(opened, first)
            tracked = (t - opened).days + 1 if opened > date(y, m, 1) else None
        except ValueError:
            tracked = None
    fc = forecast(rows, budgets, settings, month, days_elapsed, days_in_month, is_current, prev_rows, tracked)
    projected = fc["expected"]
    var_by_day = {}
    for r in rows:
        if not fc["is_fixed"](r):
            var_by_day[r["date"]] = var_by_day.get(r["date"], 0) + r["amount"]
    by_day = {}
    for r in rows:
        by_day[r["date"]] = by_day.get(r["date"], 0) + r["amount"]
    daily = []
    for dnum in range(1, (days_elapsed if is_current else days_in_month) + 1):
        key = f"{month}-{dnum:02d}"
        daily.append({"date": key, "amount": round(by_day.get(key, 0)), "variable": round(var_by_day.get(key, 0))})


    prev_rows = db.month_rows(prev_month_key(date(y, m, 1)))
    prev_total = sum(r["amount"] for r in prev_rows)
    # Compare like-for-like: previous month up to the same day
    prev_same_period = sum(r["amount"] for r in prev_rows if int(r["date"][-2:]) <= days_elapsed)
    # A percentage needs a few days on both sides: in the first week of a month it swings wildly (1 day vs 1 day)
    early = is_current and days_elapsed < 7
    change_pct = round((total - prev_same_period) / prev_same_period * 100) if prev_same_period and not early else None

    week_start = t - timedelta(days=t.weekday())
    week_total = sum(r["amount"] for r in db.month_rows(month_key(t)) + (
        db.month_rows(month_key(week_start)) if month_key(week_start) != month_key(t) else [])
        if week_start.isoformat() <= r["date"] <= t.isoformat())
    today_total = sum(r["amount"] for r in rows if r["date"] == t.isoformat())

    alerts = []
    for c in cats:
        if c["status"] == "over":
            alerts.append({"level": "over", "message":
                           f"{c['category']} is over budget: ₹{_inr(c['spent'])} of ₹{_inr(c['budget'])} ({c['pct']}%)."})
        elif c["status"] == "warn":
            alerts.append({"level": "warn", "message":
                           f"{c['category']} has used {c['pct']}% of its budget (₹{_inr(c['spent'])} of ₹{_inr(c['budget'])})."})
    if cap and is_current and days_elapsed >= 7 and projected > cap:  # one day says little about the month
        alerts.append({"level": "warn", "message":
                       f"At this pace you'll spend about ₹{_inr(round(projected))} this month, "
                       f"₹{_inr(round(projected - cap))} over your ₹{_inr(round(cap))} budget."})

    return {
        "month": month, "today": t.isoformat(), "is_current": is_current,
        "days_elapsed": days_elapsed, "days_in_month": days_in_month,
        "total_spent": round(total), "budget_total": round(budget_total), "cap": round(cap), "income": db.get_income(),
        "fixed_spent": round(fc["fixed_spent"]), "fixed_due": round(fc["fixed_due"]), "fixed_expected": round(fc["fixed_expected"]),
        "variable_spent": round(fc["variable_spent"]), "variable_expected": round(fc["variable_expected"]),
        "variable_budget": round(fc["variable_budget"]), "forecast_basis": fc["basis"],
        "remaining": round(budget_total - total),
        "projected": round(projected), "prev_month_total": round(prev_total),
        "change_vs_last_month_pct": change_pct,
        "week_total": round(week_total), "today_total": round(today_total),
        "categories": cats, "daily": daily, "alerts": alerts,
        "txn_count": len(rows),
    }


def category_status(category):
    s = summary()
    return next((c for c in s["categories"] if c["category"] == category), None)


def _rows_between(lo, hi):
    """Expenses with lo <= date <= hi (dates), reading each month once."""
    months, d = [], lo.replace(day=1)
    while d <= hi:
        months.append(month_key(d)); d = (d + timedelta(days=32)).replace(day=1)
    return [r for m in months for r in db.month_rows(m) if lo.isoformat() <= r["date"] <= hi.isoformat()]


def weekly():
    """This week (Mon..today) against the same number of days last week."""
    t = db.today()
    start = t - timedelta(days=t.weekday())
    span = (t - start).days
    cur = _rows_between(start, t)
    prev = _rows_between(start - timedelta(days=7), start - timedelta(days=7) + timedelta(days=span))
    total, prev_total = sum(r["amount"] for r in cur), sum(r["amount"] for r in prev)
    by_cat = {}
    for r in cur:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + r["amount"]
    top = max(by_cat.items(), key=lambda kv: kv[1]) if by_cat else (None, 0)
    big = max(cur, key=lambda r: r["amount"]) if cur else None
    return {"week_start": start.isoformat(), "days": span + 1, "week_total": round(total), "prev_week_total": round(prev_total),
            # only a meaningful base gets a percentage; otherwise say it in rupees
            "change_vs_last_week_pct": round((total - prev_total) / prev_total * 100) if prev_total >= 500 and abs(total - prev_total) <= 3 * prev_total else None,
            "diff_vs_last_week": round(total - prev_total),
            "txn_count": len(cur), "top_category": top[0], "top_amount": round(top[1]),
            "biggest": {k: big[k] for k in ("description", "amount", "category", "date")} if big else None}


def what_if(category, pct):
    """Effect of cutting one category by pct% from today, based on this month's pace."""
    s = summary()
    c = next(x for x in s["categories"] if x["category"] == category)
    pct = max(0.0, min(100.0, float(pct)))
    elapsed = max(s["days_elapsed"], 1)
    daily = c["spent"] / elapsed
    monthly_pace = daily * s["days_in_month"]
    rest = daily * (s["days_in_month"] - s["days_elapsed"])
    saving_rest = rest * pct / 100
    return {"category": category, "pct": pct, "monthly_saving": round(monthly_pace * pct / 100),
            "rest_of_month_saving": round(saving_rest), "projected": s["projected"],
            "new_projected": round(s["projected"] - saving_rest), "budget_total": s["budget_total"],
            "early": s["is_current"] and s["days_elapsed"] < 7}   # a projection from a few days says little


# ======================================================================
# Unusual and unnecessary spending. Every number is computed here, in code,
# and each flag carries a plain-language "why" so the user can judge it.
# ======================================================================
import re
import statistics

NEEDS = {"Groceries", "Bills & Utilities", "Transport", "Health", "Education"}
WANTS = {"Food & Dining", "Shopping", "Entertainment"}
_NEED_WORDS = re.compile(r"\b(rent|bill|medic|pharma|doctor|school|fees|insurance|grocer|kirana|emi|fuel|petrol)", re.I)
_SUB_WORDS = re.compile(r"\b(netflix|spotify|prime|hotstar|jiocinema|youtube premium|zee5|sonyliv|apple|icloud|google one|"
                        r"subscription|membership|cult\.?fit|audible|kindle|linkedin|chatgpt|notion|canva)\b", re.I)
_FEE_WORDS = re.compile(r"\b(delivery|platform|convenience|handling|packaging|surge|late)\s*(fee|charge)s?\b", re.I)
_STREAMING = re.compile(r"\b(netflix|prime|hotstar|jiocinema|zee5|sonyliv|youtube premium)\b", re.I)


def need_or_want(category, description="", kinds=None):
    """'need' or 'want'. The user's own choice on the Plan page wins; then built-in categories map directly;
    anything else is judged by its wording."""
    kinds = db.get_settings()["kinds"] if kinds is None else kinds
    if kinds.get(category) in ("need", "want"):
        return kinds[category]
    if category in NEEDS:
        return "need"
    if category in WANTS:
        return "want"
    return "need" if _NEED_WORDS.search(f"{category} {description}") else "want"


def _key(desc):
    """Normalise a description so 'Swiggy dinner', 'SWIGGY  Dinner ' and 'Swiggy dinner #2' group together."""
    return " ".join(re.sub(r"[^a-z ]+", " ", desc.lower()).split()[:3])


def _fmt_date(iso):
    return date.fromisoformat(iso).strftime("%-d %b")


def _times(r):
    return f"{r:.0f}×" if r >= 3 else f"{r:.1f}×"


def _monthly_keys(rows):
    """Descriptions that repeat in 2+ months at about the same price (rent, bills, subscriptions)."""
    groups = {}
    for r in rows:
        groups.setdefault(_key(r["description"]), []).append(r["amount"])
    months = {}
    for r in rows:
        months.setdefault(_key(r["description"]), set()).add(r["date"][:7])
    return {k for k, a in groups.items() if len(months[k]) >= 2 and max(a) <= 1.15 * min(a)}


def spending_flags(lo=None, hi=None):
    """Flags for expenses dated lo..hi (default: the last 30 days), judged against the user's own history."""
    t = db.today()
    hi = hi or t
    lo = lo or (hi - timedelta(days=29))
    hist_lo = lo - timedelta(days=120)
    rows = db.rows_between(hist_lo.isoformat(), hi.isoformat())
    recent = [r for r in rows if r["date"] >= lo.isoformat()]
    monthly = _monthly_keys(rows)
    flags = []

    # 1) Single expenses far above the usual amount for their category
    by_cat = {}
    for r in rows:
        by_cat.setdefault(r["category"], []).append(r)
    for r in recent:
        if _key(r["description"]) in monthly:
            continue  # a regular monthly payment such as rent is expected to be large
        others = [x["amount"] for x in by_cat[r["category"]] if x["id"] != r["id"] and _key(x["description"]) not in monthly
                  and not _FEE_WORDS.search(x["description"])]  # tiny fees would make every real purchase look huge
        if len(others) < 5:
            continue
        usual = statistics.median(others)
        if usual > 0 and r["amount"] >= 3 * usual and r["amount"] - usual >= 500:
            ratio = r["amount"] / usual
            flags.append({"type": "outlier", "severity": "high" if ratio >= 5 else "medium", "category": r["category"],
                          "amount": round(r["amount"]), "date": r["date"], "id": r["id"],
                          "title": f"₹{_inr(round(r['amount']))} on {r['category']} is {_times(ratio)} your usual",
                          "why": f"“{r['description']}” on {_fmt_date(r['date'])} cost ₹{_inr(round(r['amount']))}. "
                                 f"A typical {r['category']} expense for you is about ₹{_inr(round(usual))} "
                                 f"(the middle value of your last {len(others)}). Big one-offs are fine if planned; "
                                 "if this was an impulse buy, it's the easiest place to save."})

    # 2) A category running well above its own monthly average
    month_lo = hi.replace(day=1)
    days_in = calendar.monthrange(hi.year, hi.month)[1]
    elapsed = (min(hi, t) - month_lo).days + 1
    if elapsed >= 7:
        prev = {}
        for r in rows:
            if r["date"] < month_lo.isoformat():
                prev.setdefault(r["date"][:7], {}).setdefault(r["category"], 0)
                prev[r["date"][:7]][r["category"]] += r["amount"]
        first = rows[0]["date"] if rows else ""
        partial = first[:7] if first and int(first[8:]) > 3 else None  # the month data starts in is only partly covered
        full_months = [m for m in prev if m != partial]
        cur, fixed = {}, {}
        for r in rows:
            if r["date"] >= month_lo.isoformat():
                cur[r["category"]] = cur.get(r["category"], 0) + r["amount"]
                if _key(r["description"]) in monthly:  # monthly payments happen once: don't extrapolate them
                    fixed[r["category"]] = fixed.get(r["category"], 0) + r["amount"]
        for cat, spent in cur.items():
            if not full_months:
                break
            avg = sum(prev[m].get(cat, 0) for m in full_months) / len(full_months)
            var = spent - fixed.get(cat, 0)
            pace = fixed.get(cat, 0) + (var / elapsed * days_in if hi >= t else var)
            if avg > 0 and pace >= 1.5 * avg and pace - avg >= 1000:
                flags.append({"type": "category_spike", "severity": "medium", "category": cat, "amount": round(pace),
                              "title": f"{cat} is heading for ₹{_inr(round(pace))} this month",
                              "why": f"You've spent ₹{_inr(round(spent))} on {cat} in {elapsed} days. At that pace the month ends near "
                                     f"₹{_inr(round(pace))}, which is {_times(pace / avg)} your average of ₹{_inr(round(avg))} over the "
                                     f"last {len(full_months)} month{'s' if len(full_months) > 1 else ''}."})

    # 3) Likely duplicates: same amount, same merchant, within a day
    seen = set()
    for i, a in enumerate(recent):
        for b in recent[i + 1:]:
            if b["date"] > (date.fromisoformat(a["date"]) + timedelta(days=1)).isoformat():
                break
            if (a["amount"] == b["amount"] and a["amount"] >= 50 and _key(a["description"]) == _key(b["description"])
                    and a["id"] not in seen and b["id"] not in seen):
                seen |= {a["id"], b["id"]}
                same = a["date"] == b["date"]
                flags.append({"type": "duplicate", "severity": "high", "category": a["category"], "amount": round(a["amount"]),
                              "date": b["date"], "id": b["id"],
                              "title": f"Possible double charge: ₹{_inr(round(a['amount']))} for {a['description']}",
                              "why": f"Two identical ₹{_inr(round(a['amount']))} entries for “{a['description']}” "
                                     f"{'on ' + _fmt_date(a['date']) if same else 'on ' + _fmt_date(a['date']) + ' and ' + _fmt_date(b['date'])}. "
                                     "If you only paid once, delete one entry; if you were charged twice, ask the merchant or your bank for a refund."})

    # 4) Subscriptions and repeating charges (same merchant, similar amount, about a month apart)
    groups = {}
    for r in rows:
        groups.setdefault(_key(r["description"]), []).append(r)
    subs = []
    for k, rs in groups.items():
        months = {r["date"][:7] for r in rs}
        amts = [r["amount"] for r in rs]
        gaps = [(date.fromisoformat(b["date"]) - date.fromisoformat(a["date"])).days for a, b in zip(rs, rs[1:])]
        steady = (len(months) >= 2 and max(amts) <= 1.05 * min(amts) and len(rs) == len(months)
                  and all(24 <= g <= 38 for g in gaps))  # same price, about a month apart
        named = bool(_SUB_WORDS.search(rs[-1]["description"])) and max(amts) <= 1.05 * min(amts)
        if not (steady or (named and len(rs) <= 3)):
            continue
        if not any(r["date"] >= lo.isoformat() for r in rs) and not steady:
            continue
        last = rs[-1]
        if need_or_want(last["category"], last["description"]) == "need" and not named:
            continue  # rent, phone and electricity are bills, not forgotten subscriptions
        amt = statistics.median(amts)
        subs.append((last, amt, sorted(months)))
    streaming = [s for s in subs if _STREAMING.search(s[0]["description"])]
    for last, amt, months in subs:
        since = date.fromisoformat(months[0] + "-01").strftime("%B")
        quiet = last["date"] < (t - timedelta(days=35)).isoformat()
        extra = (f" You pay for {len(streaming)} streaming services ({', '.join(s[0]['description'] for s in streaming)}); "
                 "most people only watch one at a time." if len(streaming) >= 2 and _STREAMING.search(last["description"]) else "")
        flags.append({"type": "subscription", "severity": "low", "category": last["category"], "amount": round(amt),
                      "title": f"{last['description']}: ₹{_inr(round(amt))} a month (₹{_inr(round(amt * 12))} a year)",
                      "why": f"Charged in {len(months)} month{'s' if len(months) > 1 else ''} since {since}"
                             f"{', last on ' + _fmt_date(last['date']) if quiet else ''}. Subscriptions are easy to forget: "
                             f"if you haven't used it in the last few weeks, cancelling saves ₹{_inr(round(amt * 12))} a year.{extra}"})

    # 5) Small leaks: many small purchases of the same kind, or fees
    leak_groups = {}
    for r in recent:
        k = "fees" if _FEE_WORDS.search(r["description"]) else _key(r["description"])
        leak_groups.setdefault(k, []).append(r)
    for k, rs in leak_groups.items():
        amts = [r["amount"] for r in rs]
        is_fee = k == "fees"
        if (is_fee and len(rs) >= 3) or (len(rs) >= 6 and statistics.median(amts) <= 150 and sum(amts) >= 500):
            total, days = sum(amts), (hi - lo).days + 1
            label = "Delivery, platform and convenience fees" if is_fee else rs[-1]["description"]
            flags.append({"type": "leak", "severity": "medium" if total >= 1000 else "low", "category": rs[-1]["category"],
                          "amount": round(total),
                          "title": f"{label}: ₹{_inr(round(total))} in small amounts",
                          "why": f"{len(rs)} charges averaging ₹{_inr(round(total / len(rs)))} in the last {days} days. Each one is small, "
                                 f"but at this rate they add up to about ₹{_inr(round(total / days * 365))} a year. "
                                 + ("Ordering less often, or picking up yourself, removes them entirely." if is_fee
                                    else "Try a weekly cap or buying in bulk.")})

    order = {"high": 0, "medium": 1, "low": 2}
    flags.sort(key=lambda f: (order[f["severity"]], -f["amount"]))
    return flags


def needs_wants(lo=None, hi=None, income=None):
    """Split spending into needs and wants, and compare with the 50/30/20 guideline."""
    t = db.today()
    hi = hi or t
    lo = lo or hi.replace(day=1)
    rows = db.rows_between(lo.isoformat(), hi.isoformat())
    out = {"need": 0.0, "want": 0.0}
    cats = {}
    kinds = db.get_settings()["kinds"]
    for r in rows:
        kind = need_or_want(r["category"], r["description"] if r["category"] not in kinds else "", kinds)
        out[kind] += r["amount"]
        cats.setdefault(r["category"], {"category": r["category"], "kind": kind, "amount": 0})
        cats[r["category"]]["amount"] += r["amount"]
    total = out["need"] + out["want"]
    res = {"needs": round(out["need"]), "wants": round(out["want"]), "total": round(total),
           "wants_pct": round(out["want"] / total * 100) if total else 0,
           "categories": sorted(({**c, "amount": round(c["amount"])} for c in cats.values()), key=lambda c: -c["amount"]),
           "income": income}
    if income:
        res["guideline"] = {"needs": round(income * .5), "wants": round(income * .3), "savings": round(income * .2)}
    return res


# ======================================================================
# History for budget planning
# ======================================================================
def monthly_history(months=3):
    """Per-category totals for up to `months` complete months before this one that have any spending."""
    t = db.today()
    first = t.replace(day=1)
    out = []
    d = first
    for _ in range(months):
        d = (d - timedelta(days=1)).replace(day=1)
        rows = db.month_rows(month_key(d))
        if not rows:
            continue
        if out and min(int(r["date"][8:]) for r in rows) > 3 and not db.month_rows(month_key((d - timedelta(days=1)).replace(day=1))):
            continue  # the month the data starts in is only partly covered: it would understate spending
        per = {}
        for r in rows:
            per[r["category"]] = per.get(r["category"], 0) + r["amount"]
        out.append({"month": month_key(d), "total": round(sum(per.values())), "categories": {k: round(v) for k, v in per.items()}})
    if not out:  # a brand-new user: use this month's pace so there is still something to plan from
        s = summary()
        if s["txn_count"] and s["days_elapsed"] >= 7:
            k = s["days_in_month"] / s["days_elapsed"]
            out.append({"month": s["month"] + " (projected)", "total": s["projected"],
                        "categories": {c["category"]: round(c["spent"] * k) for c in s["categories"] if c["spent"]}})
    return out


def category_averages(hist):
    cats = {}
    for h in hist:
        for c, v in h["categories"].items():
            cats[c] = cats.get(c, 0) + v
    return {c: v / len(hist) for c, v in cats.items()} if hist else {}


# ======================================================================
# Financial health score (0-100) with its reasoning
# ======================================================================
def health_score(income=None):
    s = summary()
    hist = monthly_history(3)
    avg_spend = sum(h["total"] for h in hist) / len(hist) if hist else s["projected"]
    parts = []

    # Savings rate (30)
    if income:
        rate = (income - avg_spend) / income
        pts = round(max(0, min(rate / .2, 1)) * 30)
        parts.append({"name": "Savings rate", "points": pts, "max": 30,
                      "why": f"You spend about ₹{_inr(round(avg_spend))} a month of your ₹{_inr(round(income))} income, saving about "
                             f"{max(round(rate * 100), 0)}%. The usual target is 20% or more."})
    else:
        parts.append({"name": "Savings rate", "points": 15, "max": 30,
                      "why": "Add your monthly income on the Plan page to score this properly (half marks for now)."})

    # Budget adherence (25)
    budgeted = [c for c in s["categories"] if c["budget"]]
    if budgeted and s["txn_count"]:
        early = s["is_current"] and s["days_elapsed"] < 7   # in the first week only what is already over counts
        k = 1 if early or not s["is_current"] else s["days_in_month"] / max(s["days_elapsed"], 1)
        within = [c for c in budgeted if c["spent"] * k <= c["budget"]]
        pts = round(len(within) / len(budgeted) * 25)
        over = [c["category"] for c in budgeted if c not in within]
        if early:
            why = (f"{len(within)} of {len(budgeted)} categories are still within their limit"
                   + (f"; {', '.join(over[:3])} {'is' if len(over) == 1 else 'are'} already over." if over else ".")
                   + " Pace-based checks start after the first week.")
        else:
            why = (f"{len(within)} of {len(budgeted)} categories are on track to stay within their limit this month"
                   + (f"; {', '.join(over[:3])} {'is' if len(over) == 1 else 'are'} heading over." if over else "."))
        parts.append({"name": "Sticking to budgets", "points": pts, "max": 25, "why": why})
    else:
        parts.append({"name": "Sticking to budgets", "points": 12, "max": 25, "why": "Not enough data this month yet (half marks)."})

    # Needs vs wants (20)
    nw = needs_wants(income=income)
    if nw["total"]:
        share = nw["wants_pct"]
        pts = 20 if share <= 35 else round(max(0, 20 - (share - 35) * 0.8))
        parts.append({"name": "Needs vs wants", "points": pts, "max": 20,
                      "why": f"Wants are {share}% of what you've spent this month. Keeping wants to about a third of spending "
                             "leaves room for savings."})
    else:
        parts.append({"name": "Needs vs wants", "points": 10, "max": 20, "why": "No spending this month yet (half marks)."})

    # Unusual spending (15)
    flags = spending_flags()
    serious = [f for f in flags if f["severity"] in ("high", "medium")]
    pts = max(0, 15 - 4 * len([f for f in flags if f["severity"] == "high"]) - 2 * len([f for f in flags if f["severity"] == "medium"]))
    parts.append({"name": "Unusual spending", "points": pts, "max": 15,
                  "why": "No unusual spending in the last 30 days." if not serious else
                  f"{len(serious)} serious item{'s' if len(serious) > 1 else ''} among the flags in the last 30 days (see Unusual spending)."})

    # Safety net (10)
    goals = db.list_goals()
    ef = next((g for g in goals if "emergency" in g["name"].lower()), None)
    if ef:
        pct = min(ef["saved"] / ef["target"], 1)
        months_cover = ef["saved"] / avg_spend if avg_spend else 0
        parts.append({"name": "Emergency fund", "points": round(pct * 10), "max": 10,
                      "why": f"Your emergency fund is {round(pct * 100)}% of its ₹{_inr(round(ef['target']))} target, about "
                             f"{months_cover:.1f} month{'s' if round(months_cover, 1) != 1 else ''} of spending. Aim for 3 to 6 months."})
    else:
        parts.append({"name": "Emergency fund", "points": 0, "max": 10,
                      "why": "No emergency fund goal yet. Add one on the Plan page: 3 to 6 months of expenses is the usual aim."})

    score = sum(p["points"] for p in parts)
    grade = "Excellent" if score >= 85 else "Good" if score >= 70 else "Fair" if score >= 50 else "Needs attention"
    weakest = min(parts, key=lambda p: p["points"] / p["max"])
    return {"score": score, "grade": grade, "parts": parts,
            "focus": f"Biggest opportunity: {weakest['name'].lower()}. {weakest['why']}"}


# ======================================================================
# Savings: what is left of the monthly income after spending
# ======================================================================
def savings(income=None, months=6):
    """Savings worked out for the user: income minus spending, this month (so far and expected at month end)
    and for each complete month before it. Fixed costs count once at their amount (see forecast()).
    Also the plan: income minus the spending cap is what is set aside each month, and how it is shared
    between the goals."""
    s = summary()
    hist = [h for h in monthly_history(months) if not h["month"].endswith("(projected)")][::-1]  # oldest first
    goals = db.list_goals()
    st = db.get_settings()
    out = {"income": round(income) if income else None, "month": s["month"],
           "spent": s["total_spent"], "projected": s["projected"],
           "fixed_expected": s["fixed_expected"], "variable_spent": s["variable_spent"],
           "variable_expected": s["variable_expected"], "cap": s["cap"] or None,
           "days_elapsed": s["days_elapsed"], "days_in_month": s["days_in_month"],
           "goals_saved": round(sum(g["saved"] for g in goals)), "goals_target": round(sum(g["target"] for g in goals)),
           "history": [{"month": h["month"], "spent": h["total"]} for h in hist]}
    out["allocation"] = allocation(income, s["cap"], goals, st)
    if not income:
        return out
    pct = lambda v: round(v / income * 100)
    expected, basis = s["projected"], s["forecast_basis"]
    out.update({"so_far": round(income - s["total_spent"]), "expected_spend": round(expected), "basis": basis,
                "this_month": round(income - expected), "rate": pct(income - expected),
                "target": round(income - s["cap"]) if s["cap"] and s["cap"] < income else round(income * .2)})
    for h in out["history"]:
        h["saved"] = round(income - h["spent"]); h["rate"] = pct(income - h["spent"])
    if out["history"]:
        done = [h["saved"] for h in out["history"]]
        out["total"] = sum(done)
        out["average"] = round(sum(done) / len(done))
        out["last_month"] = out["history"][-1]["saved"]
    return out


def allocation(income, cap, goals, st):
    """Where the planned savings go each month. Planned savings = income - spending cap. Each goal gets the
    amount the user set; goals without one get what their deadline needs (or an equal share), within what is left."""
    planned = round(income - cap) if income and cap and income > cap else 0
    alloc = {str(k): v for k, v in (st.get("alloc") or {}).items()}
    t = db.today()
    rows, left = [], planned
    open_goals = [g for g in goals if g["saved"] < g["target"]]
    for g in open_goals:  # the user's own amounts first
        if str(g["id"]) in alloc:
            amt = max(0, round(min(float(alloc[str(g["id"])]), g["target"] - g["saved"])))
            rows.append({"goal_id": g["id"], "name": g["name"], "amount": amt, "set_by": "you"})
            left -= amt
    auto = [g for g in open_goals if str(g["id"]) not in alloc]
    dated = [g for g in auto if g.get("deadline")]
    undated = [g for g in auto if not g.get("deadline")]
    for g in sorted(dated, key=lambda g: g["deadline"]):  # goals with a date get what the date needs, soonest first
        remaining = g["target"] - g["saved"]
        days = (date.fromisoformat(g["deadline"]) - t).days
        need = remaining / max(days / 30.4, 1) if days > 0 else remaining
        amt = max(0, round(min(need, remaining, max(left, 0))))
        rows.append({"goal_id": g["id"], "name": g["name"], "amount": amt, "set_by": "auto"})
        left -= amt
    share = max(left, 0) / len(undated) if undated else 0  # the rest is shared equally
    for g in undated:
        amt = max(0, round(min(share, g["target"] - g["saved"])))
        rows.append({"goal_id": g["id"], "name": g["name"], "amount": amt, "set_by": "auto"})
        left -= amt
    month = month_key(t)
    return {"planned": planned, "goals": rows, "unassigned": round(left),
            "month": month, "moved_this_month": st.get("alloc_done") == month}
