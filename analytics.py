"""Spending analysis: totals, budget status, alerts, projections."""
import calendar
from datetime import date, timedelta

import db

WARN_AT = 0.8  # alert when 80% of a category budget is used


def month_key(d: date) -> str:
    return d.strftime("%Y-%m")


def prev_month_key(d: date) -> str:
    return month_key(d.replace(day=1) - timedelta(days=1))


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

    by_day = {}
    for r in rows:
        by_day[r["date"]] = by_day.get(r["date"], 0) + r["amount"]
    daily = []
    for dnum in range(1, (days_elapsed if is_current else days_in_month) + 1):
        key = f"{month}-{dnum:02d}"
        daily.append({"date": key, "amount": round(by_day.get(key, 0))})

    budget_total = sum(budgets.values())
    projected = total / days_elapsed * days_in_month if days_elapsed else 0

    prev_rows = db.month_rows(prev_month_key(date(y, m, 1)))
    prev_total = sum(r["amount"] for r in prev_rows)
    # Compare like-for-like: previous month up to the same day
    prev_same_period = sum(r["amount"] for r in prev_rows if int(r["date"][-2:]) <= days_elapsed)
    change_pct = round((total - prev_same_period) / prev_same_period * 100) if prev_same_period else None

    week_start = t - timedelta(days=t.weekday())
    week_total = sum(r["amount"] for r in db.month_rows(month_key(t)) + (
        db.month_rows(month_key(week_start)) if month_key(week_start) != month_key(t) else [])
        if week_start.isoformat() <= r["date"] <= t.isoformat())
    today_total = sum(r["amount"] for r in rows if r["date"] == t.isoformat())

    alerts = []
    for c in cats:
        if c["status"] == "over":
            alerts.append({"level": "over", "message":
                           f"{c['category']} is over budget: ₹{c['spent']:,} of ₹{c['budget']:,} ({c['pct']}%)."})
        elif c["status"] == "warn":
            alerts.append({"level": "warn", "message":
                           f"{c['category']} has used {c['pct']}% of its budget (₹{c['spent']:,} of ₹{c['budget']:,})."})
    if budget_total and is_current and projected > budget_total:
        alerts.append({"level": "warn", "message":
                       f"At this pace you'll spend about ₹{round(projected):,} this month, "
                       f"₹{round(projected - budget_total):,} over your ₹{round(budget_total):,} budget."})

    return {
        "month": month, "today": t.isoformat(), "is_current": is_current,
        "days_elapsed": days_elapsed, "days_in_month": days_in_month,
        "total_spent": round(total), "budget_total": round(budget_total),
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
            "change_vs_last_week_pct": round((total - prev_total) / prev_total * 100) if prev_total else None,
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
            "new_projected": round(s["projected"] - saving_rest), "budget_total": s["budget_total"]}
