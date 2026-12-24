import unittest
from unittest.mock import patch
from app.services import place_generator as g


class DiscoveryAuditTests(unittest.TestCase):
    @patch.dict('os.environ', {'GROQ_API_KEY': 'test'})
    @patch.object(g, '_source_clues', return_value=[])
    @patch.object(g, '_groq_write_clues', return_value={})
    def test_clue_budget_shared_across_replacement_rounds(self, writer, source):
        token = g._clue_calls.set(0)
        try:
            for i in range(5):
                with self.assertRaises(g.InsufficientCoverage):
                    g._write_round([{'name': str(i)}], 'Hidden History')
            self.assertEqual(writer.call_count, 2)
        finally:
            g._clue_calls.reset(token)

    @patch.dict('os.environ', {'GROQ_API_KEY': '', 'CATALOG_ONLY': '0', 'GOOGLE_PLACES_API_KEY': ''})
    @patch.object(g.catalog, 'nearby', return_value=[])
    @patch.object(g, 'find_themed_wikipedia_places', return_value=[])
    @patch.object(g, 'find_landmarks')
    @patch.object(g, '_enrich')
    @patch.object(g, '_fill', side_effect=lambda pool, *a: pool)
    def test_enrich_before_rejecting_historical_leads(self, fill, enrich, osm, wiki, catalog):
        osm.return_value = [{'name': 'Example Hall', 'latitude': 10.001, 'longitude': 20,
                             'tags': {'wikidata': 'Q123'}}]
        def attach(rows):
            for row in rows:
                row['summary'] = 'African American musicians organized concerts at this hall.'
        enrich.side_effect = attach
        result = g.generate_places(10, 20, 1, 1, 'Black History')
        self.assertEqual([p['name'] for p in result], ['Example Hall'])
