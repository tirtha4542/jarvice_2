"""
apps/ai entrypoint.
"""

from contextlib import asynccontextmanager
from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from .agents.jarvis_agent import JarvisAgent
from .conversations.store import ConversationStore
from .internal_client import InternalClient
from .models import ActorContext, ChatRequest, ChatResponse, SynthesizeVoiceRequest
from .voice.service import VoiceService

internal_client = InternalClient()
conversation_store = ConversationStore()
agent = JarvisAgent(internal_client=internal_client, conversation_store=conversation_store)
voice_service = VoiceService()



@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await internal_client.aclose()


app = FastAPI(title="apps-ai — JARVIS agent runtime", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _resolve_effective_session_id(actor: ActorContext, session_id: str) -> str:
    """Strictly isolates conversation memory per table and per staff user so no table ever sees another table's chat."""
    scope = actor.resource_scope or {}
    table_code = scope.get("table_code")
    if table_code:
        table_session_id = scope.get("table_session_id") or "active"
        return f"customer_table_{table_code}_{table_session_id}_{session_id}"
    
    # Staff / employee sessions
    acting_user = actor.acting_user_id or actor.actor_type
    return f"staff_{acting_user}_{session_id}"


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/ai/chat", response_model=ChatResponse)
async def chat(payload: ChatRequest, authorization: str | None = Header(default=None)):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")

    token = authorization.split(" ", 1)[1]
    actor = await internal_client.resolve_actor(token)
    if actor is None:
        raise HTTPException(status_code=401, detail="Could not resolve actor from token")

    effective_session_id = _resolve_effective_session_id(actor, payload.session_id)
    reply = await agent.handle_message(actor=actor, session_id=effective_session_id, message=payload.message)
    return ChatResponse(session_id=payload.session_id, reply=reply)


@app.post("/ai/chat/stream")
async def chat_stream(payload: ChatRequest, authorization: str | None = Header(default=None)):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")

    token = authorization.split(" ", 1)[1]
    actor = await internal_client.resolve_actor(token)
    if actor is None:
        raise HTTPException(status_code=401, detail="Could not resolve actor from token")

    effective_session_id = _resolve_effective_session_id(actor, payload.session_id)
    return StreamingResponse(
        agent.stream_message(actor=actor, session_id=effective_session_id, message=payload.message),
        media_type="text/event-stream",
    )


@app.post("/ai/voice/transcribe")
async def voice_transcribe(
    file: UploadFile = File(...),
    authorization: str | None = Header(default=None),
):
    """
    Transcribes audio recording using Groq Cloud Whisper Turbo in ~150ms.
    Zero server CPU burden (processed on Groq LPUs).
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")

    token = authorization.split(" ", 1)[1]
    actor = await internal_client.resolve_actor(token)
    if actor is None:
        raise HTTPException(status_code=401, detail="Could not resolve actor from token")

    audio_bytes = await file.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Empty audio recording")

    text = await voice_service.transcribe_audio(
        audio_bytes=audio_bytes,
        filename=file.filename or "recording.webm",
        content_type=file.content_type or "audio/webm",
    )
    return {"text": text}


@app.post("/ai/voice/synthesize")
async def voice_synthesize_post(payload: SynthesizeVoiceRequest):
    """
    Streams studio-quality neural MP3 audio from Microsoft Edge Neural Cloud.
    Zero server CPU burden (processed on Microsoft Edge CDN).
    """
    if not payload.text or not payload.text.strip():
        raise HTTPException(status_code=400, detail="Empty text")

    return StreamingResponse(
        voice_service.stream_speech(payload.text, persona=payload.persona),
        media_type="audio/mpeg",
        headers={
            "Cache-Control": "no-cache",
            "Content-Disposition": "inline; filename=jarvis_speech.mp3",
        },
    )


@app.get("/ai/voice/synthesize")
async def voice_synthesize_get(text: str, persona: str = "uk_jarvis"):
    """
    GET endpoint allowing direct <audio src="..."> element playback.
    """
    if not text or not text.strip():
        raise HTTPException(status_code=400, detail="Empty text")

    return StreamingResponse(
        voice_service.stream_speech(text, persona=persona),
        media_type="audio/mpeg",
        headers={
            "Cache-Control": "no-cache",
            "Content-Disposition": "inline; filename=jarvis_speech.mp3",
        },
    )

