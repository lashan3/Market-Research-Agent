"""FastAPI app — single-page web UI with conversational sessions.

Endpoints:
  GET  /                                    → static index.html
  GET  /static/{file}                       → CSS / JS
  POST /api/sessions                        → create a new session
  POST /api/sessions/{id}/messages          → SSE stream of assistant reply
  GET  /api/sessions/{id}                   → current session snapshot
  GET  /api/sessions/{id}/pptx              → download deck as .pptx
  GET  /api/health                          → liveness probe
"""

from __future__ import annotations

import asyncio
import io
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from market_research_deck_agent import SlideDeckAgent
from market_research_deck_agent.state import SessionStore


_STATIC_DIR = Path(__file__).parent / "static"


app = FastAPI(
    title="Market Research Deck Agent",
    description="Multi-agent slide deck generator with cited research.",
    version="0.1.0",
)

if _STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


# Module-level singletons
_store = SessionStore()
_agent = SlideDeckAgent(store=_store)
_executor = ThreadPoolExecutor(max_workers=8)


class CreateSessionResponse(BaseModel):
    session_id: str
    phase: str
    welcome: str


class MessageRequest(BaseModel):
    message: str = Field(..., min_length=1)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "active_sessions": len(_store.list())}


@app.get("/")
def index() -> FileResponse:
    if not _STATIC_DIR.exists():
        raise HTTPException(status_code=500, detail="Static UI not bundled.")
    return FileResponse(_STATIC_DIR / "index.html")


@app.post("/api/sessions", response_model=CreateSessionResponse)
def create_session() -> CreateSessionResponse:
    state = _agent.start_session()
    welcome = (
        "Welcome to the Market Research Deck Agent. Tell me about the market you'd like to "
        "research, or just say **start** and I'll walk you through it step by step."
    )
    return CreateSessionResponse(
        session_id=state.session_id,
        phase=state.phase,
        welcome=welcome,
    )


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str) -> dict:
    state = _store.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {
        "session_id": state.session_id,
        "phase": state.phase,
        "outline_approved": state.outline_approved,
        "audience": state.audience,
        "overall_coverage": state.overall_coverage,
        "slides_authored": len(state.authored_slides),
        "outline_count": len(state.outline),
    }


@app.post("/api/sessions/{session_id}/messages")
async def post_message(request: Request, session_id: str, req: MessageRequest):
    state = _store.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found.")

    if not _agent.config.openai_api_key:
        return JSONResponse(
            {"error": "OPENAI_API_KEY is not set on the server."}, status_code=400
        )

    queue: asyncio.Queue = asyncio.Queue()
    loop = asyncio.get_running_loop()
    cancel_event = threading.Event()

    def _produce() -> None:
        try:
            for chunk in _agent.handle_message(
                session_id, req.message, cancel_event=cancel_event
            ):
                asyncio.run_coroutine_threadsafe(
                    queue.put({"type": "chunk", "content": chunk}), loop
                )
            # Send phase + counts at the end so the UI can update its sidebar.
            current = _store.get(session_id)
            if current:
                asyncio.run_coroutine_threadsafe(
                    queue.put({
                        "type": "state",
                        "phase": current.phase,
                        "outline_approved": current.outline_approved,
                        "audience": current.audience,
                        "overall_coverage": current.overall_coverage,
                        "slides_authored": len(current.authored_slides),
                        "outline_count": len(current.outline),
                    }),
                    loop,
                )
        except Exception as e:
            asyncio.run_coroutine_threadsafe(
                queue.put({"type": "error", "content": str(e)}), loop
            )
        finally:
            asyncio.run_coroutine_threadsafe(queue.put({"type": "done"}), loop)

    _executor.submit(_produce)

    async def _events():
        while True:
            # Detect client disconnect (Stop button) and signal the agent
            # thread to wind down. Poll on a 0.5s queue timeout so disconnects
            # are caught quickly without busy-waiting.
            if await request.is_disconnected():
                cancel_event.set()
                break
            try:
                event = await asyncio.wait_for(queue.get(), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            yield f"data: {json.dumps(event)}\n\n"
            if event.get("type") == "done":
                break

    return StreamingResponse(
        _events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/sessions/{session_id}/pptx")
def download_pptx(session_id: str) -> StreamingResponse:
    state = _store.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found.")
    if not state.authored_slides:
        raise HTTPException(status_code=400, detail="No slides authored yet.")

    deck = _agent.compile_deck(session_id)

    # Render to an in-memory buffer.
    import tempfile, os as _os

    tmp_path = tempfile.NamedTemporaryFile(suffix=".pptx", delete=False).name
    deck.save_pptx(tmp_path)

    with open(tmp_path, "rb") as f:
        data = f.read()
    _os.unlink(tmp_path)

    fname = (deck.inputs.market or "deck").replace(" ", "_") + ".pptx"
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
