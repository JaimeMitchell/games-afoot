import unittest
from app.services.website_research import historical_links


class HistoricalLinkPriorityTests(unittest.TestCase):

    def test_history_before_administration(self):
        html = '''
        <a href="/about/leadership">About Leadership</a>
        <a href="/about/board-members">About Board Members</a>
        <a href="/document">Our History</a>
        '''
        result = historical_links(
            html, "https://example.org/", limit=1
        )
        self.assertEqual(
            result, ["https://example.org/document"]
        )

    def test_historical_subjects_preserved(self):
        html = '''
        <a href="/about/leadership">About Leadership</a>
        <a href="/archives/leather">Leather Archives</a>
        <a href="/history/black-women">Black Women's History</a>
        <a href="/history/sexual-liberation">Sexual Liberation History</a>
        '''
        result = historical_links(
            html, "https://example.org/", limit=3
        )
        self.assertEqual(len(result), 3)
        self.assertNotIn(
            "https://example.org/about/leadership", result
        )
