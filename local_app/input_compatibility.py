"""App-owned input policy; saving never changes a live WebView controller."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import threading
import uuid

from .history import read, safe


ENVIRONMENT_VARIABLE = 'AX_WORKSPACE_INPUT_COMPATIBILITY'
PROFILE_WARNING = '저장된 입력 호환성 선택을 읽지 못했습니다. 설정을 다시 저장하면 복구됩니다.'


def environment_override(source=None):
    """Only the existing explicit process-local 1/0 switches override a choice."""
    value = (os.environ if source is None else source).get(ENVIRONMENT_VARIABLE)
    return True if value == '1' else False if value == '0' else None


def validated(value):
    if not isinstance(value, dict) or set(value) != {'enabled'} or type(value['enabled']) is not bool:
        raise ValueError('입력 호환성 설정은 켜기 또는 끄기만 선택해 주세요.')
    return {'enabled': value['enabled']}


def input_environment(value):
    """Allowlisted, bounded machine facts only; never retain paths or raw errors."""
    value = value if isinstance(value, dict) else {}
    result = {}
    patterns = {
        'productName': r'[A-Za-z0-9 ()_.-]{1,100}',
        'editionId': r'[A-Za-z0-9]{1,40}',
        'displayVersion': r'[A-Za-z0-9.]{1,20}',
        'buildNumber': r'[0-9]{1,8}',
        'sdkAssemblyVersion': r'[0-9]{1,8}(?:\.[0-9]{1,8}){3}',
        'sdkFileVersion': r'[0-9]{1,8}(?:\.[0-9]{1,8}){3}',
        'runtimeVersion': r'[0-9]{1,8}(?:\.[0-9]{1,8}){3}',
    }
    for key, pattern in patterns.items():
        item = value.get(key)
        if key == 'buildNumber' and type(item) is int:
            item = str(item)
        result[key] = item if isinstance(item, str) and re.fullmatch(pattern, item) else None
    item = value.get('ubr')
    result['ubr'] = item if type(item) is int and 0 <= item <= 99999999 else None
    item = value.get('process64Bit')
    result['process64Bit'] = item if type(item) is bool else None
    for key in ('processArchitecture', 'osArchitecture'):
        item = value.get(key)
        result[key] = item if isinstance(item, str) and item in {'x86', 'x64', 'arm', 'arm64'} else None
    return result


class InputCompatibility:
    def __init__(self, state, *, environment=None):
        self.path = Path(state) / 'input-compatibility.json'
        self.lock = threading.Lock()
        self.preference = None
        self.warning = None
        self.override = environment_override(environment)
        try:
            self.preference = validated(read(self.path, 1024))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            self.warning = PROFILE_WARNING
        # A running server owns one startup request. Later saves must not change
        # an unopened/recreated host indirectly or interrupt active work.
        self.startup_enabled = (self.override if self.override is not None else
                                self.preference['enabled'] if self.preference is not None else
                                self.warning is None)
        self.startup_automatic = (self.override is None and self.preference is None
                                  and self.warning is None)

    def _snapshot(self, host):
        host = host if isinstance(host, dict) else {}
        available = host.get('ready') is True
        applied = host.get('applied') if available and type(host.get('applied')) is bool else None
        environment = input_environment(host.get('environment'))
        can_enable = bool(self.override is None and available and applied is not None
                          and host.get('profileVerified') is True)
        automatic = self.override is None and self.preference is None and self.warning is None
        enabled = self.preference['enabled'] if self.preference is not None else self.warning is None
        requested = self.override if self.override is not None else enabled
        reason_code, reason = None, None
        if not available:
            reason_code, reason = 'desktop_unavailable', '전용 앱 창에서 실제 입력 경로의 적용 상태를 확인할 수 있습니다.'
        elif not can_enable:
            reason_code, reason = 'host_unverified', '현재 입력 경로를 확인하기 전에는 새로 켤 수 없습니다. 끄기는 언제든 저장할 수 있습니다.'
        if self.override is not None:
            reason_code = 'environment_override'
            reason = '이번 실행은 별도로 지정한 입력 경로가 우선합니다. 저장한 선택은 이 실행 설정을 제거한 뒤 앱을 다시 시작할 때 적용됩니다.'
        return {
            'enabled': enabled, 'applied': applied, 'requested': requested,
            'automatic': automatic, 'requestedKnown': True,
            'restartRequired': applied is not None and requested != applied,
            'available': available, 'canEnable': can_enable, 'override': self.override,
            'source': 'environment' if self.override is not None else 'preference' if self.preference is not None else 'automatic' if automatic else 'default',
            'reason': reason, 'reasonCode': reason_code, 'warning': self.warning,
            'environment': environment,
        }

    def snapshot(self, host=None):
        with self.lock:
            return self._snapshot(host)

    def configure(self, value, host=None):
        preference = validated(value)
        with self.lock:
            # Keeping an existing choice after an update is not a new opt-in.
            # Turning off is always allowed, including a browser-only recovery.
            if (preference['enabled'] and not (self.preference and self.preference['enabled'])
                    and not self._snapshot(host)['canEnable']):
                raise ValueError('전용 앱 창의 현재 입력 경로를 확인한 뒤 입력 호환성을 켜 주세요. 끄기는 언제든 저장할 수 있습니다.')
            if preference != self.preference:
                temporary = self.path.with_name('.input-compatibility-' + uuid.uuid4().hex + '.tmp')
                try:
                    safe(self.path)
                    with safe(temporary).open('x', encoding='utf-8') as stream:
                        json.dump(preference, stream)
                    safe(self.path)
                    os.replace(safe(temporary), self.path)
                    self.preference = preference
                    self.warning = None
                except OSError as exc:
                    raise OSError('입력 호환성 설정을 저장하지 못했습니다. 이전 선택을 유지합니다.') from exc
                finally:
                    safe(temporary).unlink(missing_ok=True)
            return self._snapshot(host)


def main(argv=None):
    parser = argparse.ArgumentParser(description='앱을 완전히 종료한 후 저장된 입력 호환성을 끕니다. Windows 설정은 변경하지 않습니다.')
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--disable', action='store_true', required=True)
    args = parser.parse_args(argv)
    try:
        preference = InputCompatibility(args.state)
        preference.configure({'enabled': False})
    except (OSError, ValueError):
        parser.exit(1, '입력 호환성 설정을 저장하지 못했습니다. 앱을 완전히 종료하고 앱 상태 폴더와 접근 권한을 확인해 주세요.\n')
    print('다음 시작의 저장된 입력 호환성을 껐습니다. 별도 실행 환경 설정이 있다면 해당 설정을 제거해야 저장한 선택이 적용됩니다.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
