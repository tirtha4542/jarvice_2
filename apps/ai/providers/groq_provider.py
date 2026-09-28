import json
import logging
from groq import AsyncGroq, RateLimitError
from ..config import settings
from .base import ModelProvider, ProviderResponse, ToolCall

logger = logging.getLogger(__name__)

FALLBACK_MODELS = [
    settings.groq_model,
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
]

class GroqProvider(ModelProvider):
    def __init__(self) -> None:
        self._client = AsyncGroq(api_key=settings.groq_api_key)
        self._model = settings.groq_model

    async def generate(self, messages: list[dict], tools: list[dict]) -> ProviderResponse:
        kwargs = {}
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        models_to_try = [self._model] + [m for m in FALLBACK_MODELS if m != self._model]
        last_exc = None

        for model_name in models_to_try:
            try:
                resp = await self._client.chat.completions.create(
                    model=model_name,
                    messages=messages,
                    **kwargs,
                )
                choice = resp.choices[0].message

                tool_calls: list[ToolCall] | None = None
                if getattr(choice, "tool_calls", None):
                    tool_calls = [
                        {
                            "id": tc.id,
                            "name": tc.function.name,
                            "arguments": json.loads(tc.function.arguments or "{}"),
                        }
                        for tc in choice.tool_calls
                    ]

                return {"role": "assistant", "content": choice.content, "tool_calls": tool_calls}
            except RateLimitError as exc:
                logger.warning("Groq model %s hit RateLimitError: %s. Trying fallback model...", model_name, exc)
                last_exc = exc
                continue

        if last_exc:
            raise last_exc
        raise RuntimeError("No Groq models available")

    async def stream_generate(self, messages: list[dict]):
        models_to_try = [self._model] + [m for m in FALLBACK_MODELS if m != self._model]
        last_exc = None

        for model_name in models_to_try:
            try:
                stream = await self._client.chat.completions.create(
                    model=model_name,
                    messages=messages,
                    stream=True,
                )
                async for chunk in stream:
                    content = chunk.choices[0].delta.content or ""
                    if content:
                        yield content
                return
            except RateLimitError as exc:
                logger.warning("Groq stream model %s hit RateLimitError: %s. Trying fallback...", model_name, exc)
                last_exc = exc
                continue

        if last_exc:
            raise last_exc
