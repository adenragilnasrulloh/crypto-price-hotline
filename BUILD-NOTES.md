# Crypto Price Hotline — Build Notes (Phase 1)

Twilio Voice AI Hackathon, Track 1 (The Voice AI Agent). Built on the official
Gemini starter (rishabkumar7/twilio-cr-gemini-python): FastAPI + Twilio
Conversation Relay WebSocket + Google Gemini (`gemini-3.5-flash-lite`).

## What changed in Phase 1 (2026-12-05)

- `tools.py` — replaced the sample store-hours tool with three crypto tools
  backed by the OKX public market API (no API key):
  - `get_price(symbol)` — last price, 24h change %, 24h high/low (USD).
  - `get_watchlist()` — spoken BTC/ETH/SOL summary.
  - `get_trend(symbol)` — 16-hour trend from 1H candles (direction + % + up-hours).
  - Symbol handling: common names (bitcoin, ethereum, solana, dogecoin,
    ripple, cardano, litecoin), tickers (BTC, ETH, SOL...), or any OKX
    USDT pair. 10-second in-memory cache per instrument, mirroring the
    proven GlanceTrade backend logic.
- `main.py` — new welcome greeting (with "not financial advice" note) and a
  hotline system prompt: numbers only from tools, never invent prices,
  short spoken answers, no buy/sell recommendations. Conversation Relay
  WebSocket flow unchanged. Tools list now `[get_price, get_watchlist, get_trend]`.
- Secrets: `GOOGLE_API_KEY` is read from `.env` only (gitignored). No key
  value exists in the repo.

## Text tests run (live OKX, 2026-12-05 ~01:56 WIB)

- `get_price('Bitcoin')` → "Bitcoin is trading at 49,330 dollars, down 5.1
  percent over the last 24 hours. The 24-hour high is 54,576 dollars and
  the low is 49,157 dollars."
- `get_price('sol')` → Solana 62.52 dollars, down 7.0 percent.
- `get_price('DOGE')` → Dogecoin 0.0541 dollars, down 2.0 percent.
- `get_watchlist()` → BTC 49,330 / ETH 1,543 / SOL 62.52 with 24h changes.
- `get_trend('Ethereum')` → sliding, down 2.9 percent over 16 hours,
  rising in 4 of the last 15 hours.
- Unknown symbol → graceful "could not fetch" message (no invented price).
- Gemini text round-trip via the Muse Gemini connector (surrogate key,
  nothing extracted): model answered in one spoken sentence using only
  the tool numbers.
- `python -m py_compile main.py tools.py` passes.

## How to run locally

1. `cp .env.example .env` and set `GOOGLE_API_KEY` (free tier, Google AI
   Studio) plus `NGROK_URL` (host only, no scheme).
2. `.venv/bin/python main.py` (listens on port 8080).
3. Expose it: `ngrok http 8080`, put the ngrok host into `NGROK_URL`.
4. In the Twilio Console, set the phone number's "A CALL COMES IN" webhook
   to `https://<ngrok-host>/twiml` (HTTP POST).
5. Call the number and ask "What's Bitcoin at?" — test calls short; the
   $25 promo credit covers Twilio usage only, Gemini free tier is separate.

## Phase 2 prep (2026-12-05, local — not deployed yet)

- **Bug found & fixed:** with the venv's fastapi 0.165.1 + opentelemetry-api
  1.46, every HTTP request 500'd (`get_logger()` signature mismatch in
  FastAPI's native telemetry) — Phase 1 only tested tools/Gemini in text,
  never the HTTP endpoints. Fix: `FastAPI(telemetry={tracing/metrics/logs:
  False})` in main.py + pinned versions in requirements.txt
  (fastapi==0.165.1, uvicorn==0.55.0, google-genai==3.7.0,
  python-dotenv==1.2.4, websockets==17.4).
- `NGROK_URL` no longer required: `PUBLIC_HOST` env wins, else NGROK_URL,
  else `/twiml` derives `wss://<Host>/ws` from the request Host header.
  Same deploy works behind ngrok, Render, or any domain.
- Added `GET /health` (host health check + keep-alive ping target).
- Added `render.yaml` (free web service, healthCheckPath /health,
  GOOGLE_API_KEY sync:false) + `Procfile`. `.env.example` updated.
- Local verification 2026-12-05 (dummy GOOGLE_API_KEY, uvicorn on :18080):
  py_compile OK; GET /health → 200 `{"status":"ok",...}`; POST /twiml with
  Host crypto-price-hotline.onrender.com → 200, ConversationRelay
  url="wss://crypto-price-hotline.onrender.com/ws"; WebSocket /ws accepted
  and held after a setup message. Full prompt round-trip still needs the
  real GOOGLE_API_KEY + a real phone call.

## What remains

- Twilio US Local number for judges: DONE 2026-12-05 — **+15103190675**
  (Fremont, CA, Voice/SMS/MMS, $1.15/month from promo balance; balance now
  $23.85; compliance profile Approved). A toll-free +18669548565 also exists
  on the account. Voice webhook wiring still pending.
- A verified-caller test call end-to-end (Conversation Relay needs the
  upgraded account — done).
- Free hosting that stays up through judging (ends 16 Feb 2027); ngrok is
  dev-only. Options to verify: free-tier PaaS with WebSocket support.
- Public repo with open-source license, English description, demo video
  (<3 min, live call in first 10–15 seconds) — submit target 24 Jan 2027.
- Optional: Voice JS SDK test page as a judge fallback.
