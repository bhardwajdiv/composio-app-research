"""Build docs/index.html (GitHub Pages) + machine-readable docs/results.json / results.csv
from data/final.json (falls back to pass2.json) and data/accuracy.json."""
import csv
import json
import os
from collections import Counter, defaultdict

from common import ROOT, load
from schema import CHECKED_FIELDS

DOCS = ROOT / "docs"
DOCS.mkdir(exist_ok=True)


def automated_stats(recs):
    """How the verify loop moved answers: field checks passing in round 1 vs final round."""
    r1 = fin = total = changed = 0
    fixes = []
    for r in recs:
        log = r.get("verify_log", [])
        checks = [e for e in log if "ok" in e and e["field"] != "*"]
        if not checks:
            continue
        last = max(e["round"] for e in checks)
        r1 += sum(e["ok"] for e in checks if e["round"] == 1)
        fin += sum(e["ok"] for e in checks if e["round"] == last)
        total += sum(1 for e in checks if e["round"] == 1)
        for e in log:
            if "fix" in e:
                a, _, b = e["fix"].partition(" -> ")
                if a != b:
                    changed += 1
                    fixes.append({"app": r["app"], "field": e["field"], "fix": e["fix"]})
    return {"round1_pass": r1, "final_pass": fin, "total": total, "changed": changed, "fixes": fixes}


def patterns(recs):
    n = len(recs)
    auth = Counter(a for r in recs for a in (r.get("auth_methods") or []))
    primary = Counter("OAuth2" if "OAuth2" in (r.get("auth_methods") or []) else
                      ((r.get("auth_methods") or ["None"])[0]) for r in recs)
    access = Counter(r.get("access") for r in recs)
    verdict = Counter(r.get("verdict") for r in recs)
    mcp = Counter(r.get("mcp") for r in recs)
    by_cat = defaultdict(Counter)
    for r in recs:
        by_cat[r["category"]][r.get("verdict")] += 1
    cat_access = defaultdict(Counter)
    for r in recs:
        cat_access[r["category"]][r.get("access")] += 1
    blockers = Counter((r.get("blocker") or "").strip().lower() for r in recs
                       if r.get("verdict") != "build-now" and r.get("blocker"))
    return {"n": n, "auth": auth.most_common(), "primary_auth": primary.most_common(),
            "access": access.most_common(), "verdict": verdict.most_common(), "mcp": mcp.most_common(),
            "verdict_by_cat": {k: dict(v) for k, v in by_cat.items()},
            "access_by_cat": {k: dict(v) for k, v in cat_access.items()},
            "blockers": blockers.most_common(15)}


def main():
    recs = load("final.json") or load("pass2.json")
    acc = load("accuracy.json")
    slim = [{k: r.get(k) for k in ["id", "app", "category", "one_liner", "auth_methods", "access",
                                    "access_notes", "api_type", "api_breadth", "mcp", "mcp_url", "verdict",
                                    "blocker", "confidence", "evidence", "sources", "needs_human",
                                    "human_checked", "human_fixes"]} for r in recs]
    payload = {"apps": slim, "patterns": patterns(recs), "auto": automated_stats(recs), "human": acc,
               "headlines": load("headlines.json")}  # hand-written headline insights (optional)
    (DOCS / "results.json").write_text(json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")
    with open(DOCS / "results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        cols = ["id", "app", "category", "one_liner", "auth_methods", "access", "access_notes", "api_type",
                "api_breadth", "mcp", "mcp_url", "verdict", "blocker", "confidence"]
        w.writerow(cols + [f"evidence_{c}" for c in CHECKED_FIELDS])
        for r in slim:
            src = {s["id"]: s["url"] for s in r["sources"] or []}
            ev = r.get("evidence") or {}
            w.writerow([("; ".join(r[c]) if isinstance(r[c], list) else r[c]) for c in cols]
                       + [src.get((ev.get(c) or {}).get("source"), "") for c in CHECKED_FIELDS])
    tpl = (ROOT / "agent" / "page_template.html").read_text(encoding="utf-8")
    tpl = tpl.replace("__REPO__", os.getenv("REPO_URL", "https://github.com/bhardwajdiv/composio-app-research"))
    html = tpl.replace("/*__DATA__*/null", json.dumps(payload, ensure_ascii=False).replace("</", "<\\/"))
    (DOCS / "index.html").write_text(html, encoding="utf-8")
    print("docs/index.html, docs/results.json, docs/results.csv written")


if __name__ == "__main__":
    main()
