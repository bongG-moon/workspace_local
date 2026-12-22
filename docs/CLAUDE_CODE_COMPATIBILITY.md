# AX Workspace의 Claude Code 호환성 점검

## 점검 기준

1. [공식 릴리즈](https://github.com/anthropics/claude-code/releases), [npm latest](https://registry.npmjs.org/@anthropic-ai/claude-code/latest), [npm stable](https://registry.npmjs.org/@anthropic-ai/claude-code/stable)과 실제 앱 실행 경로의 버전을 구분한다. 새 릴리즈가 있으면 직전 검증 버전부터 [변경 내역](https://code.claude.com/docs/en/changelog)을 읽는다.
2. 최신 버전과 다르다는 이유로 연결을 막지 않는다. 업무 연결에 필요한 양방향 메시지와 도구 승인 경로는 유지한다. 선택 기능은 정확한 옵션 이름, 실행 중인 CLI가 제공한 기능 목록과 실제 응답을 확인해 사용한다. 미지원 기능 때문에 전체 연결을 종료하거나 이미 전송한 요청을 자동 재전송하지 않는다.
3. 일반 대화, 제목 생성, 인계문 요약의 도구 차단 조건은 유지한다. 예를 들어 일반 대화는 입력 내용을 명령으로 오인하지 않도록 지원 여부가 확인된 버전과 필수 옵션을 함께 검사한다. 이 조건을 업무 전체의 최소 버전으로 쓰지 않는다.
4. 변경과 관련된 회귀 테스트를 실행한다. 확인된 문제는 수정 후 직전 지원 버전과 함께 재검증한다. 검증 실패나 생략을 통과로 기록하지 않는다.

## 실제 CLI 연결 시험

신뢰할 수 있는 공식 배포 파일을 준비하고 외부 통신이 제한된 환경에서 실행한다. 설치 변경은 필요 없다. PowerShell에서 저장소 루트를 기준으로 실행한다.

```powershell
$cli = (Get-Command claude.cmd -CommandType Application).Source
python -X utf8 -B scripts/test-lab/check-workspace-cli-compat.py $cli --check-denial
python -X utf8 -B scripts/test-lab/check-workspace-cli-compat.py $cli --check-denial --without-partials
```

다른 버전은 `$cli`에 격리한 공식 실행 파일의 절대 경로를 넣는다. 이 도구는 임시 프로필과 업무 폴더를 만들고 실제 AX 연결 코드와 실행 파일을 사용한다. 모델 대신 PC 안의 임시 서버가 시험용 답변을 돌려준다. 개인 인증, 회사 모델, 실제 외부 도구 및 Windows 화면은 별도 검증 대상이다.

- 업무에서 새 답변을 받은 뒤 이전 세션을 다시 열고, 독립 분기를 지원하면 새 세션도 연다. 각 요청에 직전 답변이 포함됐는지와 세션 ID를 확인한다.
- `--check-denial`은 업무에서 시험 파일 쓰기를 요청하고 거절한 뒤 파일이 생성되지 않았는지 확인한다. 일반 대화에서는 모델 요청에 도구가 포함되지 않았는지 본다.
- `--without-partials`는 도움말에서 부분 응답 옵션을 숨겨 최종 응답만으로 처리되는지 시험한다. 실제 CLI의 버전 정보와 파일은 바꾸지 않는다.
- `ok`는 해당 시험의 결과이고 `skipped`는 지원 조건을 확인하지 못한 항목이다. `usageReported`는 시험 응답에서 컨텍스트 정보를 받았다는 의미다. 회사 모델의 용량과 과금 정확도를 확인한 값은 아니다.

## 2026년 12월 22일 확인 결과

AX Workspace 0.23.55에서 [Claude Code 2.1.354](https://github.com/anthropics/claude-code/releases/tag/v2.1.354), 2.1.353, 2.1.352를 격리 실행했다. 로컬 시험 서버를 이용해 업무와 일반 대화 응답, 쓰기 거절, 복원과 분기를 확인했다. 2.1.353과 2.1.354에서 백그라운드 작업 하나가 끝난 뒤 후속 답변과 완료 이벤트가 한 번씩 도착했다. 장시간 작업과 실제 사내 모델은 별도 확인이 필요하다.

세 버전의 명령 목록은 같았다. `/autocompact`는 인수 없이 기준을 조회하며 값을 지정하면 Claude 사용자 설정에 저장될 수 있다. `/fast`는 목록에 있어도 시험 연결에서는 사용할 수 없었다. `/status`는 목록에 없었고 직접 요청해도 실행되지 않았다. 명령을 제공한다는 표시와 계정의 실행 권한을 구분한다.

2.1.306에서 수동 압축 직후 직전 `/autocompact` 또는 `/fast` 결과가 다시 도착했다. 압축 경계와 원래 응답의 식별자 및 본문이 일치하거나 재연결 후 원래 명령의 합성 출력임이 확인될 때만 중복을 제외한다. 실제 응답이나 원인이 다른 압축 오류는 그대로 표시한다.

## 2026년 12월 20일 확인 결과

AX Workspace 0.23.54 소스에서 [Claude Code 2.1.353](https://github.com/anthropics/claude-code/releases/tag/v2.1.353)과 2.1.348, 2.1.306을 비교했다. 세 버전 모두 업무 응답, 도구 실행 거절, 대화 복원과 분기, 일반 대화의 도구 차단을 통과했다. 2.1.353은 npm의 CMD와 PowerShell 실행 경로를 모두 시험했다. 2.1.353과 2.1.306에서는 부분 응답 옵션이 없는 조건도 통과했다.

최신 CLI의 `earlier_results`는 일괄 JSON 출력에 추가됐다. AX의 실시간 대화는 `stream-json`으로 각 요청의 답변을 받는다. 단일 요청인 제목 생성과 인계문에는 다른 턴의 내용을 합치지 않는다.

[MCP 서버가 제공하는 스킬의 공식 지원 범위](https://code.claude.com/docs/en/mcp#where-mcp-skills-are-supported)에서 AX가 사용하는 `claude -p`는 제외된다. 기존 MCP 도구와 로컬 스킬은 각각 CLI가 제공하는 목록으로 확인한다. 인증이 필요한 서버는 Claude Code 터미널의 `/mcp`에서 인증한 뒤 AX에서 연결 목록을 다시 확인한다.
