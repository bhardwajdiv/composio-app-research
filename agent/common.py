"""Shared helpers: config, disk cache, page fetching, web search, LLM calls."""
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
CACHE = ROOT / "cache"
CACHE.mkdir(exist_ok=True)
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)

UA = "Mozilla/5.0 (compatible; toolkit-research-bot/0.1)"


# ---------- disk cache (makes runs reproducible + cheap to re-run) ----------
def _ck(kind, key):
    return CACHE / kind / (hashlib.sha1(key.encode()).hexdigest() + ".json")


def cached(kind, key, fn):
    p = _ck(kind, key)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    val = fn()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(val, ensure_ascii=False), encoding="utf-8")
    return val


# ---------- fetch ----------
def fetch(url, max_chars=40000):
    """Return {'url','status','text'}; text is visible page text, truncated."""
    if not url.startswith("http"):
        url = "https://" + url

    def go():
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=20, allow_redirects=True)
            ctype = r.headers.get("content-type", "")
            if "html" in ctype:
                soup = BeautifulSoup(r.text, "html.parser")
                for t in soup(["script", "style", "noscript", "svg"]):
                    t.decompose()
                text = re.sub(r"\s+", " ", soup.get_text(" "))
            else:
                text = r.text
            return {"url": r.url, "status": r.status_code, "text": text[:max_chars]}
        except Exception as e:  # network errors are data, not crashes
            return {"url": url, "status": 0, "text": "", "error": str(e)[:200]}

    return cached("fetch", url, go)


# ---------- search: Composio search tool first, DuckDuckGo HTML fallback ----------
def _composio_search(query):
    from composio import Composio

    c = Composio(api_key=os.environ["COMPOSIO_API_KEY"])
    # COMPOSIO_SEARCH (built-in) was retired in Nov 2026, so we run Tavily *through* Composio:
    # the Tavily key lives in a Composio connected account for user "research-agent".
    slug = os.getenv("COMPOSIO_SEARCH_TOOL", "TAVILY_SEARCH")
    res = c.tools.execute(slug, arguments={"query": query, "max_results": 6}, user_id="research-agent",
                          dangerously_skip_version_check=True)
    data = res.get("data", res) if isinstance(res, dict) else res
    out = []
    blob = json.dumps(data)
    for m in re.finditer(r'"(?:url|link)"\s*:\s*"(https?://[^"]+)"', blob):
        if m.group(1) not in out:
            out.append(m.group(1))
    return out[:8]


def _tavily_search(query):
    r = requests.post("https://api.tavily.com/search", timeout=30,
                      json={"api_key": os.environ["TAVILY_API_KEY"], "query": query, "max_results": 6})
    r.raise_for_status()
    return [x["url"] for x in r.json().get("results", [])]


def search(query):
    """Official search APIs only (no scraping of search engines). Empty result -> agent uses hint URL only."""
    def go():
        for name, key, fn in (("composio", "COMPOSIO_API_KEY", _composio_search),
                              ("tavily", "TAVILY_API_KEY", _tavily_search)):
            if os.getenv(key):
                try:
                    hits = fn(query)
                    if hits:
                        return {"engine": name, "urls": hits}
                except Exception as e:
                    print(f"  {name} search failed ({str(e)[:120]})")
        return {"engine": "none", "urls": []}

    res = cached("search", query, go)
    if not res["urls"]:  # don't let an empty result stick in the cache
        _ck("search", query).unlink(missing_ok=True)
    return res


# ---------- Gemini free-tier friendly caller ----------
# Free tier = per-model requests/minute AND requests/day. We (1) space calls out globally,
# (2) on a per-minute 429 wait the server's retryDelay, (3) on a per-day 429 retire that model
# for this run and move to the next one (each model has its own daily bucket).
_lock = threading.Lock()
_last_call = [0.0]
_dead_models = set()
MIN_GAP = float(os.getenv("GEMINI_MIN_GAP_SECONDS", "7"))  # ~8 requests/minute


def _gemini(prompt):
    from google import genai

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"].strip(),
                          http_options={"timeout": 120_000})  # ms; never hang the run
    models = [m.strip() for m in os.getenv(
        "GEMINI_MODELS", "gemini-3.6-flash,gemini-3.5-flash,gemini-3.7-flash,gemini-3.8-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite").split(",")]
    for _ in range(12):
        live = [m for m in models if m not in _dead_models]
        if not live:
            raise SystemExit("All Gemini models hit their daily free quota. Re-run tomorrow: "
                             "finished apps are cached, so the run resumes where it stopped.")
        model = live[0]
        with _lock:
            wait = _last_call[0] + MIN_GAP - time.time()
            if wait > 0:
                time.sleep(wait)
            _last_call[0] = time.time()
        try:
            resp = client.models.generate_content(
                model=model, contents=prompt,
                config={"response_mime_type": "application/json", "temperature": 0})
            return resp.text
        except Exception as e:
            s = str(e)
            if "429" in s and re.search(r"PerDay|per_day|daily", s, re.I):
                print(f"  {model}: daily free quota used up -> switching model")
                _dead_models.add(model)
            elif "429" in s:
                m = re.search(r"retryDelay['\"]?:\s*['\"]?(\d+)", s)
                time.sleep(int(m.group(1)) + 2 if m else 30)
            elif "503" in s or "UNAVAILABLE" in s:  # overloaded: try the next model, come back later
                models.append(models.pop(models.index(model)))
                time.sleep(15)
            else:
                raise
    raise RuntimeError("Gemini kept failing")


# ---------- LLM (Gemini free tier or Anthropic, picked by which key exists) ----------
def llm_json(prompt, model_role="research"):
    """Call the configured LLM and parse a JSON object out of the reply."""
    def go():
        if os.getenv("ANTHROPIC_API_KEY"):
            import anthropic

            model = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
            msg = anthropic.Anthropic().messages.create(
                model=model, max_tokens=4000,
                messages=[{"role": "user", "content": prompt}])
            text = msg.content[0].text
        elif os.getenv("GEMINI_API_KEY"):
            from google import genai

            text = _gemini(prompt)
        else:
            raise SystemExit("Set ANTHROPIC_API_KEY or GEMINI_API_KEY in .env")
        # parse the FIRST complete JSON object; models sometimes append extra text/objects
        return json.JSONDecoder().raw_decode(text[text.index("{"):])[0]

    for attempt in range(4):
        try:
            return cached("llm", model_role + "\n" + prompt, go)
        except SystemExit:
            raise
        except Exception as e:
            wait = 5 * (attempt + 1)
            print(f"  llm error ({str(e)[:120]}); retry in {wait}s")
            time.sleep(wait)
    raise RuntimeError("LLM failed 4 times")


def load_apps():
    import csv

    with open(ROOT / "apps.csv", encoding="utf-8") as f:
        return [dict(r, id=int(r["id"])) for r in csv.DictReader(f)]


def save(name, obj):
    (DATA / name).write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")


def load(name):
    p = DATA / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
