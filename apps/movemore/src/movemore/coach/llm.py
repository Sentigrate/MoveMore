"""The language-model seam: one JSON-in, JSON-out call per task, with a cost log.

Tests pass a fake :class:`CoachLLM`; the app uses :class:`ClaudeLLM` (``uv sync --extra coach``).
Credentials come from the environment (``ANTHROPIC_API_KEY``) or an ``ant auth login`` profile,
never from the repository.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Literal, Protocol

log = logging.getLogger("imm-movemore.coach")

Task = Literal["review", "tags"]

#: Model per task: diary tagging is simple extraction, the weekly review needs judgement.
MODELS: dict[Task, str] = {"review": "claude-sonnet-5-5", "tags": "claude-haiku-5-5"}


def facts_hash(facts: dict[str, Any], prompt_version: str) -> str:
    """Short digest of the facts, prompt and model; a saved text is fresh while it matches."""
    blob = json.dumps(facts, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(f"{prompt_version}|{MODELS['review']}|{blob}".encode()).hexdigest()[:16]


EFFORT: dict[Task, Literal["low", "medium"]] = {"review": "medium", "tags": "low"}
MAX_TOKENS: dict[Task, int] = {"review": 8000, "tags": 2000}
#: USD per million tokens (input, output, cache read), Claude API list prices October 2026.
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-sonnet-5-5": (2.00, 10.00, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}


class CoachUnavailable(RuntimeError):
    """The model could not be reached or gave no usable answer; the app falls back to rules."""


class CoachLLM(Protocol):
    def json(self, task: Task, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        """Return the model's answer to ``user`` as a dict matching ``schema``."""
        ...


def credentials_present() -> bool:
    """A cheap hint for the settings page; the first call is the real test."""
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    return (Path.home() / ".config" / "anthropic").exists()


class ClaudeLLM:
    def __init__(self, usage_log: Path | None = None, client: Any = None) -> None:
        self._client = client
        self.usage_log = usage_log

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                import anthropic
            except ImportError as exc:
                raise CoachUnavailable("install the coach extra: uv sync --extra coach") from exc
            try:
                self._client = anthropic.Anthropic(timeout=60.0, max_retries=2)
            except Exception as exc:  # missing credentials surface here or on the first call
                raise CoachUnavailable(f"no Claude API credentials: {exc}") from exc
        return self._client

    def json(self, task: Task, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        import anthropic

        client = self._get_client()
        model = MODELS[task]
        request: dict[str, Any] = {
            "model": model,
            "max_tokens": MAX_TOKENS[task],
            # the system prompt is frozen, so repeated calls can reuse it from the prompt cache
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user}],
            "output_config": {
                "effort": EFFORT[task],
                "format": {"type": "json_schema", "schema": schema},
            },
        }
        t0 = time.monotonic()
        try:
            if model.startswith("claude-sonnet-5-5"):
                # if a safety classifier declines, the API retries on a fallback model in-call
                response = client.beta.messages.create(
                    **request, betas=["server-side-fallback-2026-07-01"], fallbacks="default"
                )
            else:
                response = client.messages.create(**request)
        except anthropic.AuthenticationError as exc:
            raise CoachUnavailable("Claude API key missing or invalid") from exc
        except TypeError as exc:
            # the SDK raises this before sending when no key or profile is configured
            if "authentication" not in str(exc).lower():
                raise
            raise CoachUnavailable("no Claude API key: set ANTHROPIC_API_KEY") from exc
        except anthropic.RateLimitError as exc:
            raise CoachUnavailable("Claude API rate limit; try again in a minute") from exc
        except anthropic.APIStatusError as exc:
            raise CoachUnavailable(f"Claude API error {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise CoachUnavailable("cannot reach the Claude API (offline?)") from exc
        self._log_usage(task, response, time.monotonic() - t0)
        if response.stop_reason == "refusal":
            raise CoachUnavailable("the model declined this request")
        if response.stop_reason == "max_tokens":
            raise CoachUnavailable("the answer was cut off")
        text = "".join(b.text for b in response.content if b.type == "text")
        try:
            out = json.loads(text)
        except json.JSONDecodeError as exc:
            raise CoachUnavailable("the model returned malformed JSON") from exc
        if not isinstance(out, dict):
            raise CoachUnavailable("the model returned an unexpected shape")
        return out

    def _log_usage(self, task: Task, response: Any, seconds: float) -> None:
        u = response.usage
        cache_read = getattr(u, "cache_read_input_tokens", 0) or 0
        cache_write = getattr(u, "cache_creation_input_tokens", 0) or 0
        p_in, p_out, p_cache = PRICES.get(response.model, PRICES[MODELS[task]])
        cost = (
            (u.input_tokens + 1.25 * cache_write) * p_in
            + u.output_tokens * p_out
            + cache_read * p_cache
        ) / 1e6
        entry = {
            "t": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "task": task,
            "model": response.model,
            "input_tokens": u.input_tokens,
            "cache_read": cache_read,
            "cache_write": cache_write,
            "output_tokens": u.output_tokens,
            "usd": round(cost, 5),
            "seconds": round(seconds, 1),
        }
        log.info("coach %s: %s", task, entry)
        if self.usage_log is not None:
            self.usage_log.parent.mkdir(parents=True, exist_ok=True)
            with self.usage_log.open("a") as f:
                f.write(json.dumps(entry) + "\n")
