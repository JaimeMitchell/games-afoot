import itertools
import math
import random
import unittest
from unittest.mock import patch
import requests
from app.services import selection as s, discovery_fallback as d, website_research as w, place_generator as g

class CriticalRegression(unittest.TestCase):
    def test_route_optimizer_against_exhaustive_oracle(self):
        rng = random.Random(4821)
        for n in range(1, 7):
            for trial in range(12):
                matrix = [[0 if i == j else rng.choice([20, 40, 100, 300, math.inf]) for j in range(n+1)] for i in range(n+1)]
                for end in (None, 0):
                    expected = min(sum(matrix[a][b] for a,b in zip((0,)+p,p+((0,) if end == 0 else ()))) for p in itertools.permutations(range(1,n+1)))
                    order, cost = s.shortest_order(matrix,n,end)
                    self.assertEqual(cost,expected)
                    if math.isfinite(cost):
                        self.assertEqual(sorted(order),list(range(1,n+1)))
                        self.assertEqual(sum(matrix[a][b] for a,b in zip((0,)+tuple(order),tuple(order)+((0,) if end == 0 else ()))),cost)
                    else:
                        self.assertIsNone(order)

    def test_walking_matrix_rejects_invalid_provider_data(self):
        for matrix in ([[0]], [[0,-1],[1,0]], [[0,float('nan')],[1,0]]):
            with self.subTest(matrix=matrix), patch('requests.get') as get:
                get.return_value.json.return_value={'distances':matrix}
                with self.assertRaises(ValueError): s.walking_matrix([(40,-74),(40.01,-74)])
        with patch('requests.get',side_effect=requests.Timeout):
            with self.assertRaises(ValueError): s.walking_matrix([(40,-74),(40.01,-74)])

    def test_walking_matrix_coordinate_order_and_disconnection(self):
        with patch('requests.get') as get:
            get.return_value.json.return_value={'distances':[[0,None],[20,0]]}
            self.assertEqual(s.walking_matrix([(40,-74),(40.01,-74)]),[[0,math.inf],[20,0]])
            self.assertIn('routed-foot/',get.call_args.args[0])
            self.assertIn('-74,40;-74,40.01',get.call_args.args[0])

    def test_independent_queries_deduplicate_and_preserve_later_results(self):
        for area in ('Kingston, US','London, UK','Cape Town, ZA'):
            with self.subTest(area=area), patch('time.sleep'), patch.object(d,'photon',side_effect=[[{'public_id':'a'}],[{'public_id':'a'},{'public_id':'b'}],[{'public_id':'c'}]]) as provider:
                rows=d.search_queries(provider,['first','second','third'],area)
                self.assertEqual({p['public_id'] for p in rows},{'a','b','c'})
                self.assertEqual([c.args for c in provider.call_args_list],[(q,area) for q in ('first','second','third')])

    def test_independent_search_preserves_results_on_timeout(self):
        with patch('time.sleep'), patch.object(d,'photon',side_effect=[[{'public_id':'a'}],requests.Timeout]) as provider:
            self.assertEqual(d.search_queries(provider,['first','second','third'],'Example'),[{'public_id':'a'}])
            self.assertEqual(provider.call_count,2)

    def test_ai_names_do_not_become_unverified_places(self):
        record={'name':'Example Hall','latitude':40,'longitude':-74}
        with patch.object(d,'photon',return_value=[{'name':'Unrelated Hall'}]):
            self.assertEqual(d.verify_names(['EXAMPLE HALL','Invented Hall'],'Example',[record]),[record])

    def test_website_rejects_unrelated_evidence(self):
        with patch.object(w,'fetch',return_value='Unrelated history '*40):
            self.assertEqual(w.research('https://example.org','Example Hall'),{})

    def test_website_extracts_named_evidence(self):
        text='Example Hall '+ 'Public archive documents its history. '*10
        with patch.object(w,'fetch',return_value=text):
            result=w.research('https://example.org','Example Hall')
            self.assertEqual(result['website_evidence'],text)
            self.assertEqual(result['website_evidence_url'],'https://example.org/about')

    def test_website_blocks_private_dns(self):
        for ip in ('127.0.0.1','10.0.0.1','169.254.169.254','::1'):
            with self.subTest(ip=ip), patch.object(w.socket,'getaddrinfo',return_value=[(0,0,0,'',(ip,443))]), patch.object(w.socket,'create_connection') as connect:
                with self.assertRaises(ValueError): w.PublicHTTPS('example.org').connect()
                connect.assert_not_called()

    def test_reported_malformed_clues(self):
        for text in ('Founded in 1848, as a land grant from wealthy Black residents, Mrs','The establishment functioned as a cocktail bar under the name it.','The building was named after it.','The building was founded by'):
            with self.subTest(text=text): self.assertFalse(g._complete_hint(text))
        self.assertTrue(g._complete_hint('The building opened as a community center in 1923.'))
