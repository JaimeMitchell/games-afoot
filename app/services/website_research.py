"""Bounded public website research. No player data or paid AI calls."""
import http.client
import ipaddress
import socket
import ssl
import re
import time
from html.parser import HTMLParser
from urllib.parse import urlsplit, urljoin

class Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.parts = []
    def handle_starttag(self, tag, attrs):
        if tag in ('script','style','nav','footer','header','noscript','svg'):
            self.skip += 1
        if tag in ('p','div','article','section','h1','h2','li','br'):
            self.parts.append(' ')
    def handle_endtag(self, tag):
        if tag in ('script','style','nav','footer','header','noscript','svg'):
            self.skip = max(0,self.skip-1)
        if tag in ('p','div','article','section','li'):
            self.parts.append(' ')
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

def fetch(url):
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
            parser=Text(); parser.feed(r.read(250000).decode('utf-8','replace'))
            return re.sub(r'\s+',' ',''.join(parser.parts)).strip()[:9000]
        finally:
            conn.close()
    return ''

def research(url, name):
    # Require a recognizable venue name in the source; never use AI memory as evidence.
    for candidate in (urljoin(url.rstrip('/')+'/', 'about'), url):
        try:
            text=fetch(candidate)
        except (OSError, ValueError, http.client.HTTPException):
            continue
        if name.casefold() in text.casefold() and len(text.split()) >= 35:
            return {'website_evidence':text, 'website_evidence_url':candidate}
    return {}

def enrich(pool, settled, cache, end):
    targets={}
    for p in pool:
        tags=p.get('tags') or {}
        url=p.get('website') or tags.get('website') or tags.get('contact:website')
        if isinstance(url,str) and 0<len(url)<400:
            if not url.startswith(('http://','https://')): url='https://'+url
            key='website-v1:'+url+'|'+p['name']
            if len(key)<=512: targets.setdefault(key,(url,[]))[1].append(p)
    targets=dict(list(targets.items())[:24])
    if not targets or time.monotonic()>=end: return
    hits=cache.exchange(targets,deadline=min(end,time.monotonic()+.5))
    jobs={k:lambda u=u,n=rows[0]['name']:research(u,n) for k,(u,rows) in targets.items() if k not in hits}
    updates=settled(jobs,max(0,min(4,end-time.monotonic())),ttl=0) if jobs else {}
    updates={k:v for k,v in updates.items() if v}
    if updates: cache.exchange(updates=updates,deadline=end)
    for k,v in {**hits,**updates}.items():
        for p in targets[k][1]:
            p.update(v)
            # Preserve archive accounts; append public website text to existing summary.
            p['summary']=' '.join(filter(None,(p.get('summary'),v.get('website_evidence'))))
