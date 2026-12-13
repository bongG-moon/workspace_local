"""Lexical discovery only. A link is not evidence of a write or permission to read."""
from __future__ import annotations

from pathlib import Path
import re
from urllib.parse import unquote


# Never discover destinations outside the portion shown by the bookmark picker.
MAX_TEXT = 12_000
MAX_LINKS = 24
_FENCE = re.compile(r'(`{3,}|~{3,})')
_TOKEN = re.compile(r'`+|!?\[([^\[\]]{1,256})\]\(')
_INVALID = re.compile(r'[\x00-\x1f\x7f\ud800-\udfff\u202a-\u202e\u2066-\u2069"<>|*?]')


def _destinations(text):
    fence = inline = ''
    for line in text.splitlines():
        stripped = line.lstrip(' >\t')
        marker = _FENCE.match(stripped)
        if fence:
            if marker and marker[1].startswith(fence) and not stripped[marker.end():].strip():
                fence = ''
            continue
        if marker:
            fence, inline = marker[1], ''
            continue
        if line.startswith(('    ', '\t')):
            continue
        pos = 0
        while token := _TOKEN.search(line, pos):
            pos = token.end()
            if token[0].startswith('`'):
                if not inline or inline == token[0]:
                    inline = '' if inline else token[0]
                continue
            if inline:
                continue
            # Consume the complete target even for images and rejected URLs.
            # A secondary '[...](...)' inside one is not a standalone link.
            start = pos
            if line.startswith('<', start):
                end = line.find('>)', start)
                if end < 0:
                    break
                raw, pos = line[start+1:end], end+2
            else:
                depth = 1
                while pos < len(line) and depth:
                    depth += (line[pos] == '(') - (line[pos] == ')')
                    pos += 1
                if depth:
                    break
                raw = line[start:pos-1]
            if (not token[0].startswith('!') and token[1].strip()
                    and (not token.start() or line[token.start()-1] != '\\')):
                yield raw


def linked_results(answer_text: str, root: Path) -> list[Path]:
    """Return unique, absolute in-workspace Markdown paths without touching disk."""
    if (not isinstance(answer_text, str) or not root.is_absolute()
            or '..' in root.parts or root.as_posix().startswith('//')):
        return []
    found = {}
    for raw in dict.fromkeys(_destinations(answer_text[:MAX_TEXT])):
        if not raw or len(raw) > 4096 or '#' in raw or re.search(r'%(?![0-9a-fA-F]{2})', raw):
            continue
        try:
            name = unquote(raw, errors='strict').replace('\\', '/')
        except UnicodeError:
            continue
        if (_INVALID.search(name) or '//' in name or name.endswith('/')
                or any(part.startswith('.') or part.endswith((' ', '.')) for part in name.split('/'))):
            continue
        # Do not let pathlib turn a rooted or drive-relative name into a path
        # under a different drive. Non-drive colons include schemes and streams.
        path = type(root)(name)
        if ((path.anchor and not path.is_absolute()) or ':' in name[len(path.drive):]
                or (path.drive and not re.fullmatch('[A-Za-z]:', path.drive))):
            continue
        candidate = root / path
        if candidate != root and candidate.is_relative_to(root) and len(str(candidate)) <= 4096:
            found[candidate] = None
            if len(found) == MAX_LINKS:
                break
    return list(found)
