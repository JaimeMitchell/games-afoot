import unittest, json
from unittest.mock import patch, MagicMock
from app.services import hosted_ai as h
class HostedAIRegression(unittest.TestCase):
    def test_empty_then_success(self):
        def response(content):
            r=MagicMock(); r.__enter__.return_value.read.return_value=json.dumps({"choices":[{"message":{"content":content}}]}).encode(); return r
        rows=[("openrouter","https://example.com","fake","openrouter/free"),("groq","https://example.com","fake","test")]
        with patch.object(h,"providers",return_value=rows),patch.object(h,"urlopen",side_effect=[response(None),response('{"clues":[{"id":0,"hints":["a","b","c"]}]}')]),patch.dict(h._until,{},clear=True):
            self.assertEqual(h.complete("test",timeout=5)["clues"][0]["id"],0)
