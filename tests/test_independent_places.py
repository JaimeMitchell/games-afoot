import unittest
from unittest.mock import patch, Mock
from app.services import live_places

class IndependentPlacesTests(unittest.TestCase):
    @patch.dict('os.environ', {'GOOGLE_PLACES_API_KEY': ''})
    @patch.object(live_places.requests, 'post')
    def test_disabled_without_key(self, post):
        self.assertEqual(live_places.discover((10,20), 800, 'local favorites'), [])
        post.assert_not_called()

    @patch.dict('os.environ', {'GOOGLE_PLACES_API_KEY': 'test'})
    @patch.object(live_places.requests, 'post')
    def test_live_records_and_closed_filter(self, post):
        response = Mock()
        post.return_value = response
        row = dict(displayName={'text':'Example Cafe'}, location={'latitude':10.001,'longitude':20}, primaryType='cafe', userRatingCount=30)
        response.json.return_value = {'places':[row, dict(row, businessStatus='CLOSED_PERMANENTLY')]}
        places = live_places.discover((10,20), 800, 'local favorites')
        self.assertEqual(len(places), 1)
        self.assertEqual(places[0]['tags'], {'amenity':'cafe'})
