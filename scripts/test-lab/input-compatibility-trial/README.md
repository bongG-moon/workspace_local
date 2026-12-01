# AX Workspace 입력 경로 비교 시험판

빠르게 누르고 떼는 클릭이 빠지는 PC에서 입력 전달 경로를 비교하는 별도 시험판입니다. 정식 업데이트나 설치 프로그램이 아니며, Windows 10의 클릭 누락을 해결했다고 검증한 버전도 아닙니다. 기존 앱의 알림과 클릭 상태 정리 개선은 세 모드에 동일하게 포함됩니다.

## 실행

ZIP을 새 폴더에 모두 풀고 아래 파일을 실행하세요. 기존 AX Workspace를 삭제하거나 다시 설치할 필요가 없습니다. 현재 PC의 Python 3.11 이상과 WebView2 Runtime을 사용하며 별도 설치·다운로드는 하지 않습니다.

| 실행 파일 | 비교 조건 |
|---|---|
| `A-baseline.cmd` | I0: 기존 초기화. 옵션 객체 없이 생성하며 실제 옵션 값은 미관측으로 기록 |
| `C-explicit-false.cmd` | I1: `AllowHostInputProcessing=false`를 명시한 옵션 객체로 생성 |
| `B-compatibility.cmd` | I2: `AllowHostInputProcessing=true`를 명시한 옵션 객체로 생성 |

I0와 I1은 같은 조건으로 간주하지 않습니다. I2는 개발 PC에서 HTML 드래그 취소와 후속 자료 드롭 회귀가 확인된 실험 경로이며 정식 앱의 기본값으로 채택하지 않았습니다. I1의 클릭 개선 효과도 아직 확인하지 않았습니다.

1. A를 실행하고 새 업무 만들기, 업무 전환, 라디오 선택 등 문제가 있던 버튼을 평소처럼 짧게 누릅니다. 실행 창의 **Trial mode: baseline**을 확인하세요.
2. 누락을 발견하면 바로 **F8**을 누릅니다. 1~2초 간격의 짧은 클릭과 조금 길게 누르는 클릭을 구분해 확인하세요. 자동 입력 비교에서는 10·15·20ms와 30~80ms를 따로 측정합니다. 손으로 정확한 시간을 맞출 필요는 없습니다.
3. **F9**로 기록을 끝내고 시험 앱의 트레이 메뉴에서 종료합니다. 창의 X만 누르면 백그라운드에 남을 수 있습니다.
4. C를 실행하고 **Trial mode: explicit-false**, B를 실행하고 **Trial mode: compatibility**를 각각 확인합니다. 이전 시험 앱을 종료한 뒤 같은 업무 수와 화면, 같은 실행 중/완료 상태를 구성해 같은 버튼을 비교하세요. 새 업무 창을 취소한 후 홈으로 바뀌었다면 원래 업무 화면으로 돌아온 뒤 다음 클릭을 합니다.
5. 다른 모드에서 좋아졌더라도 드래그, 텍스트 선택, 모달 취소, 다른 앱에서 돌아오는 첫 클릭, 완료 알림 이후 클릭을 함께 확인하세요. A에서도 실패가 재현되지 않으면 이번 비교만으로 효과를 판정할 수 없습니다. 비교 순서도 바꾸어 반복하고 요청한 누름 시간과 실제 OS 누름 길이를 구분합니다.

각 실행은 `%LOCALAPPDATA%\CompanyAgent\input-trial\<시각-A또는B또는C-ID>`에 새 상태와 캐시, WebView 프로필을 만듭니다. Windows 10의 경로 길이 제한을 고려한 짧은 폴더명입니다. 기존 업무, 설정, WebView 프로필은 가져오지 않습니다. 비교 시 새 시험용 업무 폴더를 선택하세요. 실제 Claude 요청에는 현재 PC에 설치된 Claude와 기존 로그인 환경을 사용할 수 있으며, 런처가 Claude 계정이나 MCP, 스킬 설정을 변경하지는 않습니다.

## 기록 확인

앱의 제목은 세 모드 모두 `AX Workspace`입니다. 모드는 실행 파일과 실행 창에서 구분하며 결과 폴더도 실행 창에 표시됩니다. `launch.json`에는 선택한 모드와 실행 파일 해시가 남습니다. `records`의 `.jsonl` 첫 `start` 행의 `controllerCreation`은 실제 사용한 생성 오버로드, 생성 완료, 옵션 읽기 확인 값을 기록합니다. I0의 `hostInputProcessing`은 `null`이며 미설정을 명시적 false로 해석하지 않습니다. 읽기 확인은 WebView 내부 라우팅을 독립 측정한 결과가 아닙니다. 옵션 미지원, 값 불일치, 런처와 호스트의 모드 불일치는 다른 모드로 대체하지 않고 시작 실패로 처리합니다.

`environment.windows`에는 읽은 레지스트리 위치와 상태, ProductName, EditionID, DisplayVersion, CurrentBuild, UBR, 조합한 `fullBuild`가 남습니다. 읽기 실패와 누락 값은 미확인 상태로 보존합니다. `.NET` 등록 Version과 Release, SDK Core DLL의 assembly/file 버전도 따로 기록합니다. SDK 패키지 버전은 `provenance.sdkPackage`, 실제 로드된 Runtime은 `start.runtime`입니다. NT 10.0이나 ProductName 하나만으로 Windows 10/11을 판정하지 않습니다.

F8/F9는 시험 앱이 전경일 때 동작합니다. 이미 다른 앱이 단축키를 사용하면 `start`의 등록 결과에 실패가 표시됩니다. 기록은 최대 5분이며 앱 사용 자체는 계속할 수 있습니다. 비교가 길어지면 앱을 종료한 뒤 새 실행으로 기록하세요. 확인 요청 시 비교한 모드들의 `launch.json`, `records/*.jsonl`, 같은 이름의 `.summary.json`과 어느 버튼에서 실패했는지 전달하세요. `state` 폴더 전체는 업무 내용을 포함할 수 있으므로 진단을 위해 보낼 필요가 없습니다.

기본은 `light` 관찰입니다. DOM 이벤트와 별도 Raw Input, 상태와 메모리 수치를 기록하며 전역 저수준 마우스 훅을 설치하지 않습니다. 창 메시지 전달 경계가 필요한 경우에만 다음처럼 `detail`로 비교할 수 있습니다. 세 모드의 관찰 수준은 같게 유지하세요.

```powershell
.\Start-InputCompatibilityTrial.ps1 -Mode baseline -TraceMode detail
.\Start-InputCompatibilityTrial.ps1 -Mode explicit-false -TraceMode detail
.\Start-InputCompatibilityTrial.ps1 -Mode compatibility -TraceMode detail
```

`detail`은 시험 창과 WebView 하위 창의 메시지 훅에 더해 OS 저수준 마우스 훅(`WH_MOUSE_LL`)도 켭니다. 계측 자체가 입력 타이밍에 영향을 줄 수 있으므로 기본 `light`와 구분해 해석합니다. 보안 정책에 막히면 제한을 해제하거나 관리자 권한으로 우회하지 말고 지원 여부를 기록합니다. 훅 기록이 없다는 사실만으로 실제 놓음 유실을 판정하지 않습니다. 정상적인 실제 입력에서도 큐의 놓음과 DOM 클릭은 있으나 프로시저 훅의 놓음은 기록되지 않은 비교 사례가 있습니다.

`summarize.py`는 저장된 기록을 읽기만 하는 분석 도구입니다. F8 앞 1.5초와 뒤 1초의 Windows/웹 관측을 각 웹 수집 구간의 시계 오차와 함께 보여줍니다. 입력을 자동으로 짝짓거나 유실 횟수를 추정하지 않습니다. 표시 상한 및 생략 수는 요약에 포함됩니다.

```powershell
python -X utf8 -B .\summarize.py "결과폴더\records\input-trial-....jsonl" --output "검토-요약.json"
```

## 검증 범위와 제작

이 패키지는 같은 소스로 옵션만 비교합니다. 모든 경로가 통과한 개발 PC 결과만으로 문제가 있는 Windows 10 PC의 개선을 증명할 수 없습니다. 실제 개선 판정에는 A에서 실패한 동일 조건이 후보 모드에서 정상 처리되고 기능이 정확히 한 번 실행되는 기록이 필요합니다. 입력 재생이나 `pointerdown`에서 업무를 실행하는 우회는 포함하지 않습니다.

빌드 PC에서는 다음 명령으로 새로운 출력 경로를 사용합니다. 고정 SDK 캐시와 기존 Visual C++/.NET 컴파일러만 사용하며 정식 설치·커밋·업로드·릴리스 변경은 하지 않습니다.

```powershell
powershell -File scripts/test-lab/input-compatibility-trial/build.ps1 -Stage build/input-trial-fresh -OutputDirectory outputs/input-trial-fresh
```

`trace-build.json`은 기반 커밋과 실제 작업 트리·계측·시험 패키지 소스 해시를 구분합니다. `trial-package.json`과 `SHA256SUMS.txt`는 배포 파일 무결성 확인용이며 클릭 개선의 증거가 아닙니다. 기존 공개 r9 패키지는 갱신하지 않습니다.
