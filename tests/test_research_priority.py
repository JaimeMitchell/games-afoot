import unittest
from app.services.discovery_fallback import research_priority


def record(category):
    return {
        "name": "Example Place",
        "website": "https://example.org",
        "evidence_sources": [
            {"source": "overture", "description": category}
        ]
    }


class ResearchPriorityTests(unittest.TestCase):

    def test_lgbtqi_research(self):
        for category in (
            "dance club", "bathhouse", "cocktail bar",
            "leather community", "social club"
        ):
            self.assertGreater(
                research_priority(record(category), "LGBTQI History"),
                research_priority(record("parking lot"), "LGBTQI History")
            )

    def test_black_history_research(self):
        self.assertGreater(
            research_priority(record("cultural center"), "Black History"),
            research_priority(record("parking lot"), "Black History")
        )

    def test_womens_history_research(self):
        self.assertGreater(
            research_priority(record("community association"), "Women's History"),
            research_priority(record("parking lot"), "Women's History")
        )

    def test_other_categories_remain_researchable(self):
        self.assertGreater(
            research_priority(record("parking lot"), "LGBTQI History"),
            0
        )
