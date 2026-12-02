# AX Workspace 0.23.50 — 클릭 호환성 기본 사용과 끄기 설정

2026-12-02 동일 버전 제품 갱신 안내입니다. 이번 소스와 설치본은 클릭 호환성을 기본으로 사용합니다. 공개 파일 교체 여부와 최종 해시는 GitHub 릴리즈의 게시 내역 및 `SHA256SUMS.txt`를 기준으로 확인하세요.

## 클릭 호환성을 기본으로 사용합니다

별도로 저장한 선택이나 시험용 실행 설정이 없으면 `AllowHostInputProcessing=true`로 시작합니다. 특정 Windows 빌드나 WebView2 버전으로 적용 범위를 제한하지 않습니다. 클릭 시간 하한을 두거나, 누락된 클릭을 합성하거나, 누르는 순간에 업무를 강제로 실행하지 않습니다.

**설정 → 클릭 호환성**에서 다음 상태를 구분합니다.

- **현재 실행:** 실제 실행 중인 창에서 확인한 입력 방식입니다. 확인하지 못하면 그 상태를 표시합니다.
- **적용 설정:** 별도 선택이 없으면 **기본값(사용)**으로 표시합니다. 사용자가 저장한 켜기와 끄기는 기본값보다 우선합니다.
- **다음 실행:** 앱을 완전히 종료한 뒤 다시 실행할 때 요청할 입력 방식입니다.

설정 저장은 진행 중인 업무나 창을 중단하지 않습니다. 새 입력 방식은 다음 시작 때 적용하며 실제 적용값을 확인합니다. 적용 확인이 누락되거나 요청과 다르면 성공으로 표시하지 않습니다.

## 끄기와 다시 켜기

1. **설정 → 클릭 호환성 → 기존 방식으로 되돌리기**를 누릅니다. 또는 사용을 끄고 **선택 저장**을 누릅니다.
2. 트레이나 설정에서 앱을 **완전히 종료**합니다. 창의 X만 누르면 앱이 남아 있을 수 있습니다.
3. 앱을 다시 실행하면 기존 방식으로 시작합니다.

저장한 끄기는 재시작과 업데이트 후에도 유지됩니다. 준비된 앱 창에서 다시 사용을 켜고 저장한 뒤 완전히 재시작할 수도 있습니다. 현재 입력 상태를 확인할 수 없어 다시 켜기가 제한된 경우에도 끄기는 저장할 수 있습니다. 시험용 실행 설정이 있으면 해당 설정이 저장한 선택보다 우선한다는 안내를 표시합니다.

**일부 환경에서 글자나 링크를 끌다가 Escape로 취소하는 문제가 남아 있습니다.** 입력에 문제가 생기면 호환성을 끄고 다시 실행하세요. 이번 기본값 변경을 이 취소 문제의 수정이나 모든 환경의 무결함으로 설명하지 않습니다.

## 이번에 확인한 범위

- **사용자가 제공한 REV3 현장 보고:** 호환 경로의 첫 키 비교 28/28과 실제 Claude 명령 및 완료 알림을 포함한 57/57, 합계 85/85 성공입니다. Windows 10 Enterprise LTSC 2021, 19044.6332, Runtime 158.0.4370.45, SDK 1.0.4258.31에서 얻은 보고서 수치이며, 이번 제품 빌드에서 같은 85회를 다시 시험한 결과는 아닙니다.
- **이번 기본 사용 정책의 집중 검사:** 설정 저장, 기본값과 명시적인 끄기의 우선순위, 적용 확인, 복구, 화면 및 앱 업데이트 내역 검사에서 126개 통과, 심볼릭 링크 생성 권한이 필요한 1개는 건너뛰었습니다.
- **실제 시작과 설정 인계:** 별도 임시 demo 상태에서 실제 Python 부모와 제품 Desktop EXE를 두 번 실행했습니다. 선택 파일 없이 기본 사용, 끄기 저장 후 현재 창 유지, 완전 재시작 후 끄기 적용, 다시 켜기 저장의 네 가지를 확인했습니다. 두 실행은 정상 종료했고 사용자 설치 앱과 기존 프로필은 변경하지 않았습니다.

이번 정책 변경에서는 큰 입력 반복 시험과 장시간 메모리 시험을 다시 수행하지 않았습니다. 이전 입력 회귀와 메모리 표본을 이번 빌드의 신규 결과로 합산하지 않습니다. 개발 PC의 정상 수락 드롭과 Escape 취소는 서로 다른 조건이며, 남은 취소 실패도 기록에 유지합니다. [현장 보고, 이전 검사와 이번 검사 구분](REV3_CLICK_COMPATIBILITY_20261202.md)

## 같은 버전의 새 설치본 적용

앱 버전은 **0.23.50**을 유지합니다. 기존 0.23.50 사용자는 트레이에서 앱을 **완전 종료**한 뒤 새 Setup을 다시 받아 설치하고 앱을 시작하세요. 같은 버전이므로 새 버전 알림이 나타나지 않을 수 있으며, 이미 내려받은 예전 파일은 바뀌지 않습니다.

설치는 프로그램을 갱신합니다. 기존 업무, 대화, 업무 폴더, 첨부, 앱 설정과 Claude 인증을 삭제하지 않습니다. Windows 전역 환경이나 공용 WebView2 Runtime을 변경하지 않습니다.

- [Windows Setup](https://github.com/bongG-moon/workspace_local/releases/download/v0.23.50/AX-Workspace-0.23.50-Setup.exe)
- [EXE ZIP](https://github.com/bongG-moon/workspace_local/releases/download/v0.23.50/AX-Workspace-0.23.50-exe.zip) / [VBS ZIP](https://github.com/bongG-moon/workspace_local/releases/download/v0.23.50/AX-Workspace-0.23.50-vbs.zip)
- [사내 반입용 소스 ZIP](https://github.com/bongG-moon/workspace_local/releases/download/v0.23.50/workspace-local-0.23.50-source.zip)
- [공개 파일 SHA256 목록](https://github.com/bongG-moon/workspace_local/releases/download/v0.23.50/SHA256SUMS.txt)

제품 ZIP 네 개, 설치 파일 및 호환 다운로드 이름 네 개, 소스 ZIP과 체크섬 목록을 갱신 대상으로 합니다. `Company-Workspace` 이름의 파일은 기존 업데이트 경로와의 호환성을 위한 것입니다. 제품 태그 `v0.23.50`과 제품 소스 ZIP의 기준점은 이번 제품 커밋으로 갱신하며, 최종 커밋과 공개 파일 확인 결과는 게시 내역에 기록합니다.

## 별도 진단 파일은 그대로 보존합니다

이번 갱신에서 기존 진단 및 보조 파일 일곱 개는 교체하지 않습니다. 제품의 새 기본값과 별도 진단 프로그램의 시험 경로를 혼동하지 마세요.

- [클릭 진단 r9 rev3](https://github.com/bongG-moon/workspace_local/releases/download/v0.23.50/AX-Workspace-Click-Diagnostic-0.23.50-r9_rev3.zip)와 기존 r9 다운로드 이름은 같은 진단판을 유지합니다.
- [진단 r9 rev3 소스 ZIP](https://github.com/bongG-moon/workspace_local/releases/download/v0.23.50/AX-Workspace-Click-Diagnostic-0.23.50-r9_rev3-source.zip)의 진단 소스 기준은 `3fc0329`입니다. 진단 안의 제품 기준점 `baseCommit`은 `40ae01e58d8f51d5103648e2392cbd5962fa1019`로 유지됩니다.
- [입력 호환 비교 시험판](https://github.com/bongG-moon/workspace_local/releases/download/v0.23.50/AX-Workspace-Input-Compatibility-Trial-0.23.50.zip)은 A 기존 초기화, C 명시적인 false, B 명시적인 true를 비교하는 기존 도구입니다.
- [클릭 진단 r5](https://github.com/bongG-moon/workspace_local/releases/download/v0.23.50/AX-Workspace-Click-Diagnostic-0.23.49-r5.zip), [Claude 연결 종합 진단 r3](https://github.com/bongG-moon/workspace_local/releases/download/v0.23.50/AX-Workspace-Connection-Check-All-0.23.49-r3.zip), [사번 목록 조회 도구](https://github.com/bongG-moon/workspace_local/releases/download/v0.23.50/export_registration_employee_ids.py)도 보존합니다.

진단은 새 폴더에 풀고 ZIP 안의 사용안내를 따르세요. 예전 검증 수치는 해당 진단 소스와 환경의 결과이며, 이번 제품 기본값 변경의 전 환경 검증을 대신하지 않습니다. 앞선 0.23.50 변경 이력은 앱의 업데이트 내역과 Git 기록에 보존합니다.
