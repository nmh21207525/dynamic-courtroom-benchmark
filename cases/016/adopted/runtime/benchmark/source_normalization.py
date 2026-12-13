import re
from html.parser import HTMLParser

class TextParser(HTMLParser):
    BLOCKS = {"p", "div", "br", "h1", "h2", "h3", "h4", "li", "tr", "blockquote", "pre", "section"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.skip += 1
        if not self.skip and tag in self.BLOCKS:
            self.parts.append("\n\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.skip = max(0, self.skip - 1)
        if not self.skip and tag in self.BLOCKS:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)

def normalize(opinion):
    for field in ("html_with_citations", "html_columbia", "html_lawbox", "html_anon_2020", "html", "plain_text", "xml_harvard"):
        value = opinion.get(field)
        if not value or not value.strip():
            continue
        if field == "plain_text":
            text = value
        else:
            parser = TextParser()
            parser.feed(value)
            text = "".join(parser.parts)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        paragraphs = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text)]
        paragraphs = [p for p in paragraphs if p]
        if paragraphs:
            return field, paragraphs
    raise ValueError("Opinion has no usable full-text field; snippet is not a substitute.")
