# 버전 관리

현재 버전의 원본은 `local_app/server.py`의 `WORKSPACE_VERSION` 하나입니다. 시작 스크립트, Python 실행 진단, 독립 실행 진단과 번들 이름에 필요한 값은 이 원본에서 생성합니다. 앱 실행 중 새 파일을 읽거나 반복 조회하지 않습니다.

## 버전 변경

1. `local_app/server.py`의 `WORKSPACE_VERSION`만 수정합니다.
2. 저장소 최상위에서 `powershell -NoProfile -File scripts/Sync-WorkspaceVersion.ps1`을 실행합니다. 필요한 상수와 시작 진단 해시가 함께 갱신됩니다. 생성된 diff를 검토합니다. 해시 생성은 코드 검토를 대신하지 않습니다.
3. 아래 방법으로 사용자 안내를 작성하고 검토한 문안을 배포 이력에 반영합니다. 과거 버전의 설명은 버전 동기화 도구가 수정하지 않습니다.
4. `powershell -NoProfile -File scripts/Sync-WorkspaceVersion.ps1 -Check`로 일치 여부를 확인합니다. 소스를 stage한 뒤 기존 `scripts/write-workspace-source-manifest.py`로 소스 목록을 만들고 그 목록도 stage합니다.

모든 `deploy/New-Workspace*.ps1` 빌드는 파일 생성이나 다운로드 전에 같은 읽기 전용 검사를 실행합니다. 생성된 값·진단 해시가 오래됐거나 배포 이력의 현재 버전이 다르면 빌드를 중단합니다. 빌드가 소스를 몰래 변경하지 않으며, 잘못된 템플릿은 자동으로 추정하지 않고 수정 위치를 안내합니다.

생성은 UTF-8 BOM과 기존 줄바꿈, 버전과 관련 없는 수정 내용을 유지합니다. 버전 원본은 기존 형식 그대로여서 사내 배포 도구와 소스 ZIP 검증기가 동일하게 읽습니다. 사용자 PC의 Python/Claude 설치 및 개인 설정과 무관한 개발·빌드 단계 기능입니다.

## 사용자용 업데이트 안내

[0.23.52 안내](RELEASE_NOTES_0.23.52.md)와 같은 형식으로 작성합니다. GitHub 릴리즈 본문, 사내 배포 도구의 기본 문구와 앱에 포함하는 안내의 원본은 `docs/RELEASE_NOTES_<버전>.md` 한 곳입니다. 제목은 별도 입력란에 표시되므로 본문에서 반복하지 않습니다.

1. 새 버전이라면 `python -X utf8 -B scripts/write-workspace-release-notes.py --version <버전> --init`으로 초안을 만듭니다. 이미 문서가 있으면 해당 파일을 열어 수정합니다.
2. 첫 문장에서 사용자가 어떤 일을 더 쉽게 할 수 있는지 소개합니다. 변경된 주제에만 번호를 붙이고 그 아래에 짧은 문장으로 정리합니다. 작은 수정은 한 항목으로 충분합니다.
3. 실제 화면의 메뉴 이름과 사용 방법을 적습니다. 오류 수정은 언제 겪던 불편이 어떻게 달라지는지 설명합니다. 필요한 경우에만 마지막에 사용자의 조치나 기존 자료에 미치는 영향을 적습니다.
4. 배포 도구와 업데이트 창에는 글자가 그대로 보입니다. 제목 기호, 굵은 글씨 기호, 코드 블록이나 표를 쓰지 않습니다. 개발 과정과 테스트 수치는 별도 검증 기록에 남깁니다.
5. 검토 후 `python -X utf8 -B scripts/write-workspace-release-notes.py --version <버전>`으로 배포 이력을 갱신합니다. 제목은 ‘AX Workspace <버전> 업데이트 안내’로 채워집니다. 필요하면 `--title`을 지정할 수 있습니다.
6. 원본과 `deploy/workspace-release-notes.json`을 함께 반영합니다. 같은 버전의 안내를 교체하면 `deploy/workspace-previous-notes.json`도 함께 반영합니다. 이 파일은 이전 안내와 직접 편집한 문구를 구별하기 위해 최근 원문 최대 8개의 해시만 보관합니다.
7. GitHub 릴리즈를 만들거나 갱신할 때는 위 원본을 `--notes-file`로 지정하고 배포 이력과 같은 제목을 사용합니다. 게시 후 공개 문안과 새 소스 ZIP의 배포 도구 기본 문구가 일치하는지 확인합니다.
