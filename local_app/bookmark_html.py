"""Read a bounded text excerpt of an HTML report, without rendering or running it."""
from __future__ import annotations

import codecs
from html.parser import HTMLParser
from io import StringIO
import json
import re


# A self-contained report may start with several MiB of embedded font CSS.
MAX_BYTES = 16 * 1024 * 1024
_CHUNK = 32 * 1024
_MAX_TOKEN = 64 * 1024
_BLOCKS = frozenset('article aside blockquote br dd div dl dt figcaption figure footer '
                    'h1 h2 h3 h4 h5 h6 header hr li main ol p pre section summary table tr ul'.split())
_VOID = frozenset('area base br col embed hr img input link meta param source track wbr'.split())
_OMIT = frozenset('iframe noscript object script style template title textarea'.split())
_INVISIBLE = re.compile(r'(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\b', re.I)
_CONTROLS = re.compile(r'[\x00-\x08\x0b\x0e-\x1f]')


class _Full(Exception):
    pass


class _Report(HTMLParser):
    def __init__(self, limit):
        super().__init__(convert_charrefs=True)
        self.limit = limit
        self.out = StringIO()
        self.gap = ''
        self.skip = None
        self.depth = 0
        self.graph = None
        self.tags = 0

    def handle_starttag(self, tag, attrs):
        self.tags += 1
        if self.tags > 100_000:
            raise ValueError('Too many tags in HTML report')
        if self.skip:
            if self.skip == tag:
                self.depth += 1
            return
        if tag in _VOID and tag not in ('br', 'hr'):
            return
        fields = dict(attrs)
        hidden = ('hidden' in fields or (fields.get('aria-hidden') or '').lower() == 'true'
                  or _INVISIBLE.search(fields.get('style') or ''))
        if tag in _OMIT or hidden and tag not in _VOID:
            self.skip = tag
            self.depth = 1
            if (tag == 'script' and not hidden and 'src' not in fields
                    and (fields.get('type') or '').strip().lower() == 'application/json'):
                self.graph = StringIO()
        elif tag in _BLOCKS:
            self.gap = '\n'
        elif tag in ('td', 'th') and self.gap != '\n':
            self.gap = '\t'

    def handle_endtag(self, tag):
        if self.skip:
            if self.skip == tag:
                self.depth -= 1
                if not self.depth:
                    self.skip = None
                    if self.graph is not None:
                        self._append_graph()
        elif tag in _BLOCKS:
            self.gap = '\n'

    def _append_graph(self):
        # Select only inert structured graph fields, never executable JS or
        # unrelated application state held in the same JSON object.
        raw, self.graph = self.graph.getvalue(), None
        try:
            fields = json.loads(raw)
        except (ValueError, RecursionError):
            return
        if isinstance(fields, dict) and isinstance(fields.get('nodes'), list):
            graph = {k: fields[k] for k in ('nodes', 'edges', 'links') if isinstance(fields.get(k), list)}
            try:
                text = json.dumps(graph, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
                text.encode('utf-8')
            except (ValueError, RecursionError):
                return
            self.gap = '\n'
            self.handle_data(text)
            self.gap = '\n'

    def handle_data(self, data):
        if self.skip:
            if self.graph is not None:
                if self.graph.tell() + len(data) > _MAX_TOKEN:
                    self.graph = None
                else:
                    self.graph.write(data)
            return
        if not data:
            return
        if data[0].isspace() and not self.gap:
            self.gap = ' '
        text = ' '.join(data.split())
        if text:
            if self.out.tell():
                text = self.gap + text
            left = self.limit - self.out.tell()
            self.out.write(text[:left])
            if len(text) > left:
                raise _Full
            self.gap = ' ' if data[-1].isspace() else ''

    def feed(self, data):
        super().feed(data)
        # HTMLParser buffers raw text until </style> or </script>. Discard the
        # ignored prefix between chunks, keeping a split closing tag intact.
        if len(self.rawdata) > _MAX_TOKEN:
            if not getattr(self, 'cdata_elem', None):
                raise ValueError('Oversized HTML token')
            self.graph = None
            self.rawdata = self.rawdata[-128:]


def _read(stream, encoding, limit):
    parser = _Report(limit)
    decoder = codecs.getincrementaldecoder(encoding)()
    try:
        remaining = MAX_BYTES
        while True:
            block = stream.read(min(_CHUNK, remaining + 1))
            remaining -= len(block)
            if remaining < 0:
                raise ValueError('HTML report grew past its size limit')
            text = decoder.decode(block, final=not block)
            if _CONTROLS.search(text):
                raise ValueError('Binary HTML report')
            parser.feed(text)
            if not block:
                break
        parser.close()
    except _Full:
        return parser.out.getvalue().rstrip(), True
    except AssertionError as exc:
        raise ValueError('Malformed HTML report') from exc
    return parser.out.getvalue(), False


def extract(stream, limit=4000):
    """Extract from an already authorized, seekable binary file. Leave it open."""
    if type(limit) is not int or limit < 1 or stream.seek(0, 2) > MAX_BYTES:
        raise ValueError('Invalid HTML excerpt size')
    stream.seek(0)
    bom = stream.read(2)
    stream.seek(0)
    if bom in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        return _read(stream, 'utf-16', limit)
    try:
        return _read(stream, 'utf-8-sig', limit)
    except UnicodeDecodeError:
        stream.seek(0)
        return _read(stream, 'cp949', limit)
