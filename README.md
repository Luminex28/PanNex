# PanNex: personal finance, made simple

PanNex is a free, open-source budgeting app for beginners. Tell it what you earn and it builds a starter budget; add
expenses by typing them like a message ("coffee 80 and lunch 200"); see what's left, what you've spent and what you'll
save on one screen; split bills with the people you live with. Amounts are in rupees and the assistant explains money
basics in plain language.

- **Website:** https://pannex.vercel.app: what PanNex is, [downloads](https://pannex.vercel.app/download), [docs](https://pannex.vercel.app/docs) (including [AI setup](https://pannex.vercel.app/docs/ai-setup)) and a [live demo](https://pannex.vercel.app/demo). Its pages are in `templates/site/` and `static/site/`; every link it uses is in `site_config.py`
- **Web app:** https://pannex.vercel.app/app (installs to your phone's home screen)
- **Desktop app for Linux and Windows:** https://luminex28.github.io/PanNex/ (everything stays on your computer)
- **Releases:** https://github.com/Luminex28/PanNex/releases

No ads, no trackers, no bank login. PanNex gives general budgeting help, not investment advice.

## Features
| Feature | Where |
|---|---|
| **First-run setup**: enter your monthly income, get a needs / wants / savings plan you can adjust, then a short tour of the dashboard | `/app/welcome`, `static/welcome.js`, `static/tour.js` |
| Expense categorisation, including several expenses in one sentence | `ai.categorize`, `ai.parse_expenses` (Gemini, rule-based fallback), Add page |
| Monthly budgets per category, with your own categories (name, icon, colour, need or want, fixed) | Plan page, `/api/plan`, `POST /api/categories` |
| **Monthly money**: income and a spending cap the category limits add up to; what's left is shared between savings goals | Plan page, `/api/plan`, `/api/savings/move` |
| **Savings**: income minus spending for every month (this month estimated); fixed costs such as rent count once | Dashboard, Plan page, `/api/savings` |
| Spending pace, budget alerts and a month-end forecast | Dashboard, `analytics.summary` |
| **Unusual spending**: outliers against your own norm, likely double charges, subscriptions, small recurring fees, needs vs wants. Every flag explains why | Insights page, `analytics.spending_flags`, `/api/flags` |
| **Money health score** and a printable monthly report | Insights page, `analytics.health_score`, `/report?month=YYYY-MM` |
| **Statement import**: bank or UPI CSV, PDF statement or screenshot, with a review table before saving and a sample UPI statement to try | Add → Import, `statement.py`, `/api/statement/parse` → `/api/statement/import` |
| **Suggest my budget** from 2–3 months of history, each limit explained | Plan page, `ai.suggest_budget` (numbers computed in code; Gemini only adjusts within ±25% and writes the reasons) |
| Savings goals and a plan to reach them ("save ₹10,000 by March") | Plan page, `ai.savings_plan`, `/api/goals` |
| What-if ("what if I cut Food by 15%?") | Insights slider, Assistant, `/api/what-if` |
| **Assistant**: questions about your own spending, plus a Learn mode for money basics (emergency fund, compound interest, credit scores, safe UPI, SIPs). Requests for stock or investment picks are declined | Assistant page, `/api/chat`, `ai.classify_question` |
| Voice input for expenses and questions | Mic on the Add and Assistant pages |
| Recurring bills, posted once a month | Plan page, `/api/recurring` |
| **Split bills** with flatmates or family: equal split among whoever takes part, who-paid-what record, fewest repayments to settle up; your share is logged as your own expense | `/app/split`, `/api/split/...` |
| **Households**: invite people with an 8-letter code (valid 7 days, works once). Everyone adds shared expenses; nobody sees anyone else's income, personal expenses or budgets | `/app/split`, `/api/split/join` |
| Accounts: email and password, Continue with Google, password reset by email, profile photo, demo mode with sample data | `/app/login`, `accounts.py` |
| Edit expenses, export CSV | Expenses page, `/api/export.csv` |
| Install on a phone (PWA) | `manifest.webmanifest`, `sw.js` |

Without a `GEMINI_API_KEY`, or when a call fails, PanNex falls back to built-in rules and labels each answer
"Gemini" or "Rule-based", so everything keeps working without AI.

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # optional: paste a Gemini key (aistudio.google.com/apikey)
python app.py               # http://localhost:5000
```
Tests (no key needed): `python -m unittest discover -s tests -v`

## Privacy and security
- Every row belongs to a user and every query filters by the signed-in user. Passwords are hashed (Werkzeug scrypt).
- Sessions are signed, HTTP-only, SameSite=Lax cookies (Secure over HTTPS). API writes need an `X-BB` header, which
  other sites can't send (CSRF defence). Sign-in and AI endpoints are rate-limited.
- Responses forbid framing (clickjacking), MIME sniffing and full-URL referrers.
- **Password reset:** a one-time link valid for 30 minutes; only its hash is stored, a new request replaces the old link,
  and using it signs out every other device. The reply is the same whether or not the email has an account.
- **AI:** when a Gemini key is set, the text of a question and the expenses needed to answer it are sent to Google Gemini.
  Without a key, no spending data is sent to any AI service.
- **Desktop app:** the server listens on `127.0.0.1` only and answers just the PanNex window, which holds a per-launch
  secret cookie. Data and the optional Gemini key stay on the computer.
- Delete your account and all its data at any time from Account (asks you to confirm first).

Found a security problem? Please report it privately through
[GitHub's security advisories](https://github.com/Luminex28/PanNex/security/advisories/new) rather than a public issue.

## Accounts and data
- Sign up with email and password, or tap **Try the demo** for a private account with sample data (deleted on sign-out
  or after 7 days). Creating an account while in demo mode keeps the demo data.
- New accounts see a short welcome flow (income → starter budget) and a one-time tour of the dashboard.
- **Password reset emails** need a sender: set `BREVO_API_KEY` and `MAIL_FROM` (a free Brevo account with your Gmail
  verified as sender), or `RESEND_API_KEY`, or SMTP settings (see `.env.example`). With none configured, the link is
  written to the server log, which is enough for local use.
- **Continue with Google:** set `GOOGLE_CLIENT_ID` (an OAuth "Web application" client with your site as an authorised
  JavaScript origin). Google's verified email signs you in to the account with that email, so it also recovers a
  forgotten password. The desktop app doesn't show it.
- Storage is SQLite by default (`data/finance.db`).

### PostgreSQL (recommended when deployed)
Free hosts wipe local files on restart, so use a hosted database (Neon and Supabase have free tiers).
Set `DATABASE_URL=postgresql://user:password@host:5432/db?sslmode=require` and the app creates its tables on start.
To check a database before relying on it, run the test suite against a throwaway one:
```bash
DATABASE_URL="postgresql://..." python -m unittest discover -s tests -v
```

## Desktop app (Linux and Windows)
`desktop/` packages PanNex as a desktop app that runs entirely on your computer: an Electron window around the same
Flask app, served by Waitress on `127.0.0.1` from a portable Python bundled inside (no Python needed on the machine).
Data lives in `~/.local/share/pannex/finance.db` (Windows: `%LOCALAPPDATA%\PanNex\data`). The Gemini key is optional:
add it under Account → AI (Gemini API key); it is saved in `~/.config/PanNex/config.json`, mode 600
(Windows: `%APPDATA%\PanNex\config.json`), and takes effect straight away.

Install from the [download page](https://luminex28.github.io/PanNex/) or the [latest release](https://github.com/Luminex28/PanNex/releases/latest):

| File | Install |
|---|---|
| `PanNex-<ver>-x64.pacman` | Arch, Omarchy, Manjaro, EndeavourOS: download, then `sudo pacman -U ~/Downloads/PanNex-<ver>-x64.pacman` |
| `PanNex-<ver>-amd64.deb` | Debian, Ubuntu, Mint, Pop!_OS: `sudo apt install ./PanNex-<ver>-amd64.deb` |
| `PanNex-<ver>-x86_64.AppImage` | Any distro: `chmod +x` and run (without FUSE 2, run it with `--appimage-extract-and-run`) |
| `PanNex-Portable-<ver>-x64.exe` | Windows 10/11: double-click to run, nothing installed |
| `PanNex-<ver>-x64.zip` | Windows: unzip anywhere and run `PanNex.exe` |

The Windows files are not code-signed, so SmartScreen shows "Windows protected your PC" the first time: click
**More info → Run anyway**. Each release includes `SHA256SUMS-<ver>.txt` to check downloads.

### Building
Needs Node 20+, curl and tar; output goes to `desktop/dist/`.
```bash
cd desktop && ./build.sh linux     # or: windows, all
```
`./build.sh linux` also makes an `.rpm` when `rpmbuild` is installed, and `./build.sh windows` makes a Setup installer
when Wine is installed (or on Windows). `PANNEX_ARCH=aarch64 ./build.sh` builds for ARM64. `cd desktop && npm start`
runs the window from source using `../.venv`.

Voice: Electron has no working browser speech recognition, so the mic records a clip and `/api/transcribe` has Gemini
transcribe it (the same path serves Firefox and Safari on the website). The text is shown for checking, never saved
automatically.

## Download page and releases
`docs/index.html` is the download page, served by GitHub Pages from the `docs/` folder on `main`
(https://luminex28.github.io/PanNex/). It reads the latest GitHub Release and links each file, so it never needs
editing for a new version. To publish a release (needs `github-cli` and `gh auth login`):
```bash
cd desktop && ./build.sh all && ./release.sh
```

## Deploy on Vercel (free)
Vercel starts the app in a second or two. `vercel.json` runs it in Singapore (`sin1`, next to a Neon database in
ap-southeast-1) and leaves tests, the desktop app and the download page out of the bundle.
1. vercel.com → Add New → Project → import the GitHub repo. Vercel detects Flask from `app.py`; no build settings needed.
2. Environment variables (Settings → Environment Variables):
   - `DATABASE_URL`: Neon's **pooled** connection string (host contains `-pooler`), since Vercel runs several copies of the app
   - `SECRET_KEY`: a long random value (`python -c "import secrets; print(secrets.token_hex(32))"`); the app won't start without it
   - `COOKIE_SECURE=1`, `APP_TZ=Asia/Kolkata`, `PUBLIC_URL=https://<your-project>.vercel.app`
   - optional: `GEMINI_API_KEY`, `BREVO_API_KEY` + `MAIL_FROM`, `GOOGLE_CLIENT_ID`
3. Deploy, then add the new address under Authorised JavaScript origins of the Google OAuth client (if you use Google sign-in).

Vercel refuses requests over 4.5 MB, so statement uploads are capped at 4 MB there (8 MB elsewhere).
The free Hobby plan is for non-commercial use.

## Deploy on Render (free)
1. Fork or push this repo to GitHub (`.env` and `data/` are git-ignored).
2. render.com → New → Blueprint (uses `render.yaml`) or New → Web Service
   (build `pip install -r requirements.txt`, start `gunicorn app:app`).
3. Add `DATABASE_URL` and, optionally, `GEMINI_API_KEY`. `SECRET_KEY` is generated and `COOKIE_SECURE=1` is preset in `render.yaml`.
4. Open the URL. The free tier sleeps when idle and takes up to a minute to wake.

## Project layout
```
app.py          pages, expenses, plan, budgets, insights, AI and desktop routes
accounts.py     sign-up, sign-in, password reset, Continue with Google, profile photos
split_routes.py split bills and households (groups, invites, settle-up)
web.py          shared helpers: error replies, rate limits, input checks
db.py           SQLite / PostgreSQL layer, schema, demo data and per-user queries
db_split.py     the database side of split bills and households
ai.py           Gemini + rule-based fallback, literacy, budget planner
analytics.py    totals, alerts, forecast, flags, health score, savings shares
statement.py    CSV/PDF/screenshot statement import
mailer.py       password-reset emails (Brevo, Resend or SMTP)
templates/      base.html + one page per task
static/         style.css, common.js, one JS file per page
desktop/        Electron desktop app, build and release scripts
docs/           download page (GitHub Pages)
eval/           accuracy check for the AI features: python eval/eval_ai.py
tests/          148 automated tests
```

## Contributing
Issues and pull requests are welcome. Please run the tests before opening a pull request, and keep the app usable
without a Gemini key.

## License
MIT. See [LICENSE](LICENSE). Free to use, change and share.
