# rev2 현장 결과에 따른 첫 키 입력 경계 검증

기준: 사용자가 제공한 2026-12-02 Win10 LTSC 19044.6332 보고서. 아래 현장 수치는 제공 문서의 집계이며 원본 JSON을 독립 재처리한 결과가 아니다. Runtime 158.0.4370.45, SDK 1.0.4258.31, 기반 커밋 40ae01e.

## 원인 범위의 변경

새 실행에서 키를 쓰지 않은 업무 전환 16회는 모두 성공했다. 별도의 두 실행에서 Escape 또는 Shift 한 번 이후 16회 중 6회는 정확한 대상에 down만 남았다. 따라서 Claude 요청, 응답 출력, 큰 대화량은 이 재현의 필수 조건이 아니다. 첫 키 입력 이후의 네이티브 입력 경계를 우선 조사한다.

정식 242회 중 64회 기능 실패를 모두 입력 손실로 부르지 않는다. 62회는 down_only, 2회는 좌표 확보 후 목록이 이동해 다른 업무를 누른 target_moved_before_down이다. 실제 명령 흐름의 정확한 대상 64회끼리 비교하면 기본 경로는 24회 해제 미관찰, 호환 경로는 0회였다. 이 수치를 일반적인 실패 확률로 확대하지 않는다.

호환 경로에서 글자 이동을 시도한 뒤 8회 성공한 결과에는 dragstart/drop/dragend가 없었다. 실제 HTML 드래그 회귀 통과로 세지 않는다. 앞선 로컬 시험에서 host input 경로의 실제 selected-text drag 종료 누락이 있었으므로 기본 경로와 제품 설정 UI는 그대로 유지한다.

## 이번 구현

- 진단 런처의 `-KeyboardBoundaryTrace`를 명시한 새 실행에서만 키 경계를 기록한다. 기본 실행은 상속된 환경값이 있어도 키 관측을 켜지 않는다.
- 네이티브 관측은 앱에 속한 창/스레드의 Escape, Shift, Enter 메시지와 해당 WM_GETDLGCODE에 한정한다. 문자, 일반 키 코드, scan code, MSG 포인터, 본문은 보관하지 않고 전역 키보드 훅을 설치하지 않는다.
- 기존 마우스 기록 DLL의 88바이트 행과 기존 시작 함수 계약을 유지한다. 새 opt-in 시작 함수를 사용하는 진단에서만 허용된 키 범주를 기록한다.
- 웹 관측은 허용된 시험 키와 내용 없는 composition 시작/종료 횟수만 추가한다. 종료 시 리스너를 제거하며 기존 고정 버퍼와 기록 시간/파일 크기 제한을 유지한다.
- 실제 제품 입력 시험기에 키별 새 프로필을 쓰는 `--keyboard-transition-key Escape|Shift|Enter` 모드를 추가한다. 빈 업무 3개, 요청/합성 출력 없음, 키 전후 동일 누름 길이와 순서, 실제 Windows 입력 및 기능 결과를 비교한다. 기존 키보드/드래그 준비 회귀와 혼용하지 않는다.
- 키 입력 전 오염 여부는 관측기 설치 이후 페이지 키 이벤트의 값 없는 개수로 검사한다. 네이티브 허용 목록만으로 모든 종류의 키가 없었다고 주장하지 않는다. Enter는 의도치 않은 전송/버튼 실행을 피하는 별도 초점 조건을 보고한다.

## 실제 SDK 검토와 제품 변경 판단

배포 SDK의 관리 IL에서는 WebView2가 PreProcessMessage/ProcessCmdKey를 재정의하거나 첫 키 처리 후 지속 상태를 바꾸는 코드를 찾지 못했다. 키 콜백은 WinForms 키 이벤트 전달과 Handled 복사이며 네이티브 Runtime 내부까지 조사한 결과는 아니다.

공식 API에서 Shift는 AcceleratorKeyPressed 대상에서 제외되고, AreBrowserAcceleratorKeysEnabled 설정은 그 이벤트 발생 여부를 바꾸지 않는다. 따라서 단축키 설정 전환이나 관리 키 콜백 제거를 공통 원인 수정으로 채택할 근거가 없다. [AcceleratorKeyPressed](https://learn.microsoft.com/en-us/dotnet/api/microsoft.web.webview2.core.corewebview2controller.acceleratorkeypressed), [AreBrowserAcceleratorKeysEnabled](https://learn.microsoft.com/en-us/dotnet/api/microsoft.web.webview2.core.corewebview2settings.arebrowseracceleratorkeysenabled)

이번 변경은 재현 조건 통제와 관측 개선이다. 공개 릴리즈에서는 진단 r9 rev3와 해당 진단 소스를 갱신하며, 제품 설치 파일, 클릭 동작, 호환 경로 기본값과 설치된 앱은 유지한다. 클릭 문제 해결 완료로 표시하지 않는다. 입력 합성, pointerdown 업무 확정, 강제 포커스, AttachThreadInput 연결/해제 우회를 추가하지 않는다.

## 후속 판정

Win10 현장에서 새 계측으로 첫 키 앞뒤의 호스트/브라우저 큐, 창 메시지와 DOM 해제를 비교한다. 큐 제거 콜백은 기능 처리 완료가 아니며, 기록 범위 밖의 해제 메시지 존재까지 배제하지 않는다. 관리 콜백 밖에서 지연이 시작되면 해당 네이티브 스레드의 호출 스택/대기를 추가 조사한다. 수정 후보는 키 전후 짧은 클릭과 실제 dragstart/drop/dragend 및 후속 클릭을 모두 통과한 뒤 제품에 적용한다.

실행 결과는 `outputs/rev2-keyboard-20261202/`에 실행별로 보관한다. 개발 PC의 결과를 Win10 현장 재현 또는 무실패 보장으로 대신하지 않는다.

## 이번 로컬 실행 결과

개발 OS 10.0.26300.0, Runtime 158.0.4370.45, 기본 입력 경로(false)에서 실행했다. 제품 호스트와 업무 화면의 기능 소스는 40ae01e와 동일하다.

| 실행 | 클릭 설정 | 결과 |
| --- | --- | --- |
| Escape 새 실행 | 10/20/30/50/100/150/300ms 각 2회, 키 전후 | 28/28, 키 전 14회 및 후 14회 |
| Shift 새 실행 | 같은 설정, 새 프로필 | 28/28, 키 전 14회 및 후 14회 |
| Enter 새 실행 | 같은 구간 각 1회, 비동작 영역 초점 조건 | 14/14, 키 전 7회 및 후 7회 |
| 기존 동작 회귀 | 10/20/30/50/80ms 버튼 및 드래그 후 클릭 | 41/41, 별도 회귀 9/9 |

총 111회는 표식 있는 Windows SendInput 시험이다. 설정 누름 시간, 호출 QPC 구간, DOM 이벤트 간격을 구분한다. 물리 마우스 입력이나 정확한 장치 발생 시간으로 해석하지 않는다. 순수 키 비교 3개 실행은 종료 시에도 업무 3개 모두 messages=0, requests=0, lastRunId 없음, idle을 확인했고 합성 출력은 0건이었다.

회귀 9종에는 키보드 편집/탭, 모달 Escape, 업무 손잡이 취소, 텍스트 선택, 실제 텍스트/링크 내부 드래그, custom MIME 실제 drop, 버튼 바깥 해제, HTML 드래그 Escape가 포함된다. 이 기본 경로의 통과를 호환 경로의 드래그 해결로 대신하지 않는다. 실제 Claude 출력/부모 트레이/완료 알림 종단 시험 및 한글 IME는 이번 자동 시험 범위 밖이다.

합산 Python 검사 50개, DOM 합성 이벤트 100만 건, 네이티브 필터 65,536개 값, 관리형 옵션/ABI 검사를 통과했다. 실제 새 진단 EXE를 별도 프로필로 실행해 브라우저 프로세스 큐에서 Shift down/up과 DOM의 신뢰된 down/up을 확인했다. F9 종료 후 finalWebCaptured=true, writer/overflow/contention/failure/cleanupFailure=0, 활성 훅=0을 확인하고 해당 시험 앱만 정상 종료했다.

메모리 표본에서 순수 키 비교 실행의 정착 후 호스트+WebView private memory는 약 319~335MiB, 합성 출력을 포함한 기존 회귀 실행은 약 442MiB였다. 회귀 실행의 직전 표본 약 449MiB에서 내려갔지만, 짧은 표본만으로 장기 누수 부재를 확정하지 않는다. Python 프로세스는 이 합계에 포함하지 않는다. 관찰기 버퍼와 리스너 종료 검사를 별도로 통과했다.

근거: `validation-summary.json`, 각 실행의 `product-click-result.json`, `server-result.json`, `timing-summary.json`. 진단 실행파일의 내장 페이로드 검증도 통과했다. 이번 산출물은 진단 r9 rev3이며 정식 앱 설치 파일의 업데이트가 아니다. `validation-summary.json`의 `publicReleaseChanged=false`는 검증 당시의 상태를 보존한 값이다. 이후 공개 배포 정보와 최종 ZIP 해시는 릴리즈 안내와 `SHA256SUMS.txt`를 확인한다. 제품 기준 태그 v0.23.50은 40ae01e를 유지하고 새 진단 소스의 커밋은 릴리즈에서 별도로 안내한다.
