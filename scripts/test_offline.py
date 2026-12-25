
from unittest.mock import patch as _overture_patch
_overture_mock = _overture_patch(
    "app.services.overture_discovery.discover",
    return_value=[]
)
_overture_mock.start()
import os, unittest
from unittest.mock import patch
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
keys=("OPENROUTER_API_KEY","MISTRAL_API_KEY","GEMINI_API_KEY","GROQ_API_KEY")
for key in keys: os.environ.pop(key,None)
from app.services import hosted_ai, discovery_fallback

# Isolate Wikidata transport during offline tests.
from app.services import wikidata_evidence as _offline_wikidata
_offline_wikidata.geographic_discovery = lambda *a, **kw: []
_offline_wikidata.fetch_entities = lambda *a, **kw: {}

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
        with patch.object(discovery_fallback, "get", return_value={}), patch("time.sleep", return_value=None):
            result=unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.discover("tests"))
raise SystemExit(not result.wasSuccessful())
