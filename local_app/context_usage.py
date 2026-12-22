"""Measure usage against the full model capacity when the controller provides it."""
import re
import unicodedata
from typing import NamedTuple

from .context_report import parse_context_header, report_header


def _count(value):
    return type(value) is int and 0 <= value <= 2**31 - 1


_GROUPS = {
    'messages': 'messages', 'system_tools': 'tools', 'mcp_tools': 'tools',
    'mcp_instructions': 'tools', 'system_prompt': 'system', 'skills': 'skills',
    'memory_files': 'memory', 'custom_agents': 'other',
}
_SCOPES = {'project': 'project', 'local': 'project', 'user': 'user',
           'managed': 'managed', 'automem': 'auto', 'auto': 'auto'}
_FILE_LIMIT = 32
_PENDING_MODEL_LIMIT = 8


def _instructions(rows, *, native):
    files = []
    if not isinstance(rows, list):
        return files
    for row in rows[:_FILE_LIMIT]:
        if not isinstance(row, dict):
            continue
        name = row.get('path' if native else 'name')
        tokens = row.get('tokens')
        if not isinstance(name, str) or len(name) > 32767 or not _count(tokens):
            continue
        name = name.replace('\\', '/').rsplit('/', 1)[-1]
        # Only a display label survives. Paths, source bodies and arbitrary
        # controller strings never become links, tooltips or history fields.
        if (not 3 < len(name) <= 160 or not name.casefold().endswith('.md')
                or any(c in ':<>|"?*' or unicodedata.category(c).startswith('C') for c in name)):
            continue
        scope = row.get('type' if native else 'scope')
        files.append({'name': name, 'tokens': tokens,
                      'scope': _SCOPES.get(scope.lower(), 'unknown') if isinstance(scope, str) else 'unknown'})
    return files


def _breakdown(value, *, native):
    """Keep a bounded projection, never a copy of the CLI's display payload."""
    if not isinstance(value, dict):
        return None
    groups = {}
    if native:
        rows = value.get('categories')
        if isinstance(rows, list):
            for row in rows[:64]:
                if not isinstance(row, dict) or row.get('isDeferred') or row.get('is_deferred'):
                    continue
                key = row.get('id') or row.get('name')
                tokens = row.get('tokens')
                if not isinstance(key, str) or len(key) > 80 or not _count(tokens) or not tokens:
                    continue
                key = key.lower().replace(' ', '_')
                if key.endswith(('_buffer', '_deferred', '_(deferred)')) or key == 'free_space':
                    continue
                # Earlier CLIs lack stable ids. A missing kind is admissible
                # only for known loaded categories, never for arbitrary rows.
                if row.get('kind', 'used' if key in _GROUPS else None) != 'used':
                    continue
                group = _GROUPS.get(key, 'other')
                groups[group] = groups.get(group, 0) + tokens
        raw = value.get('memoryFiles', value.get('memory_files'))
    else:
        rows = value.get('groups')
        if isinstance(rows, dict):
            groups = {key: rows[key] for key in set(_GROUPS.values()) if _count(rows.get(key)) and rows[key]}
        raw = value.get('files')
    files = _instructions(raw, native=native)
    if not groups and not files:
        return None
    result = {'groups': groups, 'files': files}
    if (isinstance(raw, list) and len(raw) > _FILE_LIMIT) or (not native and value.get('limited') is True):
        result['limited'] = True
    return result


def usage_snapshot(used, window, model_window=None, *, estimated=False, breakdown=None):
    # A completed model request always has input. Some providers send all
    # zeroes when the current usage is unavailable, including in old history.
    if not _count(used) or not used or not _count(window) or not window or used > window:
        return None
    result = {'usedTokens': used, 'windowTokens': window}
    if estimated is True:
        result['estimated'] = True
    if breakdown:
        result['breakdown'] = breakdown
    # The async receiver correlates the pre-summary model capacity even
    # when the model and effective context windows happen to be identical.
    if _count(model_window) and (model_window > window or (breakdown and model_window == window)):
        result['modelWindowTokens'] = model_window
    capacity = result.get('modelWindowTokens', window)
    result['percent'] = (100 * used + capacity // 2) // capacity
    return result


def normalize_snapshot(value, *, live=False):
    """Disk history and reconnects retain counts only."""
    if isinstance(value, dict):
        return usage_snapshot(value.get('usedTokens'), value.get('windowTokens'),
                              value.get('modelWindowTokens'), estimated=value.get('estimated'),
                              breakdown=_breakdown(value.get('breakdown'), native=False) if live else None)
    return None


def supports_summary(version):
    # Older CLIs may silently interpret an unknown detail option as a full
    # (billable token-count API) request. Only use the tested summary protocol.
    # Verified with 2.1.306 and 2.1.346, including provider aliases.
    match = re.match(r'^v?(\d{1,5})\.(\d{1,5})\.(\d{1,5})(?:[\s+-]|$)', str(version).strip())
    return bool(match and tuple(map(int, match.groups())) >= (2, 1, 306))


def reported_usage(detail, model_window=None):
    """The control response uses camelCase, the /context frame uses snake_case."""
    if not isinstance(detail, dict):
        return None
    used = detail.get('totalTokens', detail.get('total_tokens'))
    window = detail.get('maxTokens', detail.get('max_tokens',
                        detail.get('rawMaxTokens', detail.get('raw_max_tokens'))))
    return usage_snapshot(used, window, model_window, breakdown=_breakdown(detail, native=True))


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
    if not isinstance(name, str) or not name or not isinstance(models, dict):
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


def _resolved_model(active_model, models):
    # Only follow a unique alias explicitly supplied by this controller.
    if not active_model or not models:
        return None
    matches = (row for row in models if isinstance(row, dict)
               and models_match(row.get('value'), active_model))
    row = next(matches, None)
    if row and next(matches, None) is None:
        return row.get('resolvedModel')
    return None


class ContextSample(NamedTuple):
    session: str
    model: str
    message_id: str | None
    used: int | None
    window: int | None
    estimated: bool = False
    input_counts: tuple[int, int, int] | None = None
    inline_window: int | None = None
    breakdown: dict | None = None
    pending_windows: dict | None = None

    def with_result_windows(self, data, active_model, models):
        """Keep only possible root limits until this turn's summary identifies its model."""
        rows = data.get('modelUsage', data.get('model_usage'))
        if self.session != data.get('session_id') or data.get('isReplay') or not isinstance(rows, dict):
            return self
        names = [_model_parts(name) for name in (self.model, active_model, _resolved_model(active_model, models))]
        windows = {}
        for key in rows:
            # An unsuffixed assistant name must not mask a different
            # explicit variant selected by the active controller.
            base, size = _model_parts(key)
            variants = [variant for name, variant in names if name == base]
            if not base or not variants or (size and any(v and v != size for v in variants)):
                continue
            if len(windows) >= _PENDING_MODEL_LIMIT:
                return self
            value = _model_window(rows, key)
            # Preserve ambiguous keys, never the cumulative usage or response body.
            windows[key] = {'contextWindow': value if _count(value) and value else None}
        return self._replace(pending_windows=windows or None)

    def for_summary(self, detail, capacity, active_model, models):
        """Use a self-contained reading for this turn, or refine its model limit."""
        if not isinstance(detail, dict):
            return None
        source = detail.get('model')
        same_model = models_match(source, self.model)
        resolved = _resolved_model(active_model, models)
        # capacity denotes a reading already published. A limit without a
        # count must not suppress the first reading or its failure event.
        limit = capacity
        if limit is None:
            limit = _model_window(self.pending_windows, self.model if source is None else source)
            # A self-alias cannot override a conflicting capacity suffix.
            if limit is None and resolved and _model_parts(active_model)[0] != _model_parts(resolved)[0]:
                if models_match(source, resolved):
                    limit = _model_window(self.pending_windows, active_model)
                elif models_match(source, active_model):
                    limit = _model_window(self.pending_windows, resolved)
            if limit is None and (same_model or source is None):
                limit = self.inline_window
        usage = reported_usage(detail, limit)
        if not usage:
            return None
        same_count = self.used is None or usage['usedTokens'] == self.used
        if capacity is not None and (usage['windowTokens'] > capacity or
                (usage['windowTokens'] == capacity and not usage.get('breakdown'))):
            return None
        if same_model and same_count:
            return usage
        # Gateways may return a backend deployment name and input-only
        # counts on assistant frames. Use the controller's total and session
        # window, never a capacity guessed from a model name.
        if models_match(source, active_model) or models_match(source, resolved):
            return usage
        if source is None and models_match(active_model, self.model) and same_count:
            return usage
        return None

    def for_result(self, data):
        if self.session != data.get('session_id') or data.get('isReplay'):
            return None
        # inputTokens/outputTokens here are cumulative. Use only the
        # capacity of the model that produced the last root response.
        capacity = _model_window(data.get('modelUsage', data.get('model_usage')), self.model)
        if capacity is None:
            capacity = self.inline_window
        return usage_snapshot(self.used, self.window if self.window is not None else capacity,
                              capacity, estimated=self.estimated, breakdown=self.breakdown)


_INPUT_FIELDS = ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens')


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
            return ContextSample(session, model, message_id, snapshot['usedTokens'], snapshot['windowTokens'],
                                 breakdown=snapshot.get('breakdown'))
    if context_command:
        if previous and previous.session == session and previous.window is not None:
            return previous
        report = parse_context_header(report_header(message.get('content')))
        if report:
            model, used, window = report
            if used:
                return ContextSample(session, model, None, used, window, estimated=True)
    model = message.get('model')
    if not isinstance(model, str) or not 0 < len(model) <= 256 or not model.strip() or model == '<synthetic>':
        return None
    usage = message.get('usage')
    if not message_id or not previous or (session, model, message_id) != previous[:3]:
        previous = None
    if usage is not None and not isinstance(usage, dict):
        return None
    usage = usage or {}
    inline = previous.inline_window if previous else None
    for source in (usage, message, data):
        window = source.get('contextWindow', source.get('context_window'))
        if _count(window) and window:
            inline = window
            break
    if previous and previous.inline_window != inline:
        previous = previous._replace(inline_window=inline)
    # Streaming usage fields are cumulative for a single model message.
    # Replace supplied components instead of adding a delta to previous usage.
    prior = previous.input_counts if previous else None
    if 'input_tokens' not in usage and prior is None:
        return previous or ContextSample(session, model, message_id, None, None, inline_window=inline)
    values = tuple(usage.get(key, old) for key, old in zip(_INPUT_FIELDS, prior or (0, 0, 0)))
    if not all(_count(value) for value in values):
        return None
    if previous and previous.used and not any(usage.get(key) for key in _INPUT_FIELDS):
        return previous
    # Keep the identity even when the count is missing so a matching
    # controller summary can supply the first actual reading.
    return ContextSample(session, model, message_id, sum(values) or None, None, input_counts=values, inline_window=inline)


def capture_delta(data, message_id, previous):
    """Accept only the active root stream's cumulative usage update."""
    event = data.get('event')
    if (not previous or previous.window is not None or not message_id or previous.message_id != message_id
            or previous.session != data.get('session_id') or data.get('parent_tool_use_id')
            or data.get('isReplay') or data.get('error')
            or not isinstance(event, dict) or event.get('type') != 'message_delta'
            or not isinstance(event.get('usage'), dict)):
        return previous
    for frame in (data, event):
        if frame.get('message_id', message_id) != message_id or frame.get('model', previous.model) != previous.model:
            return previous
    message = {'id': message_id, 'model': previous.model, 'usage': event.get('usage')}
    return capture_sample({'session_id': previous.session}, message, previous) or previous
