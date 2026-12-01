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

`off`는 관찰자 없이 현재 소스를 실행합니다. `light`는 DOM과 별도 Raw Input, 프로세스 상태만 기록합니다. `detail`은 OS 왼쪽 버튼 훅과 대상 스레드 메시지 훅을 추가합니다. 새 실행마다 같은 업무 화면과 상태를 구성해서 비교하세요. 실행 후 셸의 진단 환경변수는 원래 값으로 복원됩니다. EXE를 직접 실행해도 별도 진단 기본 상태를 사용하지만 위 시작 파일로 실행하는 방법을 권장합니다.

## 관측 경계와 판정

| native layer | 실제 의미 |
|---|---|
| 1 | 앱이 전경일 때의 OS 저수준 왼쪽 버튼 관찰. 포인터 아래 창은 현재 표본이며 최종 수신 창이 아님 |
| 2 | 대상 스레드 `WH_GETMESSAGE`의 `PM_REMOVE`. 큐에서 읽힌 기록이며 window procedure 실행 증거와 구분 |
| 3 | `WH_CALLWNDPROC` 콜백에서 관찰한 대상 창 메시지 |
| 4 | `WH_CALLWNDPROCRET` 콜백에서 관찰한 처리 후 메시지 |

`pid/tid`는 실제 콜백 실행 프로세스와 스레드입니다. `native_target`은 설치 시도 결과일 뿐이며, 다른 프로세스 WebView 콜백이 실제로 기록됐는지 확인해야 합니다. 해당 하위 창에 아무 콜백도 없으면 `unsupported/not_observed`로 남기고 놓음 유실로 확정하지 않습니다. 창 수명이나 스레드가 바뀔 수 있어 최대 32개 스레드를 동적으로 발견합니다. 한도를 넘으면 계측 범위가 불완전합니다.

Raw Input은 독립 관찰입니다. 다른 앱 전경 입력과 현재 활성화 이전 큐에 대기한 패킷은 내용을 읽기 전에 제외합니다. 기존 마우스 Raw Input 등록이 있으면 바꾸지 않습니다. 좌표, 창 식별자, 포커스/캡처, 버튼 상태와 시각만 기록합니다. 키 입력, 업무 제목, 입력값, 응답 본문은 읽지 않습니다.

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
node --expose-gc scripts/test-lab/click-diagnostic-r9/verify-dom.cjs
powershell -File scripts/test-lab/click-diagnostic-r9/build-native.ps1 -OutputDirectory outputs/trace-native-test -RunSelfTest
powershell -File scripts/test-lab/click-diagnostic-r9/live-test.ps1 -OutputDirectory outputs/trace-memory-test -MemoryOnly
powershell -File scripts/test-lab/click-diagnostic-r9/live-test.ps1 -OutputDirectory outputs/trace-live-test
```

마지막 시험은 새 독립 창을 전경으로 선택해야 시작됩니다. 120초 안에 선택되지 않으면 입력 없이 중단합니다. 다른 창이 전경이 되거나 외부 마우스 이동이 관찰되면 남은 입력을 중단합니다. 짧은 누름 100회, 중간/긴 누름 각 30회와 알림 표시 뒤 짧은 누름 100회를 고정된 테스트 버튼에서 실행합니다. 실제 누름 길이를 QPC로 남기며 요청 시간만 보고 60ms 시험이라고 판정하지 않습니다.

메모리 시험은 실제 WebView2 환경의 호스트와 브라우저/렌더러 등 프로세스의 private bytes, working set, 핸들을 함께 표본 수집합니다. 10만 합성 DOM 이벤트, 수집/해제, 종료 후 새 문서의 관찰자 미설치를 확인합니다. 합성 DOM 시험과 숨김 네이티브 메시지 시험은 실제 사용자 마우스 전달의 합격 근거가 아닙니다. 고정 페이지의 Windows 입력 시험도 실제 Claude 명령 실행 중 업무 전환의 검증을 대신하지 않습니다.

```powershell
python -X utf8 -B scripts/test-lab/click-diagnostic-r9/summarize.py <기록.jsonl> --output <요약.json>
```

요약의 `windowMessageCoverage`는 메시지 종류와 수신 HWND별로 큐 관찰과 처리 전후 훅 관찰을 구분합니다. 정상 클릭 시험에서도 큐와 DOM의 놓음은 기록되지만 처리 전후 훅의 `WM_LBUTTONUP`은 기록되지 않은 사례가 있습니다. 따라서 다른 메시지의 훅이 관찰됐거나 놓음의 훅 기록이 없다는 이유만으로 놓음 전달 실패를 판정하지 않습니다.

`markedTimelines`는 F8 표식 앞 1.5초와 뒤 1초의 네이티브 및 웹 관찰을 함께 보여줍니다. 각 웹 수집의 송수신 구간으로 시계를 정렬하고 오차를 별도 표시합니다. 최대 16개 표식과 표식당 128행으로 제한하며 생략량을 남깁니다. 입력을 자동으로 짝짓거나 누락 횟수를 계산하지 않으므로, 원본 `.jsonl`과 종료 `.summary.json`도 함께 보관하세요.

다른 PC에서 짧게 눌렀을 때 발생한 누락의 원인은 그 환경에서 수집한 기록과 실제 기능 결과로 최종 확인해야 합니다.
