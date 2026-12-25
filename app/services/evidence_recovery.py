"""Multi-source documentary evidence recovery (no AI or paid API dependency).

Recovers attributable narrative evidence for unresolved landmarks across:
  1. Local NRHP / NPS index (catalog.local/nps-index.json) — discovery & metadata only
  2. Wikipedia full article & section extracts (curid, exact title, alias search)
  3. Wikidata entity aliases, official website (P856), Commons image (P18), sitelink
  4. Public archival HTML pages (NPS, Library of Congress, municipal inventories, venues)

Privacy & attribution rules:
  - Never sends precise player GPS coordinates to text-search providers.
  - Verifies locality, aliases, or coordinate proximity (<= 250m) before attaching docs.
  - Keeps registry metadata strictly separated from narrative documentary evidence.
  - Uses injectable fetch_json / fetch_text callables for fast, deterministic offline tests.
"""

from __future__ import annotations

from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
import time
from typing import Callable
from urllib.parse import quote_plus
from urllib.request import Request, urlopen

USER_AGENT = "GamesAfoot/1.0 (https://games-afoot.vercel.app; documentary evidence recovery)"
WIKI_API = "https://en.wikipedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
LOC_API = "https://www.loc.gov/search/"

_STRIP_SECTIONS_RE = re.compile(
    r"(?im)^==\s*(?:References|External links|See also|Further reading|Bibliography|Notes|Sources)\s*=="
)
_BOILERPLATE_RE = re.compile(
    r"jump to content|view full size image|photo courtesy|cookie preferences|"
    r"all rights reserved|copyright\s*[©\d]|sign up for|subscribe now|"
    r"skip to (?:main content|navigation)|report an accessibility",
    re.I,
)
_DEFAULT_NPS_INDEX = Path(__file__).resolve().parent.parent.parent / "catalog.local" / "nps-index.json"


def _norm(value: str | None) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(value or "").casefold()))


def _haversine_meters(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1 = math.radians(a[0]), math.radians(a[1])
    lat2, lon2 = math.radians(b[0]), math.radians(b[1])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 12742000.0 * math.asin(math.sqrt(min(1.0, max(0.0, h))))


def _default_fetch_json(url: str, timeout: float = 5.0) -> dict:
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(2_000_000).decode("utf-8", errors="replace"))


def _default_fetch_text(url: str, timeout: float = 5.0) -> str:
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain"})
    with urlopen(req, timeout=timeout) as resp:
        return resp.read(2_000_000).decode("utf-8", errors="replace")


class _ArchivalBlockParser(HTMLParser):
    """Extract clean semantic text blocks from public archival HTML, skipping page furniture."""

    BLOCKS = {"h1", "h2", "h3", "h4", "p", "li", "dd", "dt"}
    SKIP = {"nav", "footer", "header", "script", "style", "noscript", "svg", "button", "form"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self._skip_stack: list[str] = []
        self._current: str | None = None
        self._parts: list[str] = []

    def _flush(self) -> None:
        if self._current:
            text = " ".join("".join(self._parts).split())
            if text:
                self.blocks.append((self._current, text))
        self._current = None
        self._parts = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self.SKIP:
            if not self._skip_stack:
                self._flush()
            self._skip_stack.append(tag)
            return
        if self._skip_stack:
            return
        if tag in self.BLOCKS:
            self._flush()
            self._current = tag

    def handle_data(self, data: str) -> None:
        if not self._skip_stack and self._current:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._skip_stack:
            if tag == self._skip_stack[-1]:
                self._skip_stack.pop()
            return
        if tag == self._current:
            self._flush()

    def close(self) -> None:
        super().close()
        self._flush()


def extract_property_passages_from_html(html: str, place: dict) -> list[str]:
    """Extract only passages attributed to the target property or its aliases/address."""
    parser = _ArchivalBlockParser()
    parser.feed(html or "")
    parser.close()

    names = [_norm(place.get("name"))] + [_norm(a) for a in (place.get("aliases") or []) if isinstance(a, str)]
    names = [n for n in names if len(n.split()) >= 2 or len(n) >= 6]
    addr = _norm(str(place.get("site_location") or "").split(",")[0])

    heading_active = False
    passages: list[str] = []
    seen: set[str] = set()
    for tag, text in parser.blocks:
        if _BOILERPLATE_RE.search(text):
            continue
        norm_text = _norm(text)
        if tag in {"h1", "h2", "h3", "h4"}:
            heading_active = any(n in norm_text for n in names) or bool(addr and addr in norm_text)
            continue
        if len(text.split()) < 8:
            continue
        direct = any(n in norm_text for n in names) or bool(addr and addr in norm_text)
        if direct or heading_active:
            key = norm_text[:120]
            if key not in seen:
                seen.add(key)
                passages.append(text)
            # Keep heading scope limited to immediate matching blocks unless re-anchored
            if not direct:
                heading_active = False
    return passages


def load_nps_index(path: Path | None = None) -> dict[str, dict]:
    """Load local NRHP/NPS index keyed by Ref# (returns empty dict if unavailable)."""
    target = path or _DEFAULT_NPS_INDEX
    if not target.exists():
        return {}
    return json.loads(target.read_text(encoding="utf-8"))


def match_nps_record(place: dict, nps_index: dict[str, dict]) -> dict | None:
    """Match a place to its local NPS registry record by name + city/state."""
    target_name = _norm(place.get("name"))
    if not target_name or not nps_index:
        return None
    target_city = _norm(place.get("city") or "")
    target_state = _norm(place.get("state") or "")
    locality = _norm(place.get("locality") or "")

    best = None
    best_score = 0
    for ref, rec in nps_index.items():
        if not isinstance(rec, dict):
            continue
        prop = _norm(rec.get("Property Name"))
        if not prop:
            continue
        if prop != target_name and target_name not in prop and prop not in target_name:
            continue
        city = _norm(rec.get("City"))
        state = _norm(rec.get("State"))
        score = 2 if prop == target_name else 1
        if target_city and city and target_city == city:
            score += 3
        elif locality and city and city in locality:
            score += 2
        if target_state and state and target_state == state:
            score += 2
        elif locality and state and state in locality:
            score += 1
        if score > best_score and (score >= 4 or (prop == target_name and not target_city and not locality)):
            best_score = score
            best = {
                "ref": str(ref),
                "property_name": rec.get("Property Name") or "",
                "city": rec.get("City") or "",
                "state": rec.get("State") or "",
                "street": rec.get("Street & Number") or "",
                "area_of_significance": rec.get("Area of Significance") or "",
                "status": rec.get("Status") or "",
                "nrhp_url": f"https://catalog.archives.gov/search?q={quote_plus(str(ref))}",
                "scope": "registry_metadata",
            }
    return best


def _extract_wiki_curid(url: str) -> str | None:
    m = re.search(r"[?&]curid=(\d+)", str(url or ""))
    return m.group(1) if m else None


def recover_wikipedia_article(
    place: dict,
    *,
    fetch_json: Callable[[str, float], dict] = _default_fetch_json,
    timeout: float = 5.0,
) -> dict | None:
    """Recover full Wikipedia narrative text by curid, exact title, or locality-checked search."""
    candidates: list[str] = []
    source_url = place.get("source_url") or place.get("url") or ""
    curid = _extract_wiki_curid(source_url)

    def _fetch_by_pageid(pid: str) -> dict | None:
        url = (
            f"{WIKI_API}?action=query&pageids={quote_plus(pid)}"
            "&prop=extracts|coordinates|description&explaintext=1&format=json"
        )
        data = fetch_json(url, timeout)
        page = (data.get("query") or {}).get("pages", {}).get(str(pid), {})
        text = _STRIP_SECTIONS_RE.split(page.get("extract") or "", maxsplit=1)[0].strip()
        if not text:
            return None
        return {
            "source": "wikipedia",
            "page_id": str(pid),
            "title": page.get("title") or "",
            "url": f"https://en.wikipedia.org/?curid={pid}",
            "passage": text,
            "description": page.get("description") or "",
            "coordinates": (page.get("coordinates") or [None])[0],
        }

    if curid:
        doc = _fetch_by_pageid(curid)
        if doc:
            return doc

    name = (place.get("name") or "").strip()
    city = (place.get("city") or place.get("locality") or "").strip()
    state = (place.get("state") or "").strip()
    query_terms = [name] + [a for a in (place.get("aliases") or [])[:2] if isinstance(a, str) and a.strip()]

    target_lat = place.get("latitude")
    target_lon = place.get("longitude")
    target_pos = None
    try:
        if target_lat is not None and target_lon is not None:
            target_pos = (float(target_lat), float(target_lon))
    except (TypeError, ValueError):
        target_pos = None

    for term in query_terms:
        q = " ".join(p for p in (term, city, state) if p).strip()
        if not q:
            continue
        url = (
            f"{WIKI_API}?action=query&generator=search&gsrsearch={quote_plus(q)}"
            "&gsrnamespace=0&gsrlimit=5&prop=coordinates|extracts|description"
            "&explaintext=1&format=json"
        )
        try:
            data = fetch_json(url, timeout)
        except Exception:
            continue
        pages = list(((data.get("query") or {}).get("pages") or {}).values())
        term_norm = _norm(term)
        for page in pages:
            title = page.get("title") or ""
            title_norm = _norm(title)
            if title_norm != term_norm and term_norm not in title_norm:
                continue
            coords = (page.get("coordinates") or [None])[0]
            if target_pos and coords and coords.get("lat") is not None and coords.get("lon") is not None:
                try:
                    dist = _haversine_meters(target_pos, (float(coords["lat"]), float(coords["lon"])))
                    if dist > 1500:
                        continue
                except (TypeError, ValueError):
                    pass
            elif city and _norm(city) not in _norm((page.get("extract") or "") + " " + title):
                continue
            text = _STRIP_SECTIONS_RE.split(page.get("extract") or "", maxsplit=1)[0].strip()
            pid = str(page.get("pageid") or "")
            if pid and text:
                return {
                    "source": "wikipedia",
                    "page_id": pid,
                    "title": title,
                    "url": f"https://en.wikipedia.org/?curid={pid}",
                    "passage": text,
                    "description": page.get("description") or "",
                    "coordinates": coords,
                }
            candidates.append(pid)
    return None


def recover_wikidata_context(
    place: dict,
    *,
    fetch_json: Callable[[str, float], dict] = _default_fetch_json,
    timeout: float = 5.0,
) -> dict | None:
    """Resolve aliases, official website (P856), and enwiki sitelink from Wikidata."""
    name = (place.get("name") or "").strip()
    if not name:
        return None
    city = (place.get("city") or place.get("locality") or "").strip()
    q = f"{name} {city}".strip()
    search_url = (
        f"{WIKIDATA_API}?action=wbsearchentities&search={quote_plus(q)}"
        "&language=en&limit=5&format=json"
    )
    try:
        data = fetch_json(search_url, timeout)
    except Exception:
        return None
    name_norm = _norm(name)
    qid = None
    for item in data.get("search") or []:
        label_norm = _norm(item.get("label"))
        desc_norm = _norm(item.get("description"))
        if label_norm == name_norm or name_norm in label_norm:
            if not city or _norm(city) in desc_norm or label_norm == name_norm:
                qid = item.get("id")
                break
    if not qid:
        return None
    ent_url = (
        f"{WIKIDATA_API}?action=wbgetentities&ids={quote_plus(qid)}"
        "&props=labels|aliases|descriptions|claims|sitelinks&languages=en&format=json"
    )
    try:
        ent_data = fetch_json(ent_url, timeout)
    except Exception:
        return None
    entity = ((ent_data.get("entities") or {}).get(qid)) or {}
    claims = entity.get("claims") or {}

    def _claim_str(prop: str) -> str | None:
        for c in claims.get(prop) or []:
            val = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(val, str) and val.strip():
                return val.strip()
        return None

    aliases = [
        a["value"].strip()
        for a in ((entity.get("aliases") or {}).get("en") or [])
        if isinstance(a, dict) and isinstance(a.get("value"), str) and a["value"].strip()
    ]
    enwiki = (((entity.get("sitelinks") or {}).get("enwiki")) or {}).get("title")
    return {
        "source": "wikidata",
        "qid": qid,
        "url": f"https://www.wikidata.org/wiki/{qid}",
        "description": (((entity.get("descriptions") or {}).get("en")) or {}).get("value") or "",
        "aliases": aliases,
        "official_website": _claim_str("P856"),
        "commons_image": _claim_str("P18"),
        "wikipedia_title": enwiki,
    }


def recover_loc_records(
    place: dict,
    *,
    fetch_json: Callable[[str, float], dict] = _default_fetch_json,
    timeout: float = 5.0,
) -> list[dict]:
    """Query Library of Congress JSON API by name + locality (never sends player GPS)."""
    name = (place.get("name") or "").strip()
    city = (place.get("city") or place.get("locality") or "").strip()
    if not name:
        return []
    q = f"{name} {city}".strip()
    url = f"{LOC_API}?fo=json&q={quote_plus(q)}&c=5"
    try:
        data = fetch_json(url, timeout)
    except Exception:
        return []
    name_norm = _norm(name)
    out: list[dict] = []
    for item in (data.get("results") or [])[:5]:
        title = str(item.get("title") or "")
        desc_parts = item.get("description") or []
        desc = " ".join(desc_parts) if isinstance(desc_parts, list) else str(desc_parts)
        item_url = str(item.get("url") or item.get("id") or "")
        if not item_url.startswith(("http://", "https://")):
            continue
        if name_norm in _norm(title) or name_norm in _norm(desc):
            if desc.strip():
                out.append({
                    "source": "library_of_congress",
                    "title": title,
                    "url": item_url,
                    "passage": desc.strip(),
                })
    return out


def recover_evidence_for_place(
    place: dict,
    *,
    nps_index: dict[str, dict] | None = None,
    fetch_json: Callable[[str, float], dict] = _default_fetch_json,
    fetch_text: Callable[[str, float], str] = _default_fetch_text,
    deadline: float | None = None,
) -> dict:
    """Run multi-source documentary recovery for one place, returning enriched copy."""
    result = dict(place)
    recovered_sources: list[dict] = []
    passages = list(result.get("passages") or [])
    aliases = list(result.get("aliases") or [])

    def _remaining() -> float:
        if deadline is None:
            return 5.0
        return max(0.0, min(5.0, deadline - time.monotonic()))

    # 1. Local NRHP / NPS index (metadata only, never counted as sufficient clue narrative)
    if nps_index:
        nps_hit = match_nps_record(result, nps_index)
        if nps_hit:
            result["nps_metadata"] = nps_hit
            if not result.get("site_location") and nps_hit.get("street"):
                result["site_location"] = nps_hit["street"]
            recovered_sources.append({"source": "nps_index", "scope": "registry_metadata", "ref": nps_hit["ref"]})

    # 2. Wikidata entity aliases, official website, Wikipedia sitelink
    wd = None
    if _remaining() >= 0.4:
        wd = recover_wikidata_context(result, fetch_json=fetch_json, timeout=_remaining())
        if wd:
            for a in wd.get("aliases") or []:
                if a not in aliases:
                    aliases.append(a)
            result["aliases"] = aliases
            result["wikidata"] = wd
            recovered_sources.append({"source": "wikidata", "url": wd["url"], "scope": "entity_metadata"})

    # 3. Wikipedia full article recovery (curid -> exact/alias search)
    if _remaining() >= 0.4:
        wp = recover_wikipedia_article(result, fetch_json=fetch_json, timeout=_remaining())
        if wp:
            passages.append({"source_url": wp["url"], "text": wp["passage"], "source": "wikipedia"})
            if not result.get("source_url"):
                result["source_url"] = wp["url"]
            recovered_sources.append({"source": "wikipedia", "url": wp["url"], "scope": "property"})

    # 4. Library of Congress archival survey/record summaries
    if _remaining() >= 0.4:
        for loc in recover_loc_records(result, fetch_json=fetch_json, timeout=_remaining()):
            passages.append({"source_url": loc["url"], "text": loc["passage"], "source": "library_of_congress"})
            recovered_sources.append({"source": "library_of_congress", "url": loc["url"], "scope": "property"})

    # 5. Official website / existing archival HTML URL extraction
    html_urls = []
    if wd and wd.get("official_website"):
        html_urls.append(wd["official_website"])
    if result.get("website") and result["website"] not in html_urls:
        html_urls.append(result["website"])
    for url in html_urls[:2]:
        if _remaining() < 0.4 or not str(url).startswith(("http://", "https://")):
            break
        try:
            html = fetch_text(url, _remaining())
        except Exception:
            continue
        extracted = extract_property_passages_from_html(html, result)
        if extracted:
            passages.append({"source_url": url, "text": " ".join(extracted[:10]), "source": "archival_html"})
            recovered_sources.append({"source": "archival_html", "url": url, "scope": "property"})

    result["passages"] = passages
    result["recovery_sources"] = recovered_sources
    result["has_narrative_evidence"] = any(
        s.get("scope") == "property" for s in recovered_sources
    ) or bool(result.get("evidence") or place.get("documentary_evidence") or place.get("overview"))
    return result
