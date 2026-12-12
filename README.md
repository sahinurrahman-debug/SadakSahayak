# SadakSahayak · Roadside Motor Insurance Voice Claim Agent

Built on the **Gnani API Platform** (no Agent Builder):
- **Gnani Prisma v3.0 (STT)**: Streaming WebSocket (`/ws/stt` -> `wss://api.vachana.ai/stt/v3/stream`) + REST fallback (`/api/stt` -> `POST /stt/v3`) for noisy roadside audio and Indian language code-mix.
- **Gnani Evon v3.5 (LLM)**: Structured JSON claim extraction, exact ID/number normalization, voice corrections (`"nahi, MX nahi, MK"`), read-back confirmation, and injury-first **112** guardrail (`/api/turn` -> `POST /v1/chat/completions`).
- **Gnani Timbre v3.0 (TTS)**: Low-latency voice responses (`/api/tts` -> `POST /api/v1/tts/inference`).

## Setup & Run

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Configure your Gnani API key:
   ```bash
   cp .env.example .env
   # Edit .env and set GNANI_API_KEY
   ```
3. Start the server:
   ```bash
   uvicorn server:app --host 0.0.0.0 --port 8000 --reload
   ```
4. Open `http://localhost:8000` on a phone browser (or desktop mobile emulator) and hold **HOLD TO SPEAK**.
