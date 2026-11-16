"""Measure categorisation and amount-parsing accuracy: rule-based vs Gemini.

    python eval/eval_ai.py            # rules always; Gemini too if GEMINI_API_KEY is set
    python eval/eval_ai.py --no-gemini

Writes eval/results.md (paste the tables into Section 11.4 of the project document).
The labelled sample is eval/samples.json. It was written by the project author, so extend it
with descriptions from real users before quoting the numbers as general accuracy.
"""
import json
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(), "eval.db"))
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, ".env"))
except ImportError:
    pass

import ai  # noqa: E402
import db  # noqa: E402

db.init_db()
use_gemini = ai.gemini_enabled() and "--no-gemini" not in sys.argv
data = json.load(open(os.path.join(ROOT, "eval", "samples.json"), encoding="utf-8"))


def run_cat(fn):
    wrong = []
    for s in data["categorisation"]:
        got = fn(s["text"])
        if got != s["label"]:
            wrong.append((s["text"], s["label"], got))
    return wrong


def _is_multi(text):
    return any(s["amount"] is None for s in data["parsing"] if s["text"] == text)


def run_parse(fn):
    wrong = []
    for s in data["parsing"]:
        got = fn(s["text"])
        exp = s["amount"]
        ok = (isinstance(got, list) and len(got) > 1) if exp is None else got == exp  # None = multi-expense sample
        if not ok:
            wrong.append((s["text"], exp, got))
    return wrong


def rules_cat(t):
    return ai.categorize_rules(t)


def rules_amount(t):
    items = ai.parse_rules_multi(t)
    if _is_multi(t):
        return items
    return items[0]["amount"] if items else None


# Gemini is evaluated in two batched calls (all categories, all amounts). The free tier allows only
# ~20 requests per day per model, so one call per item is not possible. Batching measures the same
# model skill; the in-app path sends one message at a time.
def gemini_batch():
    texts = [s["text"] for s in data["categorisation"]]
    out = ai._gemini(
        f"Categorise each expense description into exactly one of: {', '.join(db.CATEGORIES)}.\n"
        f"Descriptions (JSON list): {json.dumps(texts, ensure_ascii=False)}\n"
        'Reply as JSON: {"categories": ["<category for item 1>", ...]} with exactly one entry per description, in order.',
        json_mode=True, timeout=90)
    cats = (ai._json(out) or {}).get("categories") or []
    cat_pred = dict(zip(texts, cats)) if len(cats) == len(texts) else {}

    ptexts = [s["text"] for s in data["parsing"]]
    out = ai._gemini(
        "Extract the expenses from each message. Amounts are in rupees; quantities such as '2 shirts' are not amounts; "
        "'12.5k' means 12500; '1,50,000' means 150000.\n"
        f"Messages (JSON list): {json.dumps(ptexts, ensure_ascii=False)}\n"
        'Reply as JSON: {"results": [[<amount>, ...], ...]} with one list of amounts per message, in order.',
        json_mode=True, timeout=90)
    res = (ai._json(out) or {}).get("results") or []
    par_pred = dict(zip(ptexts, res)) if len(res) == len(ptexts) else {}
    return cat_pred, par_pred


rows, details = [], []
n_c, n_p = len(data["categorisation"]), len(data["parsing"])
wc, wp = run_cat(rules_cat), run_parse(rules_amount)
rows.append(("Rule-based", n_c - len(wc), n_c, n_p - len(wp), n_p))
details.append(("Rule-based", wc, wp))

if use_gemini:
    cat_pred, par_pred = gemini_batch()
    if not cat_pred and not par_pred:
        print("Gemini returned nothing usable (quota or error); see the log above. Gemini row skipped.")
    else:
        wc = run_cat(lambda t: cat_pred.get(t))

        def g_amount(t):
            lst = par_pred.get(t)
            if not isinstance(lst, list):
                return None
            return lst if _is_multi(t) else (lst[0] if len(lst) == 1 else None)

        wp = run_parse(g_amount)
        rows.append((f"Gemini ({ai.GEMINI_MODEL}, batched)", n_c - len(wc), n_c, n_p - len(wp), n_p))
        details.append(("Gemini", wc, wp))

out = ["## AI accuracy (labelled sample)\n", "| Engine | Categorisation | Amount parsing |", "|---|---|---|"]
for name, c, nc, p, np_ in rows:
    out.append(f"| {name} | {c}/{nc} ({c / nc:.0%}) | {p}/{np_} ({p / np_:.0%}) |")
if not use_gemini:
    out.append("\n_Gemini not evaluated: set GEMINI_API_KEY to include it._")
for name, wc, wp in details:
    out.append(f"\n### {name}: misses")
    out += [f"- categorise “{t}”: expected {e}, got {g}" for t, e, g in wc] or ["- categorisation: none"]
    out += [f"- parse “{t}”: expected {e}, got {g}" for t, e, g in wp] or ["- parsing: none"]
text = "\n".join(out)
print(text)
open(os.path.join(ROOT, "eval", "results.md"), "w", encoding="utf-8").write(text + "\n")
