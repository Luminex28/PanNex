"""Run with: python -m unittest discover -s tests -v   (no API key needed)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["GEMINI_API_KEY"] = ""  # present-but-empty so .env cannot re-enable live calls during tests
os.environ.pop("VOICE_TOKEN", None)
os.environ.setdefault("RATE_LIMIT_PER_MIN", "1000")
os.environ.setdefault("AUTH_RATE_LIMIT_PER_MIN", "1000")
os.environ["MAIL_SYNC"] = "1"
os.environ.pop("SMTP_HOST", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import ai  # noqa: E402
import app as app_module  # noqa: E402
import db  # noqa: E402


def new_client(guest=True):
    """Test client that sends the CSRF header; by default signed in as a fresh demo user with sample data."""
    c = app_module.app.test_client()
    c.environ_base["HTTP_X_BB"] = "1"
    if guest:
        assert c.post("/api/auth/guest").status_code == 201
    return c


def newest_user_id():
    with db.conn() as k:
        return k.execute("SELECT MAX(id) AS m FROM users").fetchone()["m"]


class CategorisationTests(unittest.TestCase):
    CASES = [
        ("Swiggy dinner", "Food & Dining"), ("lunch at canteen", "Food & Dining"),
        ("vegetables from market", "Groceries"), ("Uber to office", "Transport"),
        ("metro recharge", "Transport"), ("Myntra shirt", "Shopping"),
        ("WiFi bill", "Bills & Utilities"), ("Netflix subscription", "Entertainment"),
        ("Udemy course", "Education"), ("pharmacy medicines", "Health"),
        ("gift for friend", "Other"),
    ]

    def test_rules(self):
        for text, expected in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(ai.categorize_rules(text), expected)


class ParsingTests(unittest.TestCase):
    def test_basic(self):
        p, eng = ai.parse_expense("spent 250 on lunch")
        self.assertEqual((p["amount"], p["category"], eng), (250.0, "Food & Dining", "rules"))

    def test_rupee_symbol_and_commas(self):
        p, _ = ai.parse_expense("paid ₹1,200 for electricity bill")
        self.assertEqual(p["amount"], 1200.0)
        self.assertEqual(p["category"], "Bills & Utilities")

    def test_yesterday(self):
        p, _ = ai.parse_expense("450 uber yesterday")
        self.assertEqual(p["category"], "Transport")
        self.assertLess(p["date"], db.today().isoformat())

    def test_no_amount(self):
        self.assertEqual(ai.parse_expense("bought some lunch"), (None, None))


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = new_client()

    def test_summary_has_seeded_data(self):
        s = self.c.get("/api/summary").get_json()
        self.assertGreater(s["total_spent"], 0)
        self.assertEqual(len(s["categories"]), len(db.CATEGORIES))
        self.assertGreater(s["budget_total"], 0)

    def test_add_and_delete(self):
        r = self.c.post("/api/expenses", json={"amount": 99, "description": "Chai"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["category"], "Food & Dining")
        self.assertEqual(self.c.delete(f"/api/expenses/{r.get_json()['id']}").get_json()["deleted"], 1)

    def test_validation(self):
        for body in ({"amount": -5, "description": "x"}, {"amount": "abc", "description": "x"},
                     {"amount": 5, "description": ""}, {"amount": 5, "description": "x", "date": "2999-01-01"}):
            self.assertEqual(self.c.post("/api/expenses", json=body).status_code, 400, body)

    def test_quick_add(self):
        r = self.c.post("/api/quick-add", json={"text": "spent 180 on coffee"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["category"], "Food & Dining")
        self.assertEqual(self.c.post("/api/quick-add", json={"text": "nothing here"}).status_code, 400)

    def test_budget_alert_triggers(self):
        self.c.put("/api/budgets", json={"Other": 100})
        r = self.c.post("/api/expenses", json={"amount": 500, "description": "mystery thing", "category": "Other"})
        self.assertIn("over budget", r.get_json()["alert"])
        s = self.c.get("/api/summary").get_json()
        self.assertTrue(any(a["level"] == "over" and "Other" in a["message"] for a in s["alerts"]))

    def test_chat_rules(self):
        a = self.c.post("/api/chat", json={"question": "how much did I spend this week?"}).get_json()
        self.assertIn("₹", a["answer"])
        self.assertEqual(a["engine"], "rules")
        left = self.c.post("/api/chat", json={"question": "how much is left in food?"}).get_json()["answer"]
        self.assertIn("Food & Dining", left)

    def test_investment_guardrail(self):
        a = self.c.post("/api/chat", json={"question": "which mutual fund should I buy?"}).get_json()["answer"]
        self.assertIn("not investment", a)
        b = self.c.post("/api/chat", json={"question": "should I buy bitcoin?"}).get_json()["answer"]
        self.assertIn("not investment", b)

    def test_insights(self):
        r = self.c.get("/api/insights?refresh=1").get_json()
        self.assertTrue(r["insights"] and r["tips"])

class GeminiPathTests(unittest.TestCase):
    """Mock the HTTP call so the Gemini branch is exercised without a key."""

    def setUp(self):
        ai._blocked_until = 0.0
        db.set_user(db.create_user(is_guest=True))  # ai.chat reads the current user's data

    def tearDown(self):
        db.clear_user()

    def _resp(self, text):
        m = mock.Mock()
        m.raise_for_status = lambda: None
        m.json.return_value = {"candidates": [{"content": {"parts": [{"text": text}]}}]}
        return m

    def test_parse_via_gemini(self):
        payload = '{"amount": 320, "description": "Dinner", "category": "Food & Dining", "date": "2020-01-01"}'
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "x"}), \
             mock.patch("ai.requests.post", return_value=self._resp(payload)) as post:
            p, eng = ai.parse_expense("had dinner for 320")
        self.assertEqual(eng, "gemini")
        self.assertEqual(p["amount"], 320.0)
        self.assertEqual(post.call_args.kwargs["headers"]["x-goog-api-key"], "x")

    def test_bad_category_from_gemini_falls_back(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "x"}), \
             mock.patch("ai.requests.post", return_value=self._resp('{"category": "Spaceships"}')):
            self.assertEqual(ai.categorize("swiggy order"), ("Food & Dining", "rules"))

    def test_gemini_failure_falls_back(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "x"}), \
             mock.patch("ai.requests.post", side_effect=RuntimeError("quota")):
            answer, eng = ai.chat("how much did I spend this month?")
        self.assertEqual(eng, "rules")
        self.assertIn("₹", answer)

    def test_json_fenced(self):
        self.assertEqual(ai._json('```json\n{"a": 1}\n```'), {"a": 1})


class QuotaTests(unittest.TestCase):
    def tearDown(self):
        ai._blocked_until = 0.0

    def test_quota_error_pauses_gemini_calls(self):
        ai._blocked_until = 0.0
        resp = mock.Mock(status_code=429)
        resp.json.return_value = {"error": {"details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "120s"}]}}
        resp.raise_for_status.side_effect = RuntimeError("429")
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}), mock.patch.object(ai.requests, "post", return_value=resp) as post:
            self.assertIsNone(ai._gemini("hi"))
            self.assertIsNone(ai._gemini("hi again"))
        self.assertEqual(post.call_count, 1)  # second call skipped while blocked
        self.assertEqual(ai._retry_seconds(resp), 120.0)


class PlainTextTests(unittest.TestCase):
    def test_markdown_is_stripped_from_text_replies(self):
        resp = mock.Mock(status_code=200)
        resp.raise_for_status.return_value = None
        resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": "Watch **Food** spending"}]}}]}
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}), mock.patch.object(ai.requests, "post", return_value=resp):
            self.assertEqual(ai._gemini("hi"), "Watch Food spending")


class RegressionTests(unittest.TestCase):
    def setUp(self):
        self.c = new_client()

    def test_bad_query_params_return_400(self):
        for path in ("/api/expenses?limit=abc", "/api/summary?month=abc", "/api/summary?month=2026-13"):
            with self.subTest(path=path):
                self.assertEqual(self.c.get(path).status_code, 400)

    def test_nan_and_inf_rejected(self):
        for v in ("nan", "inf"):
            r = self.c.post("/api/expenses", json={"amount": v, "description": "x"})
            self.assertEqual(r.status_code, 400)
        self.assertEqual(self.c.put("/api/budgets", json={"Other": "nan"}).status_code, 400)

    def test_taxi_is_not_tax(self):
        self.assertFalse(ai.is_regulated("how much did I spend on taxi?"))
        self.assertTrue(ai.is_regulated("which mutual fund should I buy"))
        self.assertTrue(ai.is_regulated("help me save income tax"))

    def test_guardrail_blocks_before_gemini(self):
        with mock.patch.object(ai, "_gemini") as g:
            ans, _ = ai.chat("should I invest in bitcoin?")
        g.assert_not_called()
        self.assertIn("licensed financial advisor", ans)

    def test_plural_keywords(self):
        self.assertEqual(ai.categorize_rules("2 shirts"), "Shopping")

    def test_pages_render(self):
        for path in ("/", "/add", "/insights", "/expenses", "/assistant", "/budgets"):
            with self.subTest(path=path):
                self.assertEqual(self.c.get(path).status_code, 200)

    def test_tap_to_add_needs_only_amount_and_category(self):
        r = self.c.post("/api/expenses", json={"amount": 75, "category": "Transport"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json["description"], "Transport")
        self.assertEqual(self.c.post("/api/expenses", json={"amount": 75}).status_code, 400)

    def test_amount_prefers_price_over_quantity(self):
        self.assertEqual(ai.parse_rules("bought 2 shirts for 500")["amount"], 500.0)
        self.assertEqual(ai.parse_rules("spent 12.5k on rent")["amount"], 12500.0)


class FeatureTests(unittest.TestCase):
    def setUp(self):
        self.c = new_client()

    def test_multi_expense_rules(self):
        items = ai.parse_rules_multi("coffee 80 and lunch 200")
        self.assertEqual([i["amount"] for i in items], [80.0, 200.0])
        self.assertEqual(len(ai.parse_rules_multi("bought 2 shirts and 1 bag for 500")), 1)
        self.assertEqual(len(ai.parse_rules_multi("paid 1,200 for electricity bill")), 1)

    def test_quick_add_multi(self):
        r = self.c.post("/api/quick-add", json={"text": "spent 80 on coffee and 200 on lunch yesterday"})
        self.assertEqual((r.status_code, r.json["count"]), (201, 2))
        self.assertEqual({i["date"] for i in r.json["items"]}, {(db.today() - __import__("datetime").timedelta(days=1)).isoformat()})

    def test_edit_expense(self):
        eid = self.c.post("/api/expenses", json={"amount": 100, "category": "Other"}).json["id"]
        r = self.c.put(f"/api/expenses/{eid}", json={"amount": 150, "category": "Transport", "description": "Cab"})
        self.assertEqual((r.status_code, r.json["amount"], r.json["category"]), (200, 150.0, "Transport"))
        self.assertEqual(self.c.put(f"/api/expenses/{eid}", json={"amount": -1}).status_code, 400)
        self.assertEqual(self.c.put("/api/expenses/999999", json={"amount": 5}).status_code, 404)

    def test_csv_export_is_safe(self):
        self.c.post("/api/expenses", json={"amount": 5, "description": "=HYPERLINK(1)", "category": "Other"})
        r = self.c.get("/api/export.csv")
        self.assertEqual(r.mimetype, "text/csv")
        body = r.get_data(as_text=True)
        self.assertTrue(body.startswith("date,amount,category,description,source"))
        self.assertIn("'=HYPERLINK(1)", body)

    def test_recurring_posts_once_per_month(self):
        t = db.today()
        r = self.c.post("/api/recurring", json={"description": "Gym", "amount": 999, "category": "Health", "day": t.day})
        self.assertEqual(r.status_code, 201)
        n = lambda: sum(1 for e in self.c.get("/api/expenses?limit=200").get_json() if e["description"] == "Gym")
        before = n()
        self.assertEqual(before, 1)
        self.c.get("/api/summary"); self.c.get("/api/summary")
        self.assertEqual(n(), before)  # idempotent
        self.assertEqual(self.c.post("/api/recurring", json={"description": "x", "amount": 5, "category": "Other", "day": 40}).status_code, 400)

    def test_goals(self):
        r = self.c.post("/api/goals", json={"name": "Trip", "target": 10000, "deadline": "2999-01-01"})
        self.assertEqual(r.status_code, 201)
        gid = r.json["id"]
        g = self.c.post(f"/api/goals/{gid}/contribute", json={"amount": 2500}).json
        self.assertEqual((g["saved"], g["pct"]), (2500.0, 25))
        self.assertIsNotNone(g["monthly_needed"])
        self.assertEqual(self.c.post("/api/goals", json={"name": "x", "target": -5}).status_code, 400)
        q = self.c.post("/api/quick-add", json={"text": "save 10000 by march"})
        self.assertEqual((q.status_code, q.json["kind"], q.json["goal"]["target"]), (201, "goal", 10000.0))

    def test_what_if_and_weekly(self):
        r = self.c.get("/api/what-if?category=Food%20%26%20Dining&pct=20").json
        self.assertLessEqual(r["new_projected"], r["projected"])
        self.assertEqual(self.c.get("/api/what-if?category=Nope&pct=5").status_code, 400)
        ans = self.c.post("/api/chat", json={"question": "what if I cut food by 15%?"}).json["answer"]
        self.assertIn("15%", ans)
        w = self.c.get("/api/weekly").json
        self.assertIn("text", w)

    def test_rate_limit(self):
        app_module._hits.clear()
        with mock.patch.dict(os.environ, {"RATE_LIMIT_PER_MIN": "3"}):
            codes = [self.c.get("/api/weekly").status_code for _ in range(5)]
        app_module._hits.clear()
        self.assertEqual(codes, [200, 200, 200, 429, 429])


class ConnectionReuseTests(unittest.TestCase):
    def test_one_connection_per_request(self):
        c = new_client()
        real = db._open_raw
        opened = []
        with mock.patch.object(db, "_open_raw", side_effect=lambda: opened.append(1) or real()):
            self.assertEqual(c.get("/api/summary").status_code, 200)
            self.assertEqual(c.post("/api/expenses", json={"amount": 5, "category": "Other"}).status_code, 201)
        self.assertEqual(len(opened), 2)  # one per request, however many queries each ran


class PersistentConnectionTests(unittest.TestCase):
    def test_pg_connection_is_kept_and_replaced_when_closed(self):
        class Fake:
            closed = False
            def execute(self, *a): return self
            def rollback(self): pass
            def close(self): self.closed = True
        made = []
        def opener():
            made.append(Fake()); return made[-1]
        db._tls.raw = None
        with mock.patch.object(db, "_open_raw", side_effect=opener):
            first = db._pg_shared()
            self.assertIs(db._pg_shared(), first)          # reused
            self.assertEqual(len(made), 1)
            first.closed = True                              # server dropped it
            second = db._pg_shared()
            self.assertIsNot(second, first)
            db._tls.last = 0.0                               # idle too long: pinged, still fine
            self.assertIs(db._pg_shared(), second)
        db._tls.raw = None


class PostgresAdapterTests(unittest.TestCase):
    def test_database_url_cleaning(self):
        url = "postgresql://user:pw@host.example/db?sslmode=require"
        pasted = f'# Postgres\nDATABASE_URL="{url}"\nDATABASE_URL_POOLED="postgresql://other@pool/db"\n'
        for raw in (url, f"'{url}'", f"psql '{url}'", pasted, f"  {url}  "):
            self.assertEqual(db._clean_database_url(raw), url, raw)
        self.assertEqual(db._clean_database_url(""), "")

    """No Postgres server needed: check the SQL translation. Run the whole suite with DATABASE_URL set to test a real one."""

    def test_placeholders_and_returning(self):
        seen = []

        class Raw:
            def execute(self, sql, args=()):
                seen.append((sql, args))
                return self
            def fetchone(self):
                return {"id": 7}

        with mock.patch.object(db, "IS_PG", True):
            c = db._Conn(Raw())
            self.assertEqual(c.insert("INSERT INTO t(a,b) VALUES (?,?)", (1, 2)), 7)
            c.execute("SELECT * FROM t WHERE a=? AND b LIKE ?", (1, "x-%"))
        self.assertEqual(seen[0][0], "INSERT INTO t(a,b) VALUES (%s,%s) RETURNING id")
        self.assertNotIn("?", seen[1][0])

    def test_schema_dialects(self):
        pg, lite = db._schema(True), db._schema(False)
        self.assertIn("SERIAL PRIMARY KEY", pg)
        self.assertNotIn("AUTOINCREMENT", pg)
        self.assertIn("AUTOINCREMENT", lite)
        self.assertNotIn("REAL NOT NULL", pg)  # 4-byte REAL would lose paise precision on Postgres


class PasswordResetTests(unittest.TestCase):
    def make(self, email, password="original pass 1"):
        c = new_client(guest=False)
        self.assertEqual(c.post("/api/auth/signup", json={"email": email, "password": password}).status_code, 201)
        return c

    def request_link(self, email):
        sent = []
        with mock.patch.object(app_module.mailer, "deliver", side_effect=lambda to, sub, body: sent.append((to, sub, body))):
            r = new_client(guest=False).post("/api/auth/forgot", json={"email": email})
        self.assertEqual(r.status_code, 200)
        return r.get_json(), sent

    def test_full_reset_flow_and_link_is_single_use(self):
        old = self.make("reset1@example.com")
        _, sent = self.request_link("reset1@example.com")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "reset1@example.com")
        token = sent[0][2].split("token=")[1].split()[0]
        c = new_client(guest=False)
        self.assertEqual(c.post("/api/auth/reset", json={"token": token, "password": "short"}).status_code, 400)
        self.assertEqual(c.post("/api/auth/reset", json={"token": token, "password": "brand new pass 2"}).status_code, 200)
        self.assertEqual(c.post("/api/auth/reset", json={"token": token, "password": "another pass 3"}).status_code, 400)  # used
        self.assertEqual(c.post("/api/auth/login", json={"email": "reset1@example.com", "password": "original pass 1"}).status_code, 401)
        self.assertEqual(c.post("/api/auth/login", json={"email": "reset1@example.com", "password": "brand new pass 2"}).status_code, 200)
        self.assertEqual(old.get("/api/me").status_code, 401)  # other devices are signed out

    def test_no_account_enumeration(self):
        self.make("exists@example.com")
        known, sent_known = self.request_link("exists@example.com")
        unknown, sent_unknown = self.request_link("ghost@example.com")
        self.assertEqual(known, unknown)
        self.assertEqual((len(sent_known), len(sent_unknown)), (1, 0))

    def test_expired_and_bad_tokens(self):
        self.make("exp@example.com")
        _, sent = self.request_link("exp@example.com")
        token = sent[0][2].split("token=")[1].split()[0]
        uid = db.get_user_by_email("exp@example.com")["id"]
        with db.conn() as k:
            k.execute("UPDATE password_resets SET expires_at='2000-01-01 00:00:00' WHERE user_id=?", (uid,))
        c = new_client(guest=False)
        self.assertEqual(c.post("/api/auth/reset", json={"token": token, "password": "brand new pass 2"}).status_code, 400)
        self.assertEqual(c.post("/api/auth/reset", json={"token": "nonsense", "password": "brand new pass 2"}).status_code, 400)

    def test_new_request_replaces_old_link(self):
        self.make("two@example.com")
        _, first = self.request_link("two@example.com")
        _, second = self.request_link("two@example.com")
        t1, t2 = (x[0][2].split("token=")[1].split()[0] for x in (first, second))
        c = new_client(guest=False)
        self.assertEqual(c.post("/api/auth/reset", json={"token": t1, "password": "brand new pass 2"}).status_code, 400)
        self.assertEqual(c.post("/api/auth/reset", json={"token": t2, "password": "brand new pass 2"}).status_code, 200)

    def test_pages_are_public(self):
        c = new_client(guest=False)
        self.assertEqual(c.get("/reset?token=x").status_code, 200)

    def test_mailer_logs_when_smtp_missing(self):
        import mailer
        self.assertFalse(mailer.deliver("a@b.co", "s", "body"))


class EmptyStateTests(unittest.TestCase):
    def test_new_account_has_no_data_and_no_ai_calls(self):
        c = new_client(guest=False)
        c.post("/api/auth/signup", json={"email": "fresh@example.com", "password": "fresh pass 123"})
        s = c.get("/api/summary").get_json()
        self.assertEqual((s["txn_count"], s["total_spent"], s["prev_month_total"]), (0, 0, 0))
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}), mock.patch.object(ai.requests, "post") as post:
            ins = c.get("/api/insights?refresh=1").get_json()
            wk = c.get("/api/weekly").get_json()
        post.assert_not_called()  # nothing to analyse, so no model call is spent
        self.assertEqual((ins["engine"], wk["engine"]), ("rules", "rules"))
        self.assertIn("No expenses logged", wk["text"])
        self.assertEqual(c.get("/api/expenses").get_json(), [])


class AuthTests(unittest.TestCase):
    def signup(self, email, password="correct horse 9"):
        c = new_client(guest=False)
        r = c.post("/api/auth/signup", json={"email": email, "password": password})
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        return c

    def test_requires_sign_in(self):
        c = new_client(guest=False)
        r = c.get("/api/summary")
        self.assertEqual((r.status_code, r.get_json()["auth_required"]), (401, True))
        self.assertEqual(c.get("/").status_code, 302)
        self.assertTrue(c.get("/").headers["Location"].endswith("/login"))
        self.assertEqual(c.get("/login").status_code, 200)
        self.assertEqual(c.get("/api/health").status_code, 200)

    def test_csrf_header_required_for_writes(self):
        c = new_client()
        del c.environ_base["HTTP_X_BB"]
        self.assertEqual(c.post("/api/expenses", json={"amount": 5, "category": "Other"}).status_code, 403)
        self.assertEqual(c.post("/api/auth/logout").status_code, 403)

    def test_signup_login_logout(self):
        email = "alice@example.com"
        c = self.signup(email)
        self.assertEqual(c.get("/api/summary").get_json()["txn_count"], 0)  # real accounts start empty
        self.assertGreater(c.get("/api/summary").get_json()["budget_total"], 0)
        c.post("/api/auth/logout")
        self.assertEqual(c.get("/api/summary").status_code, 401)
        bad = c.post("/api/auth/login", json={"email": email, "password": "wrong password"})
        self.assertEqual(bad.status_code, 401)
        self.assertEqual(c.post("/api/auth/login", json={"email": "nobody@example.com", "password": "whatever123"}).status_code, 401)
        ok = c.post("/api/auth/login", json={"email": email.upper(), "password": "correct horse 9"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(c.get("/api/me").get_json()["email"], email)

    def test_signup_validation(self):
        c = new_client(guest=False)
        for body in ({"email": "nope", "password": "longenough1"}, {"email": "a@b.co", "password": "short"}):
            self.assertEqual(c.post("/api/auth/signup", json=body).status_code, 400, body)
        self.signup("dup@example.com")
        self.assertEqual(c.post("/api/auth/signup", json={"email": "dup@example.com", "password": "another pass 1"}).status_code, 409)

    def test_data_isolation_between_users(self):
        a, b = self.signup("a-iso@example.com"), self.signup("b-iso@example.com")
        eid = a.post("/api/expenses", json={"amount": 123, "category": "Other"}).get_json()["id"]
        gid = a.post("/api/goals", json={"name": "Private", "target": 1000}).get_json()["id"]
        rid = a.post("/api/recurring", json={"description": "Rent", "amount": 900, "category": "Bills & Utilities", "day": 28}).get_json()["id"]
        self.assertEqual(b.get("/api/expenses").get_json(), [])
        self.assertEqual(b.get("/api/goals").get_json(), [])
        self.assertEqual(b.get("/api/recurring").get_json(), [])
        self.assertEqual(b.delete(f"/api/expenses/{eid}").get_json()["deleted"], 0)
        self.assertEqual(b.put(f"/api/expenses/{eid}", json={"amount": 1}).status_code, 404)
        self.assertEqual(b.post(f"/api/goals/{gid}/contribute", json={"amount": 5}).status_code, 404)
        self.assertEqual(b.delete(f"/api/goals/{gid}").get_json()["deleted"], 0)
        self.assertEqual(b.delete(f"/api/recurring/{rid}").get_json()["deleted"], 0)
        b.put("/api/budgets", json={"Other": 7})
        self.assertNotEqual(a.get("/api/budgets").get_json()["Other"], 7)
        self.assertEqual(len(a.get("/api/expenses").get_json()), 1)  # still there

    def test_guest_upgrade_keeps_data(self):
        c = new_client()
        before = c.get("/api/summary").get_json()["total_spent"]
        self.assertGreater(before, 0)
        r = c.post("/api/auth/signup", json={"email": "upgrade@example.com", "password": "longenough1"})
        self.assertEqual(r.status_code, 201)
        self.assertFalse(c.get("/api/me").get_json()["is_guest"])
        self.assertEqual(c.get("/api/summary").get_json()["total_spent"], before)

    def test_guest_logout_deletes_guest(self):
        c = new_client()
        uid = newest_user_id()
        self.assertIsNotNone(db.get_user(uid))
        c.post("/api/auth/logout")
        self.assertIsNone(db.get_user(uid))

    def test_purge_old_guests(self):
        c = new_client()
        uid = newest_user_id()
        with db.conn() as k:
            k.execute("UPDATE users SET created_at='2000-01-01 00:00:00' WHERE id=?", (uid,))
        self.assertGreaterEqual(db.purge_old_guests(7), 1)
        self.assertIsNone(db.get_user(uid))

    def test_reset_demo_only_for_guests(self):
        self.assertEqual(new_client().post("/api/reset-demo").status_code, 200)
        self.assertEqual(self.signup("noreset@example.com").post("/api/reset-demo").status_code, 403)

    def test_delete_account_needs_password(self):
        c = self.signup("bye@example.com")
        self.assertEqual(c.delete("/api/me", json={"password": "nope nope nope"}).status_code, 403)
        self.assertEqual(c.delete("/api/me", json={"password": "correct horse 9"}).status_code, 200)
        self.assertEqual(c.get("/api/me").status_code, 401)
        self.assertIsNone(db.get_user_by_email("bye@example.com"))

    def test_auth_rate_limit(self):
        app_module._hits.clear()
        c = new_client(guest=False)
        with mock.patch.dict(os.environ, {"AUTH_RATE_LIMIT_PER_MIN": "2"}):
            codes = [c.post("/api/auth/login", json={"email": "x@y.zz", "password": "whatever123"}).status_code for _ in range(4)]
        app_module._hits.clear()
        self.assertEqual(codes, [401, 401, 429, 429])


class CustomCategoryTests(unittest.TestCase):
    def setUp(self):
        self.c = new_client()

    def add(self, name="Pets", icon="🐶", color="#ff9500", budget=1500, client=None):
        return (client or self.c).post("/api/categories", json={"name": name, "icon": icon, "color": color, "budget": budget})

    def test_create_use_and_delete(self):
        r = self.add()
        self.assertEqual(r.status_code, 201)
        cats = self.c.get("/api/categories").get_json()
        self.assertEqual([x["name"] for x in cats["custom"]], ["Pets"])
        self.assertIn("Pets", [x["category"] for x in self.c.get("/api/summary").get_json()["categories"]])
        self.assertEqual(self.c.get("/api/budgets").get_json()["Pets"], 1500.0)
        e = self.c.post("/api/expenses", json={"amount": 300, "category": "Pets"})
        self.assertEqual((e.status_code, e.json["category"]), (201, "Pets"))
        d = self.c.delete("/api/categories/Pets")
        self.assertEqual(d.status_code, 200)
        moved = [x for x in self.c.get("/api/expenses?limit=5").get_json() if x["id"] == e.json["id"]][0]
        self.assertEqual(moved["category"], "Other")           # history is kept
        self.assertNotIn("Pets", self.c.get("/api/budgets").get_json())
        self.assertEqual(self.c.delete("/api/categories/Pets").status_code, 404)

    def test_validation(self):
        self.assertEqual(self.add(name="").status_code, 400)
        self.assertEqual(self.add(name="<script>").status_code, 400)
        self.assertEqual(self.add(name="x" * 31).status_code, 400)
        self.assertEqual(self.add(icon="not-an-emoji").status_code, 400)
        self.assertEqual(self.add(color="red").status_code, 400)
        self.assertEqual(self.add(budget=-5).status_code, 400)
        self.assertEqual(self.add(name="food & dining").status_code, 409)     # clashes with a built-in, ignoring case
        self.assertEqual(self.add().status_code, 201)
        self.assertEqual(self.add(name="PETS").status_code, 409)
        # an expense in a category the user does not have is not accepted as-is
        self.assertEqual(self.c.post("/api/expenses", json={"amount": 5, "category": "Nope", "description": "x"}).get_json()["category"] != "Nope", True)

    def test_limit(self):
        icons = ["🐶", "🏠", "✈️", "🎁", "☕", "🍺", "🎮", "🏋️", "💄", "👶"]
        for i in range(20):
            self.assertEqual(self.add(name=f"Cat {i}", icon=icons[i % len(icons)]).status_code, 201)
        self.assertEqual(self.add(name="One too many").status_code, 400)

    def test_categories_are_private_to_each_user(self):
        other = new_client()
        self.assertEqual(self.add(name="Secret").status_code, 201)
        self.assertEqual(other.get("/api/categories").get_json()["custom"], [])
        self.assertEqual(other.delete("/api/categories/Secret").status_code, 404)
        self.assertEqual(other.post("/api/expenses", json={"amount": 5, "category": "Secret", "description": "x"}).get_json()["category"] != "Secret", True)

    def test_rules_recognise_custom_name(self):
        self.add(name="Pets")
        db.set_user(newest_user_id())
        try:
            self.assertEqual(ai.categorize_rules("vet visit for my pets"), "Pets")
            self.assertEqual(ai.categorize_rules("swiggy dinner"), "Food & Dining")
        finally:
            db.clear_user()

    def test_edit_icon_and_colour(self):
        self.add()
        self.assertEqual(self.c.put("/api/categories/Pets", json={"icon": "🏠", "color": "#34c759"}).status_code, 200)
        self.assertEqual(self.c.get("/api/categories").get_json()["custom"][0]["icon"], "🏠")
        self.assertEqual(self.c.put("/api/categories/Pets", json={"icon": "x", "color": "#34c759"}).status_code, 400)

    def test_pages_receive_custom_category_meta(self):
        self.add(name="Pets")
        html = self.c.get("/add").get_data(as_text=True)
        self.assertIn("Pets", html)
        self.assertIn("CATEGORY_META", html)


class AccountPageTests(unittest.TestCase):
    def test_account_page_and_stats(self):
        c = new_client()
        self.assertEqual(c.get("/account").status_code, 200)
        me = c.get("/api/me").get_json()
        self.assertGreater(me["expense_count"], 0)
        self.assertEqual(me["custom_category_count"], 0)

    def test_change_password(self):
        c = new_client(guest=False)
        c.post("/api/auth/signup", json={"email": "chg@example.com", "password": "old password 1"})
        other = new_client(guest=False)
        other.post("/api/auth/login", json={"email": "chg@example.com", "password": "old password 1"})
        self.assertEqual(c.post("/api/me/password", json={"current": "wrong", "new": "new password 22"}).status_code, 403)
        self.assertEqual(c.post("/api/me/password", json={"current": "old password 1", "new": "short"}).status_code, 400)
        self.assertEqual(c.post("/api/me/password", json={"current": "old password 1", "new": "new password 22"}).status_code, 200)
        self.assertEqual(c.get("/api/me").status_code, 200)          # this device stays signed in
        self.assertEqual(other.get("/api/me").status_code, 401)      # other devices are signed out
        fresh = new_client(guest=False)
        self.assertEqual(fresh.post("/api/auth/login", json={"email": "chg@example.com", "password": "old password 1"}).status_code, 401)
        self.assertEqual(fresh.post("/api/auth/login", json={"email": "chg@example.com", "password": "new password 22"}).status_code, 200)

    def test_guest_cannot_change_password(self):
        self.assertEqual(new_client().post("/api/me/password", json={"current": "x", "new": "new password 22"}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
