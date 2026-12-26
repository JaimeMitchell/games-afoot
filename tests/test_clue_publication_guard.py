import unittest
from app.services import place_generator as pg

BAD = [
    'We commit to being mindful guests on this land, supporting Indigenous rights, and fostering an inclusive and respectful space for all who enter our doors.',
    'We continuously pinch ourselves at our good fortune and that we were able to realize our dream to create a home for our queer and creative community in Kingston, NY.'
]
GOOD = 'This venue was created to provide a home for the queer and creative community.'

class PublicationGuardTests(unittest.TestCase):
    def test_answer_after_question_is_never_displayed_in_any_slot(self):
        stem = "Which family built a stone bridge across the river"
        for suffix in ("? Cantine.", "?—The Smith family!", "？\nRiver Street.", "?? 1910?", "? It's the mill."):
            with self.subTest(suffix=suffix):
                raw = stem + suffix
                self.assertFalse(pg._usable_hint(raw))
                self.assertEqual(pg.playable_clues([raw] * 3), [stem + "?"] * 3)
        self.assertEqual(pg.playable_clues(["Who? Cantine.", GOOD, "Answer: Cantine."]), [None, GOOD, None])

    def test_legacy_writer_validates_the_question_without_its_answer(self):
        place = {"name": "Old Bridge", "summary": "A stone bridge crossed the river near a mill and a gate."}
        clean = ["Which family built this stone bridge?", "A mill once stood along the river.",
                 "A gate marked the eastern approach."]
        self.assertEqual(pg._validated_clues(place, [clean[0] + " Smith.", *clean[1:]], set()), clean)

    def test_saved_slots_preserved(self):
        self.assertEqual(pg.playable_clues([*BAD, GOOD]), [None, None, GOOD])

    def test_legacy_validator_rejects_promotional_copy(self):
        place = {'name': 'Example Bar', 'overview': ' '.join([*BAD, GOOD])}
        self.assertEqual(pg._validated_clues(place, [*BAD, GOOD], set()), [])

    def test_source_fallback_never_returns_raw_quotes(self):
        place = {'name': 'Example Bar', 'overview': ' '.join([*BAD, GOOD]), 'account_url': 'https://example.org', 'tags': {'amenity': 'bar'}}
        clues = pg._source_clues(place, 'LGBTQI History', set())
        self.assertTrue(all(pg._publication_copy_safe(c) for c in clues))
