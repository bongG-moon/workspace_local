"""Read the totals from a text-only Claude Code /context response."""
from decimal import Decimal
import re


_COUNT = r'((?:[0-9]{1,3}(?:,[0-9]{3}){1,3}|[0-9]{1,10})(?:\.[0-9]{1,6})?[km]?)'
_TOTAL = re.compile(rf'(?:[-*] +)?Tokens *: *{_COUNT} */ *{_COUNT}(?: +tokens)?'
                    r' *\((<1|[0-9]{1,3}(?:\.[0-9]{1,3})?) *%\)', re.I)


def _tokens(count):
    unit = count[-1].lower()
    scale = {'k': 1000, 'm': 1000000}.get(unit, 1)
    return Decimal((count[:-1] if scale > 1 else count).replace(',', '')) * scale


def report_header(content):
    """Bound the work even when the command includes large inventories."""
    if isinstance(content, str):
        return content[:2049]
    head = ''
    if isinstance(content, list):
        for block in content[:8]:
            if isinstance(block, dict) and block.get('type') == 'text' and isinstance(block.get('text'), str):
                head += block['text'][:2049 - len(head)]
                if len(head) == 2049:
                    break
    return head


def parse_context_report(text: str) -> tuple[int, int] | None:
    """Read just the counts. Abbreviated counts are approximate."""
    report = parse_context_header(text)
    return report[1:] if report else None


def parse_context_header(text: str) -> tuple[str, int, int] | None:
    """Read the optional model name and totals from an explicit /context turn."""
    if not isinstance(text, str):
        return None
    # Only inspect the header, never search through the per-tool/category tables.
    head = text[:2048]
    if len(head) < len(text):
        head = head.rpartition('\n')[0]
    head = head.strip().removeprefix('<local-command-stdout>').removesuffix('</local-command-stdout>')
    lines = (s.strip().replace('**', '').replace('`', '') for s in head.splitlines() if s.strip())
    if not re.fullmatch(r'(?:#{1,6} +)?Context +Usage', next(lines, ''), re.I):
        return None
    line = next(lines, '')
    model = re.fullmatch(r'(?:[-*] +)?Model *: *(\S.{0,255})', line, re.I)
    if model:
        line = next(lines, '')
    match = _TOTAL.fullmatch(line)
    if not match:
        return None
    used, window = _tokens(match[1]), _tokens(match[2])
    if not (0 <= used <= window <= 2**31 - 1 and window and used == int(used) and window == int(window)):
        return None
    # The displayed counts and percentage can be rounded independently.
    percent = 100 * used / window
    if match[3] == '<1':
        if percent >= 1:
            return None
    else:
        shown = Decimal(match[3])
        if shown > 100 or abs(shown - percent) > 1:
            return None
    return (model[1] if model else ''), int(used), int(window)
