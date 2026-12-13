"""Record reviewed user-facing notes before regenerating the source manifest."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workspace_publisher.config import PublisherError, checked_version, safe_path
from workspace_publisher.release_notes import MAX_NOTES, record_release


# The publisher and older update dialogs display literal text. Numbered topics
# and their indented lists also render as nested lists on GitHub.
TEMPLATE = """{{이번 업데이트로 어떤 일을 더 쉽게 할 수 있는지 한 문장으로 소개하세요.}}

1. {{새 기능이나 달라진 점}}
   - {{어디에서 무엇을 할 수 있는지 화면에 보이는 이름으로 설명하세요.}}
   - {{필요하면 실제 사용 예시를 한 문장으로 덧붙이세요.}}

2. {{사용하기 편해진 점}}
   - {{어떤 상황에서 겪던 불편이 어떻게 달라졌는지 적으세요.}}

{{필요한 조치나 기존 자료에 미치는 영향이 있으면 안내하세요.}}
"""


def main(argv=None):
    parser = argparse.ArgumentParser(description='Prepare user-facing GitHub and offline release notes.')
    parser.add_argument('--version', required=True, help='App version, for example 0.23.52')
    parser.add_argument('--title', help='Defaults to AX Workspace <version> 업데이트 안내')
    parser.add_argument('--notes-file', type=Path, help='Defaults to docs/RELEASE_NOTES_<version>.md')
    parser.add_argument('--init', action='store_true', help='Create an editable draft without replacing an existing file')
    parser.add_argument('--repo-root', type=Path, default=ROOT)
    args = parser.parse_args(argv)
    try:
        version = checked_version(args.version)
        source = args.notes_file or args.repo_root / 'docs' / f'RELEASE_NOTES_{version}.md'
        if args.init:
            source = safe_path(source.absolute())
            source.parent.mkdir(parents=True, exist_ok=True)
            with source.open('x', encoding='utf-8', newline='\n') as stream:
                stream.write(TEMPLATE)
            print(f'업데이트 안내 초안을 만들었습니다. {source}')
            print('필요한 항목만 남기고 예시를 실제 변경 내용으로 바꾼 뒤 --init 없이 다시 실행하세요.')
            return 0
        with source.open('rb') as stream:
            raw = stream.read(MAX_NOTES + 4)
        notes = raw.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
        if '{{' in notes or '}}' in notes:
            parser.exit(1, '업데이트 안내에 초안 표시가 남아 있습니다. 중괄호 부분을 작성하거나 지워 주세요.\n')
        title = args.title if args.title is not None else f'AX Workspace {version} 업데이트 안내'
        path = record_release(args.repo_root, version, title, notes)
    except FileExistsError:
        parser.exit(1, '기존 안내 파일을 유지했습니다. 내용을 확인한 뒤 --init 없이 실행하세요.\n')
    except (OSError, UnicodeError, PublisherError):
        parser.exit(1, '릴리스 기록을 저장하지 못했습니다. 버전, UTF-8 변경 내용 파일과 기존 기록을 확인해 주세요.\n')
    print(f'Saved release notes: {path}')
    print('Regenerate the source manifest after staging the release records.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
