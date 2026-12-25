"""Structure-preserving historical document extraction."""

from html.parser import HTMLParser
from .historical_evidence import normalize

class HistoricalDocument(HTMLParser):
    BLOCKS = {
        "h1", "h2", "h3", "h4", "h5", "h6",
        "p", "li", "dd", "dt", "td", "th"
    }

    FURNITURE = {
        "nav", "footer", "header", "script",
        "style", "noscript", "svg", "figure",
        "figcaption", "button"
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.hidden = []
        self.current = None
        self.parts = []

    def flush(self):
        if self.current:
            text = " ".join("".join(self.parts).split())
            if text:
                self.blocks.append({
                    "tag": self.current,
                    "text": text
                })
        self.current = None
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.FURNITURE:
            if not self.hidden:
                self.flush()
            self.hidden.append(tag)
            return

        if self.hidden:
            return

        if tag in self.BLOCKS:
            self.flush()
            self.current = tag

        elif tag == "br" and self.current:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden and self.current:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return

        if tag == self.current:
            self.flush()

    def close(self):
        super().close()
        self.flush()


def extract(html):
    parser = HistoricalDocument()
    parser.feed(html)
    parser.close()
    return parser.blocks


def sections(blocks):
    result = []
    headings = []
    current = None

    for block in blocks:
        tag = block["tag"]

        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            level = int(tag[1])
            headings = [
                h for h in headings if h[0] < level
            ]
            headings.append((level, block["text"]))

            current = {
                "headings": [h[1] for h in headings],
                "blocks": []
            }
            result.append(current)

        else:
            if current is None:
                current = {"headings": [], "blocks": []}
                result.append(current)

            current["blocks"].append(block)

    return result


def property_matches(document, place):
    address = normalize(place.get("site_location"))

    names = [
        normalize(place.get("name")),
        *[
            normalize(a)
            for a in place.get("aliases", [])
            if isinstance(a, str)
        ]
    ]

    names = [
        n.removeprefix("former ")
        for n in names if n
    ]

    matches = []

    for section in document:
        heading = normalize(
            " ".join(section["headings"])
        )

        for i, block in enumerate(section["blocks"]):
            text = normalize(block["text"])

            address_match = bool(
                address and address in text
            )

            name_match = any(
                n in text for n in names
            )

            heading_match = any(
                n in heading for n in names
            )

            if address_match or name_match or heading_match:
                matches.append({
                    "headings": section["headings"],
                    "block_index": i,
                    "address_match": address_match,
                    "name_match": name_match,
                    "heading_match": heading_match,
                    "text": block["text"],
                })

    return matches
