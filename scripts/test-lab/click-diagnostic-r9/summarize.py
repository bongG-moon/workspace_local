"""Summarize bounded observation coverage, not physical input matches or losses."""
import argparse
from bisect import insort
from collections import Counter
import json
import math
from pathlib import Path

# A full native ring has 4096 rows; allow its serialized batch while bounding reads.
MAX_LINE_CHARACTERS = 4 * 1024 * 1024
MAX_METADATA_CHARACTERS = 16384
MAX_COUNTER_KEYS = 1024
MAX_TARGETS = 64
MAX_MARKS = 16
MAX_TIMELINE_EVENTS = 128
BEFORE_MS = 1500
AFTER_MS = 1000
MESSAGES = {
    0x201: 'WM_LBUTTONDOWN', 0x202: 'WM_LBUTTONUP', 0x203: 'WM_LBUTTONDBLCLK',
    0x21: 'WM_MOUSEACTIVATE', 0x6: 'WM_ACTIVATE', 0x7: 'WM_SETFOCUS',
    0x8: 'WM_KILLFOCUS', 0x215: 'WM_CAPTURECHANGED', 0x1f: 'WM_CANCELMODE',
    0x246: 'WM_POINTERDOWN', 0x247: 'WM_POINTERUP',
}
WEB_EVENTS = {'pointerdown', 'pointerup', 'pointercancel', 'mousedown', 'mouseup',
              'click', 'gotpointercapture', 'lostpointercapture', 'focus', 'blur'}
ACTIVATION_RESULTS = {1: 'MA_ACTIVATE', 2: 'MA_ACTIVATEANDEAT',
                      3: 'MA_NOACTIVATE', 4: 'MA_NOACTIVATEANDEAT'}
MESSAGE_TIME_SOURCES = {1: 'low_level_mouse_hook_time32', 2: 'removed_queue_message_time32',
                        3: 'last_retrieved_thread_message_time32_sample',
                        4: 'last_retrieved_thread_message_time32_sample'}
WARNINGS = [
    'Queue removal and window-procedure hook observations are different boundaries. '
    'Hook installation or callbacks for another message do not prove release coverage.',
    'Successful real SendInput comparisons have shown WM_LBUTTONUP in the queue and '
    'DOM releases with no layer 3/4 WM_LBUTTONUP. Missing procedure-hook release rows '
    'alone do not prove that a window failed to receive a release.',
    'Timeline rows are independent observations, not automatically paired physical '
    'inputs. Focus/capture fields are callback-time samples, not historical destinations.',
    'Web callback time is aligned using each collection bracket and sample.now. '
    'eventTime is retained separately; the bracket uncertainty is not input latency.',
    'Layer 3/4 messageTime is GetMessageTime sampled in the callback and may belong '
    'to another queued message. It is not the original time of a sent message.',
    'Mouse-activation returns are observed only in layer 4 for WM_MOUSEACTIVATE. '
    'They describe that activation decision, not proof of a particular later release delivery.',
]


def number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def integer(value):
    return type(value) is int and 0 <= value <= 0xffffffffffffffff


def records(path):
    """Read twice without retaining raw batches; oversized lines are skipped whole."""
    with Path(path).open(encoding='utf-8-sig') as stream:
        while line := stream.readline(MAX_LINE_CHARACTERS + 1):
            if len(line) > MAX_LINE_CHARACTERS:
                while line and not line.endswith('\n'):
                    line = stream.readline(MAX_LINE_CHARACTERS + 1)
                yield None
                continue
            try:
                value = json.loads(line)
                if not isinstance(value, dict) or not isinstance(value.get('data'), dict):
                    raise ValueError('Invalid record envelope')
                yield value
            except (ValueError, RecursionError):
                yield None


def bounded_metadata(value, omitted):
    if len(json.dumps(value, ensure_ascii=False)) <= MAX_METADATA_CHARACTERS:
        return value
    omitted['metadata'] += 1
    return {'summaryOmitted': True, 'reason': 'metadata_size_limit'}


def increment(counter, key, omitted, label):
    if key in counter or len(counter) < MAX_COUNTER_KEYS:
        counter[key] += 1
    else:
        omitted[label] += 1


def native_key(event):
    if not isinstance(event, dict) or not all(integer(event.get(k)) for k in ('layer', 'message', 'pid')):
        return None
    if event['layer'] not in (1, 2, 3, 4) or event['message'] > 0xffff:
        return None
    return event['layer'], event['message'], event['pid']


def activation_result(event):
    value = event.get('mouseActivateResult')
    if (event.get('layer') == 4 and event.get('message') == 0x21
            and type(value) is int and value in ACTIVATION_RESULTS):
        return value
    # Older traces used a reserved zero field. Missing/undefined results stay unknown.
    return None


def timeline_rows(envelope, frequency):
    """No down/up matching. Yield only independently timed observations."""
    row = envelope['data']
    if row.get('kind') == 'native':
        for event in row.get('rows', []) if isinstance(row.get('rows'), list) else []:
            if native_key(event) is None or event['message'] not in MESSAGES or not integer(event.get('qpc')):
                continue
            value = {key: event[key] for key in ('qpc', 'hwnd', 'pid', 'tid', 'layer', 'messageTime',
                     'flags', 'focus', 'capture', 'foreground', 'leftDown', 'x', 'y')
                     if number(event.get(key))}
            value.update(source='native', message=hex(event['message']), messageName=MESSAGES[event['message']],
                         observedNativeMs=event['qpc'] * 1000 / frequency, clockUncertaintyMs=0,
                         messageTimeSource=MESSAGE_TIME_SOURCES[event['layer']])
            activation = activation_result(event)
            if activation is not None:
                value.update(mouseActivateResult=activation, mouseActivateResultName=ACTIVATION_RESULTS[activation])
            yield value
    elif row.get('kind') == 'web' and isinstance(row.get('sample'), dict):
        sample = row['sample']
        sent, received, now = row.get('sentQpc'), row.get('receivedQpc'), sample.get('now')
        if not (integer(sent) and integer(received) and received >= sent and number(now)):
            return
        midpoint = (sent + (received - sent) / 2) * 1000 / frequency
        uncertainty = (received - sent) * 500 / frequency
        for event in sample.get('events', []) if isinstance(sample.get('events'), list) else []:
            if (not isinstance(event, dict) or not isinstance(event.get('kind'), str)
                or event['kind'] not in WEB_EVENTS or not number(event.get('observedMs'))):
                continue
            aligned = midpoint + event['observedMs'] - now
            if not number(aligned):
                continue
            value = {key: event[key] for key in ('sequence', 'pressCandidate', 'eventTime', 'observedMs',
                     'pointerId', 'button', 'buttons', 'x', 'y') if number(event.get(key))}
            value.update({key: event[key] for key in ('trusted', 'focused', 'hidden', 'defaultPrevented')
                          if type(event.get(key)) is bool})
            target = event.get('target')
            if isinstance(target, dict):
                value['target'] = {key: val for key, val in target.items()
                                   if key in ('tag', 'id', 'sessionTitle', 'connected', 'disabled')
                                   and (val is None or type(val) is bool or isinstance(val, str) and len(val) <= 64)}
            value.update(source='web', kind=event['kind'], sentQpc=sent, receivedQpc=received,
                         sampleNow=now, observedNativeMs=aligned,
                         clockUncertaintyMs=uncertainty)
            if isinstance(sample.get('epoch'), str):
                value['webEpoch'] = sample['epoch'][:96]
            yield value


def summarize(path):
    native, web, pids, raw, omitted = (Counter() for _ in range(5))
    coverage, targets, marks = {}, [], []
    malformed, unaligned_web = 0, 0
    identity = final_health = None
    frequency = None
    for envelope in records(path):
        if envelope is None:
            malformed += 1
            continue
        row, bad = envelope['data'], False
        kind = row.get('kind')
        if kind == 'start':
            identity = bounded_metadata(row, omitted)
            candidate = row.get('qpcFrequency')
            if integer(candidate) and candidate > 0:
                frequency = candidate
        elif kind == 'native_target':
            if len(targets) < MAX_TARGETS:
                targets.append(bounded_metadata(row, omitted))
            else:
                omitted['targets'] += 1
        elif kind == 'user_mark':
            if not integer(envelope.get('qpc')):
                bad = True
            elif len(marks) < MAX_MARKS:
                marks.append(envelope['qpc'])
            else:
                omitted['marks'] += 1
        elif kind in ('native', 'raw', 'web'):
            sample = row.get('sample')
            if kind == 'web':
                items = sample.get('events', []) if isinstance(sample, dict) else []
                if sample is not None and not isinstance(sample, dict) or row.get('rows'):
                    bad = True
            else:
                items = row.get('rows', [])
            if not isinstance(items, list):
                bad, items = True, []
            for event in items:
                if kind == 'native':
                    key = native_key(event)
                    if key is None:
                        bad = True
                        continue
                    layer, message, pid = key
                    increment(native, (layer, message), omitted, 'nativeCounterRows')
                    increment(pids, (pid, layer), omitted, 'processCounterRows')
                    if layer in (2, 3, 4) and integer(event.get('hwnd')):
                        window_key = (pid, event['hwnd'], message)
                        if window_key not in coverage and len(coverage) >= MAX_COUNTER_KEYS:
                            omitted['windowMessageRows'] += 1
                        else:
                            counts = coverage.setdefault(window_key, Counter())
                            counts[layer] += 1
                            activation = activation_result(event)
                            if activation is not None:
                                counts['activation', activation] += 1
                elif kind == 'raw':
                    if not isinstance(event, dict) or not integer(event.get('flags')):
                        bad = True
                        continue
                    if event['flags'] & 1:
                        raw['down'] += 1
                    if event['flags'] & 2:
                        raw['up'] += 1
                else:
                    if not isinstance(event, dict) or not isinstance(event.get('kind'), str) or len(event['kind']) > 64:
                        bad = True
                        continue
                    increment(web, event['kind'], omitted, 'webCounterRows')
                    sent, received = row.get('sentQpc'), row.get('receivedQpc')
                    if (event['kind'] in WEB_EVENTS and not
                        (frequency and integer(sent) and integer(received) and received >= sent
                         and number(sample.get('now')) and number(event.get('observedMs')))):
                        unaligned_web += 1
        elif kind == 'health':
            final_health = bounded_metadata(row, omitted)
        malformed += int(bad)

    timelines = [dict(markIndex=i + 1, markQpc=qpc, beforeMs=BEFORE_MS, afterMs=AFTER_MS,
                      events=[], omittedEvents=0) for i, qpc in enumerate(marks)]
    if frequency:
        buckets = [(list(), list()) for _ in timelines]
        order = 0
        # Batches written after F8 may contain earlier DOM callbacks. Read again
        # without retaining all batches; do not match observations into clicks.
        for envelope in records(path):
            if envelope is None:
                continue
            for value in timeline_rows(envelope, frequency):
                order += 1
                for timeline, (before, after) in zip(timelines, buckets):
                    relative = value['observedNativeMs'] - timeline['markQpc'] * 1000 / frequency
                    uncertainty = value['clockUncertaintyMs']
                    if relative + uncertainty < -BEFORE_MS or relative - uncertainty > AFTER_MS:
                        continue
                    entry = dict(value, relativeToMarkMs=relative)
                    side = before if relative < 0 else after
                    insort(side, (relative, order, entry))
                    if len(side) > MAX_TIMELINE_EVENTS // 2:
                        side.pop(0 if relative < 0 else -1)
                        timeline['omittedEvents'] += 1
        for timeline, (before, after) in zip(timelines, buckets):
            timeline['events'] = [entry for _, _, entry in before + after]
    footer = Path(str(path) + '.summary.json')
    stop, malformed_footer = None, False
    if footer.exists():
        try:
            if footer.stat().st_size > MAX_LINE_CHARACTERS:
                raise ValueError('Oversized stop summary')
            stop = bounded_metadata(json.loads(footer.read_text(encoding='utf-8-sig')), omitted)
            if not isinstance(stop, dict):
                raise ValueError('Invalid stop summary')
        except (ValueError, RecursionError):
            stop, malformed_footer = None, True
    host = (identity or {}).get('pid')
    foreign_callbacks = sum(n for (pid, layer), n in pids.items() if pid != host and layer in (3, 4))
    windows = []
    for (p, h, m), counts in sorted(coverage.items()):
        value = dict(callbackPid=p, hwnd=h, message=hex(m), messageName=MESSAGES.get(m, 'other'),
                     queueRemovedCount=counts[2], beforeHookCount=counts[3], afterHookCount=counts[4])
        if m == 0x21:
            value['mouseActivationResults'] = [dict(value=code, name=name, count=counts['activation', code])
                for code, name in ACTIVATION_RESULTS.items() if counts['activation', code]]
            value['afterHookActivationResultUnavailable'] = counts[4] - sum(counts['activation', code] for code in ACTIVATION_RESULTS)
        windows.append(value)
    return dict(identity=identity,
                native=[dict(layer=l, message=hex(m), count=n) for (l, m), n in sorted(native.items())],
                callbackProcesses=[dict(pid=p, layer=l, count=n) for (p, l), n in sorted(pids.items())],
                web=dict(web), raw=dict(raw), targets=targets, malformedLines=malformed,
                crossProcessWindowProcedureCoverage='observed_for_listed_messages' if foreign_callbacks else 'not_observed_or_unsupported',
                releaseDeliveryVerdict='requires_per_input_review_not_counter_subtraction',
                finalHealth=final_health, stop=stop,
                windowMessageCoverage=windows, nativeMessageTimeSources=MESSAGE_TIME_SOURCES,
                coverageWarnings=WARNINGS, markedTimelines=timelines,
                timelineClock='native_qpc_with_per_web_collection_bracket' if frequency else 'unavailable_no_valid_qpc_frequency',
                unalignedWebEvents=unaligned_web, malformedFooter=malformed_footer,
                summaryLimits=dict(maxMarks=MAX_MARKS, maxEventsPerMark=MAX_TIMELINE_EVENTS,
                    maxCounterKeys=MAX_COUNTER_KEYS, maxTargets=MAX_TARGETS,
                    maxLineCharacters=MAX_LINE_CHARACTERS, maxMetadataCharacters=MAX_METADATA_CHARACTERS,
                    omitted=dict(omitted)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    text = json.dumps(summarize(args.report), ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text, encoding='utf-8')
    else:
        print(text)
