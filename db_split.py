"""Split bills and households: the database side. Re-exported by db, so callers use db.list_split_groups() etc.

A group belongs to the account that created it (split_*.user_id). Other people in it are names, and any of them can be
linked to their own account with an invite code: they then see the group, add expenses and record payments, and their
share lands in their own expenses. Nobody in a group sees another member's income, personal expenses, budgets or goals.
"""
import re
import secrets
from datetime import datetime, timedelta, timezone

from db import _insert_split, _now, _rows, conn, uid


MAX_SPLIT_MEMBERS = 20
INVITE_DAYS = 7
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O or 1/I: easy to read out


def _group_owner(c, gid):
    """The owner's id if the signed-in user may use this group (owner, or a member linked to their account)."""
    r = c.execute("SELECT g.user_id FROM split_groups g WHERE g.id=? AND (g.user_id=? OR EXISTS "
                  "(SELECT 1 FROM split_members m WHERE m.group_id=g.id AND m.account_id=?))", (gid, uid(), uid())).fetchone()
    return r["user_id"] if r else None


def list_split_groups():
    with conn() as c:
        groups = _rows(c.execute("SELECT g.id, g.name, g.created_at, g.user_id AS owner_id FROM split_groups g WHERE g.user_id=? OR EXISTS "
                                 "(SELECT 1 FROM split_members m WHERE m.group_id=g.id AND m.account_id=?) ORDER BY g.id", (uid(), uid())))
        ids = [g["id"] for g in groups] or [0]
        members = _rows(c.execute(f"SELECT m.id, m.group_id, m.name, m.account_id, m.invite_code, m.invite_expires, u.photo_at "
                                  f"FROM split_members m LEFT JOIN users u ON u.id = m.account_id "
                                  f"WHERE m.group_id IN ({','.join('?' * len(ids))}) ORDER BY m.id", ids))
    me = uid()
    for g in groups:
        owner = g.pop("owner_id")
        g["i_own"] = owner == me
        g["members"] = [{"id": m["id"], "name": m["name"], "is_me": m["account_id"] == me,
                         "joined": m["account_id"] is not None, "is_owner": m["account_id"] == owner,
                         "photo": f"/api/split/groups/{g['id']}/members/{m['id']}/photo?v={m['photo_at']}" if m["photo_at"] else None,
                         # only the owner sees pending invite codes
                         **({"invite_code": m["invite_code"], "invite_expires": m["invite_expires"]}
                            if owner == me and m["invite_code"] and m["account_id"] is None else {})}
                        for m in members if m["group_id"] == g["id"]]
    return groups


def split_member_account(gid, mid):
    """The account linked to a member of a group the signed-in user can see (for their photo), else None."""
    with conn() as c:
        owner = _group_owner(c, gid)
        r = owner and c.execute("SELECT account_id FROM split_members WHERE id=? AND group_id=? AND user_id=?", (mid, gid, owner)).fetchone()
        return r["account_id"] if r else None


def get_split_group(gid):
    return next((g for g in list_split_groups() if g["id"] == gid), None)


def add_split_group(name, member_names):
    """member_names[0] is the account owner ("You")."""
    with conn() as c:
        gid = c.insert("INSERT INTO split_groups(user_id, name, created_at) VALUES (?,?,?)", (uid(), name, _now()))
        for i, n in enumerate(member_names):
            c.insert("INSERT INTO split_members(user_id, group_id, name, is_me, account_id) VALUES (?,?,?,?,?)",
                     (uid(), gid, n, int(i == 0), uid() if i == 0 else None))
    return gid


def add_split_member(gid, name):
    with conn() as c:
        owner = _group_owner(c, gid)
        return owner and c.insert("INSERT INTO split_members(user_id, group_id, name, is_me) VALUES (?,?,?,0)", (owner, gid, name))


def rename_split_member(gid, mid, name):
    with conn() as c:
        owner = _group_owner(c, gid)
        if not owner:
            return 0
        return c.execute("UPDATE split_members SET name=? WHERE id=? AND group_id=? AND user_id=?", (name, mid, gid, owner)).rowcount


def delete_split_group(gid):
    """Only the owner can delete. Removes the group and its records; personal expenses already logged stay."""
    with conn() as c:
        sids = [r["id"] for r in c.execute("SELECT id FROM split_expenses WHERE group_id=? AND user_id=?", (gid, uid())).fetchall()]
        for sid in sids:
            c.execute("DELETE FROM split_shares WHERE split_expense_id=? AND user_id=?", (sid, uid()))
        for t in ("split_expenses", "split_settlements", "split_members"):
            c.execute(f"DELETE FROM {t} WHERE group_id=? AND user_id=?", (gid, uid()))
        return c.execute("DELETE FROM split_groups WHERE id=? AND user_id=?", (gid, uid())).rowcount


def add_split_expense(gid, description, amount, category, on_date, paid_by, members):
    with conn() as c:
        owner = _group_owner(c, gid)
        return owner and _insert_split(c, owner, gid, description, amount, category, on_date, paid_by, members, uid())


def list_split_expenses(gid):
    with conn() as c:
        owner = _group_owner(c, gid)
        rows = _rows(c.execute("SELECT * FROM split_expenses WHERE group_id=? AND user_id=? ORDER BY date DESC, id DESC", (gid, owner)))
        shares = _rows(c.execute("SELECT s.split_expense_id, s.member_id, s.share FROM split_shares s JOIN split_expenses e "
                                 "ON e.id = s.split_expense_id WHERE e.group_id=? AND s.user_id=?", (gid, owner)))
    by = {}
    for s in shares:
        by.setdefault(s["split_expense_id"], {})[s["member_id"]] = s["share"]
    me = uid()
    for r in rows:
        r["shares"] = by.get(r["id"], {})
        r["can_delete"] = owner == me or r.get("added_by") == me
        for k in ("personal_expense_id", "user_id", "added_by"):   # account ids stay on the server
            r.pop(k, None)
    return rows


def delete_split_expense(gid, sid):
    """Delete a shared expense and the personal expenses it logged (in every linked account), if still there.
    The owner can delete any; other members only what they added."""
    with conn() as c:
        owner = _group_owner(c, gid)
        if not owner:
            return 0
        r = c.execute("SELECT personal_expense_id, added_by FROM split_expenses WHERE id=? AND group_id=? AND user_id=?",
                      (sid, gid, owner)).fetchone()
        if not r or not (owner == uid() or r["added_by"] == uid()):
            return 0
        if r["personal_expense_id"]:   # older records: the owner's share was stored on the expense itself
            c.execute("DELETE FROM expenses WHERE id=? AND user_id=? AND source='split'", (r["personal_expense_id"], owner))
        for s in c.execute("SELECT s.personal_expense_id, m.account_id FROM split_shares s LEFT JOIN split_members m ON m.id = s.member_id "
                           "WHERE s.split_expense_id=? AND s.personal_expense_id IS NOT NULL", (sid,)).fetchall():
            if s["account_id"]:
                c.execute("DELETE FROM expenses WHERE id=? AND user_id=? AND source='split'", (s["personal_expense_id"], s["account_id"]))
        c.execute("DELETE FROM split_shares WHERE split_expense_id=? AND user_id=?", (sid, owner))
        return c.execute("DELETE FROM split_expenses WHERE id=? AND user_id=?", (sid, owner)).rowcount


def list_split_settlements(gid):
    with conn() as c:
        owner = _group_owner(c, gid)
        rows = _rows(c.execute("SELECT * FROM split_settlements WHERE group_id=? AND user_id=? ORDER BY date DESC, id DESC", (gid, owner)))
    for r in rows:
        r.pop("user_id", None)
    return rows


def add_split_settlement(gid, from_member, to_member, amount, on_date):
    with conn() as c:
        owner = _group_owner(c, gid)
        return owner and c.insert("INSERT INTO split_settlements(user_id, group_id, from_member, to_member, amount, date, created_at) VALUES (?,?,?,?,?,?,?)",
                                  (owner, gid, from_member, to_member, float(amount), on_date, _now()))


def delete_split_settlement(gid, sid):
    """The owner, or the person who received the money, can take a repayment back."""
    with conn() as c:
        owner = _group_owner(c, gid)
        if not owner:
            return 0
        r = c.execute("SELECT m.account_id FROM split_settlements s LEFT JOIN split_members m ON m.id = s.to_member "
                      "WHERE s.id=? AND s.group_id=? AND s.user_id=?", (sid, gid, owner)).fetchone()
        if not r or not (owner == uid() or r["account_id"] == uid()):
            return 0
        return c.execute("DELETE FROM split_settlements WHERE id=? AND group_id=? AND user_id=?", (sid, gid, owner)).rowcount


def member_in_use(gid, mid):
    with conn() as c:
        o = _group_owner(c, gid)
        return bool(c.execute("SELECT 1 FROM split_expenses WHERE group_id=? AND user_id=? AND paid_by=? UNION "
                              "SELECT 1 FROM split_shares WHERE user_id=? AND member_id=? UNION "
                              "SELECT 1 FROM split_settlements WHERE group_id=? AND user_id=? AND (from_member=? OR to_member=?)",
                              (gid, o, mid, o, mid, gid, o, mid, mid)).fetchone())


def delete_split_member(gid, mid):
    """Owner only; never the owner's own row, and never someone who has joined (they leave themselves)."""
    with conn() as c:
        return c.execute("DELETE FROM split_members WHERE id=? AND group_id=? AND user_id=? AND is_me=0 AND account_id IS NULL",
                         (mid, gid, uid())).rowcount


def create_split_invite(gid, mid):
    """Owner only: a short code that links this person's place in the group to whoever enters it (valid 7 days)."""
    code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
    expires = (datetime.now(timezone.utc) + timedelta(days=INVITE_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    with conn() as c:
        n = c.execute("UPDATE split_members SET invite_code=?, invite_expires=? WHERE id=? AND group_id=? AND user_id=? AND account_id IS NULL",
                      (code, expires, mid, gid, uid())).rowcount
    return code if n else None


def cancel_split_invite(gid, mid):
    with conn() as c:
        return c.execute("UPDATE split_members SET invite_code=NULL, invite_expires=NULL WHERE id=? AND group_id=? AND user_id=?",
                         (mid, gid, uid())).rowcount


def join_split_group(code):
    """Link the signed-in account to the member the code was made for. Returns (group id, None) or (None, reason)."""
    code = re.sub(r"[^A-Z0-9]", "", str(code or "").upper())
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with conn() as c:
        m = c.execute("SELECT id, group_id, user_id, invite_expires, account_id FROM split_members WHERE invite_code=?",
                      (code,)).fetchone() if len(code) == 8 else None
        if not m or m["account_id"] is not None:
            return None, "That code isn't valid. Ask for a new one."
        if m["invite_expires"] and m["invite_expires"] < now:
            return None, "That code has expired. Ask for a new one."
        if m["user_id"] == uid() or c.execute("SELECT 1 FROM split_members WHERE group_id=? AND account_id=?",
                                              (m["group_id"], uid())).fetchone():
            return None, "You're already in this group."
        c.execute("UPDATE split_members SET account_id=?, invite_code=NULL, invite_expires=NULL WHERE id=?", (uid(), m["id"]))
        return m["group_id"], None


def leave_split_group(gid):
    """A member who joined leaves: their name stays on past records; expenses already in their account stay."""
    with conn() as c:
        return c.execute("UPDATE split_members SET account_id=NULL WHERE group_id=? AND account_id=? AND user_id<>?",
                         (gid, uid(), uid())).rowcount
