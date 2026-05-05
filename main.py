"""FastAPI web UI for AEO Demo. Uses core.py for business logic."""

import json
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from core import (
    BASE_DIR, MOCK_MODE, init_db,
    create_business, get_business, list_businesses, list_prompts,
    run_audit, get_audit_details, db,
)

app = FastAPI(title="AEO Demo")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
static_dir = BASE_DIR / "static"
static_dir.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.on_event("startup")
async def startup():
    init_db()


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse("index.html", {
        "request": request,
        "businesses": list_businesses(),
        "mock_mode": MOCK_MODE,
    })


@app.post("/businesses")
async def create_business_route(
    name: str = Form(...),
    website_url: str = Form(...),
    city: str = Form(...),
    state: str = Form(...),
    service_category: str = Form(...),
    competitors: str = Form(""),
):
    competitor_list = [c.strip() for c in competitors.split(",") if c.strip()]
    bid = create_business(name, website_url, city, state, service_category, competitor_list)
    return RedirectResponse(f"/businesses/{bid}", status_code=303)


@app.get("/businesses/{bid}", response_class=HTMLResponse)
async def business_detail(request: Request, bid: str):
    business = get_business(bid)
    if not business:
        raise HTTPException(404)
    with db() as conn:
        audits = [dict(r) for r in conn.execute(
            "SELECT * FROM audits WHERE business_id=? ORDER BY started_at DESC", (bid,)
        ).fetchall()]
    return templates.TemplateResponse("business.html", {
        "request": request,
        "business": business,
        "prompts": list_prompts(bid),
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
        exists = conn.execute("SELECT 1 FROM audits WHERE id=?", (aid,)).fetchone()
    if not exists:
        raise HTTPException(404)
    details = get_audit_details(aid)
    return templates.TemplateResponse("audit.html", {
        "request": request,
        "audit": details["audit"],
        "business": details["business"],
        "queries": details["queries"],
        "sov_pcts": details["sov_pcts"],
        "mock_mode": MOCK_MODE,
    })


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
