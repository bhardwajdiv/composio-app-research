"""Pass 2: automated verification loop over pass-1 records.

For every checked field:
  check 1  citation integrity  - the cited quote really appears in the cited page (catches hallucinated quotes)
  check 2  skeptic judge       - a second LLM call, shown only claim + page excerpt, says supported / contradicted
  check 3  consistency rules   - cross-field logic (e.g. 'build-now' but 'partner-gated')
Failed fields are re-researched with a field-specific search and re-checked (max ROUNDS).
Whatever still fails is marked needs_human. Every step is logged so the page can show the loop.
"""
import copy
import re
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

from common import fetch, llm_json, load, save, search
from schema import CHECKED_FIELDS, FIELD_DOC

ROUNDS = 2
FIELD_QUERY = {
    "auth_methods": "{app} API authentication method",
    "access": "{app} API access requirements plan pricing developer",
    "api_type": "{app} REST API reference",
    "mcp": "{app} official MCP server",
}


def _norm(s):
    return re.sub(r"[^a-z0-9 ]", "", re.sub(r"\s+", " ", (s or "").lower())).strip()


def quote_in_page(quote, text):
    """Exact normalized match, or a >=85% fuzzy window match (handles whitespace/markup drift)."""
    q, t = _norm(quote), _norm(text)
    if not q or not t:
        return False
    if q in t:
        return True
    n = len(q)
    step = max(1, n // 4)
    best = 0.0
    for i in range(0, max(1, len(t) - n), step):
        best = max(best, SequenceMatcher(None, q, t[i:i + n]).ratio())
        if best >= 0.85:
            return True
    return False


def excerpt(text, quote, width=1500):
    i = _norm(text).find(_norm(quote)[:40]) if quote else -1
    i = max(0, i - width // 2) if i >= 0 else 0
    return text[i:i + width]


def judge_all(app, claims):
    """One LLM call judges every claim for an app (saves free-tier quota vs one call per field)."""
    parts = "\n\n".join(
        f"[{c['field']}] claim: {c['field']} = {c['value']!r}\nPage ({c['url']}) excerpt:\n\"\"\"{c['excerpt']}\"\"\""
        for c in claims)
    prompt = f"""You are a skeptical fact-checker for claims about {app}'s public developer API.
For each claim, judge ONLY from its own excerpt whether the excerpt supports it.

{parts}

Reply JSON: {{"<field>": {{"verdict": "supported" | "partial" | "contradicted" | "insufficient", "reason": "<=20 words"}}, ...}}"""
    return llm_json(prompt, "judge")


def rule_issues(r):
    issues = []
    if r.get("verdict") == "build-now" and r.get("access") in ("partner-gated", "no-public-api"):
        issues.append(("access", "verdict build-now contradicts access gate"))
    if r.get("mcp") == "official" and not r.get("mcp_url"):
        issues.append(("mcp", "official MCP claimed without a URL"))
    if r.get("api_type") == "None" and r.get("verdict") in ("build-now", "build-with-friction"):
        issues.append(("api_type", "no API but marked buildable"))
    if not r.get("auth_methods"):
        issues.append(("auth_methods", "empty auth"))
    return issues


def check_fields(r):
    """Checks 1+2 for every checked field. Returns {field: {"ok", "why"}}."""
    results, claims = {}, []
    for field in CHECKED_FIELDS:
        ev = (r.get("evidence") or {}).get(field) or {}
        if not isinstance(ev, dict):  # malformed citation (model wrote a bare string) = no citation
            ev = {}
        src = next((s for s in r.get("sources", []) if s["id"] == ev.get("source")), None)
        if not src or not ev.get("quote"):
            results[field] = {"ok": False, "why": "no citation"}
            continue
        page = fetch(src["url"])
        if not quote_in_page(ev["quote"], page["text"]):
            results[field] = {"ok": False, "why": "quote not found on cited page"}
            continue
        claims.append({"field": field, "value": r.get(field), "url": src["url"],
                       "excerpt": excerpt(page["text"], ev["quote"])})
    if claims:
        verdicts = judge_all(r["app"], claims)
        for c in claims:
            j = verdicts.get(c["field"]) or {}
            ok = j.get("verdict") in ("supported", "partial")
            results[c["field"]] = {"ok": ok, "why": j.get("reason") if ok
                                   else f"judge: {j.get('verdict')} - {j.get('reason')}"}
    return results


def reresearch(r, field, why):
    urls = search(FIELD_QUERY[field].format(app=r["app"]))["urls"][:4]
    new_sources = []
    base = len(r["sources"])
    for u in urls:
        p = fetch(u)
        if p["status"] == 200 and len(p["text"]) > 300:
            new_sources.append({"id": f"S{base + len(new_sources) + 1}", "url": p["url"], "text": p["text"][:6000]})
    if not new_sources:
        return None
    block = "\n\n".join(f"[{s['id']}] {s['url']}\n{s['text']}" for s in new_sources)
    prompt = f"""Re-check ONE field for {r['app']}. Previous answer {field}={r.get(field)!r} failed verification: {why}.
{FIELD_DOC}
Using ONLY these sources, return JSON {{"value": <new value for {field}>, "mcp_url": <only if field is mcp>, "evidence": {{"source": "S<n>", "quote": "<verbatim>"}}}}

{block}"""
    out = llm_json(prompt, "reresearch")
    r["sources"] += [{"id": s["id"], "url": s["url"]} for s in new_sources]
    return out


def verify_one(r1):
    r = copy.deepcopy(r1)
    log = []
    for rnd in range(1, ROUNDS + 2):  # check, fix, check, fix, final check
        rules = dict(rule_issues(r))
        failed = {}
        checks = check_fields(r)
        for f in CHECKED_FIELDS:
            res = checks[f]
            if f in rules:
                res = {"ok": False, "why": "rule: " + rules[f]}
            log.append({"round": rnd, "field": f, **res})
            if not res["ok"]:
                failed[f] = res["why"]
        if not failed or rnd > ROUNDS:
            break
        for f, why in failed.items():
            fix = reresearch(r, f, why)
            if fix and "value" in fix:
                log.append({"round": rnd, "field": f, "fix": f"{r.get(f)!r} -> {fix['value']!r}"})
                r[f] = fix["value"]
                if f == "mcp" and fix.get("mcp_url"):
                    r["mcp_url"] = fix["mcp_url"]
                r.setdefault("evidence", {})[f] = fix.get("evidence")
    final_round = [e for e in log if e.get("round") == max(x["round"] for x in log) and "ok" in e]
    r["needs_human"] = [e["field"] for e in final_round if not e["ok"]]
    r["verify_log"] = log
    print(f"  [{r['id']:>3}] {r['app']}: needs_human={r['needs_human']}")
    return r


def safe_verify(r1):
    try:
        return verify_one(r1)
    except SystemExit:
        raise
    except Exception as e:  # one broken app must not kill the run; it goes to the human queue
        r = copy.deepcopy(r1)
        r["needs_human"] = list(CHECKED_FIELDS)
        r["verify_log"] = [{"round": 1, "field": "*", "ok": False, "why": f"verifier error: {str(e)[:150]}"}]
        print(f"  [{r['id']:>3}] {r['app']}: verifier error -> needs_human")
        return r


def main():
    p1 = load("pass1.json")
    out = [None] * len(p1)
    stopped = None
    with ThreadPoolExecutor(max_workers=2) as ex:
        futs = {ex.submit(safe_verify, r): i for i, r in enumerate(p1)}
        for f, i in futs.items():
            try:
                out[i] = f.result()
            except SystemExit as e:  # daily LLM quota gone: keep what is done
                stopped = e
                break
    done = [r for r in out if r is not None]
    save("pass2.json", done)
    print(f"pass2 -> data/pass2.json ({len(done)}/{len(p1)} apps verified)")
    if stopped:
        raise stopped


if __name__ == "__main__":
    main()
