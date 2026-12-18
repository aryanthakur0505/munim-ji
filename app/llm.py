"""Model backends: the ONLY place that knows which LLM provider we use.

Both backends offer the same four methods, so the agent loop in agent.py
doesn't care whether Claude or Gemini is answering:

    add_user_text(history, text)        put what the shopkeeper said into history
    step(history) -> Step               call the model once, append its reply to history
    add_tool_results(history, results)  put our tool outputs back into history
    add_assistant_text(history, text)   record a reply we spoke without asking the model

`history` is a plain list kept in the Session; its items are in the provider's own
format (Anthropic message dicts or Gemini Content objects). We always append the
model's reply exactly as received; both providers need that for their hidden
"thinking" data to stay valid.

Pick the provider with LLM_PROVIDER=gemini (free tier) or LLM_PROVIDER=claude in .env.
"""

import os
import time
import uuid
from dataclasses import dataclass, field


class ProviderAuthError(Exception):
    """API key missing or wrong: the shopkeeper can't fix this, the developer must."""


class ProviderTemporaryError(Exception):
    """Network, rate limit or server trouble: worth simply trying again."""


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class ToolResult:
    id: str
    name: str
    content: str
    is_error: bool


@dataclass
class Step:
    tool_calls: list[ToolCall] = field(default_factory=list)
    text: str = ""
    refused: bool = False   # provider's safety filter blocked the reply
    failed: bool = False    # model produced something unusable (e.g. a broken tool call)


# ---------------------------------------------------------------- Claude

class ClaudeBackend:
    name = "claude"

    def __init__(self, client=None, model: str | None = None, effort: str | None = None):
        import anthropic

        self._anthropic = anthropic
        self.client = client or anthropic.Anthropic()
        self.model = model or os.getenv("KIRANA_MODEL", "claude-opus-5-5")
        # Voice needs speed more than deep reasoning: low effort keeps each turn quick.
        self.effort = effort or os.getenv("KIRANA_EFFORT", "low")

    def add_user_text(self, history: list, text: str) -> None:
        history.append({"role": "user", "content": text})

    def step(self, history: list, system: str, tools: list[dict]) -> Step:
        a = self._anthropic
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=system,
                tools=tools,
                messages=history,
                output_config={"effort": self.effort},
                cache_control={"type": "ephemeral"},  # reuse the cached system prompt + tools each turn
                # If a safety classifier wrongly declines a turn, the API retries it on a fallback model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except a.AuthenticationError as e:
            raise ProviderAuthError("Claude API key is wrong. Check ANTHROPIC_API_KEY in .env.") from e
        except TypeError as e:
            # The SDK raises TypeError (not an API error) when no key is configured at all.
            if "authentication" in str(e):
                raise ProviderAuthError("No Claude API key found. Put ANTHROPIC_API_KEY in .env and restart.") from e
            raise
        except (a.APIConnectionError, a.RateLimitError, a.APIStatusError) as e:
            raise ProviderTemporaryError(repr(e)) from e

        history.append({"role": "assistant", "content": response.content})
        if response.stop_reason == "refusal":
            return Step(refused=True)
        return Step(
            tool_calls=[ToolCall(b.id, b.name, dict(b.input)) for b in response.content if b.type == "tool_use"],
            text=" ".join(b.text for b in response.content if b.type == "text").strip(),
        )

    def add_assistant_text(self, history: list, text: str) -> None:
        history.append({"role": "assistant", "content": text})

    def add_tool_results(self, history: list, results: list[ToolResult]) -> None:
        history.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": r.id, "content": r.content, "is_error": r.is_error}
            for r in results
        ]})


# ---------------------------------------------------------------- Gemini

class GeminiBackend:
    name = "gemini"

    def __init__(self, client=None, model: str | None = None, thinking: str | None = None):
        from google import genai
        from google.genai import errors, types

        self.types, self.errors = types, errors
        real_client = client is None  # tests pass a fake client and set their own model chain
        if client is None:
            key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
            if not key or key.startswith("your-"):
                raise ProviderAuthError("No Gemini API key found. Put GEMINI_API_KEY in .env and restart.")
            # Found in testing: on the free tier a busy model can HANG (43s once) instead of
            # failing, which skipped the fallback. Cap each request so a slow model is skipped.
            # Google rejects deadlines under 10s ("Minimum allowed deadline is 10s"), so clamp.
            timeout_ms = int(max(10.0, float(os.getenv("GEMINI_TIMEOUT_S", "10"))) * 1000)
            client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=timeout_ms))
        self.client = client
        # Measured on 15 Dec: flash-lite answered in ~1-2s; gemini-3.6-flash took 10-43s on the
        # free tier (it "thinks" more and is often overloaded). For a shopkeeper waiting at the
        # counter, speed wins, so the lite model is the default and 3.6-flash is the last resort.
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        # Free-tier limits are per model (e.g. 5 requests/minute), so when one model is
        # rate-limited or overloaded we carry on with the next one instead of failing the turn.
        default_chain = "gemini-3.1-flash-lite,gemini-3.6-flash"
        fallbacks = os.getenv("GEMINI_FALLBACK_MODELS", default_chain if real_client else "")
        self.models = [self.model] + [m.strip() for m in fallbacks.split(",") if m.strip() and m.strip() != self.model]
        self.last_model_used = self.model
        self.resting_until: dict[str, float] = {}  # model -> time when its quota is back
        self.thinking = (thinking or os.getenv("GEMINI_THINKING", "low")).upper()
        self._config_cache: dict = {}

    def _config(self, system: str, tools: list[dict]):
        """Build the request config once: same system prompt + tools every turn."""
        key = (system, tuple(t["name"] for t in tools))
        if key not in self._config_cache:
            t = self.types
            declarations = []
            for tool in tools:
                schema = tool["input_schema"]
                decl = {"name": tool["name"], "description": tool["description"]}
                if schema.get("properties"):  # tools with no inputs get no schema at all
                    decl["parameters_json_schema"] = schema
                declarations.append(t.FunctionDeclaration(**decl))
            self._config_cache[key] = t.GenerateContentConfig(
                system_instruction=system,
                tools=[t.Tool(function_declarations=declarations)],
                # We run the tools ourselves (manual loop), so the SDK must not.
                automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True),
                thinking_config=t.ThinkingConfig(thinking_level=self.thinking),
            )
        return self._config_cache[key]

    def add_user_text(self, history: list, text: str) -> None:
        t = self.types
        history.append(t.Content(role="user", parts=[t.Part(text=text)]))

    @staticmethod
    def _retry_delay(e) -> float | None:
        """Seconds Google asks us to wait (from the 429's RetryInfo), if it says."""
        try:
            for d in e.details["error"]["details"]:
                if "RetryInfo" in d.get("@type", ""):
                    return float(d["retryDelay"].rstrip("s"))
        except (KeyError, TypeError, ValueError, AttributeError):
            pass
        return None

    def _generate(self, history: list, config):
        """Try each model in turn; a short wait-and-retry if Google says 'retry in ~1s'."""
        last_error = None
        for model in self.models:
            if self.resting_until.get(model, 0) > time.time():
                continue  # known to be out of quota (e.g. daily limit): don't waste a request
            for attempt in range(2):
                try:
                    response = self.client.models.generate_content(model=model, contents=history, config=config)
                    self.last_model_used = model
                    return response
                except self.errors.ClientError as e:
                    msg = str(e)
                    if e.code in (401, 403) or "API key" in msg or "API_KEY" in msg:
                        raise ProviderAuthError("Gemini API key is wrong. Check GEMINI_API_KEY in .env.") from e
                    if e.code != 429:
                        raise
                    last_error = e
                    delay = self._retry_delay(e)
                    if attempt == 0 and delay is not None and delay <= 3:
                        time.sleep(delay + 0.5)
                        continue
                    # long wait (per-minute window or daily limit): rest this model, try the next
                    self.resting_until[model] = time.time() + (delay if delay is not None else 60)
                    break
                except self.errors.ServerError as e:  # 503 "high demand" etc.
                    last_error = e
                    break
                except Exception as e:  # network errors
                    name = type(e).__name__.lower()
                    if "connect" in name or "timeout" in name:
                        last_error = e
                        if "timeout" in name:  # too slow right now: skip it for 5 minutes
                            # (1 minute was too short: the slow model came back and cost 12s again)
                            self.resting_until[model] = time.time() + 300
                        break
                    raise
        if last_error is None:  # every model is resting
            soonest = min(self.resting_until.values()) - time.time()
            raise ProviderTemporaryError(f"All Gemini models out of free quota for ~{int(soonest)}s more.")
        raise ProviderTemporaryError(f"All Gemini models busy or rate-limited: {last_error}")

    def step(self, history: list, system: str, tools: list[dict]) -> Step:
        response = self._generate(history, self._config(system, tools))

        cand = response.candidates[0] if response.candidates else None
        finish = getattr(cand, "finish_reason", None)
        finish = getattr(finish, "name", str(finish))
        if cand is None or cand.content is None or not cand.content.parts:
            # Nothing usable came back: don't add an empty turn to history.
            blocked = finish in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII") or response.prompt_feedback
            return Step(refused=bool(blocked), failed=not blocked)

        history.append(cand.content)  # as received: keeps Gemini's thought signatures intact
        if finish == "MALFORMED_FUNCTION_CALL":
            return Step(failed=True)
        calls = [ToolCall(fc.id or f"call_{uuid.uuid4().hex[:8]}", fc.name, dict(fc.args or {}))
                 for p in cand.content.parts if (fc := p.function_call)]
        text = " ".join(p.text for p in cand.content.parts if p.text and not p.thought).strip()
        return Step(tool_calls=calls, text=text)

    def add_assistant_text(self, history: list, text: str) -> None:
        t = self.types
        history.append(t.Content(role="model", parts=[t.Part(text=text)]))

    def add_tool_results(self, history: list, results: list[ToolResult]) -> None:
        t = self.types
        parts = [
            t.Part(function_response=t.FunctionResponse(
                id=r.id, name=r.name,
                response={"error": r.content} if r.is_error else {"result": r.content},
            ))
            for r in results
        ]
        history.append(t.Content(role="user", parts=parts))


def make_backend():
    provider = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
    if provider == "claude":
        return ClaudeBackend()
    if provider == "gemini":
        return GeminiBackend()
    raise ProviderAuthError(f"Unknown LLM_PROVIDER '{provider}'. Use 'gemini' or 'claude'.")
