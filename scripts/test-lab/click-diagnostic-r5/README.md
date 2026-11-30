# 클릭 진단 r5 소스와 재검증

별도 진단 프로그램 `AX-Workspace-Click-Diagnostic-0.23.49-r5.zip`의 정본입니다. 일반 앱 0.23.50에는 이 진단 코드를 주입하지 않습니다. r4 결과와 비교할 수 있도록 진단 앱 기반은 0.23.49, 커밋 `eddd06b2d083c1e80928df70ffa2bc34779c8d3a`로 고정합니다.

`overlay/`의 13개 파일은 검증한 EXE의 소스 검토 ZIP에서 추출한 정확한 바이트입니다. `source-manifest.json`에는 원본과 진단 소스의 SHA-256이 있습니다. `delivery-manifest.json`은 배포 ZIP과 내부 파일의 해시를 고정합니다. 사용자의 진단 결과, 업무 기록, 인증 정보는 포함하지 않습니다.

## 진단 프로그램 사용

배포 ZIP을 새 폴더에 풀고 [사용안내.md](사용안내.md)를 따르세요. 프로그램을 실행하는 데 소스 복원은 필요하지 않습니다. 기존 검증의 범위와 한계는 [검증결과.md](검증결과.md)에 있습니다. 클릭 누락의 근본 원인이 해결됐다는 판정은 아닙니다.

## 소스 복원과 빌드

다음 명령은 이 저장소 루트에서 실행합니다. Python 3.11 이상과 Git이 필요하며, 빌드는 Windows .NET Framework 컴파일러와 고정 WebView2 SDK를 사용합니다.

```powershell
python -X utf8 -B scripts/test-lab/click-diagnostic-r5/prepare.py
powershell -File build/click-diagnostic-0.23.49-r5/Build-ClickDiagnostic.ps1
```

복원 대상 폴더가 이미 있으면 덮어쓰지 않고 중단합니다. `--destination`으로 새 경로를 지정할 수 있습니다. SDK 패키지를 미리 준비했다면 빌드 명령에 `-SdkPackage <nupkg 경로>`를 추가하세요. `deploy/WebView2.lock.json`의 해시가 일치해야 합니다.

사내 반입용 소스 ZIP에는 Git 이력이 없으므로 외부 Git 체크아웃에서 아래 기반 아카이브를 생성해 함께 반입합니다. 복원기는 아카이브의 커밋 표식과 변경 대상 파일 해시를 확인합니다.

```powershell
git archive --format=tar --output=ax-click-diagnostic-base.tar eddd06b2d083c1e80928df70ffa2bc34779c8d3a
python -X utf8 -B scripts/test-lab/click-diagnostic-r5/prepare.py --base-archive ax-click-diagnostic-base.tar
```

빌드가 생성하는 소스 번들과 EXE는 내장 파일 일치 검사를 수행합니다. 컴파일 시각 등으로 재빌드 EXE의 해시는 배포 EXE와 달라질 수 있습니다. 원본 진단 소스와 기반 커밋은 같아야 합니다.

## 배포본 무결성 확인

```powershell
python -X utf8 -B scripts/test-lab/click-diagnostic-r5/verify_release.py <AX-Workspace-Click-Diagnostic-0.23.49-r5.zip 경로>
```

ZIP 전체 해시, 내부 체크섬 목록, 소스 오버레이와 공개 파일 목록을 확인합니다. 실행하지 않는 검사이므로 Windows가 아닌 환경에서도 가능합니다.

## 회귀 시험

기본 경로에 소스를 복원하고 빌드한 뒤 실행합니다. 웹 시험은 Node.js, Playwright 및 Microsoft Edge가 필요합니다. `require('playwright')`가 가능한 환경을 준비하세요.

```powershell
python -X utf8 -B scripts/test-lab/click-diagnostic-r5/verify_unit.py
python -X utf8 -B scripts/test-lab/click-diagnostic-r5/native_verify.py
node scripts/test-lab/click-diagnostic-r5/verify-startup.cjs build/click-diagnostic-0.23.49-r5 outputs/ax-click-diagnostic-0.23.49-r5
node scripts/test-lab/click-diagnostic-r5/verify-input-path.cjs build/click-diagnostic-0.23.49-r5 outputs/ax-click-diagnostic-0.23.49-r5
node scripts/test-lab/click-diagnostic-r5/verify-evidence-channels.cjs build/click-diagnostic-0.23.49-r5 outputs/ax-click-diagnostic-0.23.49-r5
powershell -File scripts/test-lab/click-diagnostic-r5/live-webview-test.ps1
powershell -File scripts/test-lab/click-diagnostic-r5/visibility-test.ps1
```

결과는 `outputs/`에만 저장합니다. 실제 WebView 시험은 별도 숨김 창과 독립 프로필을 사용합니다. 합성 이벤트와 창 배치 검증은 실제 문제 PC의 물리 입력 전달을 증명하지 않습니다. 배포 ZIP의 `개발검토/tests`는 기존 검증 시점의 스크립트 모음이며 일부 패키지 조립 검사는 당시의 이전 빌드 자료를 전제로 합니다. 현재 저장소에서 재실행할 수 있는 명령은 위 목록입니다.
