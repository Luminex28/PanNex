# PanNex (formerly FinNex) — AI-Powered Personal Finance & Budgeting Assistant

Capstone prototype (Problem Statement 3). Flask + SQLite web app with Gemini (Google AI Studio) for
categorisation, insights and Q&A, and the browser's built-in speech recognition for voice expense logging and questions.
**Dummy data only. General budgeting help, not investment advice.**

## Features (maps to the brief)
| Brief requirement | Where |
|---|---|
| Expense categorisation | `ai.categorize` / `ai.parse_expense` (Gemini, rule-based fallback) |
| Monthly budget planning | Editable per-category budgets (dashboard → Edit budgets) |
| Spending pattern analysis | `analytics.summary`, daily chart, month-over-month, projection |
| Personalised savings recommendations | "AI insights" panel (`/api/insights`) |
| Budget alerts | 80% warning / over-budget alerts + projected overspend; also spoken by voice agent |
| Conversational budgeting queries | Assistant page (`/api/chat`), by typing or the microphone |
| Voice-based logging | Mic button on the Add and Assistant pages (browser speech recognition, Chrome/Edge) |
| Guardrail + financial literacy | Concepts are explained (emergency fund, compound interest, credit scores, safe UPI, SIPs…) with a disclaimer; personalised picks ("which stock should I buy?") are declined. `ai.classify_question`, Assistant → Learn |

If `GEMINI_API_KEY` is missing or a call fails, the app silently falls back to built-in rules and the UI
labels each answer "Gemini" or "Rule-based". Useful for demos and testing.

## Hackathon additions
| Feature | Where |
|---|---|
| **Statement upload + bulk categorisation**: bank/UPI CSV, PDF statement or screenshot; review table to fix categories before saving; sample Indian UPI statement | `statement.py`, `/import`, `POST /api/statement/parse` → `POST /api/statement/import`. CSV columns are detected in code; PDFs and images go to Gemini as file input; every distinct merchant is categorised in **one batched Gemini call** |
| **Unusual and unnecessary spending**: outliers against your own norm ("₹4,200 on Shopping is 6× your usual"), categories running high, likely double charges, subscriptions, small recurring leaks (delivery/platform fees), needs vs wants with the 50/30/20 guide. Every flag has a plain-language "why" | `analytics.spending_flags`, `analytics.needs_wants`, Insights page, `/api/flags` |
| **Suggest my budget**: limits per category from 2–3 months of history and income, each explained | `ai.suggest_budget` (a code-computed draft; Gemini may adjust within ±25% and writes the reasons; out-of-range answers are discarded), Plan page |
| **Savings plan toward a goal**: "save ₹10,000 by March: cut these three categories by this much" | `ai.savings_plan` (numbers in code, Gemini only rewords), Plan → goal → Savings plan |
| **Financial literacy mode** | Assistant → 🎓 Learn; offline glossary when Gemini is unavailable |
| **Monthly report (PDF) + financial health score** | `/report?month=YYYY-MM` (print-ready, "Download PDF" → Save as PDF), `analytics.health_score` with per-part reasoning, Insights page |

Try it as a judge: **Try the demo** → **Add → Import a bank or UPI statement → Try a sample UPI statement → Save** → Insights.

## More features
| Feature | Where |
|---|---|
| Several expenses in one sentence ("coffee 80 and lunch 200") | `ai.parse_expenses`, Add page |
| Savings goals ("save 10000 by March") | Plan page, Dashboard, `/api/goals` |
| **Savings**, worked out as income minus spending for every month (this month estimated); fixed costs such as rent count once instead of being projected from the daily pace | Plan page, Dashboard Savings card, `/api/savings` |
| **Monthly money**: income and a spending cap that the category limits add up to ("Fit limits to the cap"); income minus the cap is shared between savings goals each month | Plan page, `/api/plan`, `/api/savings/move` |
| **Need / want and Fixed** for every category, built-in or your own | Plan page, New category form, `/api/plan` |
| Recurring bills (posted once a month) | Plan page, `/api/recurring` |
| **Split bills** for people living together: set up by number of people, equal split among whoever takes part, who-paid-what record, fewest repayments to settle up; your share is logged as a personal expense | `/split`, `/api/split/...`, `db.split_*` tables |
| **Households**: invite each person with an 8-letter code (valid 7 days, works once); once they join with their own account anyone can add shared expenses, and a repayment is marked by the person who gets the money (or the owner); the page updates live every 10 s, each share lands in that person's own expenses, and nobody sees anyone else's income, personal expenses or budgets. The person who set it up manages people and can delete it; others can leave | `/split`, `/api/split/join`, `.../members/<id>/invite`, `.../leave` |
| **Account recovery and photos**: forgot-password email (sent through Brevo or Resend over HTTPS, or SMTP), "Continue with Google" which also signs you back in to an account with the same Gmail, and a profile photo that only you and people in your shared homes can see | `/api/auth/forgot`, `/api/auth/google`, `/api/me/photo` |
| New category straight from the Add page (keeps the typed amount) | Add page tile → `POST /api/categories` |
| Edit an expense, export CSV | Expenses page, `PUT /api/expenses/<id>`, `/api/export.csv` |
| What-if ("what if I cut Food by 15%?") | Insights page slider, chat, `/api/what-if` (numbers computed in code) |
| Weekly check-in | Dashboard, `/api/weekly` |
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
  Emails need a sender: on Render set `BREVO_API_KEY` and `MAIL_FROM` (a free Brevo account with your Gmail verified as
  sender; Render's free plan blocks SMTP). `RESEND_API_KEY` or SMTP settings also work (see `.env.example`).
  With none configured the link is written to the server log instead, which is enough for local testing.
- **Continue with Google**: set `GOOGLE_CLIENT_ID` (an OAuth "Web application" client with your site as an authorised
  JavaScript origin). Google's verified email signs you in to the account with that email, so it also recovers a
  forgotten password; new emails get a new account. The desktop app doesn't show it.
- Real accounts start empty with default budgets and a welcome screen; delete your account any time from **Plan > Account** (asks for your password).
- Storage is SQLite by default. Upgrading from the pre-accounts prototype rebuilds the (dummy) database once.

### PostgreSQL (recommended when deployed)
Free hosts wipe local files on restart, so use a hosted database (Neon, Supabase and Render all have free tiers).
Set `DATABASE_URL=postgresql://user:password@host:5432/db?sslmode=require` and the app creates its tables on start.
To check a Postgres database before relying on it, run the whole suite against it (use a throwaway database):
```bash
DATABASE_URL="postgresql://..." python -m unittest discover -s tests -v
```

## Desktop app (Linux and Windows)
`desktop/` packages PanNex as a desktop app for Linux and Windows that runs entirely on your computer: an Electron window around
the same Flask app, served by Waitress on `127.0.0.1` from a portable Python bundled inside (no Python needed on the
machine). Data lives in `~/.local/share/pannex/finance.db` (Windows: `%LOCALAPPDATA%\PanNex\data`). The Gemini key is optional:
add it under Account → AI, and it is saved in `~/.config/PanNex/config.json`, mode 600 (Windows: `%APPDATA%\PanNex\config.json`). Without a key the rule-based engine is used.

Build (needs Node 20+, curl, tar; output in `desktop/dist/`):
```bash
cd desktop && ./build.sh linux     # or: windows, all
```
| File | Install |
|---|---|
| `PanNex-<ver>-x86_64.AppImage` | Any distro: `chmod +x` and run (on systems without FUSE 2, run it with `--appimage-extract-and-run`) |
| `PanNex-<ver>-x64.pacman` | Arch, Omarchy, Manjaro: `sudo pacman -U PanNex-<ver>-x64.pacman` |
| `PanNex-<ver>-amd64.deb` | Debian, Ubuntu, Mint, Pop!_OS: `sudo apt install ./PanNex-<ver>-amd64.deb` |
| `PanNex-<ver>-x86_64.rpm` | Fedora, openSUSE: built only when `rpmbuild` is installed; `sudo dnf install ./PanNex-<ver>-x86_64.rpm` |
| `PanNex-Portable-<ver>-x64.exe` | Windows 10/11: double-click to run, nothing installed |
| `PanNex-<ver>-x64.zip` | Windows: unzip anywhere and run `PanNex.exe` |
| `PanNex-Setup-<ver>-x64.exe` | Windows installer (Start menu and desktop shortcuts, uninstaller). Built on Windows, or on Linux when Wine is installed |

The Windows files are not code-signed, so SmartScreen shows "Windows protected your PC" the first time: click **More info → Run anyway**.

`PANNEX_ARCH=aarch64 ./build.sh` builds for ARM64. `cd desktop && npm start` runs the window from source using `../.venv`.
Voice: Electron has no working browser speech recognition, so the mic records a clip and `/api/transcribe` has
Gemini transcribe it (the same path serves Firefox and Safari on the website). Recorded text is shown for checking,
never saved automatically. The local server only answers requests that carry a per-launch secret cookie set by the window.

## Download page and releases

`docs/index.html` is a small download page for GitHub Pages (Settings > Pages > Deploy from a branch > `main`, folder `/docs`;
it appears at https://luminex28.github.io/PanNex/). It reads the latest GitHub Release and links each file, so it never
needs editing for a new version. To publish a release of the desktop app (needs `github-cli`: `sudo pacman -S github-cli`, then `gh auth login`):

```bash
cd desktop && ./build.sh all && ./release.sh
```

## Deploy on Vercel (free, recommended)
Vercel starts the app in a second or two, where Render's free plan sleeps and takes up to a minute to wake.
`vercel.json` runs the app in Singapore (`sin1`, next to a Neon database in ap-southeast-1) and leaves tests, the desktop
app and the download page out of the bundle.
1. vercel.com → Add New → Project → import the GitHub repo. Vercel detects Flask from `app.py`; no build settings needed.
2. Environment variables (Settings → Environment Variables):
   - `DATABASE_URL`: use Neon's **pooled** connection string (host contains `-pooler`), since Vercel runs several copies of the app
   - `SECRET_KEY`: a long random value (`python -c "import secrets; print(secrets.token_hex(32))"`); the app won't start without it
   - `COOKIE_SECURE=1`, `APP_TZ=Asia/Kolkata`, `PUBLIC_URL=https://<your-project>.vercel.app`
   - optional: `GEMINI_API_KEY`, `BREVO_API_KEY` + `MAIL_FROM`, `GOOGLE_CLIENT_ID`
3. Deploy, then add the new address under Authorised JavaScript origins of the Google OAuth client (if you use Google sign-in).

Vercel refuses requests over 4.5 MB, so statement uploads are capped at 4 MB there (8 MB on Render and the desktop app).
The free Hobby plan is for non-commercial use.

## Deploy on Render (free)
1. Push this folder to a GitHub repo (`.env` and `data/` are git-ignored).
2. render.com → New → Blueprint (uses `render.yaml`) or New → Web Service
   (build `pip install -r requirements.txt`, start `gunicorn app:app`).
3. Add env vars `GEMINI_API_KEY` and `DATABASE_URL`. `SECRET_KEY` is generated and `COOKIE_SECURE=1` is preset in `render.yaml`.
4. Open the URL. The free tier sleeps when idle, so open it a few minutes before a demo.

## Layout
```
app.py          pages, expenses, plan, budgets, insights, AI and desktop routes
accounts.py     sign-up, sign-in, password reset, Continue with Google, profile photos
split_routes.py split bills and households (groups, invites, settle-up)
web.py          shared helpers: error replies, rate limits, input checks
db.py           SQLite / PostgreSQL layer, schema, demo data and per-user queries
db_split.py     the database side of split bills and households
ai.py           Gemini + rule-based fallback, literacy, budget planner
analytics.py    totals, alerts, forecast, flags, health score, savings shares
statement.py    CSV/PDF/screenshot statement import          mailer.py  reset emails (Brevo, Resend or SMTP)
templates/      base.html + one page per task          static/  style.css, common.js, one JS file per page
tests/          138 automated tests
```

## License
MIT. See [LICENSE](LICENSE). Free to use, change and share.
