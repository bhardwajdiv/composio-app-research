# Toolkit Readiness Atlas: 100 apps

A research agent that decides, for each of 100 SaaS apps, whether it can become an AI-agent toolkit **today**. For each app it records:

- auth methods
- whether a developer can get credentials alone or has to get past a gate
- API surface and breadth
- whether an MCP server already exists
- a buildability verdict and the main blocker

Every answer cites a verbatim quote from public docs, and a verification loop checks those citations before a human samples the results.

**Live page:** https://bhardwajdiv.github.io/composio-app-research/ (GitHub Pages, built from `docs/`). **Machine-readable output:** [`docs/results.json`](docs/results.json), [`docs/results.csv`](docs/results.csv).

## How it works

```
apps.csv ─► research.py ─► data/pass1.json ─► verify.py ─► data/pass2.json ─► human_check.py ─► data/final.json ─► build_page.py ─► docs/
            search+read+extract              check+re-research                   sample+score+apply
```

1. **Search** (`agent/common.py`): 3 targeted queries per app (auth, access/pricing, MCP). They run through `TAVILY_SEARCH` **executed via the Composio SDK**: the Tavily key is a Composio connected account for user `research-agent`. A direct Tavily call is the fallback.
   Composio's built-in `COMPOSIO_SEARCH` toolkit returned *HTTP 410 retired* during the build, which is why search routes through Tavily inside Composio.
2. **Read**: up to 7 pages per app, official domains first. Every fetch is cached in `cache/`, so runs are reproducible and resumable.
3. **Extract** (`agent/research.py`): the LLM fills the schema in `agent/schema.py` from the sources only. Each checked field (`auth_methods`, `access`, `api_type`, `mcp`) must cite a source id and a verbatim quote.
4. **Verify** (`agent/verify.py`): each checked field goes through three checks:
   - *Citation integrity*: is the quote really on the cited page? A fuzzy match catches hallucinated quotes.
   - *Skeptic judge*: a second LLM call sees only the claim and the page excerpt, and answers supported / partial / contradicted / insufficient.
   - *Consistency rules*: for example, `build-now` together with `partner-gated` is a contradiction, and so is "official MCP" with no URL.

   Failed fields get a field-specific search and are re-extracted, up to 2 rounds. Fields that still fail are marked `needs_human`. Every step is logged in `verify_log`.
5. **Human check** (`agent/human_check.py`): takes 2 random apps per category (fixed seed); `flagged` builds a second sheet of every app the loop couldn't settle. A person checks them against live docs (this submission: the 20-app random sample only). `score` reports pass-1 vs after-loop accuracy, using only the random rows so the estimate is unbiased. `apply` writes the corrections into `final.json`.
6. **Page** (`agent/build_page.py`): computes the patterns and writes `docs/index.html`, `results.json` and `results.csv`.

## Run it

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt     # macOS/Linux: .venv/bin/pip
cp .env.example .env    # add GEMINI_API_KEY (or ANTHROPIC_API_KEY), COMPOSIO_API_KEY, TAVILY_API_KEY
cd agent
python research.py 5          # pass 1 on the first 5 apps; omit the number for all 100
python verify.py              # pass 2: verification loop
python human_check.py sample  # writes data/human_sample.csv; fill the truth_* columns by hand
python human_check.py score   # writes data/accuracy.json
python human_check.py apply   # writes data/final.json
python build_page.py          # writes docs/
```

Composio setup, once: create a Tavily auth config and connect your Tavily key for user `research-agent`. See the snippet in `agent/common.py` (`_composio_search`).

**Free-tier note:** the run was done on Gemini's free tier. `common._gemini` throttles calls (~8/min). On a per-minute 429 it honours the server's `retryDelay`. On a per-day 429 it retires that model and moves to the next one. All LLM calls are cached, so re-running the next day resumes where it stopped. Because of that fallback, different apps may have been processed by different Gemini Flash variants.

## Accuracy (human check)

A person checked **20 random apps** (2 per category, fixed seed; 100 field checks) against live vendor docs. Results are in [`data/accuracy.json`](data/accuracy.json) and the corrections in [`data/human_sample.csv`](data/human_sample.csv).

| Field | Pass 1 (research) | After verify loop |
|---|---|---|
| auth_methods | 70% | 55% |
| access | 65% | 65% |
| api_type | 95% | 90% |
| mcp | 70% | 65% |
| verdict | 75% | 75% |
| **overall** | **75%** | **70%** |

**The automated loop did not raise accuracy.** It fixed 4 answers (for example, it found official MCP servers for Zendesk, Harvest and Plaid) but broke 9:

- **Look-alike company names.** For *Paygent Connect* it adopted details of three unrelated "Paygent" products. For *Waterfall.io* it took Workato's unrelated "Waterfall Lead Enrichment" MCP as official.
- **Padding auth lists.** Shopify's correct 2 methods grew to 5. Citation checks pass because each method appears *somewhere* on some page.

**Where the agent was wrong most often:**

- **Trial vs free.** Zendesk, Plain, Twilio and MrScraper offer only time-limited trials, but the agent called them `self-serve-free`.
- **Missed official MCP servers.** GitHub (`github/github-mcp-server`), Harvest, Plaid, Zendesk and Commas.
- **Rebrand.** *fanbasis* is now *Commas*. The agent found nothing and called it not buildable (0/5 on that app).
- **Auth confusion.** For Otter it reported the MCP server's OAuth as the API's auth (the API uses an API key).

**Takeaway:** a loop that checks quotes against pages catches made-up quotes, but not *wrong pages*. The next improvement would be an entity check (is this page really about the same company?) before any source is used.

## Where a human was needed

- Ground truth for the accuracy sample: 20 apps checked against live docs (above).
- Apps the loop couldn't settle are marked `needs_human` (⚑ on the page). Reviewing them (`human_check.py flagged`) is the next step. It was **not** done for this submission; only the random sample was hand-checked.
- Infra: swapping the retired Composio search toolkit for Tavily-through-Composio, and working within the free LLM quotas.

## Known limitations

- "Access" is the hardest field (65% in the human check). Pricing pages often don't say whether *API* access needs a paid tier, and the agent tends to call trial-only products free.
- JS-rendered docs (Notion-style sites) return little text to a plain fetch. Those apps get fewer usable sources.
