import asyncio
import hashlib
import hmac
import os
import re
import secrets
import sys
import time
import uuid
from collections import defaultdict
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

import uvicorn
from dotenv import load_dotenv
from loguru import logger
from fastapi import FastAPI, Request, WebSocket, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware

# ── Structured logging for GKE Cloud Logging ────────────────────────────────
logger.remove()
_is_production = bool(os.environ.get("K_SERVICE") or os.environ.get("PRODUCTION"))
if _is_production:
    logger.add(sys.stderr, serialize=True, level="INFO")
else:
    logger.add(sys.stderr, level="DEBUG")

load_dotenv(override=True)

from agent_live import run_agent_live
from db import close_db, check_health, get_customers_list, get_customer_profile
from cache import get_session_store

# ── Auth ─────────────────────────────────────────────────────────────────────
AUTH_USERNAME = os.getenv("AUTH_USERNAME", "" if _is_production else "bees")
AUTH_PASSWORD = os.getenv("AUTH_PASSWORD", "" if _is_production else "brain")
if _is_production and (not AUTH_USERNAME or not AUTH_PASSWORD):
    raise RuntimeError("AUTH_USERNAME and AUTH_PASSWORD environment variables are required in production")
SESSION_SECRET = os.getenv("SESSION_SECRET", secrets.token_hex(32))
_session_store = get_session_store()
AUTH_SESSION_TTL = 86400  # 24 hours

# ── Login rate limiting ──────────────────────────────────────────────────────
_login_attempts: Dict[str, list] = defaultdict(list)  # ip → [timestamps] (fallback)
LOGIN_RATE_WINDOW = 300  # 5 minutes
LOGIN_MAX_ATTEMPTS = 10


async def _check_rate_limit(ip: str) -> bool:
    """Return True if the IP is within rate limits."""
    from cache import ValkeySessionStore, _valkey_available, VALKEY_HOST
    if _valkey_available and VALKEY_HOST and isinstance(_session_store, ValkeySessionStore):
        try:
            key = f"fc:ratelimit:{ip}"
            count = await _session_store._client.incr(key)
            if count == 1:
                await _session_store._client.expire(key, LOGIN_RATE_WINDOW)
            return count <= LOGIN_MAX_ATTEMPTS
        except Exception:
            pass  # fall through to in-memory
    now = time.monotonic()
    _login_attempts[ip] = [t for t in _login_attempts[ip] if now - t < LOGIN_RATE_WINDOW]
    return len(_login_attempts[ip]) < LOGIN_MAX_ATTEMPTS


# ── Input validation ─────────────────────────────────────────────────────────
_ALLOWED_MODELS = {
    "gemini-3.1-flash-live-preview",
    "gemini-2.5-flash-native-audio-latest",
}
_ALLOWED_VOICES = {
    "Achernar", "Achird", "Algenib", "Algieba", "Alnilam", "Aoede", "Autonoe",
    "Callirrhoe", "Charon", "Despina", "Enceladus", "Erinome", "Fenrir", "Gacrux",
    "Iapetus", "Kore", "Laomedeia", "Leda", "Orus", "Pulcherrima", "Puck",
    "Rasalgethi", "Sadachbia", "Sadaltager", "Schedar", "Sulafat", "Umbriel",
    "Vindemiatrix", "Zephyr", "Zubenelgenubi", "Custom-Male", "Custom-Female",
}
_ALLOWED_LANGUAGES = {
    "en-IN", "en-GB", "en-US", "bn-IN", "gu-IN", "hi-IN",
    "kn-IN", "ml-IN", "mr-IN", "ta-IN", "te-IN",
}


def _check_origin(request: Request) -> bool:
    """Verify Origin header matches expected host for CSRF protection."""
    if not _is_production:
        return True
    origin = request.headers.get("origin")
    if not origin:
        return True  # Non-browser clients don't send Origin
    origin_host = origin.split("//", 1)[-1].rstrip("/")
    host = request.headers.get("host", "")
    return origin_host == host


async def _record_login_attempt(ip: str) -> None:
    """Record a login attempt. Valkey version auto-records via _check_rate_limit."""
    from cache import ValkeySessionStore, _valkey_available, VALKEY_HOST
    if _valkey_available and VALKEY_HOST and isinstance(_session_store, ValkeySessionStore):
        return  # already tracked by _check_rate_limit's INCR
    _login_attempts[ip].append(time.monotonic())


def _create_session_token(username: str) -> str:
    """Create an HMAC-signed session token."""
    nonce = secrets.token_hex(16)
    payload = f"{username}:{nonce}"
    sig = hmac.new(SESSION_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


async def _verify_session_token(token: str) -> bool:
    """Verify that a session token is valid and not expired."""
    if not token:
        return False
    parts = token.rsplit(":", 1)
    if len(parts) != 2:
        return False
    payload, sig = parts
    expected = hmac.new(SESSION_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    return await _session_store.verify(token)


def _get_session_token(request_or_websocket) -> Optional[str]:
    """Extract session token from cookie or query param (for WebSocket clients)."""
    if hasattr(request_or_websocket, 'cookies'):
        token = request_or_websocket.cookies.get("session")
        if token:
            return token
    if hasattr(request_or_websocket, 'query_params'):
        token = request_or_websocket.query_params.get("token")
        if token:
            return token
    return None


# ── Active session tracking for graceful shutdown ────────────────────────────
_active_sessions: set = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    if _active_sessions:
        logger.info(f"Shutdown: waiting for {len(_active_sessions)} active session(s) to drain (max 10s)...")
        for _ in range(20):
            if not _active_sessions:
                break
            await asyncio.sleep(0.5)
        if _active_sessions:
            logger.warning(f"Shutdown: {len(_active_sessions)} session(s) still active, proceeding with shutdown")
    await close_db()

app = FastAPI(lifespan=lifespan)

_cors_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins or (["*"] if not _is_production else []),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class RequestIDMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("X-Request-ID", uuid.uuid4().hex[:12])
        start = time.monotonic()
        with logger.contextualize(request_id=request_id):
            response = await call_next(request)
            duration_ms = (time.monotonic() - start) * 1000
            response.headers["X-Request-ID"] = request_id
            response.headers["X-Response-Time"] = f"{duration_ms:.1f}ms"
            logger.debug(f"{request.method} {request.url.path} → {response.status_code} ({duration_ms:.0f}ms)")
            return response

app.add_middleware(RequestIDMiddleware)


if _is_production:
    class HTTPSRedirectMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):
            proto = request.headers.get("x-forwarded-proto", request.url.scheme)
            if proto == "http" and request.url.path != "/health":
                url = request.url.replace(scheme="https")
                return RedirectResponse(url=str(url), status_code=301)
            return await call_next(request)

    app.add_middleware(HTTPSRedirectMiddleware)


@app.get("/health")
async def health_check():
    db_ok = await check_health()
    status = "healthy" if db_ok else "degraded"
    return {
        "status": status,
        "db": db_ok,
        "active_sessions": len(_active_sessions),
    }


@app.post("/login")
async def login(request: Request):
    """Authenticate user and set session cookie."""
    if not _check_origin(request):
        raise HTTPException(status_code=403, detail="Invalid origin")

    client_ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "unknown").split(",")[0].strip()

    if not await _check_rate_limit(client_ip):
        logger.warning(f"Rate limited login from {client_ip}")
        raise HTTPException(status_code=429, detail="Too many login attempts. Try again later.")

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid request body")

    username = body.get("username", "")
    password = body.get("password", "")

    await _record_login_attempt(client_ip)

    username_ok = hmac.compare_digest(username.encode(), AUTH_USERNAME.encode())
    password_ok = hmac.compare_digest(password.encode(), AUTH_PASSWORD.encode())

    if username_ok and password_ok:
        token = _create_session_token(username)
        await _session_store.create(token)

        response = JSONResponse({"success": True})
        response.set_cookie(
            key="session",
            value=token,
            httponly=True,
            samesite="strict",
            secure=_is_production,
            max_age=AUTH_SESSION_TTL,
        )
        logger.info(f"User '{username}' logged in")
        return response

    logger.warning(f"Failed login attempt for user '{username}' from {client_ip}")
    raise HTTPException(status_code=401, detail="Invalid username or password")


@app.get("/api/v1/customers")
async def list_customers(request: Request, q: str = ""):
    """Search customers for the selection UI. Requires auth."""
    token = _get_session_token(request)
    if not await _verify_session_token(token):
        raise HTTPException(status_code=401, detail="Unauthorized")
    customers = await get_customers_list(search=q.strip(), limit=30)
    return {"customers": customers}


@app.get("/api/v1/customers/{email}/profile")
async def customer_profile(email: str, request: Request):
    """Get full customer profile with order history. Requires auth."""
    token = _get_session_token(request)
    if not await _verify_session_token(token):
        raise HTTPException(status_code=401, detail="Unauthorized")
    profile = await get_customer_profile(email)
    if not profile:
        raise HTTPException(status_code=404, detail="Customer not found")
    return {"profile": profile}


@app.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    model: str = "gemini-3.1-flash-live-preview",
    voice: Optional[str] = "Puck",
    language: str = "en-IN",
    customer_email: Optional[str] = None,
):
    # Auth check before accepting
    token = _get_session_token(websocket)
    if not await _verify_session_token(token):
        await websocket.close(code=4401, reason="Unauthorized")
        return

    # Input validation
    if model not in _ALLOWED_MODELS:
        await websocket.close(code=4400, reason=f"Invalid model: {model}")
        return
    if voice and voice not in _ALLOWED_VOICES:
        await websocket.close(code=4400, reason=f"Invalid voice: {voice}")
        return
    if language not in _ALLOWED_LANGUAGES:
        await websocket.close(code=4400, reason=f"Invalid language: {language}")
        return

    await websocket.accept()

    session_id = uuid.uuid4().hex[:8]
    _active_sessions.add(session_id)

    with logger.contextualize(session_id=session_id):
        logger.info(f"WebSocket connection accepted (model={model})")
        try:
            await run_agent_live(
                websocket,
                model=model,
                voice=voice,
                language=language,
                customer_email=customer_email,
            )
        except Exception as e:
            logger.exception(f"Exception in run_bot: {e}")
            try:
                await websocket.close(code=1011, reason="Internal server error")
            except Exception:
                pass
        finally:
            _active_sessions.discard(session_id)
            logger.info("WebSocket session ended")


@app.post("/connect")
async def bot_connect(request: Request) -> Dict[Any, Any]:
    token = _get_session_token(request)
    if not await _verify_session_token(token):
        raise HTTPException(status_code=401, detail="Unauthorized")

    query_params = request.url.query

    if _is_production:
        ws_url = f"wss://{request.url.hostname}/ws?{query_params}"
    else:
        ws_url = f"ws://{request.url.hostname}:7860/ws?{query_params}"

    logger.info(f"Generated WS URL for client: {ws_url}")
    return {"ws_url": ws_url}


# Mount the static files directory
if os.path.exists("client/dist"):
    app.mount("/assets", StaticFiles(directory="client/dist/assets"), name="assets")

    @app.get("/{catch_all:path}")
    async def read_index(catch_all: str):
        return FileResponse('client/dist/index.html')

async def main():
    port = int(os.environ.get("PORT", 7860))
    ssl_keyfile = "/app/ssl/key.pem"
    ssl_certfile = "/app/ssl/cert.pem"
    use_ssl = (
        _is_production
        and os.path.exists(ssl_keyfile)
        and os.path.exists(ssl_certfile)
    )
    config = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=port,
        ws_ping_interval=20,
        ws_ping_timeout=20,
        ssl_keyfile=ssl_keyfile if use_ssl else None,
        ssl_certfile=ssl_certfile if use_ssl else None,
    )
    server = uvicorn.Server(config)
    await server.serve()


if __name__ == "__main__":
    asyncio.run(main())
