import json
import re
from typing import Type

import httpx
from google import genai
from google.genai import errors, types

from backend.providers.base import ProviderUnavailable, QuotaExceeded, T


def _strip_fences(text: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())


class GeminiProvider:
    def __init__(self, api_key: str, model: str):
        # Google's SDK retries 429 and 5xx responses by default. A depleted free quota
        # must stop at the first 429 instead of retrying it behind the budget wrapper.
        retry_options = types.HttpRetryOptions(attempts=1)
        self.client = genai.Client(api_key=api_key,
                                   http_options=types.HttpOptions(retry_options=retry_options))
        self.model = model
        self._call_hook = None

    def set_call_hook(self, hook) -> None:
        """Register a callback invoked before each actual API request, including retries."""
        self._call_hook = hook

    def _call(self, prompt: str, config: types.GenerateContentConfig):
        if self._call_hook:
            self._call_hook()
        try:
            return self.client.models.generate_content(model=self.model, contents=prompt, config=config)
        except errors.APIError as e:
            if getattr(e, "code", None) in (402, 429):
                raise QuotaExceeded(f"Gemini quota/billing limit (HTTP {e.code}): {e}") from e
            if getattr(e, "code", None) in (500, 502, 503, 504):
                raise ProviderUnavailable(f"Gemini temporarily unavailable (HTTP {e.code}): {e}") from e
            raise
        except (httpx.TransportError, ConnectionError, TimeoutError) as e:
            raise ProviderUnavailable(f"Gemini network/timeout error: {e}") from e

    def generate_text(self, prompt: str, system: str | None = None) -> str:
        return self._call(prompt, types.GenerateContentConfig(system_instruction=system, temperature=0.3)).text or ""

    def generate_json(self, prompt: str, schema: Type[T], system: str | None = None) -> T:
        cfg = types.GenerateContentConfig(system_instruction=system, temperature=0.2,
                                          response_mime_type="application/json", response_schema=schema)
        try:
            resp = self._call(prompt, cfg)
        except errors.ClientError as e:
            if getattr(e, "code", None) != 400:
                raise
            # The structured-schema path was rejected; retry once with the schema in the prompt.
            # The registered call hook counts this retry as a separate request.
            cfg = types.GenerateContentConfig(system_instruction=system, temperature=0.2,
                                              response_mime_type="application/json")
            resp = self._call(prompt + "\n\nReturn ONLY JSON matching this JSON Schema:\n"
                              + json.dumps(schema.model_json_schema()), cfg)
        if isinstance(resp.parsed, schema):
            return resp.parsed
        if not (resp.text or "").strip():
            raise RuntimeError("Gemini returned an empty response")
        return schema.model_validate_json(_strip_fences(resp.text))
