"""The research record every app gets. One source of truth for prompts, checks and the page."""

AUTH = ["OAuth2", "API key", "Basic", "Bearer/personal token", "JWT/service account",
        "HMAC/signed request", "Other", "None"]
ACCESS = {
    "self-serve-free": "Developer can get credentials alone, free (free tier, free dev account, open source)",
    "self-serve-trial": "Credentials alone, but only during a time-limited trial",
    "paid-plan": "Needs a paid subscription/plan tier before API access works",
    "approval-required": "Needs app review / admin or developer-program approval (e.g. Meta app review, Amazon SP-API registration)",
    "partner-gated": "Partnership, contact-sales or enterprise agreement needed",
    "no-public-api": "No documented public API found",
}
API_TYPE = ["REST", "GraphQL", "REST+GraphQL", "SOAP/other", "SDK/CLI only", "None"]
BREADTH = ["broad", "moderate", "narrow", "none"]
MCP = ["official", "community", "none"]
VERDICT = {
    "build-now": "Toolkit can be built today with self-serve creds",
    "build-with-friction": "Buildable, but needs paid plan / approval / trial juggling",
    "needs-outreach": "Blocked on partnership or sales; needs a BD conversation",
    "not-buildable": "No usable API surface",
}

# Fields that get evidence + verification (the ones a reviewer will spot-check).
CHECKED_FIELDS = ["auth_methods", "access", "api_type", "mcp"]

FIELD_DOC = f"""
Fields:
- one_liner: what the product does, <= 15 words.
- auth_methods: list, subset of {AUTH}. Auth for the product's PUBLIC API.
- access: one of {list(ACCESS)}. Meanings: {ACCESS}
- access_notes: <= 25 words, the concrete gate (plan name, review process, etc.).
- api_type: one of {API_TYPE}.
- api_breadth: one of {BREADTH} (broad = most product objects readable+writable; narrow = a few endpoints).
- mcp: one of {MCP}. "official" only if the vendor itself publishes/hosts an MCP server.
- mcp_url: URL of that MCP server/repo or null.
- verdict: one of {list(VERDICT)}. Meanings: {VERDICT}
- blocker: main blocker in <= 12 words, or null if build-now.
- confidence: high | medium | low.
- evidence: object keyed by {CHECKED_FIELDS}; each value {{"source": "S<n>", "quote": "<verbatim text copied from that source, <= 30 words>"}}.
  The quote MUST be copied exactly from the source text. If no source supports a field, use {{"source": null, "quote": null}} and lower confidence.
"""
