import pytest

from google.genai import errors

from backend.providers.gemini import GeminiProvider
from backend.providers.base import ProviderUnavailable, QuotaExceeded


def test_gemini_client_disables_sdk_retries(monkeypatch):
    captured = {}

    class DummyClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr("backend.providers.gemini.genai.Client", DummyClient)
    GeminiProvider("unused", "unused")

    assert captured["http_options"].retry_options.attempts == 1


@pytest.mark.parametrize("status_code", [402, 429])
def test_gemini_quota_or_empty_credit_error_pauses(monkeypatch, status_code):
    calls = []

    class DummyModels:
        def generate_content(self, **kwargs):
            calls.append(kwargs)
            raise errors.APIError(status_code, {"message": "quota or credit balance exhausted"})

    class DummyClient:
        def __init__(self, **kwargs):
            self.models = DummyModels()

    monkeypatch.setattr("backend.providers.gemini.genai.Client", DummyClient)
    provider = GeminiProvider("unused", "unused")

    with pytest.raises(QuotaExceeded, match="Gemini quota/billing limit"):
        provider.generate_text("prompt")

    assert len(calls) == 1


@pytest.mark.parametrize("status_code", [503, 504])
def test_gemini_service_unavailable_is_resumable(monkeypatch, status_code):
    class DummyModels:
        def generate_content(self, **kwargs):
            raise errors.APIError(status_code, {"message": "temporarily unavailable"})

    class DummyClient:
        def __init__(self, **kwargs):
            self.models = DummyModels()

    monkeypatch.setattr("backend.providers.gemini.genai.Client", DummyClient)
    provider = GeminiProvider("unused", "unused")
    with pytest.raises(ProviderUnavailable, match="Gemini temporarily unavailable"):
        provider.generate_text("prompt")
