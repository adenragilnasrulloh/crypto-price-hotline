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
