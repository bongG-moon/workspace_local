# 선택한 제목을 작성창으로 드래그한 뒤 입력이 멈추는 현상 A/B 검증

검증일: 2026-12-11, 한국 시간. 기준 체크아웃: `66956006e4ba968263770a7918470b6bc34fb838`.

같은 제목 선택과 드래그를 이전 보완본 A와 추가 보완본 B의 실제 Windows 시험 창에서 실행했다. A는 제목을 작성창에 놓은 뒤 드래그 종료와 후속 DOM 마우스 입력이 끊겼다. B는 같은 드래그의 시작을 취소했고, 후속 작성창 클릭과 설정 창 열기가 동작했다. 이 기록은 재현된 경로에 대한 비교이며 모든 입력 고착의 해결이나 WebView2 내부 원인 확정을 뜻하지 않는다.

## 빌드와 공통 환경

| 구분 | A: 이전 보완본 | B: 추가 보완본 |
| --- | --- | --- |
| 표시 버전 | `0.23.52` | `0.23.52` |
| 런타임 ID | `0.23.52-abf0617fbf4faba8` | `0.23.52-9ac395f698f20a89` |
| 보존 standalone SHA-256 | `87eb8a7752456cd982e7326ce5d1c15235e6ca69cf0831d8175af531f66d3509` | `634b0158712f222f1fc4bce3554801acff2c96ea25fe52c139f3c18d6f92e992` |
| 보존 installer SHA-256 | `3c263a053850ce2bf1bab2ea2b575e251e9e9fa9986ab1afc781170970172610` | `fd288a32a4ee7555df4c8693f00af0b31cbbb982f1916788edcee13d5d6028f0` |
| 보호 범위 | 대화 영역과 해당 조상에서 시작한 드래그 | 주 문서 전체. 등록한 파일과 대기 요청 이동만 예외 |

내장 payload와 각 런타임의 파일 239개를 대조한 보존 검증은 모두 일치했다. 실행 중 생성되는 `__pycache__`와 `.pyc`를 제외한 A/B 런타임 간 변경 파일은 `local_app/web/rendering.js`, `local_app/web/workflow.js` 두 개다. 제품 호스트 EXE의 SHA-256은 양쪽 모두 `4a67ca8ec8056e369cd567e2a473832a2f8c503156f7a46c7a420b469207c1b3`이고, 호스트 소스, WebView2 SDK DLL, 시험 호스트와 관찰 스크립트의 해시도 같았다.

공통 환경은 Windows 빌드 `26300.10251`, WebView2 SDK `1.0.4258.31`, 실제 Runtime `158.0.4370.61`이다. 제품 호스트 소스는 `AllowHostInputProcessing=true`, `AllowExternalDrop=true`를 사용하고 양쪽 실행에서 `inputRouting=host`가 확인됐다. OS 레지스트리의 ProductName 문자열은 `Windows 10 Home`이지만, 이를 Windows 10 LTSC에서 시험했다는 뜻으로 사용하지 않는다.

시험은 제품 호스트 소스를 바꾸지 않고 관찰 기능을 붙인 별도 WinForms/WebView2 호스트와 제품 서버 및 화면을 사용했다. 독립 상태 폴더의 합성 대화를 사용했으며 `synthetic=true`, `claudeStarted=false`다. 마우스 선택, 드래그와 클릭은 실제 시험 창에 GUI 도구로 전달했고 이벤트의 `trusted=true`를 확인했다. 관찰기는 `capture:true, passive:true`로 기록하며 DOM 입력을 만들거나 이벤트를 취소하지 않는다. 제품 운영 프로필에서 실제 Claude 응답을 받은 시험은 아니다.

## 동일 동작 비교

두 실행에서 채팅을 열고 아래 순서를 적용했다. 좌표는 시험 창 기준이며 DOM 로그의 y좌표는 제목 표시줄 높이 때문에 23px 작다.

1. 헤더 제목을 `(291,56) → (446,56)`으로 선택한다.
2. 선택된 제목 안에서 `(365,56) → (1050,640)`으로 본문 빈 곳에 놓는다.
3. 다른 채팅을 클릭해 전환한다.
4. 제목을 같은 좌표로 다시 선택하고 `(365,56) → (602,737)`으로 작성창에 놓는다.
5. 작성창 `(602,737)`을 클릭한 뒤 설정 버튼을 클릭하고, 별도 후속 화면 조회로 결과를 확인한다.

| 검사 | A 관찰 | B 관찰 |
| --- | --- | --- |
| 제목 → 본문 | `dragstart`가 취소되지 않고 `dragend`까지 기록됨 | `dragstart_after_dispatch.defaultPrevented=true`로 차단됨 |
| 이후 채팅 전환 | trusted 클릭과 `activeSession` 변경 확인 | trusted 클릭과 `activeSession` 변경 확인 |
| 제목 → 작성창 | `dragstart`가 취소되지 않음. `pointercancel` 대상은 `TEXTAREA#prompt`. 해당 `dragend`는 없음 | `dragstart_after_dispatch.defaultPrevented=true`로 차단됨 |
| 이후 작성창과 설정 클릭 | GUI 클릭을 보냈으나 화면 변화와 후속 DOM 입력 기록이 없음 | 작성창과 `settings-open`의 trusted 클릭 기록. 후속 화면에서 설정 창 열림 확인 |

A의 첫 드래그는 페이지 시간 `198143.4ms`에 시작해 `198153.5ms`에 끝났다. `204578.9ms`의 사이드바 클릭 뒤 다른 채팅으로 바뀌었다. 따라서 첫 드래그 후부터 이미 입력이 끊긴 상태였던 것은 아니다.

A의 두 번째 드래그는 `240654.3ms`에 시작했고 최종 처리 후에도 `defaultPrevented=false`였다. 마지막 관찰은 `313718.1ms`로, **73.064초 동안 추가 `dragend`, `pointerup`, `mouseup`, `click`이 하나도 기록되지 않았다.** 이 동안 heartbeat는 `962 → 1254`, 총 292회 증가했다. 관찰 버퍼 유실은 0, 최대 heartbeat 간격은 296.4ms, 작성창 길이는 0이었다. 이는 관찰 스크립트가 멈춘 상태와 구별되는 입력 전달 고착이다. fixture 종료 성공은 사용자가 WebView UI로 종료할 수 있었다는 증거로 사용하지 않는다.

B의 두 드래그는 각각 `51513.5ms`, `80428.5ms`에 시작했고 모두 최종 `defaultPrevented=true`였다. 이후 작성창 클릭은 `87576.9ms`, 설정 클릭은 `95002.6ms`에 기록됐다. 드래그 시작이 차단됐으므로 B에서 `dragend`나 `pointercancel`이 없는 것은 의도된 결과다.

동일 동작의 B 비교 경계는 `web-events.ndjson` 189행의 설정 클릭 직후 스냅샷이다. 이후 추가 검사와 누적 횟수를 섞지 않는다.

| 누적 기록 | A 마지막 관찰 | B 동일 동작 경계 |
| --- | ---: | ---: |
| `dragstart` | 2 | 2 |
| 최종 차단한 `dragstart` | 0 | 2 |
| `dragend` | 1 | 0 |
| `pointercancel` | 2 | 0 |
| `pointerdown` / `pointerup` | 7 / 6 | 9 / 9 |
| `click` | 5 | 9 |
| 관찰 버퍼 유실 | 0 | 0 |

## B 추가 검사

B에서만 60초 합성 스트림 1회와 373개 조각을 처리하고 다음을 확인했다. A에서는 이 추가 순서를 실행하지 않았으므로 스트리밍 조건까지 동일하게 대조한 결과로 해석하지 않는다.

- 설정 창에서 Tab으로 포커스를 이동하고 닫기 버튼으로 닫았다.
- 스트리밍 중 제목 선택 후 작성창으로 드래그했다. 이어 본문에서 제목까지 범위를 선택한 뒤 제목에서 작성창으로 다시 드래그했다.
- 다른 채팅으로 전환해 한글과 영문 시험 문구를 입력했다. 작성창 길이 29가 기록됐다.
- 작성창에서 `alpha beta gamma`를 마우스로 선택하고 내부에서 끌어 옮기려 한 뒤 `a`를 입력했다. 드래그는 차단됐고 실제 화면에 `a`가 추가됐으며 길이도 29에서 30으로 증가했다.
- 응답이 완료된 채팅을 다시 열었다.

총 5건의 trusted `dragstart`는 모두 최종 `defaultPrevented=true`였다. 이 중 2건은 위 동일 동작, 2건은 스트리밍 중 헤더에서 시작한 추가 동작, 1건은 작성창 내부 동작이다. 완료 확인 스냅샷은 `click=20`, `pointerdown=20`, `pointerup=20`, `selectionchange=18`, `dropped=0`, heartbeat 최대 간격 340.7ms다. `dragend`, `pointercancel`, HTML `drop`은 없었다. fixture 오류와 관찰 저장 실패도 0이었다.

추가 드래그는 B 로그 325행, 350행, 441행에 있고, 입력 길이 변화는 401행과 457행, 완료 채팅 복귀는 473행에 있다. 화면 관찰과 완료 시점 스냅샷은 [B 추가 검사 기록](../build/drag-ab-latest-20261211-b1/B-success-observation.json)에 보존했다. 시험 종료 뒤 heartbeat만 더 증가했으므로 완료 시점 수치와 종료 직전 수치를 구분한다.

## 종료와 기존 설치 상태

A와 B 시험 프로세스는 모두 종료 코드 0으로 끝났고 fixture 상태는 `closed`다. 이후 추가 보완본의 기존 설치 앱을 다시 실행해 실제 창의 런타임 경로가 `0.23.52-9ac395f698f20a89`인 것을 확인했다. 보존 검증 담당은 설치 EXE와 제품 소스의 해시가 시험 전후 같음을 재확인했다. 이번 A/B 검증에서 제품 소스를 추가 수정하거나 재설치하지 않았다.

복귀한 앱의 입력 호환성 조회는 `enabled=true`, `requested=true`, `applied=true`, `restartRequired=false`, `source=preference`이고 Runtime은 `158.0.4370.61`이다. [복귀 후 입력 설정 기록](../build/validation/drag-ab-20261211-preserved/restored-input-compatibility.json)에 응답을 보존했다. 시험 종료와 기존 앱 복귀는 A에서 끊긴 WebView 입력이 스스로 복구됐다는 뜻이 아니다.

## 증거와 해석 범위

- [빌드 보존 목록과 SHA-256](../build/validation/drag-ab-20261211-preserved/manifest.json)
- [내장 payload와 런타임 검증](../build/validation/drag-ab-20261211-preserved/embedded-payload-verification.json)
- [A/B 런타임 파일 비교](../build/validation/drag-ab-20261211-preserved/runtime-comparison.json)
- [비교 결과와 원본 파일 해시](../build/validation/drag-ab-20261211-preserved/ab-comparison.json)
- [A 원본 이벤트](../build/drag-ab-previous-20261211-a1/web-events.ndjson): 첫 드래그 393행, 정상 전환 406행, 두 번째 드래그 477행.
- [B 원본 이벤트](../build/drag-ab-latest-20261211-b1/web-events.ndjson): 첫 차단 102행, 정상 전환 120행, 두 번째 차단 160행, 작성창 클릭 174행, 설정 클릭 189행.
- [A 실행 상태](../build/drag-ab-previous-20261211-a1/fixture-status.json), [B 실행 상태](../build/drag-ab-latest-20261211-b1/fixture-status.json), [수동 입력 없는 관찰기](../scripts/test-lab/freeze-stream-observer.js)

`events`는 매 수집에서 비우는 배열이고 `counts`는 누적값이다. 분석에서는 배열을 이어서 읽되 누적값을 행마다 합산하지 않는다. `dropped`는 관찰 버퍼 유실 수이며 HTML `drop` 이벤트 수가 아니다. 입력 시도 자체는 GUI 조작 기록과 화면 관찰을 근거로 하고, DOM 도착 여부는 passive 기록으로 확인했다.

공식 [WebView2 이슈 #5613](https://github.com/MicrosoftEdge/WebView2Feedback/issues/5613)는 host input과 external drop을 켠 상태에서 선택 텍스트를 내부에 드롭한 후 클릭이 막히는 재현을 보고한다. 이번 관찰은 그 증상과 부합하지만 WebView2 내부의 특정 함수나 미해결 callback이 원인이라고 입증한 것은 아니다. A/B는 각 한 번의 독립 실행이며 발생률, 실제 Claude 응답 중 장시간 안정성, 메모리 누수, 미리보기 iframe 안의 입력은 별도 검증 대상이다.
