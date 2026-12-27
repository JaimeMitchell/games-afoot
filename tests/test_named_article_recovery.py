import unittest
from unittest.mock import patch
from app.services import discovery_fallback as d, website_research as w

class NamedArticleRecoveryTests(unittest.TestCase):
    def test_same_name_distant_article_is_not_attached(self):
        rows = [{'name':'Example Hall','latitude':40,'longitude':-75},
                {'name':'Example Hall','latitude':41,'longitude':-75}]
        data = {'query':{'pages':{'1':{'title':'Example Hall','pageid':1,
                'fullurl':'https://en.wikipedia.org/wiki/Example_Hall',
                'coordinates':[{'lat':40,'lon':-75}], 'extract':'Documented history.'}}}}
        with patch.object(d,'get',return_value=data):
            d.recover_named_articles(rows)
        self.assertEqual(rows[0]['wikipedia_page_id'],'1')
        self.assertNotIn('wikipedia_page_id',rows[1])
        self.assertEqual(rows[0]['evidence_sources'][0]['url'],'https://en.wikipedia.org/wiki/Example_Hall')

    def test_paragraph_boundaries_preserved(self):
        parser = w.Text()
        parser.feed('<h1>Buy now</h1><p>The Example Hall was founded in 1920 by local residents.</p>')
        text = ''.join(parser.parts)
        self.assertEqual(w.documentary_text(text,'Example Hall'), 'The Example Hall was founded in 1920 by local residents.')
