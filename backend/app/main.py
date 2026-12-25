"""Assistant API. Run: uvicorn app.main:app --port 8000 (from the backend folder)."""
import json

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Optional

from . import chats, config, db, engine, llm
from . import prompts as P
from . import short_fwp as SF
from .store import store

app = FastAPI(title="Assistant")
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS,
                   allow_methods=["*"], allow_headers=["*"])


class ChatReq(BaseModel):
    customer_id: Optional[str] = None
    prompt_id: Optional[str] = None
    text: Optional[str] = None
    history: list = []
    mode: Optional[str] = None
    scenario: Optional[dict] = None
    seen: Optional[dict] = None          # follow-ups already asked or offered in this chat: {texts, ids}


@app.get("/api/health")
def health():
    return {"ok": True, "claude_key_set": llm.available(), "model": config.MODEL, "effort": config.EFFORT, "whatif_model": config.WHATIF_MODEL, "whatif_effort": config.WHATIF_EFFORT,
            "customers": len(store.customers), "storage": config.STORAGE,
            **({"database": config.MONGO_DB, **dict(zip(("database_ok", "database_error"), db.ping()))} if db.enabled() else {})}


@app.get("/api/customers")
def customers():
    out = store.summary()
    if store.error:
        raise HTTPException(503, store.error)
    return out


@app.get("/api/customers/{cid}")
def customer(cid: str):
    c = store.get(cid)
    if not c:
        raise HTTPException(404, "Unknown customer")
    return {k: v for k, v in c.items() if not k.startswith("_")}


@app.post("/api/reload")
def reload_data():
    store.reload()
    return {"customers": len(store.customers)}


@app.get("/api/library")
def library(customer: Optional[str] = None):
    c = store.get(customer) if customer else None
    return P.listing(c, store.customers)


@app.post("/api/chat")
async def chat(req: ChatReq):
    async def gen():
        try:
            async for ev in engine.chat(req.customer_id, req.prompt_id, req.text, req.history, req.mode, req.scenario, req.seen):
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except Exception as e:  # never leave the stream hanging
            yield f"data: {json.dumps({'type': 'error', 'message': f'{type(e).__name__}: {e}'})}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/short-fwp/{cid}")
def short_fwp(cid: str, d_from: Optional[str] = Query(None, alias="from"), d_to: Optional[str] = Query(None, alias="to"),
              format: str = "pdf", download: bool = False):
    """The Short FWP for two plan dates (default: the last two): format=pdf to view or download, format=html for the printable pages."""
    c = store.get(cid)
    if not c:
        raise HTTPException(404, "Unknown customer")
    try:
        a, b = SF.plans_for(c, d_from, d_to)
    except ValueError as e:
        raise HTTPException(404, str(e))
    if format == "html":
        return HTMLResponse(SF.render(c, a, b))
    try:
        path = SF.pdf(c, a, b)
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    return FileResponse(path, media_type="application/pdf", filename=SF.file_name(c, b) + ".pdf",
                        content_disposition_type="attachment" if download else "inline")


@app.get("/api/chats")
def chats_list():
    return chats.list_chats()


@app.get("/api/chats/{cid}")
def chats_get(cid: str):
    d = chats.get(cid)
    if d is None:
        raise HTTPException(404, "No such chat")
    return d


@app.put("/api/chats/{cid}")
def chats_put(cid: str, body: dict):
    try:
        return chats.put(cid, body)
    except ValueError:
        raise HTTPException(400, "Bad chat id")


@app.delete("/api/chats/{cid}")
def chats_delete(cid: str):
    try:
        chats.delete(cid)
    except ValueError:
        raise HTTPException(400, "Bad chat id")
    return {"ok": True}


# the built front end, when present
if config.FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=config.FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = config.FRONTEND_DIST / path
        if path and f.is_file():
            return FileResponse(f)
        return FileResponse(config.FRONTEND_DIST / "index.html")
