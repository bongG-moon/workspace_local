# Included only in the isolated Test build, never the production bundle.
import collections as _dc
import threading as _dt
import time as _tm
import re as _re
_diag_lock = _dt.Lock()
_diag_rows = _dc.deque(maxlen=10000)
_diag_on = False
_diag_started = 0

def _diag_record(kind, **fields):
    if not _diag_on:
        return
    with _diag_lock:
        if _diag_on:
            _diag_rows.append({'ms': round((_tm.perf_counter()-_diag_started)*1000, 3), 'kind': kind, **fields})

def diagnostic_action(data, state):
    global _diag_on, _diag_started
    action = data.get('action')
    if action == 'start':
        with _diag_lock:
            _diag_rows.clear(); _diag_started = _tm.perf_counter(); _diag_on = True
        return {'ok': True, 'build': '4ced4e9-test2'}
    if action not in ('stop', 'save'):
        raise ValueError('Unknown diagnostic action')
    with _diag_lock:
        _diag_on = False
        rows = list(_diag_rows)
    if action == 'stop':
        return {'ok': True, 'count': len(rows)}
    # No arbitrary strings, request bodies, identities, paths or credentials.
    client = []
    allowed = {'pointerdown','pointerup','pointercancel','click','request','response','failure','longtask'}
    for row in data.get('events', [])[:5000]:
        if not isinstance(row, dict) or row.get('kind') not in allowed: continue
        safe = {'kind': row['kind']}
        for key in ('ms','duration','status','delay'):
            value = row.get(key)
            if type(value) in (int, float) and 0 <= value <= 1e9: safe[key] = value
        for key, values in {'target': ('delete','apply','drag','other'), 'action': ('cancel','apply_now','reorder','steer','enqueue','other')}.items():
            if row.get(key) in values: safe[key] = row[key]
        if type(row.get('disabled')) is bool: safe['disabled'] = row['disabled']
        client.append(safe)
    folder = state / 'test-diagnostics'
    folder.mkdir(exist_ok=True)
    # A single bounded export replaces the preceding diagnostic export.
    path = folder / 'AX-Workspace-Test-diagnostics.json'
    path.write_text(json.dumps({'build':'4ced4e9-test2','server':rows,'browser':client}, ensure_ascii=False), encoding='utf-8')
    return {'ok': True, 'path': str(path), 'count': len(rows)+len(client)}

_diag_write_original = ClaudeSession._write
_diag_handle_original = ClaudeSession.handle

def _diag_write(self, value):
    if _diag_on and value.get('type') in ('user','control_request'):
        subtype = value.get('request',{}).get('subtype')
        _diag_record('cli-send', frame=value['type'], interrupt=subtype=='interrupt', stopping=self.stopping, busy=self.busy)
    return _diag_write_original(self,value)

def _diag_handle(self, data):
    if _diag_on and data.get('type') in ('result','control_response'):
        fields = {'frame':data['type'], 'stopping':self.stopping,'busy':self.busy,'error':bool(data.get('is_error'))}
        if data['type']=='control_response':
            fields['ack'] = data.get('response',{}).get('subtype')=='success'
        else:
            texts = [data.get('result',''), *data.get('errors',[]) ]
            text = ' '.join(v for v in texts if isinstance(v,str))
            fields['ede'] = '[ede_diagnostic]' in text
            fields['promptStopped'] = 'the turn was stopped before its prompt was checked' in text
            for key in ('result_type','last_content_type','stop_reason'):
                match = _re.search(r'\b'+key+r'=([a-zA-Z_/]{1,32})\b', text)
                if match: fields[key] = match.group(1)
            fields['exitCode'] = self.process.poll() if self.process else None
        _diag_record('cli-receive', **fields)
    return _diag_handle_original(self,data)

ClaudeSession._write = _diag_write
ClaudeSession.handle = _diag_handle
