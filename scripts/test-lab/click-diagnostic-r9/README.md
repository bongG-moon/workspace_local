# AX Workspace 클릭 전달 경계 진단 r9

현재 작업 트리의 AX Workspace 0.23.50 소스를 별도 폴더에 복사해 빌드합니다. 외부에서 검토한 r8의 소스가 없으므로 그 실행파일을 계승한 빌드는 아닙니다. 이전 r5 자료는 변경하지 않습니다. 일반 앱에 진단 훅을 설치하거나 입력 옵션을 변경하지 않습니다.

## 실행과 저장

배포 폴더의 `클릭-진단-시작.cmd`를 실행합니다. 현재 사용자 계정으로 실행하며 관리자 실행을 요구하지 않습니다. 매번 새 진단 상태와 WebView 프로필을 만들고 기존 앱의 업무와 설정을 사용하지 않습니다. 이미 실행 중인 일반 앱도 종료하지 않습니다.

상세 모드에서는 선택한 진단 앱과 그 WebView 하위 창의 입력 메시지를 관찰합니다. 대상 스레드에 진단 DLL을 연결하므로 회사 보안 정책이나 WebView 보호 설정에 따라 지원되지 않을 수 있습니다. 제한을 해제하거나 관리자 권한으로 우회하지 않습니다. 설치 성공만으로 WebView 메시지 수신이 관찰됐다고 판정하지 않습니다.

- F8: 문제 시점 표시. 진단 앱이 전경일 때만 처리합니다.
- F9: 기록 종료. 가능한 마지막 웹 스냅샷을 수집하고 훅과 Raw Input, 웹 리스너를 해제합니다.
- 최대 300초 후 자동 종료합니다. 네이티브 감시 스레드는 UI가 멈춰도 대상 훅 해제를 시도합니다.
- 앱을 닫거나 WebView가 재생성되면 기록을 종료합니다. 강제 종료나 응답 없는 웹에서 마지막 스냅샷이 빠진 경우 종료 요약의 `webTailCoverage`가 그 구간을 표시합니다.
- 저장 위치는 실행 시 표시되는 `%LOCALAPPDATA%\CompanyAgent\click-r9\<실행 ID>\records`입니다. `.jsonl`과 같은 이름의 `.summary.json`을 함께 보관합니다.
- F8/F9가 이미 다른 프로그램에서 사용 중이면 등록 결과가 시작 행에 남습니다. 종료 버튼이 동작하지 않아도 300초 제한은 유지됩니다.

기록 시작과 종료 후에도 본문 창 제목은 `AX Workspace`로 유지합니다. 부모 프로그램의 창 식별과 정상 종료 경로를 보존하기 위한 것이며, 기록 상태는 제목 대신 시작 파일의 안내와 기록의 `start`/`stop`, 종료 요약으로 확인합니다. F9는 기록만 끝내고 앱은 계속 사용할 수 있습니다.

PowerShell에서 모드를 선택할 수도 있습니다.

```powershell
.\Start-ClickTrace.ps1 -Mode off
.\Start-ClickTrace.ps1 -Mode light
.\Start-ClickTrace.ps1 -Mode detail
```

`off`는 관찰자 없이 현재 소스를 실행합니다. `light`는 DOM과 별도 Raw Input, 프로세스 상태만 기록합니다. `detail`은 OS 왼쪽 버튼 훅과 대상 스레드 메시지 훅을 추가합니다. 새 실행마다 같은 업무 화면과 상태를 구성해서 비교하세요. 진단 환경변수와 새 실행의 WebView 프로필 경로는 자식 프로세스에만 전달하며 실행한 셸과 전역 설정을 변경하지 않습니다. EXE를 직접 실행해도 별도 진단 기본 상태를 사용하지만 위 시작 파일로 실행하는 방법을 권장합니다.

### 첫 키 입력 전후의 선택적 경계 관측

**기본 실행에서는 키를 관측하지 않습니다.** 첫 Escape, Shift 또는 Enter 이후 마우스 놓음이 달라지는 조건을 비교할 때만 `키-입력-전후-진단-시작.cmd`를 실행합니다. 이 파일은 상세 관찰과 `-KeyboardBoundaryTrace`를 명시적으로 켭니다. PowerShell에서는 다음과 같이 실행할 수 있습니다.

```powershell
.\Start-ClickTrace.ps1 -Mode detail -KeyboardBoundaryTrace
```

런처는 해당 진단 자식 프로세스에만 `AX_CLICK_TRACE_KEYS=1`을 전달합니다. 미설정 또는 `0`은 off이며, 다른 문자열은 허용하지 않습니다. `light`와 이 옵션을 함께 쓰면 웹 경계만 추가하고, `detail`은 기존에 발견한 앱 소유 스레드의 메시지 큐/창 콜백도 관찰합니다. `off`에는 관찰자를 설치하지 않습니다. 전역 키보드 훅은 추가하지 않습니다.

- 네이티브에서는 Escape, Shift, Enter에 해당하는 `WM_KEYDOWN`, `WM_KEYUP`, `WM_SYSKEYDOWN`, `WM_SYSKEYUP`과 `WM_GETDLGCODE`만 보관합니다. 좌우 Shift는 같은 이름으로 합칩니다. 다른 키는 큐에 넣기 전에 제외하며 문자, 원래 VK 값, 스캔 코드, `lParam`과 `MSG*` 주소/내용을 저장하지 않습니다. `WM_GETDLGCODE`의 키가 0이거나 허용 목록 밖이면 기록하지 않습니다.
- 기존 88바이트 네이티브 행 형식은 유지합니다. 키 행의 `flags` bit 30은 구분 표식, bits 8~9는 Escape=1/Shift=2/Enter=3이며 `x/y`는 0입니다. layer 4의 `WM_GETDLGCODE`에만 문서화된 반환 비트 `0x21ff`를 flags 상위 영역에 담습니다. JSON의 `keyBoundaryName`과 `dialogCodeResult`는 이 제한된 값에서 계산합니다. 입력 처리 방식을 묻는 반환값이며 후속 클릭 성공이나 내부 원인 함수가 확정됐다는 뜻은 아닙니다. [Microsoft WM_GETDLGCODE 문서](https://learn.microsoft.com/en-us/windows/win32/dlgbox/wm-getdlgcode)
- 웹에서도 Escape, Shift, Enter의 `keydown/keyup`만 남깁니다. 조합 입력은 `compositionstart/end` 누적 횟수만 세며 조합한 글자나 입력값은 읽지 않습니다. 기본 해제 시간과 버퍼 한도를 그대로 사용합니다.
- `start.keyBoundaryObservation`, `native_start.keyBoundaryApplied`, 웹 스냅샷의 `keyBoundary.enabled`를 함께 확인합니다. 설정 요청, 관찰기 적용과 실제 콜백 관측은 다릅니다. 요약 도구의 `keyBoundary`가 키별/관측 경계별 수를 따로 보여 주며 콜백이 없으면 미관측으로 남깁니다. 키 이벤트를 마우스 클릭 수에 더하지 않습니다.

순수 마우스 구간에서는 **F8/F9를 포함한 키를 먼저 누르지 않습니다.** F8/F9는 허용 키 기록에 들어가지 않더라도 앱의 첫 키 입력 조건을 바꿀 수 있습니다. 먼저 새 앱에서 키 없이 버튼 동작을 확인한 뒤, 비교할 키를 한 번 누르고 같은 버튼을 확인합니다. Escape, Shift, Enter 조건은 각각 앱을 완전히 종료하고 새 실행으로 비교하세요. 단순히 창을 다시 선택하거나 다른 키 조건을 이어서 시험한 결과를 독립된 “첫 키” 조건으로 집계하지 않습니다. 기록 종료와 표식은 해당 비교 구간이 끝난 뒤 수행합니다.

이 관찰은 특정 큐/창과 DOM 사이의 변화 시점을 좁히기 위한 것입니다. 다른 스레드의 전달 여부나 WinForms/WebView2의 정확한 내부 원인을 자동으로 판정하지 않으며, 새로운 키 입력이나 클릭을 재생하지 않습니다.

### 별도 Runtime 비교와 시작 확인

공식 Fixed Version Runtime을 별도 폴더에 준비한 경우에만 다음 선택 옵션을 사용할 수 있습니다. 폴더를 자동 검색하거나 런타임을 설치하지 않습니다.

```powershell
.\Start-ClickTrace.ps1 -Mode detail -BrowserExecutableFolder 'C:\AX-Diagnostic\Runtime' -RunDirectory 'C:\AX-Diagnostic\run-new'
```

명시한 폴더가 없으면 실행하지 않습니다. 폴더를 지정하면 해당 자식 프로세스의 `WEBVIEW2_BROWSER_EXECUTABLE_FOLDER`에만 적용하고, 실제 WebView 환경의 `BrowserVersionString`과 실제 브라우저 프로세스 실행 파일의 디렉터리 일치를 확인합니다. 실행 불가, 조회 불가, 경로 불일치가 있으면 실패하며 다른 Runtime으로 자동 대체하지 않습니다. 폴더를 생략하면 기존 Runtime 선택 경로를 유지합니다. Windows 10의 Fixed Version 배포 권한 등 공식 지원 조건은 별도로 충족해야 하며, 공유 설치 Runtime 폴더가 독립 배포본처럼 실행된다고 가정하지 않습니다. 공용 Runtime 파일이나 권한을 변경하지 않습니다.

각 실행은 새 `state\webview2` 프로필을 사용합니다. 상속된 `WEBVIEW2_USER_DATA_FOLDER`가 있어도 이 실행의 프로필로 덮어쓰며, 제품 호스트가 실제 생성된 프로필도 확인합니다. 입력 호환 옵션의 기본값은 바꾸지 않습니다. Runtime 비교 자체가 클릭 개선 효과를 입증하지는 않습니다.

런처는 최대 30초 동안 Runtime 확인을 기다린 후 돌아옵니다. 필요하면 `-StartupTimeoutSeconds 1`부터 `30`까지 지정할 수 있습니다. 시작 결과는 실행 폴더의 `startup-runtime.json`과 `launch-result.json`에 저장됩니다. 요청 폴더 이름, 실제 Runtime 버전, 명시 경로 일치 여부와 호스트 PID를 기록하며 키 입력이나 업무 본문은 수집하지 않습니다. `off`에서도 Runtime 시작 확인은 수행합니다.

- `started`: 프로세스 실행 및 Runtime 확인. 앱 전체 준비, 기록 완료, 클릭 성공을 뜻하지 않습니다. `recordingStatus=not_confirmed`와 `clickSuccessVerified=false`를 유지합니다.
- `failed`: 시작 시간 초과, Runtime 검증 실패 또는 시작기 오류. 런처도 비정상 종료 코드를 반환합니다. 실행 전에 지정 경로가 잘못된 경우에는 결과 폴더를 만들지 않고 오류를 반환합니다.
- 실제 앱 종료까지 기다리는 옵션은 제공하지 않습니다. 배포 EXE의 시작 프로세스는 앱보다 먼저 끝나므로 그 종료를 앱 완료로 판단하지 않습니다. F9 이후 `.summary.json`의 최종 웹 수집, 드롭, 쓰기 실패와 해제 결과를 확인하고 실제 기능 결과를 별도로 대조해야 합니다.

시작 실패 시에도 프로세스 트리를 강제 종료하지 않습니다. 진단 앱이 남아 있으면 해당 앱의 트레이에서 종료하세요. 일반 운영 앱은 종료하지 않으며, 실패 시 `childMayStillBeRunning`이 이 한계를 표시합니다.

## 관측 경계와 판정

| native layer | 실제 의미 |
|---|---|
| 1 | 앱이 전경일 때의 OS 저수준 왼쪽 버튼 관찰. 포인터 아래 창은 현재 표본이며 최종 수신 창이 아님 |
| 2 | 대상 스레드 `WH_GETMESSAGE`의 `PM_REMOVE`. 큐에서 읽힌 기록이며 window procedure 실행 증거와 구분 |
| 3 | `WH_CALLWNDPROC` 콜백에서 관찰한 대상 창 메시지 |
| 4 | `WH_CALLWNDPROCRET` 콜백에서 관찰한 처리 후 메시지 |

`pid/tid`는 실제 콜백 실행 프로세스와 스레드입니다. `native_target`은 설치 시도 결과일 뿐이며, 다른 프로세스 WebView 콜백이 실제로 기록됐는지 확인해야 합니다. 해당 하위 창에 아무 콜백도 없으면 `unsupported/not_observed`로 남기고 놓음 유실로 확정하지 않습니다. 창 수명이나 스레드가 바뀔 수 있어 최대 32개 스레드를 동적으로 발견합니다. 한도를 넘으면 계측 범위가 불완전합니다.

Raw Input은 독립 관찰입니다. 다른 앱 전경 입력과 현재 활성화 이전 큐에 대기한 패킷은 내용을 읽기 전에 제외합니다. 기존 마우스 Raw Input 등록이 있으면 바꾸지 않습니다. 좌표, 창 식별자, 포커스/캡처, 버튼 상태와 시각만 기록하며 키보드 Raw Input은 추가하지 않습니다. 키 경계는 위 명시적 옵션에서 허용한 세 이름에 한정합니다. 업무 제목, 입력값, 응답 본문은 읽지 않습니다.

웹 `eventTime`과 콜백의 `observedMs`는 구분합니다. 웹 수집의 `sentQpc/receivedQpc` 괄호와 `sample.now`로 시계를 정렬하고 그 반구간을 오차로 기록해 해석합니다. 한 번 누름의 후보 번호는 물리 입력의 공통 식별자가 아닙니다. 총계 차이만으로 누락 횟수를 계산하지 않습니다. 정상 클릭 판정에는 DOM 놓음과 클릭 및 실제 업무 결과가 필요합니다.

종료 요약에는 실제 해제 결과, 훅 해제 실패, 이벤트/쓰기 드롭, 마지막 웹 수집 지점이 포함됩니다. 종료 요약이 없으면 정상 종료가 확인되지 않은 기록입니다. 파일 한도로 본문 저장이 멈춰도 작은 종료 요약은 별도 파일로 기록합니다.

`start.environment`에는 레지스트리에서 읽은 Windows 제품/에디션/DisplayVersion/전체 빌드(CurrentBuild+UBR), .NET Version/Release와 SDK DLL 파일 버전이 들어갑니다. 조회 실패나 없는 필드는 미확인으로 남깁니다. SDK 패키지 버전과 해시는 `provenance.sdkPackage`, 실제 실행한 Runtime은 `start.runtime`에서 확인합니다. NT 10.0이나 SDK 버전만으로 Windows 제품 또는 실행 Runtime을 판단하지 않습니다.

네이티브 `mouseActivateResult`는 layer 4의 `WM_MOUSEACTIVATE`에서 실제 관찰한 정의된 반환 코드만 보관합니다. 1은 `MA_ACTIVATE`, 2는 `MA_ACTIVATEANDEAT`, 3은 `MA_NOACTIVATE`, 4는 `MA_NOACTIVATEANDEAT`입니다. 0이나 필드 없음은 미관측이며 기본 동작을 추정한 값이 아닙니다. 요약의 `windowMessageCoverage[].mouseActivationResults`와 표식 타임라인에서 확인할 수 있습니다. 이 결정은 해당 활성화 메시지에 대한 관찰이며 이후 놓음의 실제 전달 여부를 증명하지 않습니다.

layer 2의 `messageTime`은 큐에서 읽은 메시지 시각입니다. layer 3/4는 콜백 안에서 `GetMessageTime`으로 읽은 해당 스레드의 마지막 큐 메시지 시각이므로, 동기 전송된 현재 메시지의 원본 시각과 같다고 가정하지 않습니다. 요약의 `messageTimeSource`가 이 차이를 표시합니다.

## 메모리와 처리 비용 제한

- 네이티브 고정 버퍼 4,096행, DOM 버퍼 2,048행, Raw Input 대기 1,024행.
- 디스크 쓰기는 별도 스레드에서 처리하며 대기열은 최대 8개, 한 행은 최대 1Mi 문자, 본문 파일은 최대 32MiB입니다.
- 네이티브 기록 잠금이 바쁘면 입력 스레드를 기다리게 하지 않고 드롭을 기록합니다.
- 네이티브 `maxCostTicks`와 웹 `maxCostMs`는 관찰 처리 비용입니다. 호스트 `pollingElapsedTicks`는 웹 응답 대기까지 포함한 경과시간이며 CPU 사용 시간과 같지 않습니다.
- 기록 종료 후 새 문서에서도 웹 관찰자가 재설치되지 않도록 문서 생성 스크립트 등록도 해제합니다.

## 현재 소스로 빌드

Windows x64 Visual C++ Build Tools, .NET Framework 컴파일러, 기존 고정 WebView2 SDK 패키지가 필요합니다. 빌드 과정에서 새 도구나 런타임을 설치하지 않습니다. 반드시 새 출력 폴더를 지정합니다.

```powershell
powershell -File scripts/test-lab/click-diagnostic-r9/build.ps1 -Stage build/click-r9-new -OutputDirectory outputs/click-r9-portable
```

정확한 현재 파일 해시와 기반 커밋은 내장 `trace-build.json`에 들어갑니다. 커밋 식별자가 같아도 작업 트리의 수정 파일이 다를 수 있으므로 파일 해시를 함께 대조합니다. 만들어진 앱과 시작 파일, 안내를 함께 전달해야 합니다.

## 재검증

```powershell
python -X utf8 -B -m unittest tests.test_workspace_click_trace
python -X utf8 -B -m unittest tests.test_workspace_click_trace_key_boundary tests.test_workspace_click_trace_summary
node --expose-gc scripts/test-lab/click-diagnostic-r9/verify-dom.cjs
node scripts/test-lab/click-diagnostic-r9/verify-key-boundary.cjs
powershell -File scripts/test-lab/click-diagnostic-r9/build-native.ps1 -OutputDirectory outputs/trace-native-test -RunSelfTest
powershell -File scripts/test-lab/click-diagnostic-r9/live-test.ps1 -OutputDirectory outputs/trace-memory-test -MemoryOnly
powershell -File scripts/test-lab/click-diagnostic-r9/live-test.ps1 -OutputDirectory outputs/trace-live-test
```

마지막 시험은 새 독립 창을 전경으로 선택해야 시작됩니다. 120초 안에 선택되지 않으면 입력 없이 중단합니다. 다른 창이 전경이 되거나 외부 마우스 이동이 관찰되면 남은 입력을 중단합니다. 짧은 누름 100회, 중간/긴 누름 각 30회와 알림 표시 뒤 짧은 누름 100회를 고정된 테스트 버튼에서 실행합니다. 실제 누름 길이를 QPC로 남기며 요청 시간만 보고 60ms 시험이라고 판정하지 않습니다.

`key-boundary-selftest.cpp`는 창 생성/훅 설치/입력 전송 없이 65,536개 VK 값의 허용 목록 필터, 기본 off, 반환값 마스킹과 88바이트 ABI를 검사하는 콘솔 테스트입니다. `key-boundary-managed-selftest.cs`는 실제 `ClickTraceSession.cs`와 함께 컴파일해 엄격한 옵션 값, 문서 스크립트 설정, 88바이트 구조체와 제한된 JSON 필드를 확인합니다. 이 테스트나 합성 DOM 테스트 통과는 실제 첫 키 이후의 클릭 동작 검증과 구분합니다.

메모리 시험은 실제 WebView2 환경의 호스트와 브라우저/렌더러 등 프로세스의 private bytes, working set, 핸들을 함께 표본 수집합니다. 10만 합성 DOM 이벤트, 수집/해제, 종료 후 새 문서의 관찰자 미설치를 확인합니다. 합성 DOM 시험과 숨김 네이티브 메시지 시험은 실제 사용자 마우스 전달의 합격 근거가 아닙니다. 고정 페이지의 Windows 입력 시험도 실제 Claude 명령 실행 중 업무 전환의 검증을 대신하지 않습니다.

```powershell
python -X utf8 -B scripts/test-lab/click-diagnostic-r9/summarize.py <기록.jsonl> --output <요약.json>
```

요약의 `windowMessageCoverage`는 메시지 종류와 수신 HWND별로 큐 관찰과 처리 전후 훅 관찰을 구분합니다. 정상 클릭 시험에서도 큐와 DOM의 놓음은 기록되지만 처리 전후 훅의 `WM_LBUTTONUP`은 기록되지 않은 사례가 있습니다. 따라서 다른 메시지의 훅이 관찰됐거나 놓음의 훅 기록이 없다는 이유만으로 놓음 전달 실패를 판정하지 않습니다.

`markedTimelines`는 F8 표식 앞 1.5초와 뒤 1초의 네이티브 및 웹 관찰을 함께 보여줍니다. 각 웹 수집의 송수신 구간으로 시계를 정렬하고 오차를 별도 표시합니다. 최대 16개 표식과 표식당 128행으로 제한하며 생략량을 남깁니다. 입력을 자동으로 짝짓거나 누락 횟수를 계산하지 않으므로, 원본 `.jsonl`과 종료 `.summary.json`도 함께 보관하세요.

다른 PC에서 짧게 눌렀을 때 발생한 누락의 원인은 그 환경에서 수집한 기록과 실제 기능 결과로 최종 확인해야 합니다.
