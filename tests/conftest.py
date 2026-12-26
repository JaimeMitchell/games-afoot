"""Legacy regressions use their existing mocked composer, not a user's live AI."""
import pytest

@pytest.fixture(autouse=True)
def isolate_clue_provider_environment(monkeypatch):
    # Tests that exercise article mode explicitly enable it and supply a fake
    # provider. Old tests exercise the supported offline/legacy path.
    monkeypatch.setenv("GAMES_AFOOT_ARTICLE_CLUES", "0")
    for key in ("GAMES_AFOOT_OLLAMA_MODEL", "OPENROUTER_API_KEY", "MISTRAL_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(key, raising=False)
