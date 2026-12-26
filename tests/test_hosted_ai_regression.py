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

    def test_groq_uses_app_identity_and_configurable_model(self):
        from app.services.providers import AGENT
        with patch.dict(h.os.environ, {"GROQ_API_KEY":"fake"}, clear=True), patch.object(h, "urlopen") as post:
            post.return_value.__enter__.return_value.read.return_value = json.dumps(
                {"choices": [{"message": {"content": '{"clues":["a","b","c"]}'}}]})
            h.complete("test")
            request = post.call_args.args[0]
            self.assertEqual(request.get_header("User-agent"), AGENT)
            self.assertEqual(json.loads(request.data)["model"], "openai/gpt-oss-120b")
            h.os.environ["GROQ_FALLBACK_MODEL"] = "custom-model"
            self.assertEqual(h.providers()[0][-1], "custom-model")
