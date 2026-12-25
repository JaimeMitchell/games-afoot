import unittest
from app.services.place_generator import _mask_generated_answer


class VenueNameTests(unittest.TestCase):
    def test_room_name(self):
        text = 'The Unicorn Ballroom was once a roller rink and concert hall.'
        place = {'name': 'Unicorn Bar', 'overview': text}
        self.assertEqual(_mask_generated_answer(text, place),
                         'The Ballroom was once a roller rink and concert hall.')

    def test_unrelated_name(self):
        text = 'The Crystal Ballroom was once a roller rink.'
        self.assertEqual(_mask_generated_answer(text, {'name': 'Unicorn Bar'}), text)

    def test_common_word(self):
        text = 'The grand ballroom was once a roller rink.'
        self.assertEqual(_mask_generated_answer(text, {'name': 'Grand Bar'}), text)
