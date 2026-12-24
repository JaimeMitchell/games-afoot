import unittest
from unittest.mock import patch
from app.services import place_generator as g, selection

class EvidencePipelineTests(unittest.TestCase):
    def test_imported_restaurant_not_green_space(self):
        p = dict(name='India Garden', source='overture', taxonomy={'primary':'indian_restaurant'}, tags={'amenity':'restaurant'}, description='indian restaurant')
        self.assertFalse(g._relevant(p, 'green spaces'))
        self.assertTrue(g._relevant(p, 'local favorites'))
    def test_taxonomy_not_history(self):
        p = dict(name='Example Apartments', source='overture', taxonomy={'primary':'historic_site'}, tags={'historic':'yes'}, description='historic site')
        self.assertFalse(g._relevant(p, 'hidden history'))
    def test_sparse_import_never_sent_to_ai(self):
        p = dict(name='Example Cafe', source='overture', tags={'amenity':'cafe'}, description='coffee shop')
        with patch.dict('os.environ', {'GROQ_API_KEY':'test'}), patch.object(g,'_groq_write_clues') as writer:
            with self.assertRaises(g.PlaceServiceError):
                g._write_round([p], 'Local Favorites')
            writer.assert_not_called()
    def test_no_routing_for_clueless_catalog(self):
        token = selection.round_trip_budget.set(((0,0),1609,True))
        try:
            with patch.object(g,'_source_clues',return_value=[]), patch.object(selection,'choose') as choose:
                self.assertEqual(g._catalog_stops([{'distance':i} for i in range(120)],4,None,'Local Favorites'),[])
                choose.assert_not_called()
        finally:
            selection.round_trip_budget.reset(token)
