import unittest
from unittest.mock import patch
from app.services import discovery_fallback as d
from scripts.import_overture import normalize

class DiscoveryFallbackTests(unittest.TestCase):
    def test_locality(self):
        self.assertEqual(d.locality([{'addresses':[{'locality':'Example','region':'NY','country':'US'}]}]),'Example, NY, US')
        self.assertEqual(d.locality([]),'')

    @patch.object(d,'get')
    def test_photon_uses_locality(self,get):
        get.return_value={'features':[]}
        self.assertEqual(d.photon('art','Example, NY'),[])
        self.assertEqual(get.call_args.args[1],{'q':'art Example, NY','limit':15})

    def test_community_category(self):
        raw=dict(id='test',name='Example LGBTQ Community Center',latitude=1,longitude=2,
                 taxonomy={'primary':'charity_organization'},sources=[{'license':'test'}],operating_status='open')
        self.assertTrue(normalize(raw)['playable'])
        raw['operating_status']='permanently_closed'
        self.assertFalse(normalize(raw)['playable'])

    def test_equal_community_mapping(self):
        for subject in ('Black', 'Women', 'LGBTQ', 'Jazz'):
            raw=dict(id='test',name=subject+' Community Center',latitude=1,longitude=2,
                     taxonomy={'primary':'charity_organization'},sources=[{'license':'test'}],operating_status='open')
            self.assertTrue(normalize(raw)['playable'])
            self.assertEqual(normalize(raw)['data']['tags']['amenity'],'community_centre')
            queries = d.subject_queries(subject)
            expected = 4 if subject == 'Jazz' else 8
            self.assertEqual(len(queries), expected)
            self.assertEqual(len(set(queries)), expected)
