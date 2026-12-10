# 실제 제품 화면의 짧은 클릭 검증

## 답변 내부 드래그 방지 회귀

`--conversation-drag-checks --host-input-processing --hold-ms 10 20 --per-interval 1 --no-native-trace`는 답변 본문의 새 입력 보호를 검사합니다. 새 출력 폴더에서 빌드한 뒤 기존의 소유 창 확인과 `start.signal` 절차로 시작합니다. 다른 내부 드래그 시험이나 복구용 옵션과 함께 사용할 수 없습니다.

- 실제 제품의 `#conversation .message-body` 안에 격리된 텍스트, 링크, 이미지를 준비합니다. Windows 입력으로 텍스트를 선택한 뒤 선택한 글자, 링크, 이미지를 각각 끕니다.
- 각 끌기는 신뢰된 `dragstart`가 한 번 발생하고 제품 코드가 취소해야 합니다. 기본 드래그가 시작되지 않았으므로 `drop`과 `dragend`가 없는 것이 이 경우의 기대 결과입니다. 기존 내부 드롭 시험의 성공 기준은 변경하지 않습니다.
- 제품의 `WorkspaceAttachments.makeDraggable`에 등록된 자료 항목을 같은 본문 안에 두어 예외 경로를 확인합니다. 시험 전용 MIME을 받는 영역에 실제 `dragstart/drop/dragend`가 한 번씩 발생해야 합니다. 실제 첨부 업로드나 탐색기에서 가져오는 외부 파일 시험은 아닙니다.
- 기본 키보드 편집과 Tab 이동, 모달 Escape, 업무 손잡이 취소를 포함합니다. 세 보호 동작과 자료 드롭 이후 실제 제품 버튼을 10/20ms로 누르고 Shift 입력을 확인합니다. 한 회차는 제품 버튼 26회, 회귀 8종, 후속 Shift 5쌍입니다.
- `AllowHostInputProcessing=true`, `AllowExternalDrop=true`를 유지합니다. DOM 클릭 합성, CDP 드래그 취소, 놓음 재전송을 사용하지 않습니다. `--no-native-trace`를 지정하면 OS 큐 관측 범위에 관한 결론을 내리지 않습니다.

이 시험은 합성 서버 스트림이 있는 격리된 실제 제품 화면의 입력 검증입니다. 실제 Claude 응답, 현장 Windows 10 환경, 물리 마우스, 한글 IME, 장시간 메모리 안정성 검증을 대신하지 않습니다. 선택 도중 최종 서식 렌더링과 저장 한도는 별도 프런트엔드 회귀 시험에서 확인합니다.

이 시험기는 저장소의 현재 `deploy/Workspace.Desktop.cs`를 시험용으로 다시 작성하지 않고 별도 진입점과 함께 컴파일합니다. 제품 소스 자체가 HEAD에서 변경됐는지는 빌드 기록의 `productionHostChangedFromHEAD`로 구분합니다. 실제 `LocalApp(demo=True)` 서버와 제품 HTML/API를 사용하며, 출력 폴더 아래에 업무 3개와 WebView 프로필을 만듭니다. Claude 호출과 개인 업무 데이터 변경은 없습니다. 부모 프로세스의 제어 파이프, 트레이, 알림 표시 전체 흐름을 검증하는 시험은 아닙니다.

## 빌드와 실행

저장소 루트에서 새 출력 폴더를 지정합니다. 이미 사용한 상태/프로필을 재사용하지 않습니다.

```powershell
powershell -NoProfile -File scripts/test-lab/product-short-click-native.ps1 -OutputDirectory outputs/product-native-new -BuildOnly
python -X utf8 -B scripts/test-lab/product-short-click-native.py --output outputs/product-native-new --per-interval 1
```

자동화 런처는 Python을 `Start-Process -WindowStyle Hidden`으로 실행합니다. 시험기 자체는 제품 창을 표시하지만 입력을 바로 보내지 않습니다. 실행 환경에서 루프백 HTTP와 Windows 입력을 사용할 수 있어야 합니다.

1. 출력 폴더의 `ready.json`에서 PID/HWND를 확인합니다.
2. 해당 시험 창의 실제 화면을 확인하고 전경으로 전환합니다.
3. 같은 출력 폴더에 `start.signal` 파일을 만듭니다. 이 파일이 입력 시작 신호입니다.
4. 시험 중 마우스를 사용하거나 다른 창으로 전환하면 다음 입력 전에 중단됩니다.

취소하려면 `cancel.signal`을 만듭니다. 이미 시험기가 보낸 누름은 `finally`에서 놓은 다음 종료합니다. 시작 신호 대기 시간은 최대 180초입니다.

기본 요청 구간은 20/30/40/50/60/70/80ms입니다. `--per-interval 1`은 35회, 기본값 2는 70회입니다. 각 구간에서 업무 전환, 새 업무 열기, 새 업무 취소, 설정 열기, 설정 닫기를 검증합니다. `--hold-ms 20 --per-interval 10`은 20ms만 5종 버튼에 총 50회 보냅니다. 반복은 최대 20회이며 전체 입력은 150회 이하로 제한합니다. 시작 간격은 약 1초 이상입니다. 잘린 사이드바 항목의 스크롤은 시험 준비 단계에서만 수행합니다. DOM `click()`으로 결과를 만들지 않습니다.

추가로 10ms와 15ms도 선택할 수 있습니다. `--hold-ms 10 15 20 --per-interval 2`는 세 구간과 5종 버튼으로 총 30회입니다. `--host-input-processing`을 추가하면 제품 호스트의 입력 호환 옵션을 요청합니다. 실제 컨트롤 초기화 후 `hostInputProcessingApplied` 값이 요청과 일치하는지 확인하며, 불일치하면 입력 전에 중단합니다. 기본값은 false이고 PC 전체 설정이나 일반 앱 환경 변수는 변경하지 않습니다.

### 별도 Runtime 비교

`--browser-executable-folder`로 별도로 준비한 Fixed Version Runtime 폴더를 지정할 수 있습니다. 설치된 Runtime을 찾거나 내려받거나 교체하지 않습니다. 경로가 없거나 디렉터리가 아니면 앱이나 상태를 만들기 전에 중단합니다. 폴더가 존재한다는 사실만으로 유효한 Runtime이라고 판정하지 않습니다.

```powershell
python -X utf8 -B scripts/test-lab/product-short-click-native.py --output outputs/product-native-fixed --browser-executable-folder C:\AX-Test\FixedRuntime --hold-ms 10 20 30 --per-interval 1 --host-input-processing --internal-drag-checks
```

위 출력 폴더는 먼저 빌드하고, 각 비교 실행은 새 출력 폴더와 프로필을 사용합니다. `WEBVIEW2_BROWSER_EXECUTABLE_FOLDER`는 Runtime 폴더를 명시한 경우에만 시험 자식 프로세스에서 바꿉니다. 기본 대조 실행도 `WEBVIEW2_USER_DATA_FOLDER`는 항상 해당 시험의 새 프로필로 지정하며, 상속된 공용 프로필 경로를 사용하지 않습니다. 부모 환경, Windows 공용 환경 변수, 레지스트리와 운영 앱 프로필은 바꾸지 않습니다. Runtime 옵션을 생략하면 기존 Runtime 초기화와 그 환경 값의 상속을 유지합니다.

입력을 시작하기 전에 실제 `BrowserVersionString`과 WebView 사용자 데이터 폴더를 확인합니다. Runtime을 명시하면 실제 브라우저 프로세스의 실행 디렉터리도 대조합니다. 격리 프로필이나 지정 Runtime과 다르거나 필요한 실행 위치를 확인할 수 없으면 입력 없이 실패하며 설치 Runtime으로 재시도하지 않습니다. `product-click-result.json`의 `runtimeProbe`에 요청 폴더 이름, 실제 버전, 일치 여부와 검증 상태를 남깁니다. 초기화 전에 실패하면 `server-result.json`의 요청과 자식 종료 코드 및 `startup-error.txt`가 있는지 함께 확인합니다. 이 기록은 Runtime 비교 조건을 확인한 것이며 클릭 개선 효과의 증거가 아닙니다.

기본 대조와 Runtime 비교 모두 Python 명령의 성공 종료에는 자식 종료 코드 0과 최종 JSON의 `complete=true`, `passed=true`가 필요합니다. JSON이 없거나 불완전하거나 실패하면 명령도 실패합니다. `probeSatisfied=true`라도 자연 입력이 실패한 보완 시험을 성공 종료로 바꾸지 않습니다. 앞선 시험기의 종료 코드만 비교하지 말고 해당 실행의 최종 JSON도 확인하세요.

Microsoft API는 `\Edge\Application\`이 포함된 브라우저 경로를 Fixed Version 경로로 사용하는 것을 지원하지 않습니다. 설치된 Edge 버전 폴더를 임의로 복사하거나 공용 권한을 변경하지 말고, 공식 Fixed Version 배포본을 별도 시험 폴더에 준비하세요. Windows 10의 해당 Fixed Version 배포 접근 권한 조건은 공식 안내를 확인해야 하며 이 시험기는 권한을 변경하지 않습니다. [환경 생성 API](https://learn.microsoft.com/en-us/dotnet/api/microsoft.web.webview2.core.corewebview2environment.createasync), [Runtime 배포 안내](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution)

`--hold-ms 20 --per-interval 1 --regression-checks`는 다음 세 회귀 항목과 이후 정상 클릭 5회를 검증합니다. 호환 옵션 대조에는 `--host-input-processing`을 추가합니다.

- 키보드: 격리된 빈 입력란에 Windows Unicode 입력으로 ASCII 문자를 넣고 방향키/Backspace로 편집한 뒤 Tab/Shift+Tab으로 복귀합니다. 전송 키는 누르지 않습니다.
- 모달: 설정 화면을 준비한 뒤 실제 Windows Escape 입력으로 닫힙니다.
- 드래그: 실제 마우스 누름과 OS 커서 이동으로 업무 이동 손잡이의 드래그/캡처를 시작한 뒤 Escape로 취소하고 놓습니다. 업무 순서와 선택이 유지되고 캡처/드래그 상태가 끝나는지 확인합니다. 그 뒤 정상 클릭 시험으로 이어갑니다.

키보드 시험 전에 입력란에 `--hold-ms`의 첫 구간 길이로 실제 마우스 입력을 한 번 보내고, 문서 포커스와 신뢰된 누름/놓음/클릭을 확인합니다. 이 준비 입력은 `setupInputs`에 별도로 남깁니다. 현재 관찰 대기는 놓음 이후 1초이며 누름 길이를 늘리거나 같은 클릭을 재생하는 것이 아닙니다. 준비 입력 실패 시 키보드 시험에 진입하지 않습니다. 전후 활성 창/커서와 마지막 웹 조회 QPC 구간도 기록합니다.

`--internal-drag-checks`는 위 3종 회귀에 페이지 텍스트 선택, 선택한 텍스트와 링크의 내부 드래그, custom MIME 실제 드롭, 버튼 밖에서 놓는 취소, HTML 링크 드래그 중 Escape 취소를 추가해 9종을 검증합니다. 제품의 실제 `AllowExternalDrop=true` 값을 확인합니다. 일반 텍스트/링크의 비편집 target에는 `dragover`/`drop` 취소 핸들러를 두지 않습니다. 선택은 실제 Windows 누름/놓음과 OS 커서 이동으로 만들고, 드래그는 신뢰된 `dragstart`와 `dragend`를 확인합니다. custom MIME target에는 시험 데이터 수신을 위한 정상 드롭 핸들러가 있고 실제 신뢰된 drop 1회와 payload 일치가 필수입니다. Escape는 실제 누른 상태에서 보내며 drop 없이 종료되고 다음 제품 클릭이 동작해야 합니다.

텍스트/링크/custom 드롭, 버튼 밖 놓음, HTML Escape 취소 뒤 준비 영역을 제거하고 새 업무 열기/취소와 설정 열기/닫기를 20ms로 검사합니다. 이 20개 제품 입력은 `phase`로 구분하고 전체 계획 횟수에 포함합니다. 각 묶음 뒤에는 별도 Shift 누름/놓음을 확인합니다. 업무 손잡이 취소 뒤 Shift 확인도 포함해 내부 드래그 한 회차는 회귀9종과 별도 키 확인6회입니다. `--hold-ms 10 15 20 --per-interval 1 --internal-drag-checks`는 제품 버튼35회, 회귀9종, 키 확인6회, 별도 첫 포커스 준비입력1회입니다. 10/15/20/30/40/50/60/70/80ms를 모두 지정하면 45개 구간별 입력과 20개 후속 입력으로 총65회입니다. 실제 취소나 준비 입력 실패도 보존하며 자동 재생하지 않습니다. 외부 앱/파일 드롭과 IME 검증은 포함하지 않습니다.

`--no-native-trace`는 네이티브 후크를 의도적으로 설치하지 않고 같은 실제 입력, DOM 및 제품 기능 검증을 수행합니다. 결과에 `nativeTraceStatus=intentionally_disabled`, `nativeTraceComplete=null`로 표시합니다. 미지원이나 수집 누락을 통과로 바꾸는 옵션이 아니며, 이 실행으로 창 메시지 전달 경계를 판정할 수 없습니다.

`--native-drop-bridge-probe`는 명시적인 시험 변형입니다. 제품 창 초기화 뒤 시험기에서만 `view.AllowExternalDrop=false`와 `((Control)view).AllowDrop=true`를 설정하고, 원래값과 변경 후 값을 기록합니다. 제품 기본 설정의 통과 증거로 합치지 않습니다. 내부 드래그와 이후 클릭을 비교하는 용도이며 외부 파일 첨부 성공까지 증명하지 않습니다.

`--cancel-drag-probe`는 원래 외부 드롭 설정을 유지하는 다른 시험 변형이며 `--internal-drag-checks`와 함께 사용합니다. 드래그를 실제로 놓고 1초까지 `dragend`가 없을 때만, 소유 창/커서와 OS 왼쪽 버튼 해제 상태를 다시 확인하고 `Input.dispatchDragEvent(type=dragCancel)`을 한 번 호출합니다. 현재 CSS 좌표와 빈 drag data를 사용하며 클릭/놓음 이벤트는 재생하지 않습니다. 호출 전후의 전체 관찰값과 QPC, 응답/오류를 보존하고 호출 뒤 300ms를 추가 관찰합니다. 이는 명시적 프로토콜 개입이며 실제 클릭이나 자연스러운 드래그 종료로 세지 않습니다. `--native-drop-bridge-probe`와 동시에 사용할 수 없습니다.

취소 시험에서도 custom MIME drop은 취소 호출 이전에 정확히 한 번 수신돼야 합니다. 취소 뒤 만들어진 상태를 원래 drop 성공으로 합치지 않습니다. 최신 시험기의 10/15/20ms 한 회차 계획은 제품 버튼35회, 회귀9종, 별도 키 확인6회와 포커스 준비입력1회입니다.

`--custom-drag-first`는 취소 시험의 순서 대조입니다. 기존 키보드/모달/업무 손잡이 취소 뒤, 페이지 텍스트/링크 드래그보다 custom MIME 드롭을 먼저 시험합니다. 따라서 앞선 프로토콜 취소가 이후 custom drop에 영향을 줬을 가능성을 분리할 수 있습니다. 회수와 엄격한 취소 전 drop 판정은 같으며 별도 결과 폴더에서 실행합니다.

여기에 `--repeat-custom-after-cancel`을 추가하면 첫 custom MIME 성공 뒤 텍스트/링크 드래그와 취소를 거친 다음, 같은 custom MIME 드롭을 다시 검사합니다. 두 custom 결과를 `custom_mime_internal_drop`과 `custom_mime_after_cancel`로 분리하고 각 결과 뒤 제품 버튼4회와 Shift 입력을 검증합니다. 최신 시험기의 10/15/20ms 한 회차 기준 제품 버튼39회, 회귀10종, 별도 키 확인7회와 포커스 준비입력1회입니다. 앞쪽 custom 성공만으로 이후 드롭까지 안전하다고 판단하지 않습니다.

`--accept-internal-noop-drop`은 fixture 내부 텍스트/링크만 copy/no-op으로 수락하는 별도 변형입니다. 실제 native drop을 요구하며 custom MIME handler와 구분합니다. CDP 취소나 제품 기본 동작으로 해석하지 않습니다. `--external-drop-disabled-only`는 WebView2 외부 드롭 값만 false로 바꾸고 base `Control.AllowDrop`은 유지하는 다른 변형입니다. 서로 다른 개입을 동시에 켜지 못하게 검사합니다.

마지막 `--reregister-drop-after-cancel-probe`는 취소/custom-first/repeat-custom 옵션을 모두 요구합니다. 실제 놓음 후 미종료 관찰을 보존하고 CDP 취소를 한 뒤 같은 UI 호출에서 `AllowExternalDrop`을 false/true로 재등록합니다. Escape 복구 뒤 custom MIME을 다시 검사하므로 10/15/20ms 한 회차는43버튼/11회귀/별도 키 확인8회입니다. 원래 미종료는 `passed=false`로 남고 복구 관찰은 `probeSatisfied`로 분리합니다. 이 변형도 후속 custom drop 보존에 실패했으며 제품 해결책으로 채택하지 않았습니다.

### 정상 드롭과 거절/취소 구분 및 반복

현장 정상 드롭의 `dragstart/drop/dragend=1/1/1`과 비허용 영역 드롭 또는 Escape 취소의 기대 결과는 다릅니다. 최신 결과에는 각 회귀의 `expectedOutcome`, `dragEvents`, `eventCounts`, `round`를 명시합니다. `postGestureKeyChecks`에는 후속 Shift down/up 각1회와 포커스/입력 길이/업무 유지 결과를 별도로 기록합니다. 키 확인이 성공해도 앞선 드래그 실패를 성공으로 바꾸지 않습니다.

| 시험 조건 | 기대 dragstart/drop/dragend | 현재 CLI 조건 |
|---|---|---|
| 수락 가능한 텍스트/링크 target | 1/1/1 | `--internal-drag-checks --accept-internal-noop-drop` |
| custom MIME 수락 target | 1/1/1 및 payload 일치 | 내부 드래그 suite에 포함 |
| 비편집 비허용 target | 1/0/1 | `--internal-drag-checks`, 수락 옵션 없음 |
| 드래그 도중 Escape 취소 | 1/0/1 및 실제 Escape 송신 | 내부 드래그 suite 마지막 단계 |

텍스트/링크 수락 시험은 fixture에서 copy/no-op으로 받으므로 실제 제품 첨부나 편집 내용 변경을 증명하지 않습니다. 수락 영역 시험이 통과해도 비허용 영역과 Escape 취소는 독립적으로 확인해야 합니다. 비허용 영역에서 예상치 않은 drop이 생겨도 통과하지 않습니다. 기존 CDP 복구 옵션을 제외한 아래 명령은 입력 복구나 클릭 재생을 사용하지 않습니다.

```powershell
# 각 명령은 미리 빌드한 서로 다른 새 출력 폴더에서 실행합니다.
python -X utf8 -B scripts/test-lab/product-short-click-native.py --output outputs/drag-accepted-new --host-input-processing --internal-drag-checks --accept-internal-noop-drop --regression-repeats 3 --hold-ms 20 --per-interval 1
python -X utf8 -B scripts/test-lab/product-short-click-native.py --output outputs/drag-rejected-new --host-input-processing --internal-drag-checks --regression-repeats 3 --hold-ms 20 --per-interval 1
```

`--regression-repeats`는 1~3이며 기본1을 유지합니다. 키보드/모달/업무 손잡이/내부 드래그 suite를 같은 앱에서 반복해 잔류 상태를 검사합니다. 구간별 클릭 matrix는 suite 반복 후 한 번 실행합니다. 위 각 명령은 최대 버튼65회(후속20×3+matrix5), 회귀27회, 별도 키 확인18회, 포커스 준비3회입니다. 실패하면 그 자리에서 중단하므로 계획 횟수를 수행 횟수로 읽지 마세요. 전체 클릭150회와 네이티브 수집300초 제한을 유지하며 키 전후 fresh 비교와 혼용할 수 없습니다.

이전 보존 결과의 회귀/클릭 횟수는 당시 시험기 기준입니다. 과거 `accept-noop-probe1`은 텍스트/링크/custom 수락 드롭 각각1/1/1과 후속 클릭16/16이 성공했지만 마지막 Escape 취소가1/0/0으로 실패했습니다. `true-current`의 비허용 영역 텍스트 드래그도1/0/0이었습니다. 따라서 정상 수락 드롭의 성공과 기존 취소/거절 문제를 구분해야 하며, 다른 Windows 환경의 결과를 동일 조건으로 합치지 않습니다.

회귀 항목의 준비와 정리는 정규 5종 버튼 측정 입력 성공으로 세지 않습니다. 준비 과정에서 실제 입력을 보낸 경우 그 실패도 별도 결과로 보존해야 합니다. IME, 클립보드, 외부 프로그램으로의 OLE 드롭과 장거리 화면 밖 드래그는 이 범위에 포함되지 않습니다.

별도 새 폴더에서 `--admin-api-bridge`를 추가하면 실제 호스트 API 프록시 경로를 대조할 수 있습니다. Windows 권한이나 시스템 설정은 바꾸지 않습니다.

## 190회 현장 보고에 따른 비교 설정

`--hold-ms`는 이제 10~300ms의 서로 다른 정수를 받습니다. `--shuffle-seed 190`으로 회차마다 누름 길이 순서를 재현 가능하게 섞고, `--click-gap-ms 2000`으로 클릭 시작 간격의 하한을 2초로 지정할 수 있습니다. 업무 전환 후 새 업무 열기/취소와 설정 열기/닫기의 순서는 기능상 의존성이 있어 유지합니다. 실제 입력 순서는 결과의 `trials`에 남습니다. 전체 150회 한도와 네이티브 기록 300초 한도는 유지하므로 긴 간격의 대규모 비교는 독립 실행으로 나눕니다. 중간 종료를 통과로 처리하지 않습니다.

```powershell
python -X utf8 -B scripts/test-lab/product-short-click-native.py --output outputs/product-native-new --hold-ms 10 20 30 50 70 100 150 --per-interval 1 --shuffle-seed 190 --click-gap-ms 2000 --internal-drag-checks
python -X utf8 -B scripts/test-lab/summarize-product-clicks.py outputs/product-native-new/product-click-result.json --output outputs/product-native-new/timing-summary.json
```

요약은 단계/요청 길이/버튼 종류별 성공과 실패 유형, 실제 호출 길이, DOM 간격, 누름 관찰 지연의 P50/P95/P99/최대값 및 시계 오차를 제공합니다. 놓음 호출이 반환된 뒤 DOM 누름이 관찰된 입력은 정렬 오차를 반영해 별도 표시합니다. 이 값은 OS 훅에서 측정한 놓음 시각이 아니며 현장 보고서의 OS 훅 지연값과 동일한 수치로 비교하지 않습니다. 후속 버튼 검사와 구간별 시험을 섞지 않고, 첫 실패 이후 미시도 횟수도 남깁니다.

## 판정과 한계

### 첫 키 입력 전후 비교

`--keyboard-transition-key Escape|Shift|Enter`는 별도 선택 시험입니다. 키별로 새 출력 폴더를 빌드하고 새 앱/프로필에서 한 번씩 실행합니다. 기존 `state`가 있으면 실행을 거절하며 한 실행에서 여러 키를 시험하지 않습니다. 기존 키보드/드래그 회귀와 보완 시험 옵션을 함께 지정하면 입력 전에 거절합니다.

```powershell
powershell -File scripts/test-lab/product-short-click-native.ps1 -OutputDirectory outputs/keyboard-escape-new -BuildOnly
python -X utf8 -B scripts/test-lab/product-short-click-native.py --output outputs/keyboard-escape-new --keyboard-transition-key Escape --per-interval 1 --hold-ms 10 20 30 50 100 150 300
```

Shift와 Enter는 각각 다른 새 출력 폴더에서 실행하세요. Runtime/입력 경로 대조 옵션은 별도로 지정할 수 있지만, 이 시험을 추가했다고 제품의 입력 경로 기본값이 바뀌지는 않습니다. 위 예는 키 전 업무 전환 7회와 키 후 같은 순서의 7회입니다. 누름 길이를 생략하면 10/20/30/50/100/150/300ms이며 기본 두 회차는 총 28회입니다. 셔플을 지정해도 키 전후 같은 배열을 재사용합니다.

이 모드의 업무 3개는 메시지 0개, 요청 0개, `lastRunId` 없음, idle 상태로 만듭니다. 합성 응답 스트림과 Claude 실행을 시작하지 않습니다. 최초 서버 상태와 최종 서버 상태는 `keyboardTransitionFixture`/`finalFixture`, 각 단계의 현재 업무 메시지 수와 실행 ID 유무는 `keyboardTransition.stages`에 남습니다. 업무 제목이나 본문은 별도로 수집하지 않습니다.

첫 구간은 기존 키보드 회귀를 실행하지 않습니다. 관측기를 설치한 뒤 ARM을 기다리므로 해당 앱은 마우스로 전경 선택하고, 키보드로 활성화하거나 F8/단축키를 누르지 마세요. 페이지의 모든 keydown/keyup 개수와 예정 키 일치/신뢰 여부만 확인합니다. 첫 구간에 키가 관측되거나 예정 키 외 입력이 관측되면 `invalid_key_boundary`로 중단합니다. 이 계수는 관측기 설치 이후의 DOM 범위이며 앱 시작 이전 또는 다른 프로그램의 전체 키 이력을 증명하지 않습니다. 키값, 입력 문자, scan code, 본문을 보관하지 않습니다.

각 클릭은 준비용 JS로 같은 첫 업무를 복원한 뒤 같은 둘째 업무 제목을 Windows SendInput으로 누릅니다. 준비에 키보드나 DOM click을 사용하지 않으며, 목표와 좌표를 확보하고 측정을 준비한 다음 1초를 기다려 입력합니다. 준비 JS는 측정 성공으로 세지 않습니다. 각 입력의 호출 QPC, 네이티브 큐 관측, DOM 이벤트, 실제 목표 업무 GET/선택 결과를 함께 보관합니다. 기존 호출 시간/큐 관측과 물리 장치 시각의 차이는 그대로 적용됩니다.

Escape/Shift는 마지막 측정 클릭이 남긴 업무 제목 포커스를 그대로 두고 OS 누름/놓음을 정확히 한 번 보냅니다. Enter는 버튼 활성화나 전송을 피하도록 본문 비동작 영역을 JS로 명시적으로 포커스합니다. Enter의 키 전후 각 클릭 준비에도 같은 포커스 준비를 적용하며 이 별도 조건을 `focusPreparation`에 남깁니다. 키 전후 포커스가 바뀌면 `invalid_focus_change`로 분리합니다. 예정 키의 신뢰된 DOM down/up 각 1회가 필요하며 한글 IME 시험은 포함하지 않습니다.

네이티브 계측을 켠 경우 새 `AxTraceStartKeys`를 이 모드에서만 사용하여 Escape/Shift/Enter 관련 큐/창 메시지를 `nativeKeyRows`에 따로 보존합니다. 기존 일반 시험은 원래 `AxTraceStart`를 사용합니다. 구 진단 DLL로 키 계측을 제공할 수 없으면 실패하며 조용히 일반 시험으로 바꾸지 않습니다. `--no-native-trace` 비교에서는 이 네이티브 경계가 없음을 명시합니다.

클릭 실패는 재생하거나 복구 성공으로 바꾸지 않습니다. 외부 입력/전경 변경/송신 실패/관측 손실은 중단하고, 안전 조건을 유지한 개별 클릭 실패는 기록한 뒤 다음 독립 시험의 시작 업무만 복원합니다. `target_changed`는 대상 이동/교체/다른 요소 수신이고 `dom_release_not_observed`와 별도로 집계합니다. 대상 위치는 ARM, 입력 이벤트, 클릭 미관측 종료 시 표본으로 확인하므로 짧은 이동을 모두 관측한다는 뜻은 아닙니다. 정상 click 후 화면 갱신은 입력 대상 이동으로 세지 않습니다.

모든 예정 시험을 끝내도 실패한 클릭이 하나라도 있으면 `complete=true`, `passed=false`이고 프로그램도 비정상 종료합니다. `valid_completed_comparison`은 비교 조건이 유지됐다는 뜻이지 클릭 성공 판정이 아닙니다. 키보드 선행이 없는 결과와 기존 키보드 회귀 뒤 결과를 같은 조건으로 합치지 마세요.

```powershell
python -X utf8 -B -m unittest tests.test_workspace_keyboard_transition_probe tests.test_workspace_product_runtime_probe
node scripts/test-lab/verify-keyboard-transition-observer.cjs
```

위 자동 검사는 구성/관측기의 경계 검사이며 실제 Windows 입력 검증을 대신하지 않습니다.

- 각 입력은 신뢰된 `pointerdown → mousedown → pointerup → mouseup → click` 1세트, 목표 대상, 기능 결과를 함께 확인합니다. 업무 전환은 실제 세션 GET 1회, 모달은 열림/닫힘 전환 1회를 요구합니다.
- 새 업무 창 취소 후 이전 업무가 유지돼야 합니다. 실패 후 재시도나 복구 입력을 최초 성공으로 합치지 않습니다.
- 프로토콜 개입이 필요했던 회귀는 현재 결과 형식에서 `passed=false`, `recoveryAttempted=true`로 남깁니다. 개입 뒤 기대한 상태를 관찰했는지는 `probeSatisfied`로 별도 표시하며 후속 정상 제품 클릭과 합치지 않습니다.
- `requestedHoldMs`는 `SendInput` 누름 호출이 반환된 뒤 시작한 타이머의 요청 길이입니다. `actualCallHoldMs`는 호출 시작부터 놓음 호출까지이므로 누름 호출 지연도 포함합니다. `domHoldMs`와 네이티브 메시지 시각은 각각 다른 관측점입니다. 이를 물리 마우스의 정확한 누름 시간으로 표현하지 않습니다.
- `nativeQueueEvidence`는 한 시험의 관측 구간 안에서 같은 HWND에 단 한 쌍의 누름/놓음이 있는 경우를 후보로 묶습니다. 원래 큐 메시지 시각 차이와 관측 콜백 간격을 별도로 기록하며, 일대일 대응이 불명확하면 따로 표시합니다.
- UI 스레드의 저수준 훅이 `SendInput`을 지연시키지 않도록 저수준 훅은 끕니다. 관련 창/스레드의 큐와 창 프로시저 관측은 유지합니다. 등록 성공과 실제 메시지 수신 범위는 `nativeCallbackCoverage`로 구분합니다.
- 합성 응답 조각을 실제 서버 이벤트 경로로 보냅니다. `conversationMutationTimes`는 DOM 변경 관측이며 업무 전환에 따른 화면 교체도 포함합니다. 서버가 조각을 만들었다는 사실만으로 클릭 중 스트리밍 렌더링이 겹쳤다고 판정하지 않습니다.
- 메모리는 호스트 및 WebView 프로세스 표본입니다. Python 서버는 포함하지 않으며, 호스트에는 시험 기록과 JSON 직렬화 할당도 포함됩니다. 짧은 실행 결과만으로 누수가 없다고 판정하지 않습니다.
- 진단 큐는 4096개, 보존 네이티브 행은 30000개, 입력별 DOM 이벤트는 32개로 제한됩니다. 누락/설치 실패/종료 실패가 있으면 최종 통과로 처리하지 않습니다.

## 산출물

- `product-click-result.json`: 입력별 이벤트/기능 결과, 네이티브 메시지, 시간 정렬 오차, 메모리 표본
- `server-result.json`: 합성 이벤트 수, 서버 오류와 호스트 종료 코드
- `product-build.json`: 제품, index.html 및 시험기 소스 SHA-256
- `target-geometry.json`: 마지막 입력 전 CSS/화면 좌표 및 창 경계
- `geometry-failure.json`: 소유 창 검증 실패 때 실제 hit/root/foreground 창 정보

실제 제품 코드에서 클릭이 누락된 것과 준비 단계에서 입력을 보내지 못한 것은 구분합니다. `attempted`는 정규 5종 버튼 측정만 세므로 0이어도 `setupInputs`에 실제 입력이 있을 수 있습니다. 실제 입력을 보낸 준비 실패를 입력 전 중단으로 분류하지 않습니다. 첫 실패 뒤에는 원인을 먼저 확인하고 새 출력 폴더에서 다시 실행합니다.

## 완료한 현지 검증

2026-12-02 최종 `safe-baseline-final1`은 호스트 입력 옵션 false를 유지하고 첫 포커스 전달 보완이 있는 실제 제품 소스로 실행했습니다. 시험용 드롭 변경, JS no-op, CDP 취소 없이 10/15/20/30/40/50/60/70/80ms의 제품 버튼61/61회와 회귀9/9종이 자연 통과했습니다. 첫 prompt 준비 입력10ms도 통과했고 입력 전 문서 포커스가 이미 true였습니다. 네이티브411행에서 overflow/contention/failure는0, 종료 후 hooks는0이었습니다. 요청 시간은 물리 장치의 실제 누름 길이를 뜻하지 않습니다.

이 실행의 host+WebView private 메모리는 시작363.69MiB, 회귀 후445.15MiB, 구간별45회 뒤446.11MiB, 안정화 표본436.64MiB였습니다. 호스트만 보면63.46→64.06→59.61→54.21MiB, 핸들은536→585→588→588입니다. 초기 사용 증가 이후 이 짧은 구간에서 지속 상승을 관찰하지 않았지만 Python 서버는 제외하며 장시간 누수 검증은 아닙니다.

같은 개발 PC의 대조에서는 host 입력 옵션 true와 외부 드롭 true 조합에서 비편집 영역으로 텍스트/링크를 드래그한 뒤 자연 dragend가 누락됐습니다. CDP 취소는 종료와 후속 클릭을 복구했지만 이후 custom MIME 드롭을 보존하지 못했습니다. no-op 수락 변형은 정상 드롭과 후속 custom 드롭을 보존했으나 Escape 취소에서 미종료가 남았습니다. 외부 드롭만 끄는 변형은 custom 드롭을 보존하지 못했고, 취소 뒤 외부 드롭을 재등록하는 마지막 변형도 후속 custom 드롭에 실패했습니다. 해당 후보를 전체 동작이 검증된 개선으로 합치지 않습니다. OS는 `10.0.26300.0`, runtime은 `158.0.4370.45`이며 제공된 Windows10 실패 환경의 근본 원인/해결은 아직 입증하지 못했습니다.

2026-12-01 이 개발 PC에서 실행한 결과입니다. 실제 검증 OS 버전은 `10.0.26300.0`이고 제공된 실패 기록의 OS 버전은 `10.0.19044.0`입니다. 다른 PC에서 신고된 누락의 해결 증거로 확대 해석하지 않습니다.

| 조건 | 실제 Windows 입력 | 결과 |
| --- | ---: | --- |
| 제품 화면, 일반 API 경로 (`baseline-probe5`) | 30회 | 30회 성공 |
| 제품 화면, 호스트 API 프록시 (`admin-probe5`) | 30회 | 30회 성공 |
| 제품 화면, API 프록시와 메모리 반복 (`memory-probe5`) | 90회 | 90회 성공 |
| 제품 화면, 일반 API 경로와 20ms 요청 (`quick20-probe`) | 50회 | 50회 성공 |
| 제품 화면, API 프록시와 20ms 요청 (`quick20-admin`) | 50회 | 50회 성공 |
| 제품 화면, 기본 입력 경로와 10/15/20ms (`short10-baseline`) | 30회 | 30회 성공 |
| 제품 화면, 호환 입력 경로와 10/15/20ms (`short10-compatibility`) | 30회 | 30회 성공 |
| 기본 경로, 키보드/모달/드래그 취소 후 버튼 (`regression-baseline2`) | 5회 | 5회 성공, 회귀 3종 통과 |
| 호환 경로, 키보드/모달/드래그 취소 후 버튼 (`candidate-regression3`) | 5회 | 5회 성공, 회귀 3종 통과 |
| 별도 고정 버튼, 입력 처리 옵션 false/true와 호스트 정체 유무 4조건 | 24회 | 24회 성공 |

완주한 제품 실행의 정규 버튼 시험 합계는 320/320회 성공입니다. 아래에 적은 실제 포커스 준비 입력의 실패 1건은 이 정규 버튼 집계와 별도로 보존하며, 모든 실제 입력이 성공했다는 뜻은 아닙니다. 첫 150회는 20ms를 추가하기 전의 빌드이며, 5종 컨트롤과 30~80ms 요청 구간을 포함합니다. 별도 20ms 일반 경로 50회에서 DOM 누름 간격은 12.7~25.9ms, 프록시 경로 50회에서는 11.5~22.6ms였습니다. 일반 경로의 네이티브 큐에는 누름/놓음이 각각 50개 있지만 캡처에 따라 누름과 놓음 HWND가 달랐으므로, 같은 HWND만 요구하는 엄격한 pair 후보는 생성되지 않았습니다. raw 행은 모두 보존합니다. 각 완료 실행의 네이티브 기록 손실/설치 실패/종료 실패는 0건입니다. 고정 버튼 24회는 별도 `short-click-host-ab` 시험이며 제품 흐름 검증으로 합치지 않습니다. 고정 버튼 시험의 요청 누름 시간과 실제 DOM 시간도 서로 다를 수 있습니다. 고정 버튼 시험에서 사용한 200ms는 누름 길이가 아니라 별도로 가한 호스트 정체 시간입니다.

10/15/20ms 시험의 실제 DOM 누름 간격은 기본 경로 8.2~33.3ms, 호환 경로 5.9~23.6ms였습니다. 요청 길이와 관측 간격은 같은 값이 아닙니다. 두 경로 모두 정규 버튼을 통과했으므로 이 결과는 호환 옵션의 개선 효과를 입증하지 않습니다.

호환 경로의 첫 회귀 실행(`regression-compatibility`)은 실제 20ms 포커스 준비 클릭에서 DOM 누름만 관찰되어 중단됐습니다. SendInput 누름/놓음 호출은 반환됐고 DOM 누름 이후 약 194ms까지 놓음/클릭이 없었습니다. 관측된 네이티브 행에도 UP이 없었지만 필터와 수신 창 범위 때문에 최종 메시지 미전달을 확정하지 않습니다. 이 실행은 정규 버튼 `attempted=0`이고 키보드/드래그 시험에도 진입하지 않았습니다.

관찰 대기만 1초로 늘린 별도 실행(`candidate-regression3`)에서는 준비 클릭, 회귀 3종과 정규 버튼 5회가 통과했습니다. 이때 DOM 놓음은 누름 관찰 후 17.9ms에 왔으므로 기존 실패가 짧은 관찰 대기 때문이었다고 설명할 수는 없습니다. 기존 실패는 미해명 사례로 남습니다. 호환 옵션을 현장 문제의 확정 해결책 또는 기본 경로보다 우수하다고 판정하지 않습니다.

제품 일반 API 경로에서는 관찰된 DOM 누름 구간에 대화 영역 변경이 겹친 경우가 10/30회였습니다. 업무 전환 자체를 제외하면 8/24회입니다. 실제 Claude 호출이 아닌 합성 이벤트 시험입니다.

20ms 전용 검증은 두 API 경로를 합쳐 100/100회 성공이며, 5종 버튼 각각 일반 경로 10회와 프록시 경로 10회로 총 20회씩입니다. 준비 단계에서 중단된 실행과 중간까지만 진행한 예비 시험은 위 완료 집계에 넣지 않았습니다.

첫 30회 실행의 전체 WebView/호스트 private 메모리는 일반 경로 약 327→409MiB, 프록시 경로 약 324→393MiB였습니다. 별도 새 프로필에서 90회 반복해 다음 표본을 확인했습니다. 소유 PID에 한정해 프로세스 종류를 확인했으며 전체 명령줄은 저장하지 않았습니다.

| 30회씩 반복한 회차 | 전체 private MiB | 호스트 private MiB | Renderer private MiB | GPU 프로세스 private MiB | 호스트 핸들 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1회차 | 399.59 | 59.28 | 82.23 | 200.60 | 728 |
| 2회차 | 400.34 | 61.77 | 81.68 | 198.15 | 727 |
| 3회차 | 401.51 | 59.11 | 81.88 | 201.82 | 723 |

첫 회차 전 GPU 프로세스 private 메모리는 123.77MiB였고 첫 회차에서 약 77MiB 증가했습니다. 이후 세 회차 표본에서는 비슷한 범위에 머물렀습니다. 이는 프로세스 private 메모리이며 전용 GPU 메모리나 GPU 사용률 측정값이 아닙니다. 초기 화면/기능 캐시와 시험 기록 할당을 포함한 짧은 실행이므로 장시간 누수가 없다고 판정하지 않습니다.
