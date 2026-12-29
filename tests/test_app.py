"""Run with: python -m unittest discover -s tests -v   (no API key needed)."""
import json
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
for _k in ("SMTP_HOST", "BREVO_API_KEY", "RESEND_API_KEY", "GOOGLE_CLIENT_ID"):
    os.environ.pop(_k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import ai  # noqa: E402
import analytics  # noqa: E402
import app as app_module  # noqa: E402
import accounts  # noqa: E402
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
        a = self.c.post("/api/chat", json={"question": "which mutual fund should I buy?"}).get_json()
        self.assertIn("does not give investment", a["answer"])
        self.assertEqual(a["kind"], "declined")
        b = self.c.post("/api/chat", json={"question": "should I buy bitcoin?"}).get_json()["answer"]
        self.assertIn("does not give investment", b)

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
            answer, eng, _ = ai.chat("how much did I spend this month?")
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

    def test_reply_split_across_parts_is_joined(self):
        resp = mock.Mock(status_code=200)
        resp.raise_for_status.return_value = None
        resp.json.return_value = {"candidates": [{"content": {"parts": [
            {"text": "thinking...", "thought": True}, {"text": "You are doing"}, {"text": " a great job."}]}}]}
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}), mock.patch.object(ai.requests, "post", return_value=resp):
            self.assertEqual(ai._gemini("hi"), "You are doing a great job.")


class RegressionTests(unittest.TestCase):
    def setUp(self):
        self.c = new_client()

    def test_security_headers_on_every_response(self):
        for path in ("/app/login", "/api/health", "/static/style.css"):
            with self.subTest(path=path):
                h = self.c.get(path).headers
                self.assertEqual(h.get("X-Frame-Options"), "DENY")
                self.assertIn("frame-ancestors 'none'", h.get("Content-Security-Policy", ""))
                self.assertEqual(h.get("X-Content-Type-Options"), "nosniff")
                self.assertEqual(h.get("Referrer-Policy"), "strict-origin-when-cross-origin")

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
            ans, _, kind = ai.chat("should I invest in bitcoin?")
        g.assert_not_called()
        self.assertIn("licensed financial advisor", ans)
        self.assertEqual(kind, "declined")

    def test_plural_keywords(self):
        self.assertEqual(ai.categorize_rules("2 shirts"), "Shopping")

    def test_pages_render(self):
        for path in ("/app", "/app/add", "/app/insights", "/app/expenses", "/app/assistant", "/app/budgets"):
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
        app_module.reset_rate_limits()
        with mock.patch.dict(os.environ, {"RATE_LIMIT_PER_MIN": "3"}):
            codes = [self.c.get("/api/weekly").status_code for _ in range(5)]
        app_module.reset_rate_limits()
        self.assertEqual(codes, [200, 200, 200, 429, 429])

    def test_rate_limit_count_lives_in_the_database(self):
        # Every copy of the app on Vercel reads the same count, so the limit can't be dodged by landing on another copy
        app_module.reset_rate_limits()
        self.assertEqual([db.count_hit("a|x", 100) for _ in range(3)], [1, 2, 3])
        self.assertEqual(db.count_hit("a|x", 101), 1)        # a new minute starts again
        self.assertEqual(db.count_hit("b|x", 100), 1)        # and each user and endpoint has its own count
        app_module.reset_rate_limits()
        with mock.patch.object(db, "count_hit", side_effect=RuntimeError("db down")):
            self.assertEqual(self.c.get("/api/weekly").status_code, 200)   # a broken counter never locks people out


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
        self.assertEqual(c.post("/api/auth/signup", json={"name": "Test User", "email": email, "password": password}).status_code, 201)
        return c

    def request_link(self, email):
        sent = []
        with mock.patch.object(accounts.mailer, "deliver", side_effect=lambda to, sub, body: sent.append((to, sub, body))):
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
        self.assertEqual(c.get("/app/reset?token=x").status_code, 200)

    def test_mailer_logs_when_smtp_missing(self):
        import mailer
        self.assertFalse(mailer.deliver("a@b.co", "s", "body"))


class EmptyStateTests(unittest.TestCase):
    def test_new_account_has_no_data_and_no_ai_calls(self):
        c = new_client(guest=False)
        c.post("/api/auth/signup", json={"name": "Test User", "email": "fresh@example.com", "password": "fresh pass 123"})
        s = c.get("/api/summary").get_json()
        self.assertEqual((s["txn_count"], s["total_spent"], s["prev_month_total"]), (0, 0, 0))
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}), mock.patch.object(ai.requests, "post") as post:
            ins = c.get("/api/insights?refresh=1").get_json()
            wk = c.get("/api/weekly").get_json()
        post.assert_not_called()  # nothing to analyse, so no model call is spent
        self.assertEqual((ins["engine"], wk["engine"]), ("rules", "rules"))
        self.assertIn("No expenses logged", wk["text"])
        self.assertEqual(c.get("/api/expenses").get_json(), [])

    def test_onboarding_divides_income_50_30_20(self):
        c = new_client(guest=False)
        c.post("/api/auth/signup", json={"name": "Test User", "email": "split@example.com", "password": "split pass 123"})
        p = c.post("/api/budget/split", json={"income": 40000}).get_json()
        self.assertEqual((p["needs"], p["wants"]), (20000, 12000))      # 50% and 30%
        self.assertGreaterEqual(p["savings"], 8000)                      # at least 20% left
        self.assertEqual(sum(x["limit"] for x in p["categories"]), p["needs"] + p["wants"])
        self.assertIsNone(c.get("/api/income").get_json()["income"])    # a preview saves nothing
        s = c.post("/api/budget/split", json={"income": 40000, "save": True}).get_json()
        self.assertTrue(s["saved"])
        self.assertEqual(c.get("/api/income").get_json()["income"], 40000)
        self.assertEqual(c.get("/api/budgets").get_json()["Bills & Utilities"], 8000)  # 40% of the needs half
        self.assertEqual(c.post("/api/budget/split", json={"income": 50}).status_code, 400)
        # with no history yet, Suggest my budget falls back to the same split instead of an error
        sg = c.get("/api/budget/suggest")
        self.assertEqual(sg.status_code, 200)
        self.assertEqual(sg.get_json()["total"], 32000)


class AuthTests(unittest.TestCase):
    def signup(self, email, password="correct horse 9"):
        c = new_client(guest=False)
        r = c.post("/api/auth/signup", json={"name": "Test User", "email": email, "password": password})
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        return c

    def test_requires_sign_in(self):
        c = new_client(guest=False)
        r = c.get("/api/summary")
        self.assertEqual((r.status_code, r.get_json()["auth_required"]), (401, True))
        self.assertEqual(c.get("/app").status_code, 302)
        self.assertTrue(c.get("/app").headers["Location"].endswith("/app/login"))
        self.assertEqual(c.get("/app/login").status_code, 200)
        self.assertEqual(c.get("/api/health").status_code, 200)

    def test_front_page_and_old_links(self):
        c = new_client(guest=False)
        r = c.get("/")                                    # the public front page, not the sign-in screen
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn('href="/download"', html)           # download in the navigation
        self.assertIn("data-demo", html)                  # one-click demo in the hero
        self.assertIn('href="/app"', html)
        self.assertIn('id="intro"', html)                 # the opening animation, over a page that's all there without it
        self.assertIn("Your money.", html)
        self.assertNotIn('id="auth-form"', html)
        self.assertEqual(c.get("/app/").headers["Location"], "/app")
        r = c.get("/split?join=ABC123")                   # old invite, reset and bookmark links keep working
        self.assertEqual((r.status_code, r.headers["Location"]), (301, "/app/split?join=ABC123"))
        self.assertEqual(c.get("/reset?token=x").headers["Location"], "/app/reset?token=x")
        self.assertEqual(c.get("/login").headers["Location"], "/app/login")
        self.assertIn("get-desktop", c.get("/app/login").get_data(as_text=True))
        with mock.patch.object(app_module, "DESKTOP", True):   # the desktop app has no front page
            self.assertEqual(c.get("/").headers["Location"], "/app")

    def test_website_pages(self):
        c = new_client(guest=False)
        def users():
            with db.conn() as k:
                return k.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        before = users()
        for path in ("/download", "/privacy", "/terms", "/demo", "/docs", "/docs/install", "/docs/ai-setup", "/docs/faq", "/docs/contributing"):
            r = c.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertIn('class="nav"', r.get_data(as_text=True), path)
        self.assertEqual(c.get("/docs/nope").status_code, 404)
        docs = c.get("/docs/ai-setup").get_data(as_text=True)
        self.assertIn("window.DOC_INDEX", docs)                        # docs search covers every page's headings
        self.assertIn("#troubleshooting", docs)
        self.assertIn("Opening the demo", c.get("/demo").get_data(as_text=True))
        self.assertEqual(users(), before)                                  # opening /demo never makes an account by itself
        with mock.patch.object(app_module, "DESKTOP", True):
            self.assertEqual(c.get("/download").headers["Location"], "/app")

    def test_demo_page_and_banner(self):
        g = new_client()                                                   # a demo account
        self.assertEqual(g.get("/demo").headers["Location"], "/app")
        self.assertIn('id="demo-reset"', g.get("/app").get_data(as_text=True))
        u = self.signup("real@example.com")
        self.assertNotIn('id="demo-reset"', u.get("/app").get_data(as_text=True))
        self.assertIn("already signed in", u.get("/demo").get_data(as_text=True))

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

    def test_name_is_saved_shown_and_editable(self):
        c = new_client(guest=False)
        r = c.post("/api/auth/signup", json={"name": "  Swetank   Pandey ", "email": "named@example.com", "password": "named pass 1"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(c.get("/api/me").get_json()["name"], "Swetank Pandey")   # extra spaces tidied
        c.post("/api/me/onboarded")                                              # past the one-time welcome flow
        html = c.get("/app").get_data(as_text=True)
        self.assertIn("Swetank Pandey", html)                                    # sidebar badge
        self.assertIn('data-name="Swetank"', html)                               # greeting uses the first name
        self.assertIn(">SP<", html)                                              # initials in the avatar
        self.assertEqual(c.put("/api/me/name", json={"name": "Swetank P"}).status_code, 200)
        self.assertEqual(c.get("/api/me").get_json()["name"], "Swetank P")
        self.assertEqual(c.put("/api/me/name", json={"name": ""}).status_code, 400)
        self.assertEqual(c.put("/api/me/name", json={"name": "x" * 61}).status_code, 400)
        g = new_client()                                                          # demo accounts have no name to set
        self.assertEqual(g.put("/api/me/name", json={"name": "Demo"}).status_code, 403)

    def test_signup_validation(self):
        c = new_client(guest=False)
        for body in ({"name": "Test User", "email": "nope", "password": "longenough1"}, {"name": "Test User", "email": "a@b.co", "password": "short"},
                     {"email": "a@b.co", "password": "longenough1"}, {"name": "   ", "email": "a@b.co", "password": "longenough1"}):
            self.assertEqual(c.post("/api/auth/signup", json=body).status_code, 400, body)
        self.signup("dup@example.com")
        self.assertEqual(c.post("/api/auth/signup", json={"name": "Test User", "email": "dup@example.com", "password": "another pass 1"}).status_code, 409)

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
        r = c.post("/api/auth/signup", json={"name": "Test User", "email": "upgrade@example.com", "password": "longenough1"})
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
        app_module.reset_rate_limits()
        c = new_client(guest=False)
        with mock.patch.dict(os.environ, {"AUTH_RATE_LIMIT_PER_MIN": "2"}):
            codes = [c.post("/api/auth/login", json={"email": "x@y.zz", "password": "whatever123"}).status_code for _ in range(4)]
        app_module.reset_rate_limits()
        self.assertEqual(codes, [401, 401, 429, 429])


class CustomCategoryTests(unittest.TestCase):
    def setUp(self):
        self.c = new_client()

    def add(self, name="Pets", icon="paw", color=db.COLORS[0], budget=1500, client=None):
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
        icons = ["paw", "home", "plane", "gift", "coffee", "glass", "gamepad", "dumbbell", "sparkles", "baby"]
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
        self.assertEqual(self.c.put("/api/categories/Pets", json={"icon": "home", "color": db.COLORS[1]}).status_code, 200)
        self.assertEqual(self.c.get("/api/categories").get_json()["custom"][0]["icon"], "home")
        self.assertEqual(self.c.put("/api/categories/Pets", json={"icon": "x", "color": db.COLORS[1]}).status_code, 400)

    def test_old_emoji_categories_show_as_line_icons(self):
        self.add()
        with db.conn() as c:  # a category saved before the switch to line icons
            c.execute("UPDATE categories SET icon=?, color=? WHERE name=?", ("🐶", "#ff9500", "Pets"))
        cat = self.c.get("/api/categories").get_json()["custom"][0]
        self.assertEqual((cat["icon"], cat["color"]), ("paw", db.COLORS[0]))

    def test_pages_receive_custom_category_meta(self):
        self.add(name="Pets")
        html = self.c.get("/app/add").get_data(as_text=True)
        self.assertIn("Pets", html)
        self.assertIn("CATEGORY_META", html)


class AccountPageTests(unittest.TestCase):
    def test_account_page_and_stats(self):
        c = new_client()
        self.assertEqual(c.get("/app/account").status_code, 200)
        me = c.get("/api/me").get_json()
        self.assertGreater(me["expense_count"], 0)
        self.assertEqual(me["custom_category_count"], 0)

    def test_change_password(self):
        c = new_client(guest=False)
        c.post("/api/auth/signup", json={"name": "Test User", "email": "chg@example.com", "password": "old password 1"})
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



SAMPLE_CSV = """Some Bank - account statement
Account: XXXX1234

Txn Date,Narration,Ref No,Withdrawal Amt,Deposit Amt,Balance
01/11/2026,NEFT/CR/1/ACME LTD/SALARY,1,,45000.00,90000.00
02/11/2026,UPI/DR/412345678901/SWIGGY/YESB/swiggy@ybl/Order,2,"1,250.50",,88749.50
03/11/2026,UPI/DR/412345678902/UBER INDIA/AXIS/uber@axisbank/Ride,3,230.00,,88519.50
03/11/2026,UPI/DR/412345678903/NETFLIX/HDFC/netflix@hdfcbank/Subscription,4,199.00,,88320.50
"""


class LiteracyTests(unittest.TestCase):
    def test_classification(self):
        for q, want in [("what is compound interest?", "learn"), ("how does a SIP work?", "learn"),
                        ("what is a credit score", "learn"), ("how to use UPI safely", "learn"),
                        ("what is an emergency fund", "learn"), ("what is a mutual fund", "learn"),
                        ("which stock should I buy?", "decline"), ("what is the best mutual fund", "decline"),
                        ("should I take a personal loan", "decline"), ("help me save income tax", "decline"),
                        ("how much did I spend on taxi?", "budget"), ("how can I save more?", "budget")]:
            with self.subTest(q=q):
                self.assertEqual(ai.classify_question(q), want)

    def test_explains_with_disclaimer_without_gemini(self):
        c = new_client()
        r = c.post("/api/chat", json={"question": "How does compound interest work?"}).get_json()
        self.assertEqual(r["kind"], "learn")
        self.assertIn("interest on your interest", r["answer"])
        self.assertIn(ai.DISCLAIMER, r["answer"])
        r = c.post("/api/chat", json={"question": "credit score", "mode": "learn"}).get_json()
        self.assertEqual(r["kind"], "learn")
        self.assertIn("CIBIL", r["answer"])

    def test_learn_mode_still_declines_personal_advice(self):
        r = new_client().post("/api/chat", json={"question": "which stock should I buy", "mode": "learn"}).get_json()
        self.assertEqual(r["kind"], "declined")

    def test_gemini_literacy_prompt_forbids_recommendations(self):
        with mock.patch.object(ai, "_gemini", return_value="An emergency fund is money for surprises.") as g:
            text, src = ai.explain("what is an emergency fund")
        self.assertEqual(src, "gemini")
        self.assertIn("Do NOT recommend", g.call_args.kwargs["system"])
        self.assertTrue(text.endswith(ai.DISCLAIMER))


class StatementTests(unittest.TestCase):
    def setUp(self):
        self.c = new_client(guest=False)
        self.c.post("/api/auth/signup", json={"name": "Test User", "email": f"stmt{id(self)}@example.com", "password": "password 123"})

    def _upload(self, data, name="statement.csv"):
        import io
        return self.c.post("/api/statement/parse", data={"file": (io.BytesIO(data), name)}, content_type="multipart/form-data")

    def test_us_style_dates_are_read_month_first(self):
        rows = self._upload(b"Date,Description,Amount\n11/05/2026,Swiggy,250\n11/20/2026,Uber,180\n").get_json()["rows"]
        self.assertEqual([r["date"] for r in rows], ["2026-11-05", "2026-11-20"])
        rows = self._upload(b"Date,Description,Amount\n05/11/2026,Swiggy,250\n20/11/2026,Uber,180\n").get_json()["rows"]
        self.assertEqual([r["date"] for r in rows], ["2026-11-05", "2026-11-20"])  # Indian day-first stays the default

    def test_hand_made_csv_with_item_price_and_category(self):
        r = self._upload(b"Date,Item,Category,Price\n2026-11-05,Pizza,Food,250\n2026-11-07,Rent,Bills,9000\n")
        self.assertEqual(r.status_code, 200)
        rows = r.get_json()["rows"]
        self.assertEqual([(x["description"], x["amount"], x["category"]) for x in rows],
                         [("Pizza", 250, "Food & Dining"), ("Rent", 9000, "Bills & Utilities")])

    def test_import_reports_months_so_older_statements_can_be_found(self):
        r = self.c.post("/api/statement/import", json={"rows": [{"date": "2026-08-05", "amount": 250, "description": "Swiggy", "category": "Food & Dining"}]})
        self.assertEqual(r.get_json()["months"], ["2026-08"])
        self.assertEqual(len(self.c.get("/api/expenses?month=2026-08").get_json()), 1)

    def test_unrecognised_csv_without_gemini_says_so(self):
        r = self._upload(b"hello world\nnothing here")
        self.assertEqual(r.status_code, 400)
        self.assertIn("date and amount columns", r.get_json()["error"])

    def test_helpers(self):
        import statement
        self.assertEqual(statement.parse_amount("₹1,234.50"), 1234.5)
        self.assertEqual(statement.parse_amount("(450)"), -450)
        self.assertEqual(str(statement.parse_date("12-Nov-26 10:22")), "2026-11-12")
        self.assertEqual(statement.clean_description("UPI/DR/412345678901/SWIGGY/YESB/swiggy@ybl/Order"), "Swiggy")
        self.assertEqual(statement.clean_description("UPI/DR/1/SWIGGY/YESB/swiggy@ybl/Delivery fee"), "Swiggy delivery fee")

    def test_csv_upload_review_and_import(self):
        with mock.patch.object(db, "today", return_value=__import__("datetime").date(2026, 11, 26)):
            r = self._upload(SAMPLE_CSV.encode())
            self.assertEqual(r.status_code, 200, r.get_json())
            rows = r.get_json()["rows"]
            self.assertEqual(len(rows), 4)
            salary = next(x for x in rows if x["type"] == "credit")
            self.assertFalse(salary["include"])  # money in is not an expense
            swiggy = next(x for x in rows if x["description"] == "Swiggy")
            self.assertEqual((swiggy["amount"], swiggy["category"], swiggy["date"]), (1250.5, "Food & Dining", "2026-11-02"))
            self.assertEqual(next(x for x in rows if "Uber" in x["description"])["category"], "Transport")
            # the user fixes a category in the review table before saving
            chosen = [dict(x, category="Entertainment") if "Netflix" in x["description"] else x for x in rows if x["include"]]
            imp = self.c.post("/api/statement/import", json={"rows": chosen})
            self.assertEqual(imp.status_code, 201)
            self.assertEqual(imp.get_json()["imported"], 3)
            again = self._upload(SAMPLE_CSV.encode()).get_json()["rows"]
            self.assertTrue(all(not x["include"] for x in again))  # already imported rows are unticked
        items = self.c.get("/api/expenses?month=2026-11").get_json()
        self.assertEqual({x["source"] for x in items}, {"statement"})

    def test_one_batched_gemini_call_categorises_all_rows(self):
        reply = '{"c": ["Food & Dining", "Transport", "Entertainment"]}'
        with mock.patch.object(ai, "gemini_enabled", return_value=True), mock.patch.object(ai, "_gemini", return_value=reply) as g:
            r = self._upload(SAMPLE_CSV.encode()).get_json()
        self.assertEqual(g.call_count, 1)
        self.assertEqual(r["engine"], "gemini")

    def test_pdf_and_image_go_to_gemini_as_files(self):
        out = '{"rows": [{"date": "2026-11-02", "description": "Zomato", "amount": 420, "type": "debit", "category": "Food & Dining"}]}'
        with mock.patch.object(ai, "gemini_enabled", return_value=True), mock.patch.object(ai, "_gemini", return_value=out) as g:
            r = self._upload(b"%PDF-1.4 fake", "statement.pdf").get_json()
        self.assertEqual(r["rows"][0]["description"], "Zomato")
        self.assertEqual(g.call_args.kwargs["parts"][0]["inline_data"]["mime_type"], "application/pdf")
        with mock.patch.object(ai, "gemini_enabled", return_value=False):
            r = self._upload(b"\x89PNG fake", "shot.png")
        self.assertEqual(r.status_code, 400)
        self.assertIn("needs Gemini", r.get_json()["error"])

    def test_sample_statement_and_validation(self):
        r = self.c.post("/api/statement/parse?sample=1").get_json()
        self.assertGreater(r["spend_count"], 100)
        self.assertEqual(self.c.get("/api/statement/sample.csv").status_code, 200)
        self.assertEqual(self._upload(b"hello", "notes.docx").status_code, 400)
        self.assertEqual(self.c.post("/api/statement/import", json={"rows": [{"amount": -1, "description": "x"}]}).status_code, 400)


class FlagsAndPlanningTests(unittest.TestCase):
    def setUp(self):
        self.c = new_client()  # demo data includes a big one-off, a double charge, fees and subscriptions

    def test_flags_explain_themselves(self):
        r = self.c.get("/api/flags").get_json()
        types = {f["type"] for f in r["flags"]}
        self.assertTrue({"outlier", "duplicate", "subscription", "leak"} <= types, types)
        out = next(f for f in r["flags"] if f["type"] == "outlier")
        self.assertIn("your usual", out["title"])
        self.assertTrue(all(f["why"] for f in r["flags"]))
        nw = r["needs_wants"]
        self.assertEqual(nw["needs"] + nw["wants"], nw["total"])
        self.assertIn("guideline", nw)  # demo accounts have an income

    def test_health_score(self):
        h = self.c.get("/api/health-score").get_json()
        self.assertTrue(0 <= h["score"] <= 100)
        self.assertEqual(h["score"], sum(p["points"] for p in h["parts"]))
        self.assertTrue(all(p["why"] for p in h["parts"]))

    def test_suggest_budget_respects_income(self):
        self.assertEqual(self.c.put("/api/income", json={"income": 20000}).status_code, 200)
        b = self.c.get("/api/budget/suggest").get_json()
        self.assertEqual(b["engine"], "rules")
        self.assertTrue(all(x["reason"] for x in b["categories"]))
        self.assertEqual(b["total"], sum(x["limit"] for x in b["categories"]))
        self.assertEqual(self.c.put("/api/income", json={"income": "lots"}).status_code, 400)

    def test_bad_gemini_budget_falls_back(self):
        db.set_user(newest_user_id())  # the demo user created in setUp
        try:
            with mock.patch.object(ai, "_gemini", return_value='{"limits": {"Food & Dining": {"limit": 999999}}}'):
                plan, src = ai.suggest_budget(30000)
        finally:
            db.clear_user()
        self.assertEqual(src, "rules")  # an out-of-range model answer is ignored
        self.assertLess(next(x for x in plan["categories"] if x["category"] == "Food & Dining")["limit"], 999999)

    def test_savings_plan(self):
        g = self.c.post("/api/goals", json={"name": "Trip", "target": 10000,
                                            "deadline": (db.today() + __import__("datetime").timedelta(days=100)).isoformat()}).get_json()
        p = self.c.get(f"/api/goals/{g['id']}/plan").get_json()
        self.assertGreater(p["monthly_needed"], 0)
        self.assertLessEqual(len(p["cuts"]), 3)
        self.assertIn("a month", p["text"])
        self.assertEqual(self.c.get("/api/goals/999999/plan").status_code, 404)

    def test_report_and_new_pages_render(self):
        for path in ("/app/report", "/app/import", "/app/report?month=2020-01"):
            with self.subTest(path=path):
                self.assertEqual(self.c.get(path).status_code, 200)


class DesktopAndVoiceTests(unittest.TestCase):
    """Recorded-voice transcription (all modes) and the desktop app's local Gemini key setting."""

    def setUp(self):
        ai._blocked_until = 0.0
        self.c = new_client()

    def _resp(self, text):
        m = mock.Mock()
        m.raise_for_status = lambda: None
        m.json.return_value = {"candidates": [{"content": {"parts": [{"text": text}]}}]}
        return m

    def test_transcribe_needs_key(self):
        r = self.c.post("/api/transcribe", data=b"abc", content_type="audio/webm")
        self.assertEqual(r.status_code, 503)

    def test_transcribe_via_gemini(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "x"}), \
             mock.patch("ai.requests.post", return_value=self._resp("coffee 80")) as post:
            r = self.c.post("/api/transcribe", data=b"fake-audio", content_type="audio/webm;codecs=opus")
        self.assertEqual(r.get_json(), {"text": "coffee 80"})
        part = post.call_args.kwargs["json"]["contents"][0]["parts"][0]["inline_data"]
        self.assertEqual(part["mime_type"], "audio/webm")

    def test_transcribe_no_speech(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "x"}), \
             mock.patch("ai.requests.post", return_value=self._resp("NO_SPEECH")):
            r = self.c.post("/api/transcribe", data=b"tone", content_type="audio/wav")
        self.assertEqual(r.status_code, 422)

    def test_transcribe_rejects_non_audio(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "x"}), mock.patch("ai.requests.post") as post:
            r = self.c.post("/api/transcribe", data=b"x", content_type="text/plain")
        self.assertEqual(r.status_code, 422)
        post.assert_not_called()

    def test_desktop_settings_hidden_on_web(self):
        self.assertEqual(self.c.get("/api/desktop/settings").status_code, 404)

    def test_desktop_key_saved_to_config(self):
        cfg = os.path.join(tempfile.mkdtemp(), "cfg", "config.json")
        key = "AQ.Ab8" + "k" * 40
        with mock.patch.object(app_module, "DESKTOP", True), mock.patch.object(app_module, "DESKTOP_CONFIG", cfg), \
             mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            self.assertEqual(self.c.put("/api/desktop/settings", json={"gemini_key": "bad key!"}).status_code, 400)
            s = self.c.put("/api/desktop/settings", json={"gemini_key": key}).get_json()
            self.assertTrue(s["gemini_key_set"])
            self.assertEqual(os.environ["GEMINI_API_KEY"], key)
            self.assertEqual(json.load(open(cfg))["GEMINI_API_KEY"], key)
            self.assertEqual(oct(os.stat(cfg).st_mode & 0o777), "0o600")
            self.assertFalse(self.c.put("/api/desktop/settings", json={"gemini_key": ""}).get_json()["gemini_key_set"])


class SplitBillTests(unittest.TestCase):
    def setUp(self):
        self.c = new_client()

    def _group(self, people=4, names=None):
        r = self.c.post("/api/split/groups", json={"name": "Flat", "people": people, "names": names or []})
        self.assertEqual(r.status_code, 201, r.get_json())
        return r.get_json()

    def _personal_split_rows(self):
        return [e for e in self.c.get("/api/expenses?limit=200").get_json() if e["source"] == "split"]

    def test_demo_has_a_shared_flat(self):
        groups = self.c.get("/api/split").get_json()
        self.assertEqual([g["name"] for g in groups], ["Flat 302"])
        view = self.c.get(f"/api/split/groups/{groups[0]['id']}").get_json()
        self.assertEqual(round(sum(m["balance"] for m in view["members"]), 2), 0)

    def test_create_by_count_pads_names(self):
        g = self._group(3, ["", "Rahul"])
        self.assertEqual([m["name"] for m in g["members"]], ["You", "Rahul", "Person 3"])
        self.assertTrue(g["members"][0]["is_me"])
        self.assertEqual(self.c.post("/api/split/groups", json={"people": 1}).status_code, 400)
        self.assertEqual(self.c.post("/api/split/groups", json={"people": 3, "names": ["A", "a"]}).status_code, 400)

    def test_equal_split_logs_my_share_and_balances(self):
        g = self._group(4)
        you, b, c, d = [m["id"] for m in g["members"]]
        before = len(self._personal_split_rows())
        v = self.c.post(f"/api/split/groups/{g['id']}/expenses", json={
            "description": "Groceries", "amount": 1000, "category": "Groceries", "paid_by": b, "members": [you, b, c, d]}).get_json()
        mine = self._personal_split_rows()
        self.assertEqual(len(mine), before + 1)
        self.assertEqual((mine[0]["amount"], mine[0]["category"]), (250, "Groceries"))
        bal = {m["id"]: m["balance"] for m in v["members"]}
        self.assertEqual(bal, {you: -250, b: 750, c: -250, d: -250})
        self.assertEqual(sum(s["amount"] for s in v["settle_up"]), 750)
        self.assertTrue(all(s["to"] == b for s in v["settle_up"]))

    def test_only_participants_share_and_no_personal_entry_when_im_out(self):
        g = self._group(3)
        you, b, c = [m["id"] for m in g["members"]]
        before = len(self._personal_split_rows())
        v = self.c.post(f"/api/split/groups/{g['id']}/expenses", json={
            "description": "Beer", "amount": 100, "paid_by": you, "members": [b, c]}).get_json()
        self.assertEqual(len(self._personal_split_rows()), before)
        bal = {m["id"]: m["balance"] for m in v["members"]}
        self.assertEqual(bal, {you: 100, b: -50, c: -50})

    def test_paise_are_not_lost(self):
        g = self._group(3)
        ids = [m["id"] for m in g["members"]]
        v = self.c.post(f"/api/split/groups/{g['id']}/expenses", json={
            "description": "Bill", "amount": 100, "paid_by": ids[0], "members": ids}).get_json()
        self.assertEqual(round(sum(v["expenses"][0]["shares"].values()), 2), 100)
        self.assertEqual(round(sum(m["balance"] for m in v["members"]), 2), 0)

    def test_settle_up_and_delete_removes_personal_share(self):
        g = self._group(2)
        you, b = [m["id"] for m in g["members"]]
        v = self.c.post(f"/api/split/groups/{g['id']}/expenses", json={
            "description": "Rent", "amount": 20000, "category": "Bills & Utilities", "paid_by": b, "members": [you, b]}).get_json()
        self.assertEqual(v["settle_up"], [{"from": you, "to": b, "amount": 10000}])
        v = self.c.post(f"/api/split/groups/{g['id']}/settlements", json={"from": you, "to": b, "amount": 10000}).get_json()
        self.assertEqual(v["settle_up"], [])
        self.assertTrue(all(m["balance"] == 0 for m in v["members"]))
        n = len(self._personal_split_rows())
        v = self.c.delete(f"/api/split/groups/{g['id']}/expenses/{v['expenses'][0]['id']}").get_json()
        self.assertEqual(len(self._personal_split_rows()), n - 1)
        self.assertEqual(v["expenses"], [])

    def test_validation(self):
        g = self._group(2)
        you, b = [m["id"] for m in g["members"]]
        url = f"/api/split/groups/{g['id']}/expenses"
        self.assertEqual(self.c.post(url, json={"amount": 10, "paid_by": 999, "members": [you]}).status_code, 400)
        self.assertEqual(self.c.post(url, json={"amount": 10, "paid_by": you, "members": []}).status_code, 400)
        self.assertEqual(self.c.post(url, json={"amount": -5, "paid_by": you, "members": [you]}).status_code, 400)
        self.assertEqual(self.c.post(f"/api/split/groups/{g['id']}/settlements", json={"from": you, "to": you, "amount": 5}).status_code, 400)

    def test_members_add_rename_remove(self):
        g = self._group(2)
        gid, b = g["id"], g["members"][1]["id"]
        v = self.c.post(f"/api/split/groups/{gid}/members", json={"name": "Neha"}).get_json()
        self.assertEqual(len(v["members"]), 3)
        self.assertEqual(self.c.post(f"/api/split/groups/{gid}/members", json={"name": "neha"}).status_code, 409)
        self.c.put(f"/api/split/groups/{gid}/members/{b}", json={"name": "Rahul"})
        self.assertIn("Rahul", [m["name"] for m in self.c.get(f"/api/split/groups/{gid}").get_json()["members"]])
        self.c.post(f"/api/split/groups/{gid}/expenses", json={"description": "x", "amount": 10, "paid_by": b, "members": [b]})
        self.assertEqual(self.c.delete(f"/api/split/groups/{gid}/members/{b}").status_code, 409)  # has records
        neha = v["members"][2]["id"]
        self.assertEqual(self.c.delete(f"/api/split/groups/{gid}/members/{neha}").status_code, 200)

    def test_groups_are_private(self):
        g = self._group(2)
        other = new_client()
        self.assertEqual(other.get(f"/api/split/groups/{g['id']}").status_code, 404)
        self.assertEqual(other.post(f"/api/split/groups/{g['id']}/expenses", json={"amount": 5, "paid_by": 1, "members": [1]}).status_code, 404)
        self.assertEqual(other.delete(f"/api/split/groups/{g['id']}").status_code, 404)

    def test_split_page_and_tab(self):
        html = self.c.get("/app/split").get_data(as_text=True)
        self.assertIn("Split bills", html)
        self.assertIn('href="/app/split"', self.c.get("/app/add").get_data(as_text=True))


class SavingsTests(unittest.TestCase):
    def setUp(self):
        self.c = new_client()

    def test_savings_are_income_minus_spending(self):
        v = self.c.get("/api/savings").get_json()
        self.assertEqual(v["income"], db.DEMO_INCOME)
        self.assertTrue(v["history"], "the demo has at least one full month")
        for h in v["history"]:
            self.assertEqual(h["saved"], v["income"] - h["spent"])
        self.assertEqual(v["so_far"], v["income"] - v["spent"])
        self.assertEqual(v["this_month"], v["income"] - v["expected_spend"])
        self.assertGreaterEqual(v["expected_spend"], v["spent"])
        cap = v["cap"]  # the plan: income minus the spending cap is what is set aside
        self.assertEqual(v["target"], round(v["income"] - cap) if cap and cap < v["income"] else round(v["income"] * .2))
        self.assertEqual(v["total"], sum(h["saved"] for h in v["history"]))
        self.assertEqual(v["goals_saved"], round(sum(g["saved"] for g in self.c.get("/api/goals").get_json())))

    def test_first_days_use_a_usual_month_not_the_pace(self):
        first = db.today().replace(day=1)
        with mock.patch.object(db, "today", return_value=first + __import__("datetime").timedelta(days=2)):
            v = self.c.get("/api/savings").get_json()
            alerts = self.c.get("/api/summary").get_json()["alerts"]
        self.assertEqual(v["basis"], "plan")   # day-to-day spending is assumed to follow its limits in week one
        self.assertFalse([a for a in alerts if a["message"].startswith("At this pace")])

    def test_without_income_it_asks_for_it(self):
        self.c.put("/api/income", json={"income": 0})
        v = self.c.get("/api/savings").get_json()
        self.assertIsNone(v["income"])
        self.assertNotIn("this_month", v)
        self.c.put("/api/income", json={"income": 50000})
        self.assertEqual(self.c.get("/api/savings").get_json()["income"], 50000)

    def test_pages(self):
        home = self.c.get("/app").get_data(as_text=True)
        self.assertIn('href="/app/budgets#savings"', home)          # savings KPI
        self.assertNotIn('id="goal-card"', home)                 # folded into the KPI
        self.assertNotIn('class="strip"', home)                  # repeated the KPIs
        self.assertIn('id="savings"', self.c.get("/app/budgets").get_data(as_text=True))
        self.assertEqual(new_client(guest=False).get("/api/savings").status_code, 401)


class SimplifiedUITests(unittest.TestCase):
    def setUp(self):
        self.c = new_client()

    def test_no_percentages_in_the_first_week(self):
        first = db.today().replace(day=1)
        with mock.patch.object(db, "today", return_value=first + __import__("datetime").timedelta(days=1)):
            self.assertIsNone(self.c.get("/api/summary").get_json()["change_vs_last_month_pct"])

    def test_weekly_change_in_rupees_when_the_base_is_small(self):
        w = {"txn_count": 2, "week_total": 3000, "prev_week_total": 200, "change_vs_last_week_pct": None, "diff_vs_last_week": 2800,
             "top_category": "Shopping", "top_amount": 2500, "biggest": {"description": "Shoes", "amount": 2500, "category": "Shopping", "date": "2026-12-01"}}
        text = ai.weekly_rules(w)
        self.assertIn("₹2,800 more than the same days last week", text)
        self.assertNotIn("%", text)

    def test_demo_history_is_never_thin(self):
        v = self.c.get("/api/savings").get_json()
        self.assertGreaterEqual(len(v["history"]), 1)
        self.assertTrue(any(f["type"] == "outlier" for f in self.c.get("/api/flags").get_json()["flags"]))

    def test_old_category_colours_move_to_the_new_palette(self):
        self.assertEqual(len(db.COLORS), 10)
        self.assertTrue(all(db._LEGACY_COLORS[old] in db.COLORS for old in db._OLD_COLORS))

    def test_plan_folds_its_forms_and_dashboard_is_lighter(self):
        plan = self.c.get("/app/budgets").get_data(as_text=True)
        for fold in ('id="goal-add"', 'id="rec-add"', 'id="cat-add"', 'id="suggest-card"'):
            self.assertIn(fold, plan)
        home = self.c.get("/app").get_data(as_text=True)
        self.assertNotIn('id="insight"', home)        # the weekly check-in moved to Insights
        self.assertNotIn('href="/app/import"', home.split('class="head-actions"')[1].split("</div>")[0])


class ReReviewTests(unittest.TestCase):
    def setUp(self):
        self.c = new_client()

    def test_indian_digit_grouping(self):
        import money
        self.assertEqual([money.inr(x) for x in (999, 1000, 122849, 12345678)], ["999", "1,000", "1,22,849", "1,23,45,678"])

    def test_no_projection_in_the_first_week(self):
        first = db.today().replace(day=1)
        with mock.patch.object(db, "today", return_value=first + __import__("datetime").timedelta(days=1)):
            self.assertTrue(self.c.get("/api/what-if?category=Shopping&pct=10").get_json()["early"])
            text = " ".join(self.c.get("/api/insights").get_json()["insights"])
        self.assertIn("after the first week", text)
        self.assertNotIn("At the current pace", text)

    def test_split_category_is_picked_from_the_description(self):
        g = self.c.post("/api/split/groups", json={"name": "Flat", "people": 2}).get_json()
        ids = [m["id"] for m in g["members"]]
        v = self.c.post(f"/api/split/groups/{g['id']}/expenses", json={"description": "Electricity bill", "amount": 900, "category": "",
                                                                      "paid_by": ids[0], "members": ids}).get_json()
        self.assertEqual(v["expenses"][0]["category"], "Bills & Utilities")


    def test_health_score_does_not_project_in_the_first_week(self):
        first = db.today().replace(day=1)
        with mock.patch.object(db, "today", return_value=first + __import__("datetime").timedelta(days=1)):
            h = self.c.get("/api/health-score").get_json()
        part = next(p for p in h["parts"] if p["name"] == "Sticking to budgets")
        self.assertIn("after the first week", part["why"])
        self.assertNotIn("heading over", part["why"])



class PlanFeedbackTests(unittest.TestCase):
    """Friends' testing, 2 Dec: rent on the 1st, fixed costs, need/want for own categories, cap, savings shares."""
    def setUp(self):
        self.c = new_client()

    def _rent_on_the_first(self):
        t = db.today()
        with db.conn() as k:
            uid = newest_user_id()
            k.execute("INSERT INTO recurring(user_id,description,amount,category,day,active,last_applied) VALUES (?,?,?,?,1,1,?)",
                      (uid, "Rent", 40000, "Bills & Utilities", t.strftime("%Y-%m")))
            k.execute("INSERT INTO expenses(user_id,date,amount,category,description,source,created_at) VALUES (?,?,?,?,?,?,?)",
                      (uid, t.replace(day=1).isoformat(), 40000, "Bills & Utilities", "Rent", "recurring", "x"))

    def test_rent_counts_once_not_times_the_days(self):
        self._rent_on_the_first()
        first = db.today().replace(day=1)
        with mock.patch.object(db, "today", return_value=first + __import__("datetime").timedelta(days=1)):
            s = self.c.get("/api/summary").get_json()
        self.assertGreaterEqual(s["fixed_spent"], 40000)
        # without the fix 40,000 on day 1 of 2 would project to about 6 lakh
        self.assertLess(s["projected"], s["fixed_expected"] + max(s["variable_budget"], s["variable_spent"] * 16) + 1)
        self.assertLess(s["projected"], 40000 * 3)

    def test_fixed_category_counts_its_limit_once(self):
        self.c.put("/api/budgets", json={"Health": 2000})
        self.c.put("/api/plan", json={"fixed": ["Health"]})
        s = self.c.get("/api/summary").get_json()
        self.assertIn("Health", self.c.get("/api/plan").get_json()["fixed"])
        self.assertGreaterEqual(s["fixed_expected"], 2000)

    def test_custom_category_can_be_a_need(self):
        r = self.c.post("/api/categories", json={"name": "Pet food", "icon": db.ICONS[0], "color": db.COLORS[0], "kind": "need"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.c.get("/api/plan").get_json()["kinds"]["Pet food"], "need")
        self.c.post("/api/expenses", json={"amount": 500, "category": "Pet food", "description": "kibble"})
        nw = self.c.get("/api/flags").get_json()["needs_wants"]
        self.assertEqual(next(c for c in nw["categories"] if c["category"] == "Pet food")["kind"], "need")
        self.c.put("/api/plan", json={"kinds": {"Pet food": "want"}})
        self.assertEqual(self.c.get("/api/plan").get_json()["kinds"]["Pet food"], "want")
        self.assertEqual(self.c.put("/api/plan", json={"kinds": {"Nope": "need"}}).status_code, 400)

    def test_cap_sets_planned_savings_and_shares(self):
        self.c.put("/api/income", json={"income": 30000})
        self.c.put("/api/plan", json={"cap": 24000})
        al = self.c.get("/api/savings").get_json()["allocation"]
        self.assertEqual(al["planned"], 6000)
        self.assertEqual(sum(g["amount"] for g in al["goals"]) + al["unassigned"], 6000)
        gid = self.c.get("/api/goals").get_json()[0]["id"]
        self.c.put("/api/plan", json={"alloc": {str(gid): 1500}})
        row = next(g for g in self.c.get("/api/savings").get_json()["allocation"]["goals"] if g["goal_id"] == gid)
        self.assertEqual((row["amount"], row["set_by"]), (1500, "you"))
        before = next(g for g in self.c.get("/api/goals").get_json() if g["id"] == gid)["saved"]
        self.assertEqual(self.c.post("/api/savings/move").status_code, 200)
        after = next(g for g in self.c.get("/api/goals").get_json() if g["id"] == gid)["saved"]
        self.assertEqual(after - before, 1500)
        self.assertEqual(self.c.post("/api/savings/move").status_code, 409)   # once a month

    def test_plan_shows_the_limits_as_the_cap_until_one_is_set(self):
        p = self.c.get("/api/plan").get_json()
        self.assertEqual(p["cap"], p["limits_total"])
        self.assertFalse(p["cap_set"])

    def test_dashboard_kpis(self):
        home = self.c.get("/app").get_data(as_text=True)
        self.assertIn(">Balance<", home)
        self.assertIn(">Expenses<", home)
        self.assertNotIn("k4-", home)                     # money health moved to Insights
        self.assertIn('id="health-card"', self.c.get("/app/insights").get_data(as_text=True))
        js = open(os.path.join(os.path.dirname(app_module.__file__), "static", "home.js")).read()
        self.assertIn('a.level === "over"', js)          # no 80% warnings on the dashboard

    def test_plan_page_has_monthly_money(self):
        html = self.c.get("/app/budgets").get_data(as_text=True)
        for needle in ('id="m-income"', 'id="m-cap"', 'id="alloc"', 'name="kind"'):
            self.assertIn(needle, html)

    def test_fast_model_with_a_backup(self):
        self.assertIn("lite", ai.GEMINI_MODEL)
        self.assertTrue(ai.GEMINI_BACKUP)

    def test_assistant_answers_goal_questions_without_ai(self):
        a = self.c.post("/api/chat", json={"question": "What is my savings goal", "mode": "budget"}).get_json()["answer"]
        self.assertIn("Emergency fund", a)


class HouseholdTests(unittest.TestCase):
    """Households: people in one home join a split group with their own accounts."""
    _n = 0

    def _account(self, name):
        HouseholdTests._n += 1
        c = new_client(guest=False)
        r = c.post("/api/auth/signup", json={"email": f"hh{HouseholdTests._n}@example.test", "password": "a-long-password-1", "name": name})
        self.assertEqual(r.status_code, 201, r.get_json())
        return c

    def setUp(self):
        self.owner, self.sis = self._account("Priya"), self._account("Meera")
        self.owner.put("/api/income", json={"income": 90000})
        self.sis.put("/api/income", json={"income": 40000})
        self.g = self.owner.post("/api/split/groups", json={"name": "Home", "people": 2, "names": ["Priya", "Meera"]}).get_json()
        self.me, self.her = self.g["members"][0]["id"], self.g["members"][1]["id"]

    def _join(self):
        code = self.owner.post(f"/api/split/groups/{self.g['id']}/members/{self.her}/invite").get_json()["code"]
        r = self.sis.post("/api/split/join", json={"code": code.lower()})
        self.assertEqual(r.status_code, 201, r.get_json())
        return code

    def test_join_and_both_can_add_expenses(self):
        self._join()
        view = self.sis.get(f"/api/split/groups/{self.g['id']}").get_json()
        self.assertTrue(next(m for m in view["members"] if m["id"] == self.her)["is_me"])
        self.assertFalse(view["i_own"])
        r = self.sis.post(f"/api/split/groups/{self.g['id']}/expenses", json={"description": "Milk", "amount": 100, "date": db.today().isoformat(),
                                                                             "paid_by": self.her, "members": [self.me, self.her]})
        self.assertEqual(r.status_code, 201)
        # each person's half lands in their own expenses
        for c in (self.owner, self.sis):
            self.assertTrue(any(e["description"].startswith("Milk") and e["amount"] == 50 for e in c.get("/api/expenses?limit=50").get_json()))
        bal = {m["id"]: m["balance"] for m in self.owner.get(f"/api/split/groups/{self.g['id']}").get_json()["members"]}
        self.assertEqual((bal[self.me], bal[self.her]), (-50, 50))

    def test_members_never_see_each_others_money(self):
        self._join()
        view = json.dumps(self.sis.get(f"/api/split/groups/{self.g['id']}").get_json())
        for secret in ("90000", "hh", "@example.test", "account_id", "income"):
            self.assertNotIn(secret, view)
        self.assertEqual(self.sis.get("/api/income").get_json()["income"], 40000)
        self.owner.post("/api/expenses", json={"amount": 777, "category": "Shopping", "description": "private shoes"})
        self.assertFalse(any(e["description"] == "private shoes" for e in self.sis.get("/api/expenses?limit=100").get_json()))

    def test_permissions(self):
        self._join()
        gid = self.g["id"]
        self.owner.post(f"/api/split/groups/{gid}/expenses", json={"description": "Rent", "amount": 2000, "date": db.today().isoformat(),
                                                                  "paid_by": self.me, "members": [self.me, self.her]})
        rent = self.sis.get(f"/api/split/groups/{gid}").get_json()["expenses"][0]
        self.assertFalse(rent["can_delete"])
        self.assertEqual(self.sis.delete(f"/api/split/groups/{gid}/expenses/{rent['id']}").status_code, 404)
        self.assertEqual(self.sis.delete(f"/api/split/groups/{gid}").status_code, 403)
        self.assertEqual(self.sis.post(f"/api/split/groups/{gid}/members", json={"name": "X"}).status_code, 403)
        self.assertEqual(self.sis.put(f"/api/split/groups/{gid}/members/{self.me}", json={"name": "Boss"}).status_code, 403)
        self.assertEqual(self.sis.put(f"/api/split/groups/{gid}/members/{self.her}", json={"name": "Meera D"}).status_code, 200)
        # a repayment is marked by the person who gets the money (or the owner): Meera can't clear her own debt
        r = self.sis.post(f"/api/split/groups/{gid}/settlements", json={"from": self.her, "to": self.me, "amount": 1000})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.owner.post(f"/api/split/groups/{gid}/settlements", json={"from": self.her, "to": self.me, "amount": 1000}).status_code, 201)
        sid = self.owner.get(f"/api/split/groups/{gid}").get_json()["settlements"][0]["id"]
        self.assertEqual(self.sis.delete(f"/api/split/groups/{gid}/settlements/{sid}").status_code, 404)
        # when Priya owes Meera, Meera (the one paid) can mark it
        self.assertEqual(self.sis.post(f"/api/split/groups/{gid}/settlements", json={"from": self.me, "to": self.her, "amount": 10}).status_code, 201)
        # deleting the shared expense removes both personal halves
        self.assertEqual(self.owner.delete(f"/api/split/groups/{gid}/expenses/{rent['id']}").status_code, 200)
        self.assertFalse(any(e["description"].startswith("Rent (split") for e in self.sis.get("/api/expenses?limit=100").get_json()))

    def test_codes_are_single_use_and_guests_must_sign_up(self):
        code = self._join()
        third = self._account("Anil")
        self.assertEqual(third.post("/api/split/join", json={"code": code}).status_code, 404)
        guest = new_client()
        g2 = self.owner.post("/api/split/groups", json={"name": "Trip", "people": 2}).get_json()
        c2 = self.owner.post(f"/api/split/groups/{g2['id']}/members/{g2['members'][1]['id']}/invite").get_json()["code"]
        self.assertEqual(guest.post("/api/split/join", json={"code": c2}).status_code, 403)
        self.assertEqual(self.owner.post("/api/split/join", json={"code": c2}).status_code, 409)   # already in it
        self.assertEqual(third.get(f"/api/split/groups/{self.g['id']}").status_code, 404)        # strangers see nothing

    def test_leave(self):
        self._join()
        self.assertEqual(self.owner.post(f"/api/split/groups/{self.g['id']}/leave").status_code, 400)
        self.assertEqual(self.sis.post(f"/api/split/groups/{self.g['id']}/leave").status_code, 200)
        self.assertEqual(self.sis.get(f"/api/split/groups/{self.g['id']}").status_code, 404)
        names = [m["name"] for m in self.owner.get(f"/api/split/groups/{self.g['id']}").get_json()["members"]]
        self.assertIn("Meera", names)


# a 1x1 JPEG
_JPEG = ("/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////"
         "wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA=")


class AccountRecoveryAndPhotoTests(unittest.TestCase):
    """1.5.0: profile photos (seen only by you and your households), Google sign-in, email through an HTTPS API."""

    def _account(self, email, name="Asha"):
        c = new_client(guest=False)
        self.assertEqual(c.post("/api/auth/signup", json={"email": email, "password": "a-long-password-1", "name": name}).status_code, 201)
        return c

    def test_photo_upload_and_privacy(self):
        a, b, stranger = self._account("ph1@example.test"), self._account("ph2@example.test", "Ravi"), self._account("ph3@example.test", "X")
        self.assertEqual(a.put("/api/me/photo", json={"photo": "data:image/png;base64," + _JPEG}).status_code, 400)  # wrong type claimed
        self.assertEqual(a.put("/api/me/photo", json={"photo": "data:text/html;base64,PGI+"}).status_code, 400)
        r = a.put("/api/me/photo", json={"photo": "data:image/jpeg;base64," + _JPEG})
        self.assertEqual(r.status_code, 200)
        url = r.get_json()["photo"]
        self.assertEqual(a.get(url).headers["Content-Type"], "image/jpeg")
        a.post("/api/me/onboarded")
        self.assertIn(url, a.get("/app").get_data(as_text=True))   # shown in the sidebar
        # a household member sees it through the group; a stranger can't
        g = a.post("/api/split/groups", json={"name": "Home", "people": 2, "names": ["Asha", "Ravi"]}).get_json()
        code = a.post(f"/api/split/groups/{g['id']}/members/{g['members'][1]['id']}/invite").get_json()["code"]
        b.post("/api/split/join", json={"code": code})
        mine = next(m for m in b.get(f"/api/split/groups/{g['id']}").get_json()["members"] if m["name"] == "Asha")
        self.assertEqual(b.get(mine["photo"]).status_code, 200)
        self.assertEqual(stranger.get(mine["photo"]).status_code, 404)
        self.assertEqual(a.delete("/api/me/photo").status_code, 200)
        self.assertIsNone(a.get("/api/me").get_json()["photo"])
        self.assertEqual(new_client().put("/api/me/photo", json={"photo": "data:image/jpeg;base64," + _JPEG}).status_code, 403)

    def test_google_sign_in_links_and_creates(self):
        claims = lambda email, sub: {"email": email, "sub": sub, "name": "Gita Rao", "email_verified": "true"}
        with mock.patch.object(accounts, "GOOGLE_CLIENT_ID", "cid"):
            self.assertEqual(new_client(guest=False).post("/api/auth/google", json={"credential": "bad"}).status_code, 401)
            # existing account with the same email: Google recovers it (no password needed)
            self._account("gg1@example.test")
            with mock.patch.object(accounts, "_verify_google", return_value=claims("gg1@example.test", "s1")):
                c = new_client(guest=False)
                r = c.post("/api/auth/google", json={"credential": "x"})
                self.assertEqual(r.status_code, 200)
                self.assertTrue(c.get("/api/me").get_json()["google"])
            # new email: a Google-only account is made; password sign-in is refused, and they can set a password
            with mock.patch.object(accounts, "_verify_google", return_value=claims("gg2@example.test", "s2")):
                c = new_client(guest=False)
                self.assertEqual(c.post("/api/auth/google", json={"credential": "x"}).status_code, 201)
            me = c.get("/api/me").get_json()
            self.assertEqual((me["name"], me["has_password"]), ("Gita Rao", False))
            self.assertEqual(new_client(guest=False).post("/api/auth/login", json={"email": "gg2@example.test", "password": "whatever-123"}).status_code, 401)
            self.assertEqual(c.post("/api/me/password", json={"new": "new-password-9"}).status_code, 200)
            self.assertEqual(new_client(guest=False).post("/api/auth/login", json={"email": "gg2@example.test", "password": "new-password-9"}).status_code, 200)
        self.assertEqual(new_client(guest=False).post("/api/auth/google", json={"credential": "x"}).status_code, 404)   # not configured

    def test_google_drops_a_password_nobody_proved(self):
        """Someone registers the victim's email with their own password; the victim later uses Google."""
        squatter = self._account("victim@example.test")
        claims = {"email": "victim@example.test", "sub": "v1", "name": "Victim", "email_verified": "true"}
        with mock.patch.object(accounts, "GOOGLE_CLIENT_ID", "cid"), mock.patch.object(accounts, "_verify_google", return_value=claims):
            owner = new_client(guest=False)
            r = owner.post("/api/auth/google", json={"credential": "x"})
        self.assertTrue(r.get_json()["password_cleared"])
        self.assertEqual(squatter.get("/api/me").status_code, 401)   # squatter's session is gone
        self.assertEqual(new_client(guest=False).post("/api/auth/login", json={"email": "victim@example.test", "password": "a-long-password-1"}).status_code, 401)
        self.assertEqual(owner.get("/api/me").status_code, 200)
        # an account whose email was proven by a reset link keeps its password
        self._account("proven@example.test")
        uid_ = db.get_user_by_email("proven@example.test")["id"]
        db.mark_email_verified(uid_)
        claims2 = {**claims, "email": "proven@example.test", "sub": "p1"}
        with mock.patch.object(accounts, "GOOGLE_CLIENT_ID", "cid"), mock.patch.object(accounts, "_verify_google", return_value=claims2):
            self.assertFalse(new_client(guest=False).post("/api/auth/google", json={"credential": "x"}).get_json()["password_cleared"])
        self.assertTrue(db.get_user(uid_)["password_hash"])

    def test_verify_google_checks_audience(self):
        good = {"aud": "cid", "iss": "accounts.google.com", "email": "a@b.c", "sub": "1", "email_verified": "true", "exp": "9999999999"}
        resp = mock.Mock(ok=True)
        with mock.patch.object(accounts, "GOOGLE_CLIENT_ID", "cid"), mock.patch.object(accounts.requests, "get", return_value=resp):
            resp.json.return_value = good
            self.assertTrue(accounts._verify_google("t"))
            for bad in ({"aud": "someone-else"}, {"email_verified": "false"}, {"exp": "1"}, {"iss": "evil.example"}):
                resp.json.return_value = {**good, **bad}
                self.assertIsNone(accounts._verify_google("t"))

    def test_reset_email_goes_through_brevo(self):
        import mailer
        self._account("mail1@example.test")
        with mock.patch.dict(os.environ, {"BREVO_API_KEY": "k", "MAIL_FROM": "PanNex <me@gmail.com>"}), \
                mock.patch.object(mailer.requests, "post", return_value=mock.Mock(ok=True)) as post:
            new_client(guest=False).post("/api/auth/forgot", json={"email": "mail1@example.test"})
        body = post.call_args.kwargs["json"]
        self.assertEqual(post.call_args.args[0], "https://api.brevo.com/v3/smtp/email")
        self.assertEqual((body["sender"]["email"], body["to"][0]["email"]), ("me@gmail.com", "mail1@example.test"))
        self.assertIn("/app/reset?token=", body["textContent"])


if __name__ == "__main__":
    unittest.main()


class WelcomeFlowTests(unittest.TestCase):
    """1.7.0: a new account sees the welcome flow once, right after sign-up; nobody else ever does."""

    def _signup(self, email):
        c = new_client(guest=False)
        self.assertEqual(c.post("/api/auth/signup", json={"email": email, "password": "a-long-password-1", "name": "Neha"}).status_code, 201)
        return c

    def test_new_account_sees_it_once(self):
        c = self._signup("wz1@example.test")
        r = c.get("/app")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/app/welcome"))
        page = c.get("/app/welcome").get_data(as_text=True)
        for needle in ('id="wz-income"', 'data-step="plan"', "Hello, Neha", "welcome.js"):
            self.assertIn(needle, page)
        self.assertNotIn('class="tabbar"', page)                       # no app navigation during setup
        self.assertEqual(c.get("/app/split").status_code, 200)              # an invite link still works before finishing
        self.assertEqual(c.post("/api/me/onboarded").status_code, 200)
        self.assertEqual(c.get("/app").status_code, 200)                   # done: straight to the dashboard
        self.assertEqual(c.get("/app/welcome").status_code, 302)            # and never again
        c.post("/api/auth/logout")
        c.post("/api/auth/login", json={"email": "wz1@example.test", "password": "a-long-password-1"})
        self.assertEqual(c.get("/app").status_code, 200)                   # not after signing in again either

    def test_guests_and_older_accounts_skip_it(self):
        g = new_client()
        self.assertEqual(g.get("/app").status_code, 200)
        self.assertEqual(g.get("/app/welcome").status_code, 302)
        c = self._signup("wz2@example.test")
        with db.conn() as k:                                            # an account from before 1.7.0 has no flag
            k.execute("UPDATE users SET onboarded=NULL WHERE email=?", ("wz2@example.test",))
        self.assertEqual(c.get("/app").status_code, 200)

    def test_upgraded_guest_keeps_going(self):
        g = new_client()
        self.assertEqual(g.post("/api/auth/signup", json={"email": "wz3@example.test", "password": "a-long-password-1", "name": "Om"}).status_code, 201)
        self.assertEqual(g.get("/app").status_code, 200)                   # already knows the app; their demo data stays

    def test_plan_from_the_welcome_flow(self):
        c = self._signup("wz4@example.test")
        r = c.post("/api/budget/split", json={"income": 40000, "save": True}).get_json()
        self.assertTrue(r["saved"])
        self.assertEqual(c.get("/api/income").get_json()["income"], 40000)
        self.assertEqual(c.post("/api/me/onboarded", headers={"X-BB": ""}).status_code, 403)   # CSRF header still required


class NewAccountForecastTests(unittest.TestCase):
    """1.7.0: an account opened mid-month is forecast from its plan, not from days before it existed."""

    def test_savings_follow_the_plan_for_a_new_account(self):
        c = new_client(guest=False)
        c.post("/api/auth/signup", json={"email": "fc1@example.test", "password": "a-long-password-1", "name": "Ira"})
        c.post("/api/budget/split", json={"income": 45000, "save": True})
        s = c.get("/api/summary").get_json()
        if s["days_elapsed"] > 1:   # on the 1st there is nothing before the account to ignore
            self.assertEqual(s["forecast_basis"], "plan")
            v = c.get("/api/savings").get_json()
            self.assertLess(v["this_month"], 45000)                    # not "you'll save everything"
            self.assertAlmostEqual(v["this_month"], 45000 - s["cap"], delta=50)


class TourAndAdjustTests(unittest.TestCase):
    """1.7.0: the Dashboard tour follows the welcome flow once; the suggested plan can be adjusted before saving."""

    def _signup(self, email):
        c = new_client(guest=False)
        c.post("/api/auth/signup", json={"email": email, "password": "a-long-password-1", "name": "Kabir"})
        return c

    def test_tour_once_after_welcome(self):
        c = self._signup("tour1@example.test")
        self.assertNotIn("tour.js", c.get("/app", follow_redirects=True).get_data(as_text=True))   # welcome first
        c.post("/api/me/onboarded")                                         # welcome done
        self.assertIn("tour.js", c.get("/app").get_data(as_text=True))       # the tour runs on the Dashboard
        self.assertIn("tour.js", c.get("/app").get_data(as_text=True))       # still due until it is finished or skipped
        c.post("/api/me/onboarded", json={"step": "tour"})
        self.assertNotIn("tour.js", c.get("/app").get_data(as_text=True))    # never again
        self.assertEqual(c.get("/app/welcome").status_code, 302)
        g = new_client()
        self.assertNotIn("tour.js", g.get("/app").get_data(as_text=True))    # demo accounts never get it
        g.post("/api/me/onboarded")
        self.assertNotIn("tour.js", g.get("/app").get_data(as_text=True))    # and a stray call can't start it

    def test_adjusted_shares(self):
        c = self._signup("adj1@example.test")
        r = c.post("/api/budget/split", json={"income": 50000, "needs_pct": 60, "wants_pct": 15}).get_json()
        self.assertEqual((r["needs_pct"], r["wants_pct"]), (60, 15))
        self.assertLessEqual(r["needs"], 30000); self.assertGreater(r["needs"], 29000)
        self.assertGreaterEqual(r["savings"], 50000 * 0.25)
        for bad in ({"needs_pct": 80, "wants_pct": 30}, {"needs_pct": -5}, {"wants_pct": "lots"}):
            self.assertEqual(c.post("/api/budget/split", json={"income": 50000, **bad}).status_code, 400)

    def test_typed_limits_are_saved(self):
        c = self._signup("adj2@example.test")
        base = c.post("/api/budget/split", json={"income": 40000}).get_json()
        limits = {x["category"]: x["limit"] for x in base["categories"]}
        limits["Food & Dining"] = 7000
        r = c.post("/api/budget/split", json={"income": 40000, "limits": limits, "save": True}).get_json()
        self.assertTrue(r["saved"])
        self.assertEqual(c.get("/api/budgets").get_json()["Food & Dining"], 7000)
        self.assertEqual(c.post("/api/budget/split", json={"income": 40000, "limits": {"Food & Dining": 90000}}).status_code, 400)
        self.assertEqual(c.post("/api/budget/split", json={"income": 40000, "limits": {"Yachts": 100}}).status_code, 400)
        over = {k: 10000 for k in limits}                                    # adds up to more than the income
        self.assertEqual(c.post("/api/budget/split", json={"income": 40000, "limits": over}).status_code, 400)
