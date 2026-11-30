"""Human-in-the-loop accuracy check.

  python agent/human_check.py sample   -> data/human_sample.csv
       20 apps = 2 random per category (fixed seed, chosen from apps.csv so it is independent of
       the agent's output). Shows the agent's pass-1 answer + its cited source. The human opens the
       real docs and, per field, types `ok` or the correct value.
  python agent/human_check.py flagged  -> data/human_flagged.csv  (apps the verify loop couldn't settle)
  python agent/human_check.py score    -> data/accuracy.json  (pass-1 vs after-loop accuracy, random rows only)
  python agent/human_check.py apply    -> data/final.json     (pass-2 with human corrections applied)
"""
import csv
import random
import sys
from collections import defaultdict

from common import DATA, load, load_apps, save
from schema import ACCESS, API_TYPE, AUTH, CHECKED_FIELDS, MCP, VERDICT

SEED = 7
FIELDS = CHECKED_FIELDS + ["verdict"]
ALLOWED = {"auth_methods": AUTH, "access": list(ACCESS), "api_type": API_TYPE, "mcp": MCP, "verdict": list(VERDICT)}


def _v(x):
    if isinstance(x, list):
        return "; ".join(sorted(x))
    return "" if x is None else str(x)


def _norm(s):
    return "; ".join(sorted(x.strip().lower() for x in str(s).split(";") if x.strip()))


def _sample_ids():
    by_cat = defaultdict(list)
    for a in load_apps():
        by_cat[a["category"]].append(a["id"])
    rng = random.Random(SEED)
    return [i for c in by_cat.values() for i in sorted(rng.sample(c, 2))]


def _write_sheet(path, ids, why):
    p1 = {r["id"]: r for r in load("pass1.json")}
    with open(path, "w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig so Excel opens it cleanly
        w = csv.writer(f)
        w.writerow(["id", "app", "why_sampled", "docs_hint"]
                   + [c for fl in FIELDS for c in (f"agent_{fl}", f"agent_{fl}_source", f"truth_{fl}")]
                   + ["doc_url_you_checked", "notes"])
        for i in ids:
            r = p1[i]
            src = {s["id"]: s["url"] for s in r.get("sources", [])}
            row = [i, r["app"], why, r["hint"]]
            for fl in FIELDS:
                ev = (r.get("evidence") or {}).get(fl)
                row += [_v(r.get(fl)), src.get(ev.get("source"), "") if isinstance(ev, dict) else "", ""]
            w.writerow(row + ["", ""])
    print(f"{len(ids)} apps -> {path}")
    print("Allowed values:", {k: v for k, v in ALLOWED.items()})


def sample():
    _write_sheet(DATA / "human_sample.csv", _sample_ids(), "random")


def flagged():
    p2 = load("pass2.json")
    ids = [r["id"] for r in p2 if r.get("needs_human") and r["id"] not in set(_sample_ids())]
    _write_sheet(DATA / "human_flagged.csv", ids, "flagged")


def _rows(name):
    p = DATA / name
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _truth(row, fl):
    t = row[f"truth_{fl}"].strip()
    return row[f"agent_{fl}"] if t.lower() in ("", "ok", "y", "yes") else t


def score():
    p1 = {r["id"]: r for r in load("pass1.json")}
    p2 = {r["id"]: r for r in load("pass2.json")}
    rows = [r for r in _rows("human_sample.csv") if r["truth_auth_methods"].strip()]  # only filled rows
    res = {"n_apps": len(rows), "fields": {}, "misses": [], "fixed_by_loop": []}
    for fl in FIELDS:
        hit1 = hit2 = 0
        for r in rows:
            i, truth = int(r["id"]), _truth(r, fl)
            a1, a2 = _v(p1[i].get(fl)), _v(p2[i].get(fl))
            hit1 += _norm(a1) == _norm(truth)
            hit2 += _norm(a2) == _norm(truth)
            if _norm(a2) != _norm(truth):
                res["misses"].append({"app": r["app"], "field": fl, "agent": a2, "truth": truth, "note": r["notes"]})
            elif _norm(a1) != _norm(truth):
                res["fixed_by_loop"].append({"app": r["app"], "field": fl, "pass1": a1, "final": a2})
        res["fields"][fl] = {"pass1": hit1 / len(rows), "pass2": hit2 / len(rows)}
    res["overall"] = {k: sum(v[k] for v in res["fields"].values()) / len(FIELDS) for k in ("pass1", "pass2")}
    res["n_checks"] = len(rows) * len(FIELDS)
    save("accuracy.json", res)
    print(res["overall"], f"over {res['n_checks']} field checks")


def apply():
    p2 = load("pass2.json")
    fixes = {int(r["id"]): r for r in _rows("human_sample.csv") + _rows("human_flagged.csv")
             if r["truth_auth_methods"].strip()}
    for rec in p2:
        h = fixes.get(rec["id"])
        rec["human_checked"] = bool(h)
        rec["human_fixes"] = []
        if not h:
            continue
        for fl in FIELDS:
            t = _truth(h, fl)
            if _norm(t) != _norm(_v(rec.get(fl))):
                new = [x.strip() for x in t.split(";")] if fl == "auth_methods" else t
                rec["human_fixes"].append({"field": fl, "from": rec.get(fl), "to": new})
                rec[fl] = new
        rec["needs_human"] = []
    save("final.json", p2)
    print("data/final.json written")


if __name__ == "__main__":
    {"sample": sample, "flagged": flagged, "score": score, "apply": apply}[sys.argv[1]]()
