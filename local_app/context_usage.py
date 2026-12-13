"""Use the session window for alerts, retaining the model capacity for display."""
import re
from typing import NamedTuple


def _count(value):
    return type(value) is int and 0 <= value <= 2**31 - 1


def usage_snapshot(used, window, model_window=None):
    if not _count(used) or not _count(window) or not window or used > window:
        return None
    result = {'usedTokens': used, 'windowTokens': window, 'percent': (100 * used + window // 2) // window}
    if _count(model_window) and model_window > window:
        result['modelWindowTokens'] = model_window
    return result


def normalize_snapshot(value):
    if isinstance(value, dict):
        return usage_snapshot(value.get('usedTokens'), value.get('windowTokens'), value.get('modelWindowTokens'))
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


class ContextSample(NamedTuple):
    session: str
    model: str
    message_id: str | None
    used: int
    window: int | None

    def for_result(self, data):
        if self.session != data.get('session_id') or data.get('isReplay'):
            return None
        # inputTokens/outputTokens here are cumulative. Use only the
        # capacity of the model that produced the last root response.
        models = data.get('modelUsage')
        model = models.get(self.model) if isinstance(models, dict) else None
        capacity = model.get('contextWindow') if isinstance(model, dict) else None
        return usage_snapshot(self.used, self.window if self.window is not None else capacity, capacity)


def capture_sample(data, message, previous=None):
    """An optional streamed start and its final assistant frame refer to one API call."""
    session = data.get('session_id')
    if not isinstance(session, str) or not 0 < len(session) <= 160 or not isinstance(message, dict):
        return None
    message_id = message.get('id')
    if not isinstance(message_id, str) or not 0 < len(message_id) <= 200:
        message_id = None
    detail = data.get('context_usage')  # Structured reply when the user invokes /context.
    if isinstance(detail, dict):
        snapshot = reported_usage(detail)
        if snapshot is not None:
            source = detail.get('model')
            model = source if isinstance(source, str) and len(source) <= 256 else ''
            return ContextSample(session, model, message_id, snapshot['usedTokens'], snapshot['windowTokens'])
    model = message.get('model')
    if not isinstance(model, str) or not 0 < len(model) <= 256:
        return None
    usage = message.get('usage')
    if usage is None and previous and message_id and (session, model, message_id) == previous[:3]:
        return previous
    if not isinstance(usage, dict):
        return None
    # Official statusline formula uses current input, including both cache
    # components. Output tokens are not part of that reading.
    values = (usage.get('input_tokens'), usage.get('cache_creation_input_tokens', 0),
              usage.get('cache_read_input_tokens', 0))
    if not all(_count(value) for value in values):
        return None
    return ContextSample(session, model, message_id, sum(values), None)
