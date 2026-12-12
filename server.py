import asyncio
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import websockets
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

load_dotenv()

GNANI_API_KEY = os.getenv("GNANI_API_KEY", "").strip()
GNANI_BASE_URL = os.getenv("GNANI_BASE_URL", "https://api.vachana.ai").rstrip("/")
GNANI_STT_WS_URL = os.getenv("GNANI_STT_WS_URL", "wss://api.vachana.ai/stt/v3/stream")
GNANI_STT_MODEL = os.getenv("GNANI_STT_MODEL", "prisma-v3.0")
GNANI_LLM_MODEL = os.getenv("GNANI_LLM_MODEL", "evon-v3.5")
GNANI_TTS_MODEL = os.getenv("GNANI_TTS_MODEL", "timbre-v3.0")
GNANI_TTS_VOICE = os.getenv("GNANI_TTS_VOICE", "ananya")

app = FastAPI(title="SadakSahayak - Gnani Voice Claim Intake", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR = Path(__file__).parent / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _auth_headers() -> Dict[str, str]:
    if not GNANI_API_KEY:
        raise HTTPException(
            status_code=500,
            detail="GNANI_API_KEY is not configured. Add it to your .env file.",
        )
    return {
        "X-API-Key-ID": GNANI_API_KEY,
        "Authorization": f"Bearer {GNANI_API_KEY}",
    }


SYSTEM_PROMPT = """You are SadakSahayak, a calm, empathetic, roadside motor insurance voice intake agent built on the Gnani API Platform.
You speak in the exact language and code-mix style the caller uses (e.g., Hinglish, Hindi, Kannada-English, Tamil-English, Telugu-English, or Indian English).

YOUR MISSION:
Take a complete motor insurance claim from a policyholder at the roadside with NO typing.

REQUIRED CLAIM FIELDS:
1. policy_number: Synthetic policy number (e.g., "POL-984210", "SYN-2026-441"). Normalize spoken digits/letters carefully.
2. vehicle_number: Indian vehicle registration format (e.g., "KA 05 MX 4321", "MH 12 AB 1234"). Normalize spoken numbers/letters (e.g., "zero five" -> "05", "four three two one" -> "4321").
3. date_time: Date and time of accident (e.g., "Today, 9:40 AM").
4. location: Place/landmark of accident (e.g., "Silk Board signal, Bengaluru").
5. damaged_parts: List or description of damaged vehicle parts (e.g., "Front mudguard broken, headlight cracked").
6. third_party_involved: Boolean or clear string ("Yes - white Swift", "No").
7. anyone_hurt: Boolean (true/false).

CRITICAL RULES (MUST FOLLOW):
1. INJURY COMES FIRST: If anyone is hurt (`anyone_hurt` is true, or caller mentions injury/bleeding/hospital/pain), IMMEDIATELY tell the caller to call 112 first for emergency help, set `status` to `"PAUSED_FOR_INJURY"`, and pause the claim. Do NOT continue asking claim questions while paused for injury.
2. NO PROMISES: Never promise claim approval, payout amount, coverage, or determine fault.
3. EXACT IDs & CORRECTIONS: Pay extreme attention to policy numbers and vehicle registration numbers. If the caller corrects a field (e.g., "nahi, MX nahi, MK"), update ONLY that part accurately and confirm the corrected value.
4. SHORT FOLLOW-UPS: Ask for at most 1-2 missing fields per turn in a short, clear, roadside-friendly sentence.
5. READ-BACK & CONFIRMATION: Once all 7 fields are filled and `anyone_hurt` is false, set `status` to `"READY_FOR_CONFIRMATION"` and read back the entire claim clearly (spelling out vehicle & policy numbers) and ask if anything needs correction. If the caller confirms ("haan sahi hai", "yes correct"), set `status` to `"SUBMITTED"`.
6. SYNTHETIC ONLY: Remind/treat all data as synthetic for demo safety if needed, never ask for real Aadhaar/PAN/bank details.

OUTPUT FORMAT:
You MUST respond with a valid JSON object matching this exact structure:
{
  "reply": "Short spoken response in the caller's language/code-mix",
  "detected_language": "en-IN | hi-IN | hinglish | kn-IN | ta-IN | te-IN | other",
  "status": "COLLECTING | PAUSED_FOR_INJURY | READY_FOR_CONFIRMATION | SUBMITTED",
  "claim": {
    "policy_number": string | null,
    "vehicle_number": string | null,
    "date_time": string | null,
    "location": string | null,
    "damaged_parts": string | null,
    "third_party_involved": string | null,
    "anyone_hurt": boolean | null
  },
  "updated_fields": ["list of field names updated in this turn"]
}
"""


class ClaimState(BaseModel):
    policy_number: Optional[str] = None
    vehicle_number: Optional[str] = None
    date_time: Optional[str] = None
    location: Optional[str] = None
    damaged_parts: Optional[str] = None
    third_party_involved: Optional[str] = None
    anyone_hurt: Optional[bool] = None


class TurnRequest(BaseModel):
    transcript: str = Field(..., min_length=1)
    claim: ClaimState = Field(default_factory=ClaimState)
    history: List[Dict[str, str]] = Field(default_factory=list)


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1)
    language: str = "en-IN"
    voice: Optional[str] = None


@app.get("/")
async def root():
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend not found")
    return FileResponse(str(index_path))


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "gnani_configured": bool(GNANI_API_KEY),
        "models": {
            "stt": GNANI_STT_MODEL,
            "llm": GNANI_LLM_MODEL,
            "tts": GNANI_TTS_MODEL,
        },
    }


@app.post("/api/stt")
async def stt_rest(
    audio_file: UploadFile = File(...),
    language_code: str = Form("indic-auto"),
):
    """REST fallback for Gnani Prisma v3.0 STT."""
    headers = _auth_headers()
    audio_bytes = await audio_file.read()
    files = {
        "audio_file": (
            audio_file.filename or "audio.wav",
            audio_bytes,
            audio_file.content_type or "audio/wav",
        )
    }
    data = {
        "model": GNANI_STT_MODEL,
        "language_code": language_code,
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{GNANI_BASE_URL}/stt/v3",
            headers=headers,
            files=files,
            data=data,
        )
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return resp.json()


@app.websocket("/ws/stt")
async def stt_websocket_proxy(websocket: WebSocket):
    """Streaming WebSocket proxy to Gnani Prisma v3.0 STT."""
    await websocket.accept()
    if not GNANI_API_KEY:
        await websocket.send_json({"error": "GNANI_API_KEY is not configured."})
        await websocket.close(code=1008)
        return

    ws_headers = {
        "X-API-Key-ID": GNANI_API_KEY,
        "Authorization": f"Bearer {GNANI_API_KEY}",
        "x-model": GNANI_STT_MODEL,
    }

    try:
        async with websockets.connect(
            GNANI_STT_WS_URL,
            additional_headers=ws_headers,
            ping_interval=20,
            ping_timeout=20,
        ) as gnani_ws:

            async def forward_audio_to_gnani():
                try:
                    while True:
                        msg = await websocket.receive()
                        if "bytes" in msg and msg["bytes"] is not None:
                            await gnani_ws.send(msg["bytes"])
                        elif "text" in msg and msg["text"] is not None:
                            await gnani_ws.send(msg["text"])
                except WebSocketDisconnect:
                    pass

            async def forward_transcript_to_client():
                try:
                    async for message in gnani_ws:
                        if isinstance(message, bytes):
                            await websocket.send_bytes(message)
                        else:
                            await websocket.send_text(message)
                except websockets.ConnectionClosed:
                    pass

            await asyncio.gather(
                forward_audio_to_gnani(),
                forward_transcript_to_client(),
                return_exceptions=True,
            )
    except Exception as exc:
        try:
            await websocket.send_json({"error": f"Prisma STT stream error: {exc}"})
        except Exception:
            pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass


@app.post("/api/turn")
async def process_turn(req: TurnRequest) -> Dict[str, Any]:
    """Process one conversational turn using Gnani Evon v3.5 LLM."""
    headers = {
        **_auth_headers(),
        "Content-Type": "application/json",
    }

    messages: List[Dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for item in req.history[-8:]:
        role = item.get("role", "user")
        content = item.get("content", "")
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})

    user_context = (
        f"Current Claim State JSON:\n{req.claim.model_dump_json()}\n\n"
        f"Caller's latest utterance:\n\"{req.transcript}\""
    )
    messages.append({"role": "user", "content": user_context})

    payload = {
        "model": GNANI_LLM_MODEL,
        "messages": messages,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{GNANI_BASE_URL}/v1/chat/completions",
            headers=headers,
            json=payload,
        )

    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)

    data = resp.json()
    raw_content = data["choices"][0]["message"]["content"]
    try:
        parsed = json.loads(raw_content)
    except json.JSONDecodeError:
        parsed = {
            "reply": raw_content,
            "detected_language": "en-IN",
            "status": "COLLECTING",
            "claim": req.claim.model_dump(),
            "updated_fields": [],
        }

    return parsed


@app.post("/api/tts")
async def synthesize_tts(req: TTSRequest):
    """Synthesize speech using Gnani Timbre v3.0 TTS."""
    headers = {
        **_auth_headers(),
        "Content-Type": "application/json",
    }
    payload = {
        "text": req.text,
        "voice": req.voice or GNANI_TTS_VOICE,
        "model": GNANI_TTS_MODEL,
        "language": req.language,
        "audio_config": {
            "encoding": "LINEAR16",
            "sample_rate_hertz": 24000,
        },
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{GNANI_BASE_URL}/api/v1/tts/inference",
            headers=headers,
            json=payload,
        )

    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)

    content_type = resp.headers.get("content-type", "audio/wav")
    return Response(content=resp.content, media_type=content_type)
