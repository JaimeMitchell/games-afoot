"""Source-backed community history across venues, periods and areas."""
import time
from itertools import accumulate
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from app import create_app
from app.db import db
from app.routes.game_routes import generate_locations
from app.services import (
    article_clues, catalog, discovery_fallback, fact_pipeline, place_generator as game,
    selection, themes, website_research,
)

WOMEN, LGBTQI, BLACK = "Women's History", "LGBTQI History", "Black History"
BOSTON = (42.3601, -71.0589)


@pytest.mark.parametrize(("theme", "subjects"), [
    (WOMEN, ("first-wave feminism", "second wave feminists", "third-wave feminism",
             "fourth-wave feminism", "riot grrrl", "#MeToo", "womanism", "lesbian organizers", "birth control",
             "abortion access", "sex-worker advocacy", "intersectional feminists")),
    (LGBTQI, ("lesbian history", "gay liberation", "bisexual organizers", "trans youth",
             "trans-led arts", "queer culture", "LGBTQIA2S+ advocacy", "intersex advocacy", "leather nights",
              "BDSM", "kink workshops", "sexual liberation", "sex worker rights",
              "women’s rights", "intersectional feminism")),
    (BLACK, ("the Underground Railroad", "the NAACP", "Juneteenth", "Black Lives Matter",
             "Black mutual aid", "Black filmmakers", "Black-led programs", "Black artistry",
             "Black veterans", "Black youth", "African American entrepreneurs")),
])
def test_same_documentary_standard_from_lookup_to_ranking(theme, subjects):
    archive = dict(name="Hall", distance=120, route_distance=None, tags={"historic": "yes"},
                   categories=["Landmark"], summary="Black lesbian organizers met here in 1895.")
    reference = selection.score(archive, theme, archive["summary"] * 15, 400, 1609)
    for subject in subjects:
        text = f"Local residents gather here for discussions about {subject}."
        site = dict(name="Hall", distance=120, route_distance=None, summary=text)
        assert game._relevant(site, theme.casefold()), subject
        assert fact_pipeline._theme_score(text, theme) > 0, subject
        assert selection.score(site, theme, text, 400, 1609) == reference, subject
        assert discovery_fallback.research_priority(site, theme) == discovery_fallback.research_priority(
            archive, theme), subject


@pytest.mark.parametrize(("theme", "site"), [
    (BLACK, {"summary": "The wall was painted black", "categories": ["Artists"]}),
    (BLACK, {"summary": "The historic theater has a black roof."}),
    (LGBTQI, {"description": "A shop on Gay Street sells leather accessories."}),
    (LGBTQI, {"summary": "Engineers found a kink in a water line."}),
    (LGBTQI, {"summary": "A trans-Atlantic shipping company operated here."}),
    (WOMEN, {"tags": {"female": "yes", "amenity": "toilets"}}),
    ("Black women's history", {"summary": "Lesbian artists and musicians perform here."}),
    ("Lesbian history", {"summary": "This club hosts BDSM workshops."}),
])
def test_no_incidental_or_unrelated_match(theme, site):
    assert not themes.evidence(dict(site, name="Central Hall"), theme)


@pytest.mark.parametrize(("theme", "tag"), [
    (BLACK, "black_owned"), (BLACK, "black_led"), (WOMEN, "women_owned"), (WOMEN, "women_led"),
])
def test_direct_community_map_tags(theme, tag):
    assert f'["{tag}"="yes"]' in game._overpass_query(42, -73, 800, theme)
    assert game._relevant({"name": "Hall", "tags": {tag: "yes"}}, theme.casefold())
    assert not game._relevant({"name": "Hall", "tags": {tag: "no"}}, theme.casefold())


@pytest.mark.parametrize("center", [(40.7359, -73.9903), (33.7488, -84.3877), (32.407, -87.021)])
def test_same_map_evidence_in_new_york_atlanta_and_selma(center):
    # Synthetic map records isolate the discovery and eligibility rules
    # from the varying density and availability of public provider data.
    lat, lon = center
    descriptions = {
        "Studio": "Black filmmakers teach free workshops here every month.",
        "Former club": "This club hosted local lesbian organizers and sex workers.",
        "Store": "This store sells black leather furniture.",
    }
    records = [{"lat": lat + i / 1000, "lon": lon, "tags": {
        "name": name, "description": text, **({"disused:amenity": "bar"} if i == 2 else {}),
    }} for i, (name, text) in enumerate(descriptions.items(), 1)]
    with patch.object(game, "_post_overpass", return_value={"elements": records}):
        for theme, expected in [(WOMEN, "Former club"), (LGBTQI, "Former club"), (BLACK, "Studio")]:
            rows = game._overpass_places(*center, 800, theme)
            assert [p["name"] for p in rows if game._relevant(p, theme.casefold())] == [expected]


@pytest.mark.parametrize(("theme", "text"), [
    (BLACK, "Town Hall features rotating exhibitions by Black artists."),
    (LGBTQI, "Town Hall hosts intersex organizers."),
    (WOMEN, "Town Hall hosts birth control workshops."),
])
def test_short_current_account_can_outweigh_an_unrelated_chronology(theme, text):
    def fetch(url):
        if url.endswith("/history"):
            return "Town Hall was built in 1810. The tower was restored in 1932."
        return text + " Town Hall offers souvenir shirts, buy now."

    with patch.object(website_research, "fetch", side_effect=fetch):
        result = website_research.research("https://example.org", "Town Hall")
    assert result["documentary_evidence"] == text
    assert themes.documentary_community_match(result, theme)
    assert not website_research.documentary_text(text, "Elsewhere")


def test_matching_short_article_precedes_long_unrelated_article():
    relevant = "Black musicians perform at this theater each summer in a series of free concerts for local families."
    place = {"name": "Civic Theater", "documentary_evidence": relevant,
             "overview": "This theater has a vaulted gold ceiling and a balcony over the stage. "
                         "Its designers worked with local builders to bring the sound of music "
                         "from the orchestra pit all the way to the back row."}
    assert article_clues.article(place, theme=BLACK) == relevant


def test_existing_research_keeps_programs_and_history_with_their_own_sources():
    url = "https://example.org"
    programs = ("Town Hall features rotating exhibitions by Black artists who mentor local students "
                "and teach free classes in printmaking every Saturday.")
    history = ("Town Hall was founded by lesbian organizers who raised money to create a gathering "
               "space for artists and poets in the neighborhood.")
    pages = {url: programs, url + "/history": history}
    archive = {"summary": "The building has two public entrances."}
    place = dict(name="Town Hall", latitude=42, longitude=-73, website=url, evidence_sources=[archive])
    cache = Mock()
    cache.exchange.return_value = {}

    def run(jobs, *args, **kwargs):
        return {k: job() for k, job in jobs.items()}

    with patch.object(website_research, "fetch", side_effect=lambda u: pages.get(u, "")) as fetch:
        website_research.enrich([place], run, cache, time.monotonic() + 10)
    assert fetch.call_count == 4
    assert archive in place["evidence_sources"]
    for theme, page in [(BLACK, url), (LGBTQI, url + "/history"), (WOMEN, url + "/history")]:
        assert game._relevant(place, theme.casefold())
        candidate, = game._article_candidates([place], theme)
        assert candidate["_clue_article"] == pages[page]
        assert candidate["account_url"] == page
        assert candidate["overview"] == pages[page]


def test_long_registry_text_does_not_replace_a_sourced_account():
    site = dict(name="Central Hall", latitude=42, longitude=-73)
    source = dict(site, account_url="https://example.org/programs", overview="Black artists perform here.")
    registry = dict(site, overview="A much longer description of the ornate brick and limestone facade.")
    for pair in ([source, registry], [registry, source]):
        merged, = selection.merge(pair, game._distance_meters)
        assert merged["overview"] == source["overview"]
        assert merged["account_url"] == source["account_url"]
        assert registry["overview"] in themes.retained_text(merged)


@pytest.fixture
def local_hunts(monkeypatch):
    app = create_app({"TESTING": True, "USE_BUNDLED_CATALOG": True, "SQLALCHEMY_DATABASE_URI": "sqlite://"})
    monkeypatch.setenv("GAMES_AFOOT_ARTICLE_CLUES", "1")
    monkeypatch.setenv("CATALOG_ONLY", "0")
    with app.app_context(), patch.object(game, "settled", side_effect=AssertionError("unexpected live search")), \
            patch.object(game, "_write_round", return_value=[]) as composer:
        db.create_all()
        yield composer


@pytest.mark.parametrize("theme", [WOMEN, LGBTQI, BLACK])
def test_boston_six_stops_with_no_live_discovery_or_inference(local_hunts, theme):
    stops = game.generate_places(*BOSTON, 1, 6, theme)
    assert len({s["name"] for s in stops}) == 6
    for place in local_hunts.call_args.args[0]:
        assert themes.evidence({"summary": place["_clue_article"]}, theme)
        stop = next(s for s in stops if s["name"] == place["name"])
        assert place["account_url"] in stop["description"]
        assert len(set(stop["clues"])) == 3
        assert game._distance_meters(BOSTON, selection.point(stop)) <= 1609


@pytest.mark.parametrize(("theme", "wanted", "source"), [
    (WOMEN, "tea party", "bwht.org"),
    (LGBTQI, "Larry Kramer", "cloudfront.net"),
    (BLACK, "Underground Railroad", "nps.gov"),
])
def test_same_boston_site_uses_the_right_source(local_hunts, theme, wanted, source):
    stop, = game.generate_places(42.36, -71.05611, .1, 1, theme)
    assert stop["name"] == "Faneuil Hall"
    assert wanted in stop["description"] and source in stop["description"]
    assert wanted in local_hunts.call_args.args[0][0]["_clue_article"]


@pytest.mark.parametrize(("theme", "via", "legs"), [
    (WOMEN, [(42.35694, -71.05861), (42.3575, -71.06083), (42.3590972, -71.06125)],
     [51.8, 447.7, 272.9, 272.3, 371.9]),
    (LGBTQI, [(42.35619, -71.0631), (42.35583, -71.0624556), (42.3593833, -71.0594833)],
     [51.8, 649.9, 135.7, 472.6, 104.1]),
    (BLACK, [(42.36, -71.05611), (42.35875, -71.05747), (42.35694, -71.05861)],
     [51.8, 267.5, 262.4, 254.8, 461.1]),
])
def test_default_downtown_return_walk(local_hunts, theme, via, legs):
    # Recorded routed-foot legs via City Hall, in meters. Restrict paths to
    # the measured loop so tests never need a routing service or shortcuts.
    loop = [BOSTON, (42.36028, -71.05806), *via]
    offsets = dict(zip(loop, accumulate(legs, initial=0)))

    def distance(a, b):
        if a not in offsets or b not in offsets:
            return float("inf")
        delta = abs(offsets[a] - offsets[b])
        return min(delta, sum(legs) - delta)

    def matrix(points):
        return [[distance(a, b) for b in points] for a in points]

    hunt = SimpleNamespace(start_latitude=BOSTON[0], start_longitude=BOSTON[1],
                           distance=1, num_sites=4, game_type=theme)
    with patch.object(selection, "walking_matrix", side_effect=matrix):
        stops = generate_locations(hunt, round_trip=True)
    assert len({s["name"] for s in stops}) == 4
    path = [BOSTON, *map(selection.point, stops), BOSTON]
    assert sum(distance(a, b) for a, b in zip(path, path[1:])) <= 1609.344


def test_bundled_accounts_are_scoped_and_isolated(local_hunts):
    rows = catalog.nearby(BOSTON, 5000, None, 0)
    sites = [s for s in rows if s.get("source") == "community_archive"]
    assert len(sites) >= 23
    for site in sites:
        assert site.get("wikipedia_title") or site["coordinate_source"].startswith("https://")
        for story in site["accounts"]:
            assert story["url"].startswith("https://")
            assert themes.describes_community(story["summary"]), site["name"]
    sites[0]["accounts"].clear()
    assert all(s["accounts"] for s in catalog._community_places())
    assert not any(s.get("name") in {r["name"] for r in sites}
                   for s in catalog.nearby((41.933, -73.997), 1609, None, 0))
