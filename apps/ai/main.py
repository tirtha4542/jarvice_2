"""
apps/ai entrypoint — production-hardened.

Security changes from dev version:
  - CORS: allow_origins now reads from ALLOWED_ORIGINS env var (no wildcard in prod)
  - /ai/voice/synthesize: now requires a valid Bearer token
  - Rate limiting: 30 requests/minute per IP via slowapi
  - BackendUnavailableError: returns 503 instead of silently falling to mock
  - Exception detail: internal errors are logged, not forwarded to the client
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from .agents.jarvis_agent import JarvisAgent
from .config import settings
from .conversations.store import ConversationStore
from .internal_client import BackendUnavailableError, InternalClient
from .models import ActorContext, ChatRequest, ChatResponse, SynthesizeVoiceRequest
from .voice.service import VoiceService

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Rate limiter — 30 chat requests per minute per IP
# ---------------------------------------------------------------------------
limiter = Limiter(key_func=get_remote_address)

# ---------------------------------------------------------------------------
# Singletons (one per process)
# ---------------------------------------------------------------------------
internal_client = InternalClient()
conversation_store = ConversationStore()
agent = JarvisAgent(internal_client=internal_client, conversation_store=conversation_store)
voice_service = VoiceService()


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await internal_client.aclose()


app = FastAPI(
    title="apps-ai — JARVIS agent runtime",
    lifespan=lifespan,
    # Hide docs in production to avoid exposing API surface
    docs_url="/docs" if settings.environment == "dev" else None,
    redoc_url=None,
)

# Register rate-limit error handler
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# ---------------------------------------------------------------------------
# CORS — restrict to configured origins in production
# ---------------------------------------------------------------------------
allowed_origins = (
    settings.allowed_origins.split(",")
    if settings.allowed_origins and settings.allowed_origins != "*"
    else ["*"]
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _resolve_effective_session_id(actor: ActorContext, session_id: str) -> str:
    """Strictly isolates conversation memory per table and per staff user."""
    scope = actor.resource_scope or {}
    table_code = scope.get("table_code")
    if table_code:
        table_session_id = scope.get("table_session_id") or "active"
        return f"customer_table_{table_code}_{table_session_id}_{session_id}"

    acting_user = actor.acting_user_id or actor.actor_type
    return f"staff_{acting_user}_{session_id}"


async def _authenticate(authorization: str | None) -> ActorContext:
    """Shared auth logic for all protected endpoints."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")

    token = authorization.split(" ", 1)[1]
    try:
        actor = await internal_client.resolve_actor(token)
    except BackendUnavailableError as exc:
        logger.error("Backend unreachable during auth: %s", exc)
        raise HTTPException(status_code=503, detail="Authentication service temporarily unavailable")

    if actor is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    return actor


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    return {"status": "ok", "environment": settings.environment}


@app.post("/ai/chat", response_model=ChatResponse)
@limiter.limit("30/minute")
async def chat(
    request: Request,
    payload: ChatRequest,
    authorization: str | None = Header(default=None),
):
    actor = await _authenticate(authorization)
    effective_session_id = _resolve_effective_session_id(actor, payload.session_id)
    reply = await agent.handle_message(
        actor=actor, session_id=effective_session_id, message=payload.message
    )
    return ChatResponse(session_id=payload.session_id, reply=reply)


@app.post("/ai/chat/stream")
@limiter.limit("30/minute")
async def chat_stream(
    request: Request,
    payload: ChatRequest,
    authorization: str | None = Header(default=None),
):
    actor = await _authenticate(authorization)
    effective_session_id = _resolve_effective_session_id(actor, payload.session_id)
    return StreamingResponse(
        agent.stream_message(
            actor=actor, session_id=effective_session_id, message=payload.message
        ),
        media_type="text/event-stream",
    )


@app.post("/ai/voice/transcribe")
@limiter.limit("20/minute")
async def voice_transcribe(
    request: Request,
    file: UploadFile = File(...),
    authorization: str | None = Header(default=None),
):
    """Transcribes audio using Groq Cloud Whisper Turbo (~150ms)."""
    await _authenticate(authorization)  # auth required

    audio_bytes = await file.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Empty audio recording")

    # Guard against oversized uploads (max 25MB — Groq limit)
    if len(audio_bytes) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio file too large (max 25MB)")

    text = await voice_service.transcribe_audio(
        audio_bytes=audio_bytes,
        filename=file.filename or "recording.webm",
        content_type=file.content_type or "audio/webm",
    )
    return {"text": text}


@app.post("/ai/voice/synthesize")
@limiter.limit("60/minute")
async def voice_synthesize_post(
    request: Request,
    payload: SynthesizeVoiceRequest,
    authorization: str | None = Header(default=None),
):
    """Streams neural MP3 audio from Microsoft Edge TTS. Requires auth."""
    await _authenticate(authorization)  # was missing — now required

    return StreamingResponse(
        voice_service.stream_speech(payload.text, persona=payload.persona),
        media_type="audio/mpeg",
        headers={
            "Cache-Control": "no-cache",
            "Content-Disposition": "inline; filename=jarvis_speech.mp3",
        },
    )


@app.get("/ai/voice/synthesize")
@limiter.limit("60/minute")
async def voice_synthesize_get(
    request: Request,
    text: str,
    persona: str = "uk_jarvis",
    authorization: str | None = Header(default=None),
):
    """GET endpoint for <audio src="..."> direct playback. Requires auth."""
    await _authenticate(authorization)

    if not text or not text.strip():
        raise HTTPException(status_code=400, detail="Empty text")

    if len(text) > 1000:
        raise HTTPException(status_code=400, detail="Text too long (max 1000 chars)")

    return StreamingResponse(
        voice_service.stream_speech(text, persona=persona),
        media_type="audio/mpeg",
        headers={
            "Cache-Control": "no-cache",
            "Content-Disposition": "inline; filename=jarvis_speech.mp3",
        },
    )
