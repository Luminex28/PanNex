"""Split bills and households: shared groups, equal splits, invites, settle-up."""
import math
import re

from flask import Blueprint, g, jsonify, request

import ai
import db
from web import _clean_expense, _valid_date, err, rate_limited

bp = Blueprint("split", __name__)

def _split_name(raw, what="Name", limit=40):
    name = "".join(ch for ch in re.sub(r"\s+", " ", str(raw or "")).strip() if ch.isprintable())
    if not name:
        return None, f"{what} is required."
    if len(name) > limit:
        return None, f"{what} must be at most {limit} characters."
    return name, None


def _settle_up(net):
    """Fewest payments that clear every balance: largest debtor pays largest creditor, repeat. net: {member_id: paise}."""
    debt = sorted([[-v, m] for m, v in net.items() if v < 0], reverse=True)
    cred = sorted([[v, m] for m, v in net.items() if v > 0], reverse=True)
    out, i, j = [], 0, 0
    while i < len(debt) and j < len(cred):
        pay = min(debt[i][0], cred[j][0])
        out.append({"from": debt[i][1], "to": cred[j][1], "amount": pay / 100})
        debt[i][0] -= pay
        cred[j][0] -= pay
        i += debt[i][0] == 0
        j += cred[j][0] == 0
    return out


def _split_view(group):
    """Everything the Split page shows for one group: records, who paid what, each person's share and balance."""
    gid = group["id"]
    expenses, settlements = db.list_split_expenses(gid), db.list_split_settlements(gid)
    members = {m["id"]: {**m, "paid": 0, "share": 0, "sent": 0, "received": 0} for m in group["members"]}
    for e in expenses:
        if e["paid_by"] in members:
            members[e["paid_by"]]["paid"] += round(e["amount"] * 100)
        for mid, share in e["shares"].items():
            if mid in members:
                members[mid]["share"] += round(share * 100)
        e["shares"] = {str(k): v for k, v in e["shares"].items()}
    for s in settlements:
        if s["from_member"] in members:
            members[s["from_member"]]["sent"] += round(s["amount"] * 100)
        if s["to_member"] in members:
            members[s["to_member"]]["received"] += round(s["amount"] * 100)
    net = {mid: m["paid"] - m["share"] + m["sent"] - m["received"] for mid, m in members.items()}
    for mid, m in members.items():
        m.update(paid=m["paid"] / 100, share=m["share"] / 100, sent=m["sent"] / 100, received=m["received"] / 100, balance=net[mid] / 100)
    return {**group, "members": list(members.values()), "expenses": expenses, "settlements": settlements,
            "settle_up": _settle_up(net), "total": round(sum(e["amount"] for e in expenses), 2)}


def _split_group_or_404(gid):
    group = db.get_split_group(gid)
    return (group, None) if group else (None, err("Group not found.", 404))


@bp.get("/api/split")
def api_split_groups():
    return jsonify(db.list_split_groups())


@bp.post("/api/split/groups")
def api_split_add_group():
    """{"name": "Flat 302", "people": 4, "names": ["You", "Rahul", ...]}: names are optional and padded with Person 2, 3..."""
    d = request.get_json(silent=True) or {}
    name, e = _split_name(d.get("name") or "Our home", "Group name")
    if e:
        return err(e)
    try:
        people = int(d.get("people"))
    except (TypeError, ValueError):
        return err("Number of people must be a whole number.")
    if not 2 <= people <= db.MAX_SPLIT_MEMBERS:
        return err(f"A group needs 2 to {db.MAX_SPLIT_MEMBERS} people.")
    raw = d.get("names") if isinstance(d.get("names"), list) else []
    names = []
    for i in range(people):
        given = str(raw[i]).strip() if i < len(raw) and raw[i] is not None else ""
        n, e = _split_name(given or ("You" if i == 0 else f"Person {i + 1}"))
        if e:
            return err(e)
        names.append(n)
    if len({n.casefold() for n in names}) != len(names):
        return err("Give each person a different name.")
    gid = db.add_split_group(name, names)
    return jsonify(_split_view(db.get_split_group(gid))), 201


@bp.get("/api/split/groups/<int:gid>")
def api_split_group(gid):
    group, e = _split_group_or_404(gid)
    return e or jsonify(_split_view(group))


@bp.delete("/api/split/groups/<int:gid>")
def api_split_delete_group(gid):
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if not group["i_own"]:
        return err("Only the person who set up this group can delete it. You can leave it instead.", 403)
    return jsonify({"deleted": db.delete_split_group(gid)})


# ---- households: invite people to join with their own account ----
@bp.post("/api/split/groups/<int:gid>/members/<int:mid>/invite")
def api_split_invite(gid, mid):
    """Owner only: a code for one person's place in the group. Whoever enters it is linked to that name."""
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if not group["i_own"]:
        return err("Only the person who set up this group can invite people.", 403)
    m = next((m for m in group["members"] if m["id"] == mid), None)
    if not m:
        return err("Person not found.", 404)
    if m["joined"]:
        return err(f"{m['name']} has already joined.", 409)
    code = db.create_split_invite(gid, mid)
    return jsonify({"code": code, "days": db.INVITE_DAYS, "link": request.host_url.rstrip("/") + "/app/split?join=" + code,
                    "group": _split_view(db.get_split_group(gid))}), 201


@bp.delete("/api/split/groups/<int:gid>/members/<int:mid>/invite")
def api_split_cancel_invite(gid, mid):
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if not group["i_own"]:
        return err("Only the person who set up this group can manage invites.", 403)
    db.cancel_split_invite(gid, mid)
    return jsonify(_split_view(db.get_split_group(gid)))


@bp.post("/api/split/join")
@rate_limited
def api_split_join():
    if g.user and g.user["is_guest"]:
        return err("Create a free account first, so the group can reach you on any device. Your demo data comes with you.", 403)
    gid, reason = db.join_split_group((request.get_json(silent=True) or {}).get("code"))
    if reason:
        return err(reason, 404 if "valid" in reason or "expired" in reason else 409)
    return jsonify(_split_view(db.get_split_group(gid))), 201


@bp.post("/api/split/groups/<int:gid>/leave")
def api_split_leave(gid):
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if group["i_own"]:
        return err("You set up this group, so you can't leave it. You can delete it instead.", 400)
    db.leave_split_group(gid)
    return jsonify({"left": True})


@bp.post("/api/split/groups/<int:gid>/members")
def api_split_add_member(gid):
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if not group["i_own"]:
        return err("Only the person who set up this group can add people.", 403)
    name, e = _split_name((request.get_json(silent=True) or {}).get("name"))
    if e:
        return err(e)
    if len(group["members"]) >= db.MAX_SPLIT_MEMBERS:
        return err(f"A group can have up to {db.MAX_SPLIT_MEMBERS} people.")
    if name.casefold() in {m["name"].casefold() for m in group["members"]}:
        return err("Someone in this group already has that name.", 409)
    db.add_split_member(gid, name)
    return jsonify(_split_view(db.get_split_group(gid))), 201


@bp.put("/api/split/groups/<int:gid>/members/<int:mid>")
def api_split_rename_member(gid, mid):
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if not group["i_own"] and not any(m["id"] == mid and m["is_me"] for m in group["members"]):
        return err("You can only rename yourself.", 403)
    name, e = _split_name((request.get_json(silent=True) or {}).get("name"))
    if e:
        return err(e)
    if name.casefold() in {m["name"].casefold() for m in group["members"] if m["id"] != mid}:
        return err("Someone in this group already has that name.", 409)
    if not db.rename_split_member(gid, mid, name):
        return err("Person not found.", 404)
    return jsonify(_split_view(db.get_split_group(gid)))


@bp.delete("/api/split/groups/<int:gid>/members/<int:mid>")
def api_split_delete_member(gid, mid):
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if not group["i_own"]:
        return err("Only the person who set up this group can remove people.", 403)
    if len(group["members"]) <= 2:
        return err("A group needs at least 2 people.")
    if db.member_in_use(gid, mid):
        return err("This person is part of recorded expenses or payments. Delete those first.", 409)
    if not db.delete_split_member(gid, mid):
        return err("You can't remove yourself, or someone who has joined with their own account (they can leave).", 400)
    return jsonify(_split_view(db.get_split_group(gid)))


@bp.post("/api/split/groups/<int:gid>/expenses")
def api_split_add_expense(gid):
    """{"description", "amount", "category", "date", "paid_by": member id, "members": [member ids taking part]}."""
    group, e = _split_group_or_404(gid)
    if e:
        return e
    d = request.get_json(silent=True) or {}
    v, e = _clean_expense({**d, "category": d.get("category") or "Other"})
    if e:
        return e
    if not d.get("category") or v["category"] not in db.user_categories():   # "Auto": pick it from the description
        v["category"] = ai.categorize_rules(v["description"]) if v["description"] else "Other"
    ids = {m["id"] for m in group["members"]}
    try:
        paid_by = int(d.get("paid_by"))
        members = sorted({int(x) for x in (d.get("members") or [])})
    except (TypeError, ValueError):
        return err("Pick who paid and who is sharing.")
    if paid_by not in ids:
        return err("Pick who paid from the group.")
    if not members or not set(members) <= ids:
        return err("Pick at least one person sharing this expense.")
    db.add_split_expense(gid, v["description"], v["amount"], v["category"], v["date"], paid_by, members)
    return jsonify(_split_view(db.get_split_group(gid))), 201


@bp.delete("/api/split/groups/<int:gid>/expenses/<int:sid>")
def api_split_delete_expense(gid, sid):
    if not db.delete_split_expense(gid, sid):
        return err("Expense not found, or added by someone else (only they or the group's owner can delete it).", 404)
    group, e = _split_group_or_404(gid)
    return e or jsonify(_split_view(group))


@bp.post("/api/split/groups/<int:gid>/settlements")
def api_split_settle(gid):
    """Record a repayment: {"from": member id, "to": member id, "amount", "date"}."""
    group, e = _split_group_or_404(gid)
    if e:
        return e
    d = request.get_json(silent=True) or {}
    ids = {m["id"] for m in group["members"]}
    try:
        frm, to, amount = int(d.get("from")), int(d.get("to")), float(d.get("amount"))
    except (TypeError, ValueError):
        return err("Pick who paid whom and enter an amount.")
    if frm not in ids or to not in ids or frm == to:
        return err("Pick two different people from the group.")
    if not group["i_own"] and not any(m["id"] == to and m["is_me"] for m in group["members"]):
        receiver = next(m["name"] for m in group["members"] if m["id"] == to)
        return err(f"Only {receiver} (who gets the money) or the group's owner can mark this as paid.", 403)
    if not math.isfinite(amount) or not 0 < amount <= 10_000_000:
        return err("Amount must be between 0 and 1,00,00,000.")
    when = d.get("date") or db.today().isoformat()
    if not _valid_date(when):
        return err("Date must be YYYY-MM-DD and not in the future.")
    db.add_split_settlement(gid, frm, to, round(amount, 2), when)
    return jsonify(_split_view(group)), 201


@bp.delete("/api/split/groups/<int:gid>/settlements/<int:sid>")
def api_split_delete_settlement(gid, sid):
    if not db.delete_split_settlement(gid, sid):
        return err("Payment not found, or you can't remove it (only the group's owner or the person paid can).", 404)
    group, e = _split_group_or_404(gid)
    return e or jsonify(_split_view(group))
