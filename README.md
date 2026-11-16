# BudgetBuddy — AI-Powered Personal Finance & Budgeting Assistant

Capstone prototype (Problem Statement 3). Flask + SQLite web app with Gemini (Google AI Studio) for
categorisation, insights and Q&A, and Bolna.ai webhooks for voice expense logging and queries.
**Dummy data only. General budgeting help, not investment advice.**

## Features (maps to the brief)
| Brief requirement | Where |
|---|---|
| Expense categorisation | `ai.categorize` / `ai.parse_expense` (Gemini, rule-based fallback) |
| Monthly budget planning | Editable per-category budgets (dashboard → Edit budgets) |
| Spending pattern analysis | `analytics.summary`, daily chart, month-over-month, projection |
| Personalised savings recommendations | "AI insights" panel (`/api/insights`) |
| Budget alerts | 80% warning / over-budget alerts + projected overspend; also spoken by voice agent |
| Conversational budgeting queries | Chat panel (`/api/chat`) and Bolna `/api/voice/query` |
| Voice-based logging | Mic button (browser) and Bolna `/api/voice/log` |
| Guardrail | Investment / tax / loan questions are politely declined |

If `GEMINI_API_KEY` is missing or a call fails, the app silently falls back to built-in rules and the UI
labels each answer "Gemini" or "Rule-based". Useful for demos and testing.

## More features
| Feature | Where |
|---|---|
| Several expenses in one sentence ("coffee 80 and lunch 200") | `ai.parse_expenses`, Add page, Bolna `/api/voice/log` |
| Savings goals ("save 10000 by March") | Plan page, Overview, `/api/goals` |
| Recurring bills (posted once a month) | Plan page, `/api/recurring` |
| Edit an expense, export CSV | Expenses page, `PUT /api/expenses/<id>`, `/api/export.csv` |
| What-if ("what if I cut Food by 15%?") | Insights page slider, chat, `/api/what-if` (numbers computed in code) |
| Weekly check-in | Overview, `/api/weekly` |
| Install on phone (PWA) | `manifest.webmanifest`, `sw.js` (open in Chrome/Safari, "Add to Home Screen") |
| Accounts (email + password), demo mode, per-user data | `/login`, `/api/auth/*`, `users` table |
| Rate limiting | `RATE_LIMIT_PER_MIN`, `AUTH_RATE_LIMIT_PER_MIN` in `.env` |
| Accuracy evaluation | `python eval/eval_ai.py` (rules always, Gemini if a key is set) |

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # then paste your Gemini key (aistudio.google.com → Get API key)
python app.py               # http://localhost:5000
```
Tests (no key needed): `python -m unittest discover -s tests -v`

## Accounts and data
- Sign up with email and password, or tap **Try the demo** for a private account with sample data (deleted on sign-out or after 7 days).
  Creating an account while in demo mode keeps the demo data.
- Every row belongs to a user and every query filters by the signed-in user. Passwords are hashed (Werkzeug scrypt), sessions are signed
  HTTP-only cookies, and API writes need an `X-BB` header (CSRF defence). Sign-in is rate-limited.
- **Forgot password:** the sign-in page sends a one-time link (valid 30 minutes, only its hash is stored, a new request replaces the old link,
  and using it signs out every other device). The answer is identical whether or not the email has an account.
  Emails need SMTP settings (`SMTP_HOST` etc. in `.env.example`; a Gmail app password or a free Brevo/Resend SMTP account works).
  With no SMTP configured the link is written to the server log instead, which is enough for local testing.
- Real accounts start empty with default budgets and a welcome screen; delete your account any time from **Plan > Account** (asks for your password).
- Storage is SQLite by default. Upgrading from the pre-accounts prototype rebuilds the (dummy) database once.

### PostgreSQL (recommended when deployed)
Free hosts wipe local files on restart, so use a hosted database (Neon, Supabase and Render all have free tiers).
Set `DATABASE_URL=postgresql://user:password@host:5432/db?sslmode=require` and the app creates its tables on start.
To check a Postgres database before relying on it, run the whole suite against it (use a throwaway database):
```bash
DATABASE_URL="postgresql://..." python -m unittest discover -s tests -v
```

## Deploy on Render (free)
1. Push this folder to a GitHub repo (`.env` and `data/` are git-ignored).
2. render.com → New → Blueprint (uses `render.yaml`) or New → Web Service
   (build `pip install -r requirements.txt`, start `gunicorn app:app`).
3. Add env vars `GEMINI_API_KEY` and `DATABASE_URL`. `SECRET_KEY` is generated and `COOKIE_SECURE=1` is preset in `render.yaml`.
4. Open the URL. The free tier sleeps when idle, so open it a few minutes before a demo.

## Connect Bolna.ai
Each user has a personal webhook token (it also decides whose data the call reads and writes).
1. Sign in, open **Plan > Voice assistant (Bolna)** and copy the two URLs.
2. In Bolna, create an agent and paste `suggested_agent_prompt` from `bolna_tools.json`.
3. Add two custom-function tools (`log_expense`, `ask_budget_question`) using the definitions in `bolna_tools.json`
   with those URLs. (Field names in Bolna's form may differ slightly; copy the name, description, parameters and URL.)
4. Test with curl first:
```bash
curl -X POST "https://YOUR-APP-URL/api/voice/log?token=YOUR_PERSONAL_TOKEN" \
  -H "Content-Type: application/json" -d '{"text":"spent 250 on lunch"}'
```
Both endpoints reply with `{"success": true, "message": "..."}`; the agent reads `message` aloud.
"New token" on the Plan page invalidates the old URLs. For local testing without deploying, expose port 5000 with ngrok or a Cloudflare tunnel.

## Layout
```
app.py        routes, page views + Bolna webhooks     ai.py         Gemini + rule-based fallback
analytics.py  totals, alerts, projections             db.py         SQLite + dummy-data seeding
templates/    base.html + one page per task: home, add (tap-to-add keypad), insights, expenses, assistant, budgets
static/       style.css (Apple-style design system), common.js, one JS file per page
tests/        58 automated tests
```
