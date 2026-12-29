# DeliverCall — pre-delivery voice agent

DeliverCall uses **Vobiz** for calls and **Sarvam** for speech recognition (Saarika v2) and speech synthesis (Bulbul v3). **RapidRouter** provides access to both Sarvam models and the conversation model used by LangChain.

The app uses FastAPI and plain HTML/CSS/JS (no build step).

## Run
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# Configure .env (see below), then run from the project root:
uvicorn backend.main:app --port 8000      # UI + API at http://localhost:8000
```

## Configuration
The app loads `.env` from the project root first, then reads `backend/.env` for any missing values.

| Key | What |
|---|---|
| `VOBIZ_AUTH_ID`, `VOBIZ_AUTH_TOKEN` | from your Vobiz console |
| `VOBIZ_FROM_NUMBER` | a voice number on your Vobiz account, E.164 (`+91...`) |
| `PUBLIC_BASE_URL` | your current ngrok https URL (`ngrok http 8000`) |
| `DEMO_PHONE` | **full** number, `+91` + 10 digits. Every call rings this instead of the customer |
| `RAPIDROUTER_API_KEY` | Required for Sarvam speech recognition, speech synthesis, and the LLM. No separate Sarvam key is needed. |
| `RAPIDROUTER_BASE_URL` | Optional. Defaults to `https://rapidrouter.ai/api/v1`. |
| `SARVAM_STT_MODEL` | Speech-to-text model. Default: `sarvam/saarika-v2`. |
| `SARVAM_TTS_MODEL` | Text-to-speech model. Default: `sarvam/bulbul-v3`. |
| `SARVAM_VOICE`, `SARVAM_LANGUAGE` | Default voice: `aditya`. Default language: `en-IN` (Indian English). |
| `RAPIDROUTER_LLM_MODEL` | Conversation model. Default: `openai/gpt-4o-mini`. |
| `VAD_RMS`, `VAD_START_MS`, `VAD_END_MS` | Optional barge-in tuning. Defaults: `400`, `150`, and `700`; lower the RMS threshold for quiet callers, raise it for noisy lines. |

## How a call works
1. **Start calling customers** -> backend `POST https://api.vobiz.ai/api/v1/Account/{auth_id}/Call/` with `answer_url=<PUBLIC_BASE_URL>/vobiz/answer?order_id=N`.
2. Phone rings. When answered, Vobiz fetches `/vobiz/answer`; we reply with XML containing a bidirectional `<Stream>` (mu-law 8 kHz) pointing to `wss://.../ws/vobiz/N`, followed by `<Hangup/>`.
3. Sarvam Saarika transcribes customer audio from WebSocket `media` events. The LLM generates a reply, and Sarvam Bulbul converts it to speech for Vobiz `playAudio` events.
4. Call ends -> outcome saved -> dashboard updates. If the customer is unavailable today, the voice agent explicitly asks **“Is rescheduling required?”**. A yes response stores the preferred day/time as free text and marks the order `rescheduled`; a no response is handed off to a colleague. No answer -> `/vobiz/hangup` marks it, retry after `RETRY_MINUTES`, then SMS fallback (logged only; Vobiz SMS not wired).

If the customer starts speaking while the agent is playing TTS, the energy VAD confirms speech after `VAD_START_MS` and sends Vobiz `clearAudio`. This flushes queued audio, cancels the current agent task, and records the caller's new turn after they pause for `VAD_END_MS`.

No Vobiz Application needs to be configured for outbound calls, because the answer URL is passed per call.

## Debugging
The server console prints every Vobiz request/response (`[VOBIZ] ...`), the webhooks Vobiz sends, and WebSocket events (`[WS] ...`). Dial errors also show in the yellow box on the page.

- If speech synthesis fails, check that `SARVAM_TTS_MODEL` supports the selected `SARVAM_VOICE` and `SARVAM_LANGUAGE`.
- If `hangup`/`answer` webhooks don't arrive, check the ngrok URL is current.
- SMS sender must be DLT-registered in India; WhatsApp is not wired.
