import unittest
from app.services import place_generator as g


class HistoricalInclusionTests(unittest.TestCase):

    def check_place(self, theme, description, access="private"):
        place = {
            "name": "Example Historical Site",
            "latitude": 40.0,
            "longitude": -74.0,
            "source": "wikipedia",
            "description": description,
            "summary": description,
            "tags": {"access": access},
        }
        self.assertTrue(g._relevant(place, theme))

    def test_lgbtqi_sexual_history(self):
        for subject in (
            "gay leather culture",
            "lesbian sexual liberation",
            "queer BDSM history",
            "gay bathhouses",
            "transgender activism",
            "lesbian cruising culture",
        ):
            with self.subTest(subject=subject):
                self.check_place(
                    "lgbt history",
                    f"This building hosted gatherings associated with {subject}."
                )

    def test_black_history(self):
        for subject in (
            "African American abolitionists",
            "Black women activists",
            "Black community organizers",
            "Black civil rights leaders",
        ):
            with self.subTest(subject=subject):
                self.check_place(
                    "black history",
                    f"This residence was a meeting place for {subject}."
                )

    def test_womens_history(self):
        for subject in (
            "women advocating reproductive rights",
            "feminist labor organizers",
            "lesbian women activists",
            "Black women suffragists",
        ):
            with self.subTest(subject=subject):
                self.check_place(
                    "women's history",
                    f"This building hosted meetings of {subject}."
                )

    def test_equal_property_treatment(self):
        for theme, subject in (
            ("lgbt history", "gay activists"),
            ("black history", "African American activists"),
            ("women's history", "women suffragists"),
        ):
            for access in ("private", "public", "yes", "no"):
                with self.subTest(theme=theme, access=access):
                    self.check_place(
                        theme,
                        f"This historic residence housed {subject}.",
                        access
                    )

    def test_intersectional_history(self):
        for theme in (
            "black history",
            "women's history",
            "lgbt history",
        ):
            with self.subTest(theme=theme):
                self.check_place(
                    theme,
                    "Black lesbian women organized political "
                    "and cultural events at this building."
                )


if __name__ == "__main__":
    unittest.main()
