"""one narrow interface to a language model, and the implementations of it.

the flavour pass runs POST HOC over a finished run. nothing here is imported by
the engine, and tests/test_no_llm_in_tick.py enforces that.

the interface is deliberately small — one structured call — because everything
above it (voice profiles, lineage-aware prompts, caching, budgeting) is provider
independent and should stay that way.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol


class ProviderError(RuntimeError):
    """something the caller can act on, phrased for a human."""


class OutputLimitError(ProviderError):
    """a completion exhausted its output budget before producing an answer."""


@dataclass(frozen=True)
class Completion:
    data: dict
    input_tokens: int = 0
    output_tokens: int = 0


class Provider(Protocol):
    name: str
    model: str

    def complete(self, system: str, prompt: str, schema: dict, max_tokens: int) -> Completion:
        """return the model's answer, validated against `schema`."""
        ...


class OpenAICompatibleProvider:
    """a local openai-compatible endpoint — lm studio, ollama, llama.cpp.

    raw http on purpose: this is not an anthropic endpoint, so the anthropic
    sdk has no business here.
    """

    name = "local"

    def __init__(
        self, model: str, endpoint: str, api_key: str = "not-needed",
        disable_thinking: bool = True,
    ) -> None:
        import httpx

        self._httpx = httpx
        self.model = model
        self.disable_thinking = disable_thinking
        self.endpoint = endpoint.rstrip("/")
        self._client = httpx.Client(
            base_url=self.endpoint,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(600.0, connect=10.0),
            trust_env=False,
        )

    def complete(self, system: str, prompt: str, schema: dict, max_tokens: int) -> Completion:
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "flavor", "strict": True, "schema": schema},
            },
        }
        if self.disable_thinking:
            # many local models are reasoning tuned and will spend the entire
            # output budget on a chain of thought, leaving the json truncated.
            # this pass wants the answer, not the reasoning.
            body["chat_template_kwargs"] = {"enable_thinking": False}
        try:
            response = self._client.post("/chat/completions", json=body)
            response.raise_for_status()
        except self._httpx.HTTPStatusError as exc:
            raise ProviderError(
                f"{self.endpoint} returned {exc.response.status_code}: {exc.response.text[:200]}"
            ) from None
        except self._httpx.HTTPError as exc:
            raise ProviderError(f"could not reach {self.endpoint}: {exc}") from None

        payload = response.json()
        usage = payload.get("usage") or {}
        choice = payload["choices"][0]
        content = choice["message"].get("content") or ""

        # a truncated answer is not a parse failure, and saying "did not return
        # json" sends you looking in the wrong place entirely
        if choice.get("finish_reason") == "length":
            reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
            spent = usage.get("completion_tokens", 0)
            detail = f" ({reasoning} of {spent} output tokens went to reasoning)" if reasoning else ""
            raise OutputLimitError(
                f"{self.model} hit the {max_tokens}-token output limit before finishing"
                f"{detail}. raise [flavor].max_tokens, lower [flavor].batch_size, or "
                f"load the model with a larger context."
            )
        return Completion(
            data=_parse(content),
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
        )


def _parse(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # some local models wrap json in a fence despite being asked not to
        stripped = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            raise ProviderError(f"the model did not return json: {text[:200]}") from None


def build(cfg) -> Provider:
    """the provider named in [flavor].provider."""
    flavor = cfg.flavor
    if flavor.provider == "anthropic":
        raise ProviderError("Mores flavor generation requires a local model provider")
    if flavor.provider == "local":
        return OpenAICompatibleProvider(
            model=flavor.model,
            endpoint=flavor.endpoint,
            disable_thinking=flavor.disable_thinking,
        )
    raise ProviderError(
        f"unknown [flavor].provider {flavor.provider!r}; expected 'local'"
    )
