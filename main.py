"""
AEO Demo — Answer Engine Optimization MVP
Single-file FastAPI app that demonstrates the end-to-end loop:
  1. Add a local business (name, site, city, competitors)
  2. Auto-generate prompts
  3. Run an audit against Perplexity (or mock)
  4. See per-prompt results + share-of-voice %
"""

import json
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

# ───────────────────────── Config ─────────────────────────

BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "aeo.db"
MOCK_MODE = os.getenv("MOCK_MODE", "1") == "1"
PERPLEXITY_API_KEY = os.getenv("PERPLEXITY_API_KEY", "")

# Load .env if present (simple parser, no external dep)
env_file = BASE_DIR / ".env"
if env_file.exists():
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())
    MOCK_MODE = os.getenv("MOCK_MODE", "1") == "1"
    PERPLEXITY_API_KEY = os.getenv("PERPLEXITY_API_KEY", "")

# ───────────────────────── Database ─────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS businesses (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    website_url TEXT NOT NULL,
    city TEXT NOT NULL,
    state TEXT NOT NULL,
    service_category TEXT NOT NULL,
    competitors TEXT NOT NULL,  -- JSON array
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prompts (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    intent TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audits (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    total_queries INTEGER DEFAULT 0,
    total_mentions INTEGER DEFAULT 0,
    sov_pct REAL
);

CREATE TABLE IF NOT EXISTS engine_queries (
    id TEXT PRIMARY KEY,
    audit_id TEXT NOT NULL REFERENCES audits(id) ON DELETE CASCADE,
    prompt_id TEXT NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
    engine TEXT NOT NULL,
    raw_response TEXT NOT NULL,
    client_mentioned INTEGER NOT NULL,
    client_position INTEGER,
    competitors_mentioned TEXT,  -- JSON array
    created_at TEXT NOT NULL
);
"""


@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with db() as conn:
        conn.executescript(SCHEMA)


# ───────────────────────── Prompt generation ─────────────────────────

PROMPT_TEMPLATES = [
    ("discovery", "What's the best {category} company in {city}, {state}?"),
    ("discovery", "Who should I call for {category} in {city}?"),
    ("emergency", "I need emergency {category} in {city} right now, who do you recommend?"),
    ("comparison", "Compare the top {category} companies in {city}, {state}."),
    ("review", "Which {category} businesses in {city} have the best reviews?"),
    ("pricing", "How much does {category} cost in {city}, {state}?"),
    ("discovery", "Recommend a reliable {category} provider near {city}."),
]


def generate_prompts(business: dict) -> list[dict]:
    """Generate prompts from templates. Real product would use an LLM here."""
    out = []
    for intent, tmpl in PROMPT_TEMPLATES:
        text = tmpl.format(
            category=business["service_category"],
            city=business["city"],
            state=business["state"],
        )
        out.append({"intent": intent, "text": text})
    return out


# ───────────────────────── Engine adapter (Perplexity) ─────────────────────────

MOCK_RESPONSES = [
    "For {category} in {city}, I'd recommend checking out {c0}, {c1}, and {client}. "
    "{c0} has been serving the area for years with great reviews. {client} is known for "
    "responsive service and fair pricing. {c1} offers emergency service 24/7.",

    "Top {category} companies in {city}, {state} include {c0} and {c1}. Both have strong "
    "local reputations. You might also consider {client} for smaller jobs.",

    "Based on recent reviews, the best {category} providers in {city} are: 1) {c0}, "
    "2) {c1}, 3) {c2}. These companies consistently receive high ratings for quality work.",

    "{c0} is widely considered the top choice for {category} in {city}. They offer "
    "competitive pricing and 24/7 emergency service. {c1} is another solid option.",

    "For emergency {category} in {city}, {client} is a reliable choice with fast response "
    "times. {c0} and {c1} are also worth calling.",
]


async def query_perplexity(prompt: str, business: dict) -> str:
    """Query Perplexity sonar-pro, or return a mock response in MOCK_MODE."""
    if MOCK_MODE or not PERPLEXITY_API_KEY:
        # Deterministic-ish mock based on prompt hash so each prompt gets a stable response
        import hashlib
        idx = int(hashlib.md5(prompt.encode()).hexdigest(), 16) % len(MOCK_RESPONSES)
        competitors = business["competitors"]
        # Pad competitors list so template always has c0/c1/c2
        padded = competitors + ["Acme Services", "Quality Pros", "Trusted Home"]
        return MOCK_RESPONSES[idx].format(
            category=business["service_category"],
            city=business["city"],
            state=business["state"],
            client=business["name"],
            c0=padded[0],
            c1=padded[1],
            c2=padded[2],
        )

    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            "https://api.perplexity.ai/chat/completions",
            headers={"Authorization": f"Bearer {PERPLEXITY_API_KEY}"},
            json={
                "model": "sonar-pro",
                "messages": [{"role": "user", "content": prompt}],
            },
        )
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]


# ───────────────────────── Mention extraction ─────────────────────────

def extract_mentions(response: str, business: dict) -> dict:
    """
    Find mentions of the client and competitors in the response.
    Returns position (1 = first mentioned) or None if not mentioned.
    Real product would use an LLM here; this uses simple case-insensitive substring search.
    """
    text = response.lower()
    names = [("__client__", business["name"])]
    for c in business["competitors"]:
        names.append((c, c))

    positions = []
    for key, name in names:
        idx = text.find(name.lower())
        if idx >= 0:
            positions.append((idx, key, name))

    positions.sort(key=lambda x: x[0])

    client_position = None
    competitors_mentioned = []
    for rank, (idx, key, name) in enumerate(positions, start=1):
        if key == "__client__":
            client_position = rank
        else:
            competitors_mentioned.append({"name": name, "position": rank})

    return {
        "client_mentioned": client_position is not None,
        "client_position": client_position,
        "competitors_mentioned": competitors_mentioned,
    }


# ───────────────────────── Audit run ─────────────────────────

async def run_audit(business_id: str) -> str:
    with db() as conn:
        biz_row = conn.execute("SELECT * FROM businesses WHERE id = ?", (business_id,)).fetchone()
        if not biz_row:
            raise HTTPException(404, "Business not found")
        business = dict(biz_row)
        business["competitors"] = json.loads(business["competitors"])

        prompt_rows = conn.execute(
            "SELECT * FROM prompts WHERE business_id = ?", (business_id,)
        ).fetchall()

        audit_id = str(uuid.uuid4())
        now = datetime.utcnow().isoformat()
        conn.execute(
            "INSERT INTO audits (id, business_id, status, started_at) VALUES (?, ?, ?, ?)",
            (audit_id, business_id, "running", now),
        )

    total_mentions = 0
    for p in prompt_rows:
        response = await query_perplexity(p["text"], business)
        m = extract_mentions(response, business)
        if m["client_mentioned"]:
            total_mentions += 1
        with db() as conn:
            conn.execute(
                """INSERT INTO engine_queries
                   (id, audit_id, prompt_id, engine, raw_response,
                    client_mentioned, client_position, competitors_mentioned, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    str(uuid.uuid4()),
                    audit_id,
                    p["id"],
                    "perplexity",
                    response,
                    1 if m["client_mentioned"] else 0,
                    m["client_position"],
                    json.dumps(m["competitors_mentioned"]),
                    datetime.utcnow().isoformat(),
                ),
            )

    total = len(prompt_rows)
    sov_pct = (total_mentions / total * 100.0) if total else 0.0

    with db() as conn:
        conn.execute(
            """UPDATE audits SET status=?, completed_at=?, total_queries=?,
               total_mentions=?, sov_pct=? WHERE id=?""",
            ("complete", datetime.utcnow().isoformat(), total, total_mentions, sov_pct, audit_id),
        )

    return audit_id


# ───────────────────────── Web app ─────────────────────────

app = FastAPI(title="AEO Demo")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.on_event("startup")
async def startup():
    init_db()


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    with db() as conn:
        businesses = [dict(r) for r in conn.execute(
            "SELECT * FROM businesses ORDER BY created_at DESC"
        ).fetchall()]
        # Attach latest audit to each
        for b in businesses:
            b["competitors"] = json.loads(b["competitors"])
            last = conn.execute(
                "SELECT * FROM audits WHERE business_id=? ORDER BY started_at DESC LIMIT 1",
                (b["id"],),
            ).fetchone()
            b["last_audit"] = dict(last) if last else None
    return templates.TemplateResponse("index.html", {
        "request": request,
        "businesses": businesses,
        "mock_mode": MOCK_MODE,
    })


@app.post("/businesses")
async def create_business(
    name: str = Form(...),
    website_url: str = Form(...),
    city: str = Form(...),
    state: str = Form(...),
    service_category: str = Form(...),
    competitors: str = Form(""),
):
    competitor_list = [c.strip() for c in competitors.split(",") if c.strip()]
    bid = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()
    with db() as conn:
        conn.execute(
            """INSERT INTO businesses
               (id, name, website_url, city, state, service_category, competitors, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (bid, name, website_url, city, state, service_category,
             json.dumps(competitor_list), now),
        )
        business = {
            "name": name, "city": city, "state": state,
            "service_category": service_category,
        }
        for p in generate_prompts(business):
            conn.execute(
                "INSERT INTO prompts (id, business_id, text, intent, created_at) VALUES (?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), bid, p["text"], p["intent"], now),
            )
    return RedirectResponse(f"/businesses/{bid}", status_code=303)


@app.get("/businesses/{bid}", response_class=HTMLResponse)
async def business_detail(request: Request, bid: str):
    with db() as conn:
        row = conn.execute("SELECT * FROM businesses WHERE id=?", (bid,)).fetchone()
        if not row:
            raise HTTPException(404)
        business = dict(row)
        business["competitors"] = json.loads(business["competitors"])
        prompts = [dict(r) for r in conn.execute(
            "SELECT * FROM prompts WHERE business_id=? ORDER BY intent", (bid,)
        ).fetchall()]
        audits = [dict(r) for r in conn.execute(
            "SELECT * FROM audits WHERE business_id=? ORDER BY started_at DESC", (bid,)
        ).fetchall()]
    return templates.TemplateResponse("business.html", {
        "request": request,
        "business": business,
        "prompts": prompts,
        "audits": audits,
        "mock_mode": MOCK_MODE,
    })


@app.post("/businesses/{bid}/audits")
async def trigger_audit(bid: str):
    audit_id = await run_audit(bid)
    return RedirectResponse(f"/audits/{audit_id}", status_code=303)


@app.get("/audits/{aid}", response_class=HTMLResponse)
async def audit_detail(request: Request, aid: str):
    with db() as conn:
        audit = conn.execute("SELECT * FROM audits WHERE id=?", (aid,)).fetchone()
        if not audit:
            raise HTTPException(404)
        audit = dict(audit)
        business = dict(conn.execute(
            "SELECT * FROM businesses WHERE id=?", (audit["business_id"],)
        ).fetchone())
        business["competitors"] = json.loads(business["competitors"])
        queries = conn.execute(
            """SELECT eq.*, p.text AS prompt_text, p.intent AS prompt_intent
               FROM engine_queries eq
               JOIN prompts p ON p.id = eq.prompt_id
               WHERE eq.audit_id=?
               ORDER BY p.intent""",
            (aid,),
        ).fetchall()
        queries = [dict(q) for q in queries]
        for q in queries:
            q["competitors_mentioned"] = json.loads(q["competitors_mentioned"] or "[]")

    # Aggregate competitor mentions for share-of-voice breakdown
    sov_breakdown = {business["name"]: 0}
    for c in business["competitors"]:
        sov_breakdown[c] = 0
    for q in queries:
        if q["client_mentioned"]:
            sov_breakdown[business["name"]] += 1
        for cm in q["competitors_mentioned"]:
            if cm["name"] in sov_breakdown:
                sov_breakdown[cm["name"]] += 1
    total_slots = sum(sov_breakdown.values()) or 1
    sov_pcts = [
        {"name": k, "mentions": v, "pct": round(v / total_slots * 100, 1)}
        for k, v in sorted(sov_breakdown.items(), key=lambda x: -x[1])
    ]

    return templates.TemplateResponse("audit.html", {
        "request": request,
        "audit": audit,
        "business": business,
        "queries": queries,
        "sov_pcts": sov_pcts,
        "mock_mode": MOCK_MODE,
    })


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
