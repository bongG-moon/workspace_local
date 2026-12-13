"""Use the session window for alerts, retaining the model capacity for display."""
import re
from typing import NamedTuple

from .context_report import parse_context_report, report_header


def _count(value):
    return type(value) is int and 0 <= value <= 2**31 - 1


def usage_snapshot(used, window, model_window=None, *, estimated=False):
    if not _count(used) or not _count(window) or not window or used > window:
        return None
    result = {'usedTokens': used, 'windowTokens': window, 'percent': (100 * used + window // 2) // window}
    if estimated is True:
        result['estimated'] = True
    if _count(model_window) and model_window > window:
        result['modelWindowTokens'] = model_window
    return result


def normalize_snapshot(value):
    if isinstance(value, dict):
        return usage_snapshot(value.get('usedTokens'), value.get('windowTokens'),
                              value.get('modelWindowTokens'), estimated=value.get('estimated'))
    return None


def supports_summary(version):
    # Older CLIs may silently interpret an unknown detail option as a full
    # (billable token-count API) request. Only use the tested summary protocol.
    match = re.match(r'^(\d{1,5})\.(\d{1,5})\.(\d{1,5})(?:\s|$)', str(version))
    return bool(match and tuple(map(int, match.groups())) >= (2, 1, 330))


def reported_usage(detail, model_window=None):
    """The control response uses camelCase, the /context frame uses snake_case."""
    if not isinstance(detail, dict):
        return None
    used = detail.get('totalTokens', detail.get('total_tokens'))
    window = detail.get('maxTokens', detail.get('max_tokens',
                        detail.get('rawMaxTokens', detail.get('raw_max_tokens'))))
    return usage_snapshot(used, window, model_window)


def _model_parts(name):
    if not isinstance(name, str) or not 0 < len(name) <= 256:
        return '', ''
    name = name.strip().casefold()
    suffix = re.search(r'\[(\d{1,6}(?:\.\d{1,3})?[km])\]$', name)
    return (name[:suffix.start()].rstrip(), suffix[1]) if suffix else (name, '')


def models_match(left, right):
    """A capacity suffix can be absent on one frame. It never supplies a token count."""
    a, a_size = _model_parts(left)
    b, b_size = _model_parts(right)
    return bool(a and a == b and (not a_size or not b_size or a_size == b_size))


def _model_window(models, name):
    if not name or not isinstance(models, dict):
        return None
    if name in models:
        model = models[name]
    else:
        # A worker or another model may also be present in the aggregate.
        candidates = (k for k in models if models_match(k, name))
        key = next(candidates, None)
        if key is None or next(candidates, None) is not None:
            return None
        model = models[key]
    if isinstance(model, dict):
        return model.get('contextWindow', model.get('context_window'))
    return None


class ContextSample(NamedTuple):
    session: str
    model: str
    message_id: str | None
    used: int | None
    window: int | None
    estimated: bool = False

    def for_result(self, data):
        if self.session != data.get('session_id') or data.get('isReplay'):
            return None
        # inputTokens/outputTokens here are cumulative. Use only the
        # capacity of the model that produced the last root response.
        capacity = _model_window(data.get('modelUsage', data.get('model_usage')), self.model)
        return usage_snapshot(self.used, self.window if self.window is not None else capacity,
                              capacity, estimated=self.estimated)


def capture_sample(data, message, previous=None, *, context_command=False):
    """An optional streamed start and its final assistant frame refer to one API call."""
    session = data.get('session_id')
    if not isinstance(session, str) or not 0 < len(session) <= 160 or not isinstance(message, dict):
        return None
    message_id = message.get('id')
    if not isinstance(message_id, str) or not 0 < len(message_id) <= 200:
        message_id = None
    detail = data.get('context_usage', data.get('contextUsage'))
    if isinstance(detail, dict):
        snapshot = reported_usage(detail)
        if snapshot is not None:
            source = detail.get('model')
            model = source if isinstance(source, str) and len(source) <= 256 else ''
            return ContextSample(session, model, message_id, snapshot['usedTokens'], snapshot['windowTokens'])
    if context_command:
        if previous and previous.session == session and previous.window is not None:
            return previous
        counts = parse_context_report(report_header(message.get('content')))
        if counts:
            return ContextSample(session, '', None, *counts, estimated=True)
    model = message.get('model')
    if not isinstance(model, str) or not 0 < len(model) <= 256 or not model.strip() or model == '<synthetic>':
        return None
    usage = message.get('usage')
    if usage is None and previous and message_id and (session, model, message_id) == previous[:3]:
        return previous
    if usage is None or isinstance(usage, dict) and 'input_tokens' not in usage:
        # No aggregate or inferred count. A matching summary can provide both values.
        return ContextSample(session, model, message_id, None, None)
    if not isinstance(usage, dict):
        return None
    # Official statusline formula uses current input, including both cache
    # components. Output tokens are not part of that reading.
    values = (usage.get('input_tokens'), usage.get('cache_creation_input_tokens', 0),
              usage.get('cache_read_input_tokens', 0))
    if not all(_count(value) for value in values):
        return None
    return ContextSample(session, model, message_id, sum(values), None)
