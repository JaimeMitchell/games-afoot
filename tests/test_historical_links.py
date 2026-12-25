import unittest
from app.services.website_research import historical_links


class HistoricalLinksTests(unittest.TestCase):

    def test_real_history_links(self):
        html = '''
        <a href="/our-past">Our History</a>
        <a href="/archives">Archives</a>
        <a href="/shop">Shop</a>
        '''
        result = historical_links(
            html, "https://example.org/"
        )
        self.assertEqual(set(result), {
            "https://example.org/our-past",
            "https://example.org/archives"
        })

    def test_external_and_unsafe_links(self):
        html = '''
        <a href="https://other.org/history">History</a>
        <a href="http://127.0.0.1/history">History</a>
        <a href="javascript:void(0)">History</a>
        <a href="/history">History</a>
        '''
        self.assertEqual(
            historical_links(html, "https://example.org/"),
            ["https://example.org/history"]
        )

    def test_bounded_unique_links(self):
        html = "".join(
            f'<a href="/history/{i}">History</a>'
            for i in range(20)
        )
        self.assertEqual(len(historical_links(
            html, "https://example.org/"
        )), 4)

    def test_inclusive_documentary_subjects(self):
        html = '''
        <a href="/leather-history">Leather History</a>
        <a href="/black-history">Black History</a>
        <a href="/womens-history">Women's History</a>
        <a href="/sexual-liberation-archives">
            Sexual Liberation Archives
        </a>
        '''
        self.assertEqual(len(historical_links(
            html, "https://example.org/"
        )), 4)
