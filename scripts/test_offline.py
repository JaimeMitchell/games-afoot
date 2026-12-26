"""Run the standalone offline suite without changing pytest during collection."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    os.environ["GAMES_AFOOT_ARTICLE_CLUES"] = "0"
    for key in ("OPENROUTER_API_KEY", "MISTRAL_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY",
                "SAMBANOVA_API_KEY", "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN",
                "COHERE_API_KEY", "GAMES_AFOOT_OLLAMA_MODEL"):
        os.environ.pop(key, None)

    from app.services import discovery_fallback, hosted_ai, overture_discovery, wikidata_evidence

    with (
        patch.object(overture_discovery, "discover", return_value=[]),
        patch.object(wikidata_evidence, "geographic_discovery", return_value=[]),
        patch.object(wikidata_evidence, "fetch_entities", return_value={}),
        patch.object(hosted_ai, "_post", side_effect=AssertionError("Live inference disabled")),
        patch.object(discovery_fallback, "_original_geographic_wikipedia",
                     discovery_fallback.geographic_wikipedia, create=True),
        patch.object(discovery_fallback, "geographic_wikipedia", return_value=[]),
        patch.object(discovery_fallback, "get", return_value={}),
        patch("time.sleep", return_value=None),
    ):
        suite = unittest.defaultTestLoader.discover("tests")
        return unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful()


if __name__ == "__main__":
    raise SystemExit(not main())
