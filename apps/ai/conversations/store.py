"""
ConversationStore — conversation memory keyed by session_id.

Strategy:
  - Production: Redis (shared across workers, survives restarts)
  - Dev / Redis unavailable: in-memory dict (single process only)

The store is bounded to MAX_TURNS per session to prevent unbounded token
growth. In production, keys expire after SESSION_TTL_SECONDS so stale
guest sessions clean themselves up automatically.
"""

import json
import logging
from typing import Optional

logger = logging.getLogger(__name__)

MAX_TURNS = 20          # keep last N messages per session
SESSION_TTL_SECONDS = 60 * 60 * 4  # 4-hour auto-expiry for guest sessions


class ConversationStore:
    def __init__(self) -> None:
        self._redis: Optional[object] = None
        self._local: dict[str, list[dict]] = {}
        self._try_connect_redis()

    def _try_connect_redis(self) -> None:
        """Attempt to connect to Redis. Falls back to in-memory silently in dev."""
        try:
            from .config import settings
            import redis.asyncio as aioredis  # type: ignore

            self._redis = aioredis.from_url(
                settings.redis_url,
                encoding="utf-8",
                decode_responses=True,
            )
            logger.info("ConversationStore: Redis backend connected at %s", settings.redis_url)
        except Exception as exc:
            logger.warning(
                "ConversationStore: Redis unavailable (%s). Using in-memory fallback "
                "(single-process only — do NOT use this in production with multiple workers).",
                exc,
            )
            self._redis = None

    # ------------------------------------------------------------------
    # Public API (async-first; in-memory path is sync-wrapped)
    # ------------------------------------------------------------------

    def get(self, session_id: str) -> list[dict]:
        """Return conversation history synchronously (in-memory path)."""
        if self._redis is None:
            return list(self._local.get(session_id, []))
        # Redis path: called from async context via get_async
        return list(self._local.get(session_id, []))

    def append(self, session_id: str, message: dict) -> None:
        """Append message synchronously (in-memory path)."""
        if self._redis is None:
            self._local.setdefault(session_id, []).append(message)
            self._local[session_id] = self._local[session_id][-MAX_TURNS:]
            return
        # Redis path: called from async context via append_async
        self._local.setdefault(session_id, []).append(message)
        self._local[session_id] = self._local[session_id][-MAX_TURNS:]

    async def get_async(self, session_id: str) -> list[dict]:
        """Return conversation history, preferring Redis when available."""
        if self._redis is None:
            return list(self._local.get(session_id, []))
        try:
            raw = await self._redis.get(f"jarvis:conv:{session_id}")  # type: ignore
            if raw:
                return json.loads(raw)[-MAX_TURNS:]
        except Exception as exc:
            logger.warning("Redis get failed for session %s: %s", session_id, exc)
        return list(self._local.get(session_id, []))

    async def append_async(self, session_id: str, message: dict) -> None:
        """Append a message, persisting to Redis when available."""
        if self._redis is None:
            self._local.setdefault(session_id, []).append(message)
            self._local[session_id] = self._local[session_id][-MAX_TURNS:]
            return
        try:
            key = f"jarvis:conv:{session_id}"
            raw = await self._redis.get(key)  # type: ignore
            history: list[dict] = json.loads(raw) if raw else []
            history.append(message)
            history = history[-MAX_TURNS:]
            await self._redis.set(key, json.dumps(history), ex=SESSION_TTL_SECONDS)  # type: ignore
        except Exception as exc:
            logger.warning("Redis append failed for session %s: %s — using in-memory", session_id, exc)
            self._local.setdefault(session_id, []).append(message)
            self._local[session_id] = self._local[session_id][-MAX_TURNS:]
