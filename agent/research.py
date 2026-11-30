"""Pass 1: for each app, gather sources (hint URL + targeted web searches) and have an LLM
extract a structured record where every checked field cites a verbatim quote from a source."""
import sys
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from common import fetch, llm_json, load_apps, save, search
from schema import FIELD_DOC

QUERIES = [
    "{app} API authentication OAuth API key developer docs",
    "{app} API access pricing plan developer account",
    "{app} MCP server model context protocol",
]
MAX_SOURCES = 7
CHARS_PER_SOURCE = 5000


def _domain(u):
    return urlparse(u if u.startswith("http") else "https://" + u).netloc.removeprefix("www.")


def gather_sources(app):
    hint = app["hint"].split(" ")[0]
    urls = [hint]
    for q in QUERIES:
        urls += search(q.format(app=app["app"]))["urls"][:3]
    # official-looking domains first, then the rest; dedupe
    root = _domain(hint).split(".")[-2] if "." in _domain(hint) else _domain(hint)
    seen, ranked = set(), []
    for u in sorted(urls, key=lambda u: 0 if root in _domain(u) else 1):
        key = u.split("#")[0].rstrip("/")
        if key not in seen:
            seen.add(key)
            ranked.append(u)
    sources = []
    for u in ranked:
        page = fetch(u)
        if page["status"] == 200 and len(page["text"]) > 300:
            sources.append({"id": f"S{len(sources) + 1}", "url": page["url"],
                            "text": page["text"][:CHARS_PER_SOURCE]})
        if len(sources) >= MAX_SOURCES:
            break
    return sources


def extract(app, sources):
    src_block = "\n\n".join(f"[{s['id']}] {s['url']}\n{s['text']}" for s in sources)
    prompt = f"""You research SaaS apps so an AI-agent platform can decide whether to build a toolkit (API integration) for them.

App: {app['app']} (category: {app['category']}; hint: {app['hint']})

Use ONLY the sources below. Do not rely on memory for anything you cite.
{FIELD_DOC}
Return one JSON object with exactly those fields.

SOURCES:
{src_block}"""
    return llm_json(prompt, "research")


def research_one(app):
    sources = gather_sources(app)
    try:
        rec = extract(app, sources) if sources else {"confidence": "low", "evidence": {}}
    except SystemExit:
        raise
    except Exception as e:  # keep going; verifier will route this app to a human
        rec = {"confidence": "low", "evidence": {}, "error": str(e)[:150]}
    rec.update(id=app["id"], app=app["app"], category=app["category"], hint=app["hint"],
               sources=[{"id": s["id"], "url": s["url"]} for s in sources])
    print(f"  [{app['id']:>3}] {app['app']}: {rec.get('verdict')} ({len(sources)} sources)")
    return rec


def main(limit=None):
    apps = load_apps()[:limit] if limit else load_apps()
    with ThreadPoolExecutor(max_workers=2) as ex:
        recs = list(ex.map(research_one, apps))
    save("pass1.json", recs)
    print(f"pass1: {len(recs)} apps -> data/pass1.json")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
