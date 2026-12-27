"""FastAPI app: serves the page and the four endpoints the page talks to.

    GET  /              the page
    POST /api/session   start a session, get Margaret's opening line
    POST /api/turn      one student turn: audio (or text) in, Margaret's reply out
    POST /api/resume    come back after a safety pause
    POST /api/feedback  end the session, get the debrief
    GET  /api/health    what models are configured, and whether a key is present

Run it with:  python app.py
"""

from __future__ import annotations

import os
import socket
import threading
import uuid
import webbrowser
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import agent
import llm

BASE = Path(__file__).parent
llm.load_env(BASE / ".env")

app = FastAPI(title="Margaret - care communication simulation")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

SESSIONS: dict[str, agent.Session] = {}
MAX_SESSIONS = 40


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "mock": llm.MOCK,
        "key_present": llm.key_present(),
        "models": llm.models(),
        "sessions": len(SESSIONS),
    }


@app.post("/api/session")
def new_session():
    if len(SESSIONS) >= MAX_SESSIONS:
        SESSIONS.clear()
    sid = uuid.uuid4().hex[:12]
    SESSIONS[sid] = agent.Session(sid=sid)
    return {"session_id": sid, "opening": agent.OPENING_LINE}


@app.post("/api/turn")
async def turn(
    session_id: str = Form(...),
    duration_ms: int = Form(0),
    text: str = Form(""),
    audio: Optional[UploadFile] = File(None),
):
    session = SESSIONS.get(session_id)
    if session is None:
        return JSONResponse({"error": "Unknown session. Reload the page."}, status_code=400)

    student_text = (text or "").strip()
    if not student_text and audio is not None:
        data = await audio.read()
        if len(data) < 1200:
            return JSONResponse(
                {"error": "That recording was too short to hear. Hold on a little longer."},
                status_code=400,
            )
        try:
            student_text = llm.transcribe(data, audio.filename or "turn.webm")
        except Exception as exc:
            return JSONResponse({"error": f"Could not transcribe that: {exc}"}, status_code=502)
        # The audio bytes are dropped here; nothing is written to disk.

    if not student_text:
        return JSONResponse(
            {"error": "I didn't catch that. Try again, or type it."}, status_code=400
        )

    seconds = max(duration_ms / 1000.0, 0.1)
    words = len(student_text.split())
    wpm = (words / seconds) * 60.0 if duration_ms > 0 else 0.0
    if wpm > 400:  # a very short clip distorts the maths; treat pace as unknown
        wpm = 0.0

    try:
        payload = agent.run_turn(session, student_text, wpm)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=502)
    return payload


@app.post("/api/resume")
async def resume(payload: dict):
    session = SESSIONS.get(payload.get("session_id", ""))
    if session is None:
        return JSONResponse({"error": "Unknown session. Reload the page."}, status_code=400)
    return agent.resume(session)


@app.post("/api/feedback")
async def feedback(payload: dict):
    session = SESSIONS.get(payload.get("session_id", ""))
    if session is None:
        return JSONResponse({"error": "Unknown session. Reload the page."}, status_code=400)
    try:
        data = agent.build_feedback(session)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=502)
    data["transcript"] = [
        {
            "student": t["student"],
            "margaret": t["margaret"],
            "approach": t["approach"],
            "mode": t["mode"],
        }
        for t in session.turns
    ]
    return data


def _free_port(preferred: int) -> int:
    """If the preferred port is already taken (another app, or an old copy still running),
    step up until one is free, so a busy port never stops the demo."""
    for candidate in range(preferred, preferred + 12):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", candidate))
                return candidate
            except OSError:
                continue
    return preferred


def _open_browser(url: str) -> None:
    if os.environ.get("MARGARET_NO_BROWSER") == "1":
        return
    threading.Timer(1.8, lambda: webbrowser.open(url)).start()


if __name__ == "__main__":
    import uvicorn

    port = _free_port(int(os.environ.get("PORT", "8000")))
    url = f"http://127.0.0.1:{port}"
    print(f"\n  Margaret is starting at {url}\n  Press Ctrl+C to stop.\n")
    if llm.MOCK:
        print("  MOCK MODE: no API calls are made. Unset MARGARET_MOCK to use Groq.\n")
    elif not llm.key_present():
        print("  No GROQ_API_KEY found. Copy .env.example to .env and paste your key in.\n")
    _open_browser(url)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
