import os, unittest
from unittest.mock import patch
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
keys=("OPENROUTER_API_KEY","MISTRAL_API_KEY","GEMINI_API_KEY","GROQ_API_KEY")
for key in keys: os.environ.pop(key,None)
from app.services import hosted_ai, discovery_fallback
discovery_fallback._original_geographic_wikipedia = discovery_fallback.geographic_wikipedia
with patch.object(hosted_ai,"configured",return_value=False), patch.object(hosted_ai,"urlopen",side_effect=AssertionError("Live hosted inference forbidden in unit tests")):
    with patch.object(discovery_fallback,
                      "geographic_wikipedia", return_value=[]):
        _original_test_run = unittest.TestCase.run

        def _isolated_test_run(self, *args, **kwargs):
            module = type(self).__module__.split(".")[-1]

            if module == "test_place_generator":
                with patch.object(discovery_fallback, "search_queries", return_value=[]):
                    return _original_test_run(self, *args, **kwargs)

            return _original_test_run(self, *args, **kwargs)
        with patch.object(discovery_fallback, "get", return_value={}):
            result=unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.discover("tests"))
raise SystemExit(not result.wasSuccessful())
