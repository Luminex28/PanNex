"""Every address the public website links to, in one place. Templates get it as `site`, scripts as `window.SITE`."""

REPO = "Luminex28/PanNex"
GITHUB = f"https://github.com/{REPO}"

SITE = {
    "name": "PanNex",
    "app": "/app",                       # the web app (sign-in, dashboard)
    "login": "/app/login",
    "signup": "/app/login?mode=signup",
    "demo": "/demo",                     # starts a sample-data account, then opens the app
    "download": "/download",
    "docs": "/docs",
    "docs_install": "/docs/install",
    "docs_ai": "/docs/ai-setup",
    "docs_faq": "/docs/faq",
    "docs_contributing": "/docs/contributing",
    "privacy": "/privacy",
    "terms": "/terms",
    "repo": REPO,
    "github": GITHUB,
    "releases": f"{GITHUB}/releases",
    "changelog": f"{GITHUB}/releases",
    "issues": f"{GITHUB}/issues",
    "new_issue": f"{GITHUB}/issues/new",
    "license": f"{GITHUB}/blob/main/LICENSE",
    "api_repo": f"https://api.github.com/repos/{REPO}",
    "api_latest_release": f"https://api.github.com/repos/{REPO}/releases/latest",
    "api_contributors": f"https://api.github.com/repos/{REPO}/contributors?per_page=100",
    "gemini_keys": "https://aistudio.google.com/apikey",
    "gemini_pricing": "https://ai.google.dev/gemini-api/docs/pricing",
    "gemini_terms": "https://ai.google.dev/gemini-api/terms",
}

# Documentation pages, in sidebar order. `search` is extra text the docs search looks through.
DOCS = [
    {"slug": "", "title": "Overview", "search": "start here what is pannex web app desktop app"},
    {"slug": "install", "title": "Install the desktop app", "search": "download windows linux arch debian ubuntu appimage deb pacman exe zip sha256 update uninstall"},
    {"slug": "ai-setup", "title": "Enable AI", "search": "gemini api key ai assistant voice statement categorise remove key cost quota privacy"},
    {"slug": "faq", "title": "FAQ", "search": "questions offline data phone mac currency free"},
    {"slug": "contributing", "title": "Contributing", "search": "source code run locally tests pull request issue bug"},
]

# Sample month shown on the front page (fictional, the same shape as the app's own demo data). The intro, the
# dashboard preview, the charts and the example assistant answer all read these numbers, so they always agree.
SAMPLE = {
    "name": "Aarav",
    "income": 30000,
    "month": "December 2026",
    "categories": [   # spent this month, spent last month, monthly budget (0 = none)
        {"name": "Bills & Utilities", "icon": "zap", "color": "#8796A5", "spent": 10450, "last": 10450, "cap": 11000, "kind": "need"},
        {"name": "Food & Dining", "icon": "utensils", "color": "#CDB57F", "spent": 5240, "last": 3330, "cap": 6000, "kind": "want"},
        {"name": "Groceries", "icon": "cart", "color": "#64E6A1", "spent": 3180, "last": 3020, "cap": 3500, "kind": "need"},
        {"name": "Shopping", "icon": "bag", "color": "#E58B7B", "spent": 2760, "last": 1610, "cap": 2500, "kind": "want"},
        {"name": "Transport", "icon": "car", "color": "#8FB3D9", "spent": 1490, "last": 1420, "cap": 2000, "kind": "need"},
        {"name": "Entertainment", "icon": "film", "color": "#B79CDB", "spent": 1090, "last": 900, "cap": 1500, "kind": "want"},
        {"name": "Health", "icon": "pill", "color": "#A8C66C", "spent": 650, "last": 610, "cap": 0, "kind": "need"},
    ],
    "week": [["Wed", 640], ["Thu", 1820], ["Fri", 410], ["Sat", 760], ["Sun", 520], ["Mon", 180], ["Today", 760]],
    "daily_budget": 850,
    "month_weeks": [["1–7", 12640], ["8–14", 3410], ["15–21", 3720], ["22–28", 4330], ["29", 760]],
    "trend": [["Jul", 19880], ["Aug", 22410], ["Sep", 20950], ["Oct", 23700], ["Nov", 21340], ["Dec", 24860]],
    "recent": [
        {"d": "Swiggy dinner", "c": "Food & Dining", "a": 420, "w": "Today"},
        {"d": "Metro card recharge", "c": "Transport", "a": 500, "w": "Today"},
        {"d": "BigBasket groceries", "c": "Groceries", "a": 1240, "w": "Yesterday"},
        {"d": "Movie tickets", "c": "Entertainment", "a": 560, "w": "26 Dec"},
        {"d": "Rent for December", "c": "Bills & Utilities", "a": 9000, "w": "1 Dec"},
    ],
    "goals": [
        {"name": "Goa trip", "target": 15000, "saved": 8400, "note": "₹2,200 a month gets you there by March"},
        {"name": "Emergency fund", "target": 60000, "saved": 22000, "note": "Three months of needs, saved a little at a time"},
    ],
}
SAMPLE["spent"] = sum(c["spent"] for c in SAMPLE["categories"])
SAMPLE["last_spent"] = sum(c["last"] for c in SAMPLE["categories"])
SAMPLE["saved"] = SAMPLE["income"] - SAMPLE["spent"]
