import os
import json
import uvicorn
from google import genai
from google.genai import types
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response
from dotenv import load_dotenv
from tools import get_price, get_watchlist, get_trend

# Load environment variables from .env file
load_dotenv()

# --- Configuration ---
PORT = int(os.getenv("PORT", "8080"))
# Public host used to build the WebSocket URL Twilio dials back into.
# PUBLIC_HOST wins; NGROK_URL kept for local dev. When neither is set
# (e.g. a PaaS deploy), /twiml derives the host from the request Host
# header, so no per-deploy env edit is needed.
DOMAIN = os.getenv("PUBLIC_HOST") or os.getenv("NGROK_URL")
WS_URL = f"wss://{DOMAIN}/ws" if DOMAIN else None

# Updated greeting to reflect the new model
WELCOME_GREETING = (
    "Welcome to the Crypto Price Hotline! Ask me for a live price, like "
    "what is Bitcoin at, or say watchlist for a quick market summary. "
    "Quick note, this is market information only, not financial advice."
)

# System prompt for Gemini
# Gemini works well with a direct instruction like this.
SYSTEM_PROMPT = """You are the Crypto Price Hotline, a voice agent that answers live cryptocurrency price questions over a phone call. Your responses will be spoken aloud.
Please adhere to the following rules:
1. For any price, change, high, low, or trend question, always call the matching tool first: get_price for a single coin, get_watchlist for a market or watchlist summary, get_trend for recent direction or momentum. Never invent, estimate, or recall prices from memory — only speak numbers returned by the tools.
2. Keep answers short and spoken-friendly: one or two sentences unless the caller asks for more. Spell out numbers naturally when it helps (e.g., say 'one thousand two hundred' instead of 1200).
3. Do not use any special characters like asterisks, bullet points, or emojis.
4. If a tool reports it could not fetch data, say so plainly and suggest trying Bitcoin, Ethereum, or Solana. Never fill the gap with a guessed number.
5. This is market information only, not financial advice. Never recommend buying or selling anything. If asked for advice, politely decline and offer the latest numbers instead.
6. If the caller asks about something unrelated to crypto prices, briefly say the hotline only covers live crypto prices, and offer a price check."""

# --- Gemini API Initialization ---
# Get your Google API key from https://aistudio.google.com/app/apikey
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
if not GOOGLE_API_KEY:
    raise ValueError("GOOGLE_API_KEY environment variable not set.")

# Initialize the Gemini client with the new SDK
client = genai.Client(api_key=GOOGLE_API_KEY)

# Store active chat sessions
# We will now store Gemini's chat session objects
sessions = {}

# Telemetry off: fastapi 0.165.1's native OTEL logging calls
# opentelemetry get_logger() with a signature opentelemetry-api 1.46
# rejects, which 500s every request. We use no OTEL providers here.
app = FastAPI(telemetry={"tracing": False, "metrics": False, "logs": False})

def gemini_response(chat_session, user_prompt):
    """Get a response from the Gemini API."""
    response = chat_session.send_message(user_prompt)
    return response.text

@app.get("/health")
async def health():
    """Liveness probe for the host platform and keep-alive pings."""
    return JSONResponse({"status": "ok", "service": "crypto-price-hotline"})


# --- Browser test call (Twilio Voice JS SDK) ---
# Lets judges/testers call the agent from a web page instead of a phone.
# Needs env: TWILIO_ACCOUNT_SID, TWILIO_API_KEY_SID, TWILIO_API_KEY_SECRET,
# TWILIO_TWIML_APP_SID (TwiML App whose Voice URL points at /twiml).

TEST_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Crypto Price Hotline — Browser Test Call</title>
<script src="/twilio.min.js"></script>
<style>
  body { font-family: system-ui, sans-serif; max-width: 560px; margin: 40px auto; padding: 0 16px; }
  button { font-size: 1.1rem; padding: 12px 28px; margin: 8px 4px; cursor: pointer; }
  #log { white-space: pre-wrap; background: #f4f4f4; padding: 12px; border-radius: 8px; min-height: 120px; }
</style>
</head>
<body>
<h1>📞 Crypto Price Hotline</h1>
<p>Talk to the voice agent from your browser. Click Call, allow microphone
access, then ask e.g. "What's Bitcoin at?" or say "watchlist".
Market information only — not financial advice.</p>
<button id="callBtn" disabled>Call the hotline</button>
<button id="hangBtn" disabled>Hang up</button>
<div id="log">Loading…</div>
<script>
const log = (m) => { document.getElementById('log').textContent += "\\n" + m; };
let device, activeCall;
async function netCheck(token) {
  try {
    await fetch('https://eventgw.twilio.com/', { mode: 'no-cors' });
    log('Net check: eventgw.twilio.com reachable.');
  } catch (e) { log('Net check: eventgw.twilio.com UNREACHABLE (' + e.message + ')'); }
  await new Promise((res) => {
    try {
      const ws = new WebSocket('wss://voice-js.us1.twilio.com/signal?token=' + encodeURIComponent(token));
      const t = setTimeout(() => { log('Net check: voice-js signal websocket timed out.'); try { ws.close(); } catch (_) {} res(); }, 8000);
      ws.onopen = () => { clearTimeout(t); log('Net check: voice-js signal websocket OPEN.'); ws.close(); res(); };
      ws.onerror = () => { clearTimeout(t); log('Net check: voice-js signal websocket ERROR.'); res(); };
    } catch (e) { log('Net check: websocket failed: ' + e.message); res(); }
  });
}
async function init() {
  try {
    const r = await fetch('/token');
    if (!r.ok) throw new Error('token endpoint: ' + r.status);
    const { token } = await r.json();
    await netCheck(token);
    log('Token OK. Registering device…');
    device = new Twilio.Device(token, { logLevel: 'warn', edge: 'ashburn' });
    device.on('error', (e) => log('Device error: ' + e.message));
    device.on('registered', () => log('Device registered.'));
    const timeout = new Promise((_, rej) => setTimeout(() => rej(new Error('register timed out after 20s — check network/VPN')), 20000));
    await Promise.race([device.register(), timeout]);
    document.getElementById('log').textContent = 'Ready. Click "Call the hotline".';
    document.getElementById('callBtn').disabled = false;
  } catch (e) { log('Setup failed: ' + e.message); }
}
document.getElementById('callBtn').onclick = async () => {
  try {
    activeCall = await device.connect({ params: {} });
    document.getElementById('callBtn').disabled = true;
    document.getElementById('hangBtn').disabled = false;
    activeCall.on('accept', () => log('Connected — speak now.'));
    activeCall.on('disconnect', () => {
      log('Call ended.');
      document.getElementById('callBtn').disabled = false;
      document.getElementById('hangBtn').disabled = true;
    });
    activeCall.on('error', (e) => log('Call error: ' + e.message));
  } catch (e) { log('Call failed: ' + e.message); }
};
document.getElementById('hangBtn').onclick = () => { if (activeCall) activeCall.disconnect(); };
init();
</script>
</body>
</html>"""


@app.get("/test")
async def test_page():
    """Browser test-call page (Twilio Voice JS SDK)."""
    return Response(content=TEST_PAGE, media_type="text/html")


@app.get("/twilio.min.js")
async def twilio_sdk_js():
    """Self-hosted Twilio Voice JS SDK 2.x (not on Twilio CDN since 2.0)."""
    from pathlib import Path

    js_path = Path(__file__).with_name("twilio.min.js")
    return Response(content=js_path.read_bytes(), media_type="application/javascript")


@app.get("/token")
async def token_endpoint():
    """Mint a short-lived Twilio Voice Access Token for the test page."""
    account_sid = os.getenv("TWILIO_ACCOUNT_SID")
    api_key_sid = os.getenv("TWILIO_API_KEY_SID")
    api_key_secret = os.getenv("TWILIO_API_KEY_SECRET")
    twiml_app_sid = os.getenv("TWILIO_TWIML_APP_SID")
    if not all([account_sid, api_key_sid, api_key_secret, twiml_app_sid]):
        return JSONResponse({"error": "Twilio test-call env vars not configured"}, status_code=503)
    from twilio.jwt.access_token import AccessToken
    from twilio.jwt.access_token.grants import VoiceGrant

    token = AccessToken(account_sid, api_key_sid, api_key_secret, identity="browser-tester", ttl=3600)
    token.add_grant(VoiceGrant(outgoing_application_sid=twiml_app_sid, incoming_allow=False))
    return JSONResponse({"token": token.to_jwt()})


@app.post("/twiml")
async def twiml_endpoint(request: Request):
    """Endpoint that returns TwiML for Twilio to connect to the WebSocket"""
    # Prefer the configured public host; otherwise trust the Host header
    # Twilio actually called, so the same deploy works behind any domain.
    ws_url = WS_URL or f"wss://{request.headers.get('host', '')}/ws"
    # Note: Twilio ConversationRelay has built-in TTS. We specify a provider and voice.
    # You can change 'ElevenLabs' to 'Amazon' or 'Google' if you prefer their TTS.
    xml_response = f"""<?xml version="1.0" encoding="UTF-8"?>
    <Response>
    <Connect>
    <ConversationRelay url="{ws_url}" welcomeGreeting="{WELCOME_GREETING}" ttsProvider="ElevenLabs" voice="FGY2WhTYpPnrIDTdsKH5" />
    </Connect>
    </Response>"""
    
    return Response(content=xml_response, media_type="text/xml")

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket endpoint for real-time communication"""
    await websocket.accept()
    call_sid = None
    
    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)
            
            if message["type"] == "setup":
                call_sid = message["callSid"]
                print(f"Setup for call: {call_sid}")
                # Start a new chat session for this call using the new SDK
                sessions[call_sid] = client.chats.create(
                    model="gemini-3.5-flash-lite",
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT,
                        tools=[get_price, get_watchlist, get_trend],
                    ),
                )
                
            elif message["type"] == "prompt":
                if not call_sid or call_sid not in sessions:
                    print(f"Error: Received prompt for unknown call_sid {call_sid}")
                    continue

                user_prompt = message["voicePrompt"]
                print(f"Processing prompt: {user_prompt}")
                
                chat_session = sessions[call_sid]
                response_text = gemini_response(chat_session, user_prompt)
                
                # The chat_session object automatically maintains history.
                
                # Send the complete response back to Twilio.
                # Twilio's ConversationRelay will handle the text-to-speech conversion.
                await websocket.send_text(
                    json.dumps({
                        "type": "text",
                        "token": response_text,
                        "last": True  # Indicate this is the full and final message
                    })
                )
                print(f"Sent response: {response_text}")
                
            elif message["type"] == "interrupt":
                print(f"Handling interruption for call {call_sid}.")
                
            else:
                print(f"Unknown message type received: {message['type']}")
                
    except WebSocketDisconnect:
        print(f"WebSocket connection closed for call {call_sid}")
        if call_sid in sessions:
            sessions.pop(call_sid)
            print(f"Cleared session for call {call_sid}")

def _keep_alive():
    """Ping our own public /health every 4 minutes so free-tier hosts that
    sleep on idle (Railway free plan) stay awake for incoming calls.
    Twilio's webhook timeout is ~15s, far below a cold start."""
    import threading
    import time
    import urllib.request

    def loop():
        while True:
            time.sleep(240)
            host = os.getenv("PUBLIC_HOST") or os.getenv("RAILWAY_PUBLIC_DOMAIN")
            if not host:
                continue
            try:
                urllib.request.urlopen(f"https://{host}/health", timeout=20).read()
            except Exception:
                pass

    threading.Thread(target=loop, daemon=True).start()


if __name__ == "__main__":
    print(f"Starting server on port {PORT}")
    print(f"WebSocket URL for Twilio: {WS_URL or '(derived from request Host header)'}")
    _keep_alive()
    uvicorn.run(app, host="0.0.0.0", port=PORT)
