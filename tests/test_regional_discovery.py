import unittest
from unittest.mock import patch
from app.services import discovery_fallback as d

class RegionalDiscoveryTests(unittest.TestCase):
    def test_existing_locality_avoids_request(self):
        with patch.object(d, 'get') as get:
            self.assertEqual(d.resolve_locality([{'addresses':[{'locality':'Example'}]}], (42,-76)), 'Example')
            get.assert_not_called()

    def test_coarse_reverse_without_catalog(self):
        for center in [(42.12345,-76.98765),(32.4074,-87.0211),(37.76123,-122.43123)]:
            with patch.object(d,'get',return_value={'features':[{'properties':{'city':'Example','state':'State','country':'US'}}]}) as get:
                self.assertEqual(d.resolve_locality([],center),'Example, State, US')
                self.assertEqual(get.call_args.args[1]['lat'],round(center[0],2))
                self.assertEqual(get.call_args.args[1]['lon'],round(center[1],2))

    def test_unavailable_locality(self):
        with patch.object(d,'get',return_value={}):
            self.assertEqual(d.resolve_locality([], (42,-76)), '')

    def test_invalid_center(self):
        with patch.object(d,'get') as get:
            self.assertEqual(d.resolve_locality([], (100,-76)), '')
            get.assert_not_called()

    def test_website_evidence_retained(self):
        incoming={'website_evidence':'Public venue history.', 'website_evidence_url':'https://example.org/about'}
        result=d.merge_public_evidence({'summary':'Original'},incoming)
        self.assertIn(incoming,result['evidence_sources'])
        self.assertEqual(result['summary'],'Original')
        self.assertEqual(d.merge_public_evidence(result,incoming),result)
