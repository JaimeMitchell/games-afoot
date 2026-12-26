"""Bounded public website research. No player data or paid AI calls."""
import http.client
import ipaddress
import socket
import ssl
import re
import time
from html.parser import HTMLParser
from urllib.parse import urlsplit, urljoin
from . import themes

class Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.parts = []
    def handle_starttag(self, tag, attrs):
        if tag in ('script','style','nav','footer','header','noscript','svg'):
            self.skip += 1
        if tag in ('p','div','article','section','h1','h2','li','br'):
            self.parts.append('\n')
    def handle_endtag(self, tag):
        if tag in ('script','style','nav','footer','header','noscript','svg'):
            self.skip = max(0,self.skip-1)
        if tag in ('p','div','article','section','li'):
            self.parts.append('\n')
    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)

class PublicHTTPS(http.client.HTTPSConnection):
    def connect(self):
        addresses = socket.getaddrinfo(self.host, 443, type=socket.SOCK_STREAM)
        ips = [a[4][0] for a in addresses]
        if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):
            raise ValueError('Nonpublic address')
        raw = socket.create_connection((ips[0],443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise

def fetch(url, *, raw=False):
    if not url.startswith(('http://','https://')):
        url = 'https://' + url
    for _ in range(3):
        u = urlsplit(url)
        if u.scheme not in ('http','https') or not u.hostname or u.username or u.password or u.port not in (None,443,80):
            return ''
        conn = PublicHTTPS(u.hostname, timeout=2, context=ssl.create_default_context())
        try:
            conn.request('GET', (u.path or '/') + ('?'+u.query if u.query else ''), headers={'User-Agent':'GamesAfoot public place research','Accept':'text/html','Accept-Encoding':'identity'})
            r=conn.getresponse()
            if r.status in (301,302,303,307,308):
                url=urljoin('https://'+u.netloc+u.path,r.getheader('Location',''))
                continue
            if r.status != 200 or 'text/html' not in r.getheader('Content-Type',''):
                return ''
            html = r.read(250000).decode('utf-8','replace')
            if raw:
                return html
            parser=Text(); parser.feed(html)
            return '\n'.join(re.sub(r'\s+', ' ', line).strip() for line in ''.join(parser.parts).splitlines() if line.strip())[:9000]
        finally:
            conn.close()
    return ''


_TRANSACTIONAL = re.compile(
    r"\b(?:add to cart|buy now|checkout|in stock|"
    r"out of stock|free shipping|ships in|last one left|"
    r"subscribe now|select quantity|ships within)\b",
    re.I
)

_DOCUMENTARY = re.compile(
    r"\b(?:founded|established|opened|built|designed|"
    r"organized|formed|created|formerly|originally|"
    r"historic|history|heritage|activism|advocacy|"
    r"community|movement|liberation|served|"
    r"operated|occupied|renamed|relocated|"
    r"preserved|restored|since|dedicated)\b",
    re.I
)

# Contemporary cultural activity is documentary evidence too. Generic
# merchandise, transactions and page furniture remain excluded.
_CURRENT_CULTURE = re.compile(
    r"\b(?:hosts?|organizes?|organises?|presents?|runs?|provides?|supports?|"
    r"advocates?|celebrates?|sponsors?|holds?|showcases?|offers?)\b"
    r"[^.!?]{0,110}\b(?:workshops?|mutual aid|performances?|concerts?|exhibitions?|"
    r"protests?|rallies|marches|community|advocacy|rights|justice|"
    r"cultural events?|drag shows?|sex workers?|pride|art shows?|support groups?|"
    r"educational programs?|public programs?)\b", re.I
)

_ACTIVITY = re.compile(
    r"\b(?:hosts?|features?|exhibits?|presents?|performs?|stages?|teaches?|"
    r"organizes?|organises?|convenes?|offers?|runs?|provides?|supports?|"
    r"gathers?|meets?|celebrates?|sponsors?|serves?|advocates?|mentors?|"
    r"showcases?|funds?|distributes?|operates?|leads?|owns?|led|owned)\b", re.I
)


def _community_activity(sentence):
    return bool(_ACTIVITY.search(sentence) and themes.describes_community(sentence))


def documentary_text(text, name):
    if not text or name.casefold() not in text.casefold():
        return ""

    sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
    retained = []

    for sentence in sentences:
        sentence = sentence.strip()
        words = sentence.split()

        if not 5 <= len(words) <= 100:
            continue
        if _TRANSACTIONAL.search(sentence):
            continue
        if not (_DOCUMENTARY.search(sentence) or _CURRENT_CULTURE.search(sentence)
                or _community_activity(sentence)):
            continue
        if sentence not in retained:
            retained.append(sentence)

    return " ".join(retained)[:6000]


def _with_other_accounts(primary, records):
    """Keep distinct accounts from the same bounded lookup for other themes."""
    seen = {primary["documentary_evidence"]}
    others = []
    for record in records:
        evidence = record["documentary_evidence"]
        url = record.get("website_evidence_url")
        if evidence not in seen and url:
            others.append({"documentary_evidence": evidence, "website_evidence_url": url})
            seen.add(evidence)
    return {**primary, "evidence_sources": others} if others else primary


def research(url, name):
    from concurrent.futures import ThreadPoolExecutor, wait

    root = urlsplit(url)
    base = root.scheme + "://" + root.netloc

    candidates = list(dict.fromkeys([
        urljoin(base, "/about"),
        urljoin(base, "/history"),
        urljoin(base, "/about-us"),
        url
    ]))

    def evaluate(candidate):
        try:
            text = fetch(candidate)
        except (OSError, ValueError, http.client.HTTPException):
            return None

        if not text or name.casefold() not in text.casefold():
            return None

        evidence = documentary_text(text, name)
        if not evidence:
            return None

        sentences = re.split(r"(?<=[.!?])\s+|\n+", evidence)
        sentences = [x for x in sentences if x.strip()]

        score = (any(themes.describes_community(s) for s in sentences), len(sentences), len(evidence.split()))

        return score, {
            "website_evidence": text,
            "documentary_evidence": evidence,
            "website_evidence_url": candidate
        }

    executor = ThreadPoolExecutor(max_workers=4)

    try:
        jobs = [executor.submit(evaluate, u) for u in candidates]
        done, pending = wait(jobs, timeout=3)

        results = []

        for i, job in enumerate(jobs):
            if job not in done:
                continue
            result = job.result()
            if result:
                score, record = result
                results.append((score, -i, record))

        if results:
            best = max(results, key=lambda x: (x[0], x[1]))[2]
            return _with_other_accounts(best, (record for _, _, record in results))

        return {}

    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def website_url(place):
    tags = place.get("tags") or {}
    values = [
        place.get("website"),
        tags.get("website"),
        tags.get("contact:website"),
    ]
    websites = place.get("websites") or []
    if isinstance(websites, str):
        websites = [websites]
    if isinstance(websites, (list, tuple)):
        values.extend(websites)

    for value in values:
        if not isinstance(value, str):
            continue
        value = value.strip()
        if not value or len(value) >= 400:
            continue
        if "://" not in value:
            value = "https://" + value
        try:
            parsed = urlsplit(value)
            if (
                parsed.scheme in ("http", "https")
                and parsed.hostname
                and "." in parsed.hostname
                and not parsed.username
                and not parsed.password
                and parsed.port in (None, 80, 443)
            ):
                return value
        except ValueError:
            continue
    return None



def _valid_research_record(value):
    return (
        isinstance(value, dict)
        and isinstance(value.get("documentary_evidence"), str)
        and bool(value["documentary_evidence"].strip())
    )


def enrich(pool, settled, cache, end):
    from .providers import WEBSITE
    targets={}
    for p in pool:
        tags=p.get('tags') or {}
        url=website_url(p)
        if isinstance(url,str) and 0<len(url)<400:
            if not url.startswith(('http://','https://')): url='https://'+url
            key='website-v12:'+url+'|'+p['name']
            if len(key)<=512: targets.setdefault(key,(url,[]))[1].append(p)
    targets=dict(list(targets.items())[:24])
    if not targets or time.monotonic()>=end: return
    hits=cache.exchange(targets,deadline=min(end,time.monotonic()+.5))
    hits = {
        k: v for k, v in hits.items()
        if k in targets and _valid_research_record(v)
    } if isinstance(hits, dict) else {}

    jobs={k:lambda u=u,n=rows[0]['name']:research(u,n) for k,(u,rows) in targets.items() if k not in hits}
    website_end = min(end, time.monotonic() + 5)

    updates = settled(
        jobs, max(0, min(3.5, website_end-time.monotonic())),
        ttl=0, pool=WEBSITE
    ) if jobs else {}

    updates = {
        k: v for k, v in updates.items()
        if k in targets and _valid_research_record(v)
    } if isinstance(updates, dict) else {}

    remaining = website_end - time.monotonic()

    if remaining > .5:
        secondary = {
            k: lambda u=u, n=rows[0]['name']: research_linked_history(u,n)
            for k,(u,rows) in targets.items()
            if k not in hits and k not in updates
        }

        secondary = dict(list(secondary.items())[:4])

        linked = settled(
            secondary,
            max(0, website_end-time.monotonic()),
            ttl=0, pool=WEBSITE
        ) if secondary else {}

        for k, records in (
            linked.items() if isinstance(linked, dict) else ()
        ):
            if k not in targets:
                continue
            if isinstance(records, dict):
                records = [records]
            if not isinstance(records, (list, tuple)):
                continue
            records = [
                record for record in records
                if _valid_research_record(record)
            ]
            if not records:
                continue

            best = max(records, key=lambda record: len(record["documentary_evidence"].split()))
            updates[k] = _with_other_accounts(best, records)
    if updates: cache.exchange(updates=updates,deadline=end)
    for k,v in {**hits,**updates}.items():
        for p in targets[k][1]:
            previous = list(p.get("evidence_sources") or [])
            p.update(v)
            if v.get("evidence_sources"):
                p["evidence_sources"] = previous + [s for s in v["evidence_sources"] if s not in previous]
            # Preserve archive accounts; append public website text to existing summary.
            p['summary']='\n'.join(filter(None,(p.get('summary'),v.get('documentary_evidence'))))




def historical_links(html, url, limit=4):
    """Discover actual same-host documentary links."""
    from html.parser import HTMLParser
    from urllib.parse import urljoin, urlsplit, urldefrag

    class Links(HTMLParser):
        def __init__(self):
            super().__init__()
            self.links = []
            self.current = None
            self.words = []

        def handle_starttag(self, tag, attrs):
            if tag == "a":
                self.current = dict(attrs).get("href")
                self.words = []

        def handle_data(self, data):
            if self.current:
                self.words.append(data)

        def handle_endtag(self, tag):
            if tag == "a" and self.current:
                self.links.append((
                    self.current, " ".join(self.words)
                ))
                self.current = None

    parser = Links()
    parser.feed(html)

    origin = urlsplit(url)
    found = {}

    for href, label in parser.links:
        candidate = urldefrag(urljoin(url, href))[0]
        parts = urlsplit(candidate)

        if (
            parts.scheme not in ("http", "https")
            or parts.hostname != origin.hostname
            or parts.username or parts.password
            or parts.port not in (None, 80, 443)
            or parts.query
            or candidate == url
        ):
            continue

        text = label + " " + parts.path.replace("-", " ")

        score = sum(
            bool(re.search(pattern, text, re.I))
            for pattern in (
                r"\bhistory\b",
                r"\bheritage\b",
                r"\barchives?\b",
                r"\bour story\b",
                r"\bfounding\b",
                r"\banniversary\b",
                r"\babout\b",
                r"\btimeline\b",
                r"\bmilestones?\b",
                r"\blegacy\b",
                r"\b(?:programs?|events?|advocacy|community|exhibitions?|mission|culture)\b",
            )
        )

        if score:
            historical = bool(re.search(
                r"\b(?:history|heritage|archives?|timeline|"
                r"founding|anniversary|legacy|milestones?|programs?|events?|advocacy|community|exhibitions?|mission|culture)\b",
                text, re.I
            ))

            administrative = bool(re.search(
                r"\b(?:leadership|board members|job descriptions?|"
                r"officers|committee assignments|membership forms?)\b",
                text, re.I
            ))

            score += 10 * historical
            score -= 3 * administrative

            found[candidate] = max(
                score, found.get(candidate, -100)
            )

    return sorted(
        found, key=lambda u: (-found[u], u)
    )[:limit]


def research_linked_history(url, name):
    """Research actual documentary links with bounded concurrency."""
    from concurrent.futures import ThreadPoolExecutor, wait
    import time

    started = time.monotonic()

    try:
        html = fetch(url, raw=True)
        candidates = historical_links(html, url, limit=4)
    except (OSError, ValueError, http.client.HTTPException):
        return []

    def evaluate(candidate):
        try:
            text = fetch(candidate)
            evidence = documentary_text(text, name)

            if not evidence:
                return None

            sentences = re.split(r"(?<=[.!?])\s+|\n+", evidence)

            if not any(
                re.search(
                    r"\b(?:founded|established|organized|formed|"
                    r"opened|built|formerly|originally|"
                    r"relocated|renamed|preserved|restored|"
                    r"since|history|advocacy|activism|liberation)\b",
                    sentence, re.I
                ) or _CURRENT_CULTURE.search(sentence) or _community_activity(sentence)
                for sentence in sentences
            ):
                return None

            return {
                "website_evidence": text,
                "documentary_evidence": evidence,
                "website_evidence_url": candidate
            }
        except (OSError, ValueError, http.client.HTTPException):
            return None

    remaining = max(0, 6 - (time.monotonic() - started))

    if not candidates or not remaining:
        return []

    executor = ThreadPoolExecutor(max_workers=4)

    try:
        jobs = [executor.submit(evaluate, u) for u in candidates]
        done, pending = wait(jobs, timeout=remaining)

        results = []
        seen = set()

        for job in jobs:
            if job not in done:
                continue

            result = job.result()

            if result:
                evidence = result["documentary_evidence"]
                if evidence not in seen:
                    seen.add(evidence)
                    results.append(result)

        return results

    finally:
        executor.shutdown(wait=False, cancel_futures=True)
