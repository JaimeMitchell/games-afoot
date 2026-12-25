import unittest
from app.services import place_generator as pg

BAD = [
    'We commit to being mindful guests on this land, supporting Indigenous rights, and fostering an inclusive and respectful space for all who enter our doors.',
    'We continuously pinch ourselves at our good fortune and that we were able to realize our dream to create a home for our queer and creative community in Kingston, NY.'
]
GOOD = 'This venue was created to provide a home for the queer and creative community.'

class PublicationGuardTests(unittest.TestCase):
    def test_saved_slots_preserved(self):
        self.assertEqual(pg.playable_clues([*BAD, GOOD]), [None, None, GOOD])

    def test_legacy_validator_rejects_promotional_copy(self):
        place = {'name': 'Example Bar', 'overview': ' '.join([*BAD, GOOD])}
        self.assertEqual(pg._validated_clues(place, [*BAD, GOOD], set()), [])

    def test_source_fallback_never_returns_raw_quotes(self):
        place = {'name': 'Example Bar', 'overview': ' '.join([*BAD, GOOD]), 'account_url': 'https://example.org', 'tags': {'amenity': 'bar'}}
        clues = pg._source_clues(place, 'LGBTQI History', set())
        self.assertTrue(all(pg._publication_copy_safe(c) for c in clues))
