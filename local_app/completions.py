"""Bounded metadata suggestions for the current task, without running the CLI."""
from __future__ import annotations

from collections import deque
from collections import OrderedDict
import copy
import hashlib
import os
from pathlib import Path
import re
import stat
import time
import threading
import unicodedata

from .artifacts import DOCUMENT_TYPES, EXCLUDED, ARCHIVE_FILE_TYPES, REFERENCE_FILE_TYPES
from .windows_paths import redirects_path, workspace_path

MAX_ATTACHMENTS = 12
MAX_SAVED_ATTACHMENTS = 200
MAX_COMMANDS = 1000
_COMMAND = re.compile(r'[\w][\w.:-]{0,199}', re.UNICODE)
_COMMAND_DIRECTORY = re.compile(r'[\w.][\w.-]*', re.UNICODE)
_WORDS = re.compile(r'[\W_]+', re.UNICODE)
_COMMAND_DESCRIPTION = '현재 업무 연결에서 보고한 명령'
_AMBIGUOUS_COMMAND_DESCRIPTION = _COMMAND_DESCRIPTION + ' · 같은 호출명은 하나로 표시'
# These entries explain only known terminal/dialog commands if a CLI version
# reports them. Never classify every built-in as terminal-only: the SDK exposes
# /clear, /compact, /context, /usage and argument forms of other commands, and
# the live runtime list remains the source of available invocations. Checked:
# https://code.claude.com/docs/en/agent-sdk/slash-commands
# https://code.claude.com/docs/en/headless and /docs/en/commands (2026-09-29).
_TERMINAL_COMMANDS = {
    'login': '로그인은 기존 Claude 터미널에서 진행해 주세요.',
    'logout': '로그아웃은 기존 Claude 터미널에서 진행해 주세요.',
    'permissions': '이번 연결의 승인 방식은 상단 승인 모드에서 선택할 수 있습니다.',
    'allowed-tools': '이번 연결의 승인 방식은 상단 승인 모드에서 선택할 수 있습니다.',
    'theme': '이 앱의 화면은 Workspace 디자인을 사용합니다.',
    'terminal-setup': '앱에서는 Shift+Enter로 줄을 바꿀 수 있습니다.',
    'keybindings': '터미널 키 설정은 기존 Claude 터미널에서 변경해 주세요.',
}


class CompletionDiscovery:
    """Short-lived, bounded metadata cache; never starts Claude or a plugin.

    A separate key for each exact folder prevents an earlier task's project
    skills from leaking into the home composer. The lock coalesces overlapping
    keystrokes while an uncached inventory is being read.
    """
    def __init__(self, client, *, ttl=5., max_contexts=8):
        self.client, self.ttl, self.max_contexts = client, ttl, max_contexts
        self._cache, self._lock = OrderedDict(), threading.Lock()

    def invalidate(self, workspace=None):
        key = os.path.normcase(str(workspace)) if workspace else None
        with self._lock:
            self._cache.pop(key, None)

    def clear(self):
        with self._lock:
            self._cache.clear()

    def inventory(self, workspace=None):
        key = os.path.normcase(str(workspace)) if workspace else None
        with self._lock:
            now = time.monotonic()
            cached = self._cache.get(key)
            if cached and now - cached[0] < self.ttl:
                self._cache.move_to_end(key)
                return copy.deepcopy(cached[1])
            try:
                snapshot = self.client.completion_inventory(workspace)
                if not isinstance(snapshot, dict) or not isinstance(snapshot.get('skills'), list):
                    raise ValueError('Invalid completion inventory')
            except (ValueError, OSError, UnicodeError, TypeError):
                snapshot = {'skills': [], 'skillsLimited': True}
            self._cache[key] = (time.monotonic(), snapshot)
            self._cache.move_to_end(key)
            while len(self._cache) > self.max_contexts:
                self._cache.popitem(last=False)
            return copy.deepcopy(snapshot)


def _text(value, limit):
    if (not isinstance(value, str) or len(value) > limit
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        return None
    try:
        value.encode('utf-8')
    except UnicodeError:
        return None
    return value


def _identity(kind, value):
    return kind + '-' + hashlib.sha256(value.encode('utf-8')).hexdigest()[:24]


def _runtime_command_name(name):
    """Accept CLI-reported nested skills without treating names as file paths."""
    if '/' not in name:
        return _COMMAND.fullmatch(name) is not None
    # Claude names nested skills as apps/web:deploy. Only the CLI may supply
    # that qualified name; installed metadata retains its native validator.
    # No path is resolved or traversed, and an ordinary bad/command is invalid.
    directory, separator, command = name.partition(':')
    return bool(separator and _COMMAND.fullmatch(command)
                and all(part not in {'.', '..'} and _COMMAND_DIRECTORY.fullmatch(part)
                        for part in directory.split('/')))


# Fallbacks for CLI releases that report built-ins without their aliases.
# /fork and /branch, and /simplify and /code-review, have distinct meanings.
_COMMAND_FAMILIES = (
    ('usage', 'cost', 'stats'), ('clear', 'reset', 'new'), ('loop', 'proactive'),
    ('changelog', 'release-notes'), ('usage-credits', 'extra-usage'),
    ('config', 'settings'), ('doctor', 'checkup'), ('rename', 'name'),
    ('list-agents', 'peers'), ('code-review', 'review'),
)
_LOCAL_ACTIONS = frozenset({
    'model', 'effort', 'permissions', 'allowed-tools', 'mcp', 'plugin', 'skills', 'skill',
    'ax-help', 'btw', 'tasks', 'branch', 'export', 'memory', 'diff', 'invisible',
    'rewind', 'undo', 'checkpoint', 'mcp-skills', 'earlier-results', 'add-dir', 'ultracode',
})
_BUILTIN_NAMES = frozenset(name for family in _COMMAND_FAMILIES for name in family) | {
    'compact', 'context', 'status', 'goal', 'recap', 'verify', 'autocompact',
}


def excluded_command(value):
    """Reserve exactly /fast, not similarly named skills or model options."""
    name = value.get('name') if isinstance(value, dict) else value
    return isinstance(name, str) and name.removeprefix('/').casefold() == 'fast'


def checked_command_token(text):
    """Reject excluded commands before a connection, schedule or interrupt."""
    if not isinstance(text, str) or not text.lstrip().startswith('/'):
        return ''
    name = text.split(None, 1)[0][1:]
    if name.casefold() == 'fast':
        raise ValueError('AX Workspace에서는 /fast 명령을 사용할 수 없어요.')
    return name if len(name) <= 200 and _runtime_command_name(name) else ''


def _command_rows(connection):
    raw = connection.get('slashCommands')
    flags = connection.get('reported')
    if not (isinstance(flags, dict) and flags.get('commands') is True and isinstance(raw, list)):
        return {}
    rows = {}
    for value in raw[:MAX_COMMANDS]:
        if excluded_command(value):
            continue
        entry = value if isinstance(value, dict) else {'name': value}
        name = entry.get('name')
        if isinstance(name, str) and len(name) <= 201:
            name = name.removeprefix('/')
            if name and len(name) <= 200 and _runtime_command_name(name):
                if name in rows:
                    entry = {'ambiguous': True, 'supported': rows[name].get('supported') is not False
                             and entry.get('supported') is not False}
                rows[name] = entry
    return rows


def command_aliases(connection, rows=None):
    """Use only same-connection evidence. Never infer aliases from descriptions."""
    rows = _command_rows(connection) if rows is None else rows
    candidates = {}
    skills = connection.get('skills')
    skill_names = set()
    if isinstance(skills, list):
        for skill in skills[:MAX_COMMANDS]:
            name = skill.get('name') if isinstance(skill, dict) else skill
            if isinstance(name, str):
                skill_names.add(name.removeprefix('/'))

    def eligible(name):
        row = rows[name]
        return (not row.get('ambiguous') and row.get('builtin') is not False
                and (row.get('builtin') is True or name not in skill_names))

    for name, row in rows.items():
        aliases = row.get('aliases')
        if not isinstance(aliases, list) or not eligible(name):
            continue
        for alias in aliases[:32]:
            if not isinstance(alias, str) or len(alias) > 200:
                continue
            alias = alias.removeprefix('/')
            if (excluded_command(alias) or alias in rows or alias in _LOCAL_ACTIONS or alias in skill_names
                    or not _COMMAND.fullmatch(alias) or name in _LOCAL_ACTIONS):
                continue
            if alias in _BUILTIN_NAMES and not any(alias in family and name in family for family in _COMMAND_FAMILIES):
                continue
            if len(candidates) >= MAX_COMMANDS and alias not in candidates:
                continue
            if row.get('builtin') is True or any(alias in family and name in family for family in _COMMAND_FAMILIES):
                candidates[alias] = name if candidates.get(alias, name) == name else None
    for family in _COMMAND_FAMILIES:
        target = next((name for name in family if name in rows and eligible(name)), None)
        # Older /review can be a single-pass skill, not the multi-agent
        # /code-review. Only the CLI itself may declare that reverse mapping.
        if target and target != 'review':
            for alias in family:
                if alias not in rows and alias not in skill_names:
                    candidates.setdefault(alias, target)
    return {alias: name for alias, name in candidates.items() if name}


def command_restriction(name, connection):
    terminal = connection.get('terminalSlashCommands')
    if name in _TERMINAL_COMMANDS or isinstance(terminal, list) and name in terminal:
        return '이 명령은 Claude Code 터미널에서만 사용할 수 있어요.'
    return ''


def route_command(text, connection, *, has_attachments=False):
    """Validate again at dispatch, including saved requests and changed command lists."""
    name = checked_command_token(text)
    if not name:
        return text
    connection = connection or {}
    args = text.lstrip()[len(name)+1:]
    lower = name.lower()
    if lower in _LOCAL_ACTIONS or (args.strip() == '--help' and lower in _BUILTIN_NAMES):
        raise ValueError('이 명령은 업무 입력창에서 직접 사용해 주세요.')
    rows = _command_rows(connection)
    if name not in rows and lower in _BUILTIN_NAMES:
        name = lower
    target = name if name in rows else command_aliases(connection, rows).get(name)
    if not target or connection.get('connected') is False:
        raise ValueError('현재 연결에서 이 명령의 지원 여부를 확인할 수 없어 전송하지 않았어요. 명령어 목록을 확인해 주세요.')
    if args.strip() == '--help' and target != name:
        raise ValueError('명령어 목록에서 사용법을 확인해 주세요.')
    reason = command_restriction(name, connection) or command_restriction(target, connection)
    if reason or rows[target].get('supported') is False:
        raise ValueError(reason or '현재 연결에서 사용할 수 없는 명령입니다.')
    # The server appends selected file paths to the command as extra arguments.
    if has_attachments and target in {'clear', 'reset', 'new'}:
        raise ValueError('이 명령은 첨부 자료 없이 실행해 주세요. 첨부는 그대로 두었습니다.')
    return '/' + target + args


def _fold(value):
    # Match composed and decomposed Korean text alike, without changing the
    # exact path or invocation returned to the caller.
    return unicodedata.normalize('NFC', value.replace('\\', '/')).casefold()


def _match_rank(row, query):
    label = _fold(row['label'])
    slash = 'invocation' in row
    value = label.removeprefix('/') if slash else label
    name = value.rsplit(':' if slash else '/', 1)[-1]
    if not query or value == query or (not slash and name == query):
        return 0
    if value.startswith(query) or name.startswith(query):
        return 1
    if any(word.startswith(query) for word in _WORDS.split(value) if word):
        return 2
    if query in value:
        return 3
    # Search descriptions only after invocation matches. Generic UI copy and
    # conflicting descriptions are not command metadata to search against.
    description = row['description']
    if (slash and description not in {_COMMAND_DESCRIPTION, _AMBIGUOUS_COMMAND_DESCRIPTION}
            and query in _fold(description)):
        return 4
    return None


def _rank(row, query):
    label = _fold(row['label'])
    return (_match_rank(row, query), label, row['id'])


def _absolute(value):
    if not _text(value, 32767):
        raise ValueError('파일의 전체 경로를 확인해 주세요.')
    candidate = Path(value)
    if not candidate.is_absolute() or '..' in candidate.parts:
        raise ValueError('파일의 전체 경로를 확인해 주세요.')
    # Reject redirection before resolve can erase evidence of a junction/link.
    workspace_path(candidate)
    return candidate.resolve(strict=True)


def _file_row(path, root):
    if path.is_relative_to(root):
        label = path.relative_to(root).as_posix()
        description = '업무 폴더의 파일'
    else:
        label = path.name
        description = '직접 선택한 파일 · ' + str(path.parent)
    return {'id': _identity('file', os.path.normcase(str(path))), 'label': label,
            'description': description, 'path': str(path), 'supported': True}


def _files(item, request, query, *, safe_suffixes, max_items, max_entries,
           max_directories, max_depth, deadline):
    root = _absolute(item.get('workspace'))
    if not root.is_dir():
        raise ValueError('현재 업무 폴더를 확인해 주세요.')
    suffixes = frozenset(safe_suffixes) & REFERENCE_FILE_TYPES
    rows, limited = {}, False

    def add(path, info):
        if (not stat.S_ISREG(info.st_mode) or redirects_path(info)
                or path.suffix.lower() not in suffixes or not _text(str(path), 32767)):
            return
        row = _file_row(path, root)
        if _match_rank(row, query) is not None:
            rows[row['id']] = row

    # Explicit attachments may be outside the workspace, but their siblings are
    # never enumerated. Prefer this small set before spending the scan budget.
    saved = item.get('attachments', [])
    if not isinstance(saved, list):
        saved, limited = [], True
    if len(saved) > MAX_SAVED_ATTACHMENTS:
        limited = True
    selected = request.get('attachments', []) + saved[-MAX_SAVED_ATTACHMENTS:]
    seen = set()
    for value in selected:
        if time.monotonic() >= deadline:
            limited = True
            break
        if not isinstance(value, str) or value in seen:
            continue
        seen.add(value)
        try:
            path = _absolute(value)
            add(path, path.lstat())
        except (OSError, ValueError, RuntimeError):
            limited = True  # Deleted or no longer safely accessible.

    pending = deque([(root, 0)])
    directories, entries = 1, 0
    while pending:
        if time.monotonic() >= deadline:
            limited = True
            break
        directory, depth = pending.popleft()
        try:
            # Recheck a queued directory before enumerating it. File selection
            # and send independently revalidate paths; this reads no contents.
            if _absolute(str(directory)) != directory:
                limited = True
                continue
            with os.scandir(directory) as children:
                for child in children:
                    if entries >= max_entries or time.monotonic() >= deadline:
                        return _finish(rows.values(), query, max_items, True)
                    entries += 1
                    if child.name.startswith('.') or child.name.casefold() in EXCLUDED:
                        continue
                    try:
                        info = child.stat(follow_symlinks=False)
                        if redirects_path(info):
                            continue
                        path = Path(child.path)
                        if stat.S_ISDIR(info.st_mode):
                            if depth < max_depth and directories < max_directories:
                                pending.append((path, depth + 1))
                                directories += 1
                            else:
                                limited = True
                        elif (stat.S_ISREG(info.st_mode) and path.suffix.lower() in suffixes
                              and path.resolve(strict=True).parent == directory):
                            add(path, info)
                    except (OSError, ValueError, RuntimeError):
                        limited = True
        except (OSError, ValueError, RuntimeError):
            limited = True
    return _finish(rows.values(), query, max_items, limited)


def _finish(rows, query, max_items, limited):
    ordered = sorted(rows, key=lambda row: _rank(row, query))
    return {'items': ordered[:max_items], 'limited': limited or len(ordered) > max_items}


def _slash(item, query, max_items, deadline, *, alias_query=''):
    bridge, connection = item.get('bridge'), item.get('connection')
    if (bridge is None or getattr(bridge, 'closed', True)
            or not getattr(bridge, 'process', None) or bridge.process.poll() is not None):
        return {'items': [], 'limited': True, 'connectRequired': True}
    if not isinstance(connection, dict):
        return {'items': [], 'limited': True}
    reported = connection.get('reported')
    raw = connection.get('slashCommands')
    if (not isinstance(reported, dict) or reported.get('commands') is not True
            or not isinstance(raw, list)):
        return {'items': [], 'limited': True}
    rows, limited = {}, len(raw) > MAX_COMMANDS
    for value in raw[:MAX_COMMANDS]:
        if time.monotonic() >= deadline:
            limited = True
            break
        entry = {'name': value} if isinstance(value, str) else value
        if not isinstance(entry, dict):
            limited = True
            continue
        name = _text(entry.get('name'), 201)
        name = name.removeprefix('/') if name else ''
        if excluded_command(name):
            continue
        if not _runtime_command_name(name):
            limited = True
            continue
        invocation = '/' + name
        # The exact runtime name is the invocation. Arbitrary invocation fields
        # or descriptions cannot inject arguments or another command.
        reason = _TERMINAL_COMMANDS.get(name.casefold())
        blocked = command_restriction(name, connection)
        if entry.get('supported') is False and not blocked:
            blocked = '현재 연결에서 사용할 수 없는 명령입니다.'
        description = _text(entry.get('description', ''), 800) or _COMMAND_DESCRIPTION
        row = {'id': _identity('slash', invocation), 'label': invocation,
               'description': description, 'invocation': invocation,
               'supported': not (reason or blocked), 'source': 'runtime',
               'scope': 'folder', 'availability': 'reported'}
        if reason:
            row['reason'] = '이 앱의 대화 입력에서는 지원하지 않습니다. ' + reason
        elif blocked:
            row['reason'] = blocked
            if entry.get('supported') is False:
                row['axKind'] = '안내'
        old = rows.get(invocation)
        if old and not old['supported']:
            row.update(supported=False, reason=old['reason'], axKind=old.get('axKind', '터미널'))
        if old and old['description'] != description:
            # A single CLI invocation cannot choose between identically named
            # sources. Do not present an arbitrary source as the selected one.
            row['description'] = _AMBIGUOUS_COMMAND_DESCRIPTION
        rows[invocation] = row
    # Keep the initial list short. Show alternate spellings only when searched.
    if alias_query:
        aliases = connection.get('commandAliases')
        if not isinstance(aliases, dict):
            aliases = command_aliases(connection)
        for alias, target in aliases.items():
            if excluded_command(alias):
                continue
            source = rows.get('/' + target)
            if source and alias.casefold().startswith(alias_query.casefold()) and '/' + alias not in rows:
                invocation = '/' + alias
                rows[invocation] = {**source, 'id': _identity('slash', invocation),
                                    'invocation': invocation, 'label': invocation,
                                    'description': '/' + target + '와 같은 명령', 'aliasFor': target}
                blocked = command_restriction(alias, connection)
                if blocked:
                    rows[invocation].update(supported=False, reason=blocked, axKind='터미널')
    # Inspect the bounded runtime list before trimming. A later exact match
    # must not be crowded out by the first matching descriptions or names.
    matches = (row for row in rows.values() if _match_rank(row, query) is not None)
    return _finish(matches, query, max_items, limited)


def _discovered_slash(snapshot, query, max_items, *, workspace=None):
    """Installed names are insertion candidates, not runtime availability claims."""
    candidates, rows = {}, {}
    raw = snapshot.get('skills', [])
    limited = snapshot.get('skillsLimited') is True or len(raw) > MAX_COMMANDS
    for entry in raw[:MAX_COMMANDS]:
        if not isinstance(entry, dict):
            continue
        name = _text(entry.get('invocation'), 201)
        name = name.removeprefix('/') if name else ''
        if excluded_command(name) or not _COMMAND.fullmatch(name):
            continue  # Internal/library references cannot invent slash names.
        storage = entry.get('storageScope')
        if storage not in {'personal', 'company', 'project'} or (not workspace and storage == 'project'):
            continue
        invocation = '/' + name
        candidates.setdefault(invocation, []).append(entry)
    for invocation, entries in candidates.items():
        # Resolve exact native names before filtering visibility. A private
        # personal skill shadows a public project skill of the same name; the
        # hidden personal row must not accidentally expose its project alias.
        # Plugin installation scope does not establish which version is loaded.
        # Keep those collisions ambiguous until the CLI reports the invocation.
        if all(entry.get('source') in {'user', 'project'} and not entry.get('pluginNamespace')
               for entry in entries):
            priority = max(entry.get('source') == 'user' for entry in entries)
            entries = [entry for entry in entries if (entry.get('source') == 'user') == priority]
        if any(entry.get('userInvocable') is not True for entry in entries):
            continue
        entry = entries[0]
        storage = entry.get('storageScope')
        row = {'id': _identity('slash', invocation), 'label': invocation,
               'description': _text(entry.get('description', ''), 800) or '설치 메타데이터에서 발견한 항목',
               'invocation': invocation, 'supported': True, 'source': 'installed',
               'scope': 'folder' if storage == 'project' else 'common',
               'availability': 'discovered'}
        if len(entries) > 1:
            row['description'] = '같은 호출명의 설치 항목이 있습니다. 실제 연결에서 적용되는 항목을 확인합니다.'
            row['scope'] = 'folder' if workspace else 'common'
        rows[invocation] = row
    matches = (row for row in rows.values() if _match_rank(row, query) is not None)
    return {**_finish(matches, query, max_items, limited), 'discovery': True}


def workspace_commands(result, query):
    """Add UI actions at the HTTP boundary, separately from CLI discovery."""
    query = _fold(str(query).strip().removeprefix('/'))
    commands = {'model': '현재 업무의 모델 선택 · /model 모델명',
                'skill': '스킬 사용 상태 관리',
                'skills': '스킬 사용 상태 관리 · Claude 표준 설정',
                'plugin': '설치된 플러그인 사용 여부 관리',
                'mcp': '연결된 MCP 서버와 도구 상태 확인',
                'permissions': '현재 업무의 승인 모드 선택'}
    if query and 'allowed-tools'.startswith(query):
        commands['allowed-tools'] = '/permissions와 같은 승인 모드 선택'
    if query and any(name.startswith(query) for name in commands):
        result = {**result, 'connectRequired': False}
    rows = [item for item in result['items'] if item.get('invocation') not in {'/' + name for name in commands}]
    for name, description in commands.items():
        row = {'id': _identity('slash', '/' + name), 'label': '/' + name, 'invocation': '/' + name,
               'description': description, 'supported': True, 'source': 'workspace',
               'scope': 'session', 'availability': 'local'}
        if _match_rank(row, query) is not None:
            rows.append(row)
    return {**result, **_finish(rows, query, 40, result.get('limited', False))}


def _session_controls(result, connection, query, max_items):
    """Expose the app's session control only when this connection supports it."""
    capabilities = connection.get('capabilities')
    if not isinstance(capabilities, dict) or capabilities.get('setEffort') is not True:
        return result
    row = {'id': _identity('slash', '/effort'), 'label': '/effort', 'invocation': '/effort',
           'description': '현재 연결의 Effort 선택 · /effort high처럼 입력 · auto는 기존 설정 상속',
           'supported': True, 'source': 'workspace', 'scope': 'session', 'availability': 'local'}
    rows = [item for item in result['items'] if item.get('invocation') != '/effort']
    if _match_rank(row, query) is not None:
        rows.append(row)
    return {**result, **_finish(rows, query, max_items, result.get('limited', False))}


def complete(item, request, *, safe_suffixes=REFERENCE_FILE_TYPES, max_items=40,
             max_entries=3000, max_directories=128, max_depth=4, seconds=.1,
             discovery=None):
    """Return metadata from a validated task snapshot, without a persistent cache.

    The server owns authentication and task/workspace validation. Deadline checks
    bound traversal between filesystem operations; they cannot interrupt an OS
    filesystem call. A supplied discovery provider reads only bounded metadata
    through its short-lived cache, including skills installed after the current
    CLI connection started. It never starts a subprocess.
    """
    if not isinstance(item, dict) or not isinstance(request, dict):
        raise ValueError('추천할 업무와 입력 내용을 확인해 주세요.')
    kind = request.get('kind')
    if kind not in {'file', 'slash', 'command'}:
        raise ValueError('파일 또는 명령 추천을 선택해 주세요.')
    query = _text(request.get('query', ''), 512)
    if query is None:
        raise ValueError('검색어는 줄바꿈 없이 512자 이내로 입력해 주세요.')
    attachments = request.get('attachments', [])
    if (not isinstance(attachments, list) or len(attachments) > MAX_ATTACHMENTS
            or any(not _text(value, 32767) for value in attachments)):
        raise ValueError('파일은 전체 경로로 한 번에 12개까지 선택할 수 있습니다.')
    query = _fold(query.strip().removeprefix('@' if kind == 'file' else '/'))
    max_items = max(1, min(40, int(max_items)))
    deadline = time.monotonic() + max(0., min(.5, float(seconds)))
    if kind in {'slash', 'command'}:
        # Merge before matching or trimming: a runtime name must keep its
        # description/support state even when only a conflicting installed
        # description matches. An exact new skill must also outrank the first
        # page of broader runtime matches.
        result = _slash(item, '', MAX_COMMANDS, deadline, alias_query=query)
        bridge = item.get('bridge')
        live = (bridge is not None and not getattr(bridge, 'closed', True)
                and getattr(bridge, 'process', None) and bridge.process.poll() is None)
        connection = item.get('connection')
        connection = connection if isinstance(connection, dict) else {}
        reported = connection.get('reported')
        reported = reported if isinstance(reported, dict) else {}
        authoritative = (live and reported.get('commands') is True
                         and isinstance(connection.get('slashCommands'), list))
        if discovery is not None:
            workspace = item.get('workspace')
            fallback = _discovered_slash(discovery.inventory(workspace), '', MAX_COMMANDS,
                                         workspace=workspace)
            rows = {row['invocation']: row for row in fallback['items']}
            rows.update((row['invocation'], row) for row in result['items']
                        if not row.get('aliasFor') or row['invocation'] not in rows)
            matches = [row for row in rows.values() if _match_rank(row, query) is not None]
            # An absent runtime report does not make a complete installed
            # metadata scan incomplete. Both sources retain their own evidence
            # labels; discovery never claims the CLI has loaded a new skill.
            limited = fallback['limited'] or (authoritative and result['limited'])
            combined = _finish(matches, query, max_items, limited)
            if not authoritative or any(row['source'] == 'installed' for row in combined['items']):
                combined['discovery'] = True
            if result.get('connectRequired'):
                combined['connectRequired'] = True
            result = combined
        else:
            matches = (row for row in result['items'] if _match_rank(row, query) is not None)
            result = {**result, **_finish(matches, query, max_items, result['limited'])}
        return _session_controls(result, connection, query, max_items) if live else result
    # Query text is only a filter, never a path to traverse. In particular, no
    # '..', absolute path, wildcard, or catalog folder widens the task scope.
    return _files(item, request, query, safe_suffixes=safe_suffixes,
                  max_items=max_items, max_entries=max(1, min(3000, int(max_entries))),
                  max_directories=max(1, min(128, int(max_directories))),
                  max_depth=max(0, min(4, int(max_depth))), deadline=deadline)
