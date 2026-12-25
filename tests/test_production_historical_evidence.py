import unittest
from app.services import themes, place_generator as pg
from app.services.historical_records import evidence_record, property_passages

class ProductionHistoricalEvidenceTests(unittest.TestCase):
    def test_shared_pipeline(self):
        for theme, text in [('LGBTQI History', 'Lesbian organizers gathered here in 1975.'), ('Black History', 'African American organizers gathered here in 1975.'), ("Women's History", 'Women organized for suffrage here in 1915.')]:
            with self.subTest(theme=theme):
                p = {'name':'Example Building', 'public_id':'one', 'site_location':'100 Main St'}
                p['historical_evidence'] = [evidence_record(p,text,'https://example.org/history','property')]
                self.assertIn(text, themes.retained_text(p))
                self.assertTrue(themes.evidence(p,theme))
                self.assertIn(text, pg._grounded_facts(p))
                key = pg._clue_cache_key(p,theme)
                p['historical_evidence'] = []
                self.assertNotEqual(key,pg._clue_cache_key(p,theme))

    def test_disputed_and_foreign_records_not_promoted(self):
        p = {'name':'Example Building','public_id':'one'}
        p['historical_evidence'] = [evidence_record(p,'Lesbian history','https://example.org/history','review'), evidence_record({'public_id':'two'},'Black history','https://example.org/history','property'), None, {'scope':'property','property_id':'one'}]
        self.assertEqual(property_passages(p),[])
        self.assertEqual(themes.retained_text(p),[])
        self.assertNotIn('Lesbian history',pg._grounded_facts(p))
