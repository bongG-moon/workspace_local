'use strict';
// Fixed guidance only. Never copy raw CLI/server errors or credentials into the dialog.
globalThis.WorkspaceErrorHelp = (() => {
  const editModelSettings = '기본 모델을 바꾸려면 이 창을 닫고 오류 아래의 ‘Claude 설정 파일 열기’를 누르세요. 메모장에서 현재 연결의 사용자 설정 파일(settings.json)을 수정하고 저장한 뒤, 앱 상단의 ‘Claude Code 재시작’을 누르세요.';
  const launchReasons = {
    profile_parse:'PowerShell이 시작 설정 파일의 문법을 읽지 못했어요.',
    profile_load:'PowerShell이 시작 설정 파일을 불러오다가 멈췄어요.',
    command_not_found:'이 실행 환경에서 Claude 명령을 찾지 못했어요.',
    config_root:'Claude 설정 폴더의 전체 경로를 확인해 주세요.',
    function_changed:'다시 불러온 Claude 함수가 처음 확인한 함수와 달라요.',
    cli_start:'Claude 실행 파일을 시작하지 못했어요.',
    cli_version:'Claude 실행 버전을 확인하지 못했어요.',
    cli_options:'Claude가 앱에 필요한 실행 옵션을 제공하는지 확인하지 못했어요.',
    cli_initialize:'Claude의 첫 연결 응답을 확인하지 못했어요.',
    cli_protocol:'Claude의 연결 응답 형식을 읽지 못했어요.'
  };
  function connectionCause(code) {
    if(code==='model_permission'||code==='model_not_found')return code;
    if(code==='resume_session_not_found')return 'missing_session';
    if(code==='cli_authentication'||code==='authentication_failed')return 'auth';
    return null;
  }
  const stages = {launcher_profile:'실행기 프로필',profile_restore:'프로필 불러오기',command_resolution:'명령 찾기',
    function_restore:'함수 확인',process_start:'프로세스 시작',version:'버전 확인',help:'실행 옵션 확인',
    initialize:'첫 연결 응답',protocol:'응답 형식 확인'};
  let shellControls;
  function diagnosticSummary(d, nested=false) {
    if(!d || typeof d!=='object')return '';
    const lines=[], ctx=shellControls?.context()||{};
    if(!nested&&/^\d+\.\d+\.\d+$/.test(ctx.version))lines.push('AX Workspace '+ctx.version);
    if(!nested&&/^[a-f0-9]{64}$/i.test(ctx.build))lines.push('빌드 '+ctx.build.slice(0,12));
    if(!nested&&ctx.root){
      const parts=String(ctx.root).toLowerCase().replaceAll('\\','/').split('/');
      const updated=parts.some((part,i)=>part==='updates'&&parts[i+1]==='versions');
      lines.push('실행 위치  '+(updated?'업데이트 버전 폴더':parts.includes('workspace-runtime')?'설치 실행 폴더':'별도 실행 폴더'));
    }
    if(Object.hasOwn(launchReasons,d.category)||connectionCause(d.category))lines.push('진단  '+d.category);
    if(connectionCause(d.category)==='auth'&&d.authAmbiguous===true)lines.push('거절 사유  모델 권한 또는 인증 문제인지 확인되지 않음');
    if(Object.hasOwn(stages,d.stage))lines.push('단계  '+stages[d.stage]+' ('+d.stage+')');
    if(/^\d{1,2}\.\d{1,3}(?:\.\d{1,6}){0,2}$/.test(d.shellVersion))lines.push('PowerShell '+d.shellVersion);
    if(['Function','Application','ExternalScript','Alias','Unknown'].includes(d.commandType))lines.push('명령 유형  '+d.commandType);
    if(['exe','cmd','bat','ps1','function'].includes(d.entryKind))lines.push('실행 항목  '+d.entryKind);
    if(d.exceptionType==='ParseException')lines.push('예외 유형  ParseException');
    if(typeof d.loadProfiles==='boolean')lines.push('호출 시 프로필 로드  '+(d.loadProfiles?'예':'아니요'));
    if(Number.isInteger(d.errorLine)&&d.errorLine>0)lines.push('오류 위치  '+d.errorLine+'행');
    if(d.encodingHint==='utf8_without_bom')lines.push('인코딩  같은 파일을 UTF-8로 해석했을 때 문법 검사를 통과했어요.');
    if(!nested&&d.startupProfile?.stage==='launcher_profile'&&Object.hasOwn(launchReasons,d.startupProfile.category)){
      lines.push('','실행기 시작 시 관찰',diagnosticSummary(d.startupProfile,true));
    }
    return lines.join('\n');
  }
  const entries = {
    not_found: ['Claude Code를 찾지 못했어요', '앱이 현재 실행 환경에서 Claude 명령을 찾지 못했어요.', ['Claude Code가 설치되지 않았거나 앱의 실행 경로에서 보이지 않을 수 있어요.', '터미널과 앱의 실행 계정이나 환경이 다를 수 있어요.'], ['PowerShell에서 claude --version을 확인하세요. claude.ps1이 차단되면 실행 정책을 바꾸지 말고 아래 안내서에서 설치 위치와 claude.cmd 확인 방법을 보세요.', '명령을 찾지 못하면 회사의 Claude Code 설치 안내를 따르거나 담당자에게 문의하세요.', '터미널에서는 되는데 앱에서만 안 되면 앱의 설정에서 완전히 종료한 뒤 같은 Windows 계정으로 다시 열어 보세요.']],
    unsupported: ['Claude 연결 기능을 확인해 주세요', '현재 Claude Code가 앱에 필요한 연결 옵션을 제공하지 않았어요.', ['Claude Code 버전이 오래됐거나 다른 실행 파일을 사용 중일 수 있어요.'], ['Windows 시작 메뉴에서 PowerShell을 열고 claude --version을 입력해 버전을 확인하세요.', '회사에 정해진 업데이트 방법이 있으면 그 안내를 따르세요. 그렇지 않으면 터미널에서 claude를 실행하고 Claude에게 ‘최신 버전으로 업데이트해 줘’라고 요청하세요. 실행 전 제안된 변경을 확인하세요.', 'Claude가 실행되지 않거나 업데이트가 제한되면 회사 담당자에게 업데이트 방법을 문의하세요.', '업데이트가 완료됐는지 확인한 뒤 앱의 설정에서 완전히 종료하고 다시 열어 연결해 보세요.']],
    missing_chat: ['원래 대화 기록을 찾지 못했어요', 'Claude가 이 대화의 세션 기록을 찾지 못했어요.',
      ['원래 사용한 Claude 설정 폴더가 바뀌었거나 세션 기록이 이동 또는 삭제됐을 수 있어요.'],
      ['설정에서 Claude 실행 환경을 열고 원래 쓰던 설정 폴더가 맞는지 확인하세요.',
       '원래 기록을 찾기 어렵다면 새 대화를 열어 필요한 내용을 복사해 주세요.'],
      '앱에 저장된 이전 대화는 유지돼요.'],
    missing_session: ['원래 대화 기록을 찾지 못했어요', 'Claude가 이 업무에 연결된 세션 기록을 찾지 못했어요.',
      ['원래 사용한 Claude 설정 폴더가 바뀌었거나 세션 기록이 이동 또는 삭제됐을 수 있어요.'],
      ['설정에서 Claude 실행 환경을 열고 원래 쓰던 설정 폴더가 맞는지 확인하세요.',
       '원래 기록을 찾기 어렵다면 이 창을 닫고 업무 화면에 ‘기록으로 새 대화’가 표시되는지 확인하세요. 앱에 남은 대화를 정리해 새 대화에서 이어갈 수 있어요.'],
      '전달할 내용을 확인한 뒤 직접 시작할 수 있어요. 원래 업무 기록은 유지돼요.'],
    access_unknown: ['모델 권한과 인증을 확인해 주세요', 'Claude Code가 요청을 거절했지만 구체적인 사유를 알려 주지 않았어요.',
      ['현재 API 키나 계정에 선택한 모델의 사용 권한이 없거나, 로그인 정보가 유효하지 않을 수 있어요.'],
      ['입력창 아래 모델에서 회사가 허용한 모델을 확인하세요.', '같은 모델을 터미널에서도 사용할 수 없다면 로그인 상태와 모델 권한을 담당자에게 확인하세요.', '터미널에서는 된다면 ‘실행 환경 자동 확인’에서 실행 파일과 설정 폴더가 같은지 비교하세요.'],
      'API 키나 토큰 값은 공유하지 마세요.'],
    auth: ['Claude 인증을 확인해 주세요', 'Claude Code가 인증 실패를 알려왔어요.', ['로그인이 만료됐거나, 앱이 평소 쓰는 터미널과 다른 설정 폴더 또는 실행 파일을 사용하고 있을 수 있어요.'],
      ['아래 ‘실행 환경 자동 확인’에서 ‘자동으로 찾기’를 누르세요. 사용할 환경의 ‘이 환경 사용’을 누르면 새 연결부터 적용돼요.',
       '연결이 안 되면 업무 자료가 없는 폴더에서 PowerShell을 열고 claude를 실행해 같은 모델에 짧은 질문을 보내 보세요. 이 질문도 토큰 사용량에 포함될 수 있어요.',
       '터미널에서도 인증 오류가 나면 회사의 Claude 로그인 또는 인증 갱신 안내를 따르세요. 터미널에서만 된다면 ‘자동 찾기로 연결되지 않을 때’를 펼쳐 설정하세요.'],
      '‘기본 모델 응답까지 확인’을 선택하고 찾으면 실제 질문을 보내요. 업무에서 선택한 다른 모델의 권한은 별도로 확인하세요.'],
    timeout: ['Claude 연결 준비가 오래 걸려요', 'Claude가 준비 응답을 제시간에 보내지 않았어요.', ['로그인 대기, MCP 연결, 시작 후크 또는 네트워크 지연이 원인일 수 있어요.'], ['같은 Windows 계정에서 PowerShell을 열고 claude를 입력해 정상적으로 시작되는지 확인하세요.', '터미널에서도 오래 걸리면 로그인 안내, 네트워크 및 최근 추가한 MCP 연결을 확인하거나 담당자에게 문의하세요.', '문제를 확인한 뒤 앱의 연결 다시 확인을 누르고 다시 요청하세요.']],
    closed: ['Claude 연결이 종료됐어요', 'Claude 연결이 예상보다 일찍 종료됐어요.', ['인증, 네트워크, CLI 실행 환경이나 보안 프로그램 등 여러 원인이 가능해요.'], ['오류가 나기 전의 안내와 발생 시점을 확인하세요.', '대화와 이번 결과에서 이미 수행된 작업 및 파일 변경을 먼저 확인하세요.', '같은 계정에서 PowerShell을 열고 claude가 정상 실행되는지 확인한 뒤 앱의 연결 다시 확인을 누르세요. 계속되면 오류 내용과 시점을 담당자에게 알려 주세요.']],
    model_rejected: ['모델 변경이 거절됐어요', '연결된 Claude가 모델 변경을 받아들이지 않았어요.', ['모델 이름이나 연결 설정이 맞지 않거나 해당 CLI가 변경을 지원하지 않을 수 있어요.'], ['현재 진행 중인 작업이 끝날 때까지 기다리세요.', '입력창 아래의 모델 버튼을 눌러 회사에서 사용할 수 있는 모델을 고르거나 기존 설정 사용을 선택하세요.', editModelSettings, '계속 거절되면 연결 다시 확인을 누른 뒤 회사 모델 설정과 Claude Code 버전을 확인해 주세요.']],
    model_timeout: ['모델 변경 결과를 확인하지 못했어요', 'Claude의 모델 변경 응답이 제시간에 오지 않았어요.', ['연결이 끊겼거나 CLI 응답이 지연됐을 수 있어요.'], ['계속할 준비가 되면 같은 대화에 필요한 다음 요청을 보내세요. 다시 연결하며 이전 요청은 자동으로 재실행하지 않습니다.', '입력창 아래의 모델 버튼에서 현재 표시된 모델을 확인하세요.', '계속 반복되면 같은 계정의 터미널에서 claude를 실행해 모델 변경이 되는지 확인하거나 담당자에게 문의하세요.']],
    model_permission: ['모델 사용 권한을 확인해 주세요', '현재 선택한 모델을 사용할 권한이 없다고 응답했어요.', ['현재 API 키나 계정, 소속 팀에 허용된 모델과 선택한 모델이 다를 수 있어요.', '모델 목록은 설정된 후보이며, 목록에 있다고 사용 권한이 확인된 것은 아니에요.'], ['다시 요청하기 전에 현재 대화와 이번 결과에서 이미 수행된 작업과 파일 변경을 확인하세요.', '오류 아래의 모델 선택 또는 입력창 아래의 모델 버튼에서 회사가 허용한 모델을 선택한 뒤 필요한 내용만 요청하세요.', '기존 설정 사용은 처음 연결한 모델로 돌아갑니다. 그 모델에도 권한이 없으면 다른 허용 모델을 선택하세요.', editModelSettings, '계속되면 사내 LLM 서비스 담당자에게 팀과 모델 이름을 알려 주고 접근 권한을 확인해 달라고 요청하세요.'], 'KEY나 토큰 값은 공유하지 않아도 됩니다.'],
    model_not_found: ['사용할 모델을 다시 선택해 주세요', '현재 연결에서 요청한 모델을 찾을 수 없거나 지원하지 않는다고 응답했어요.', ['모델 이름이나 Claude 설정의 별칭이 현재 회사 서비스와 맞지 않을 수 있어요.'], ['현재 대화와 이번 결과에서 이미 수행된 작업과 파일 변경을 확인하세요.', '오류 아래의 모델 선택에서 회사가 안내한 모델을 선택하거나 정확한 모델 이름을 입력하세요.', editModelSettings, '필요한 내용만 다시 요청하세요. 모델 변경만으로 이전 요청이 자동 전송되지는 않습니다.'], '목록에 표시되는 모델의 실제 사용 가능 여부는 회사 서비스의 응답으로 확인됩니다.'],
    diagnostic: ['진행 결과를 먼저 확인해 주세요', 'Claude가 도구 처리 뒤 최종 답변을 완료하지 못했어요.', ['연결 중단이나 요청 전환 등 여러 상황에서 발생할 수 있어 이 안내만으로 원인을 확정할 수 없어요.'], ['이 창을 닫고 현재 대화에서 마지막 진행 내용과 답변을 확인하세요.', '오른쪽 이번 결과와 업무 폴더에서 이미 만들어지거나 변경된 파일을 확인하세요.', '확인한 결과를 바탕으로 필요한 내용만 같은 대화에 적어 보내세요.'], '이전 요청은 자동으로 다시 실행하지 않습니다.'],
    generic: ['오류 내용을 확인해 주세요', '현재 표시된 오류만으로 원인을 확정하기 어려워요.', ['연결, 도구, 설정 또는 저장 위치 등 여러 원인이 있을 수 있어요.'], ['이 창을 닫고 상단의 오류 문구와 발생 시점을 확인하세요.', '작업 중이었다면 대화와 이번 결과에서 이미 수행된 작업과 파일 변경을 먼저 확인하세요.', '필요한 내용만 다시 요청하고, 반복되면 오류 문구와 발생 시점을 담당자에게 알려 주세요.'], 'KEY나 토큰 값은 전달하지 마세요.']
  };
  function classify(message, code, diagnostic) {
    const s=String(message||'').toLowerCase(), c=String(code||'').toLowerCase();
    const explicit=connectionCause(c.replace(/^launch_/,''));
    const detail=connectionCause(diagnostic?.category);
    const cause=explicit||detail;
    if(cause==='missing_session')return cause;
    if(explicit==='model_not_found'||explicit==='model_permission')return explicit;
    if(detail==='model_not_found'||detail==='model_permission')return detail;
    if (/\bmodel_(?:access_denied|permission_denied|not_allowed|forbidden)\b/.test(s) ||
        /모델(?:을|에 대한|에)?\s*(?:접근|사용|이용)(?:할)?\s*권한이?\s*없/.test(s) ||
        /\b(?:team|key|token|user)[^\n]{0,200}\bnot allowed[^\n]{0,100}\bmodel\b/.test(s) || /\b(?:no|not have|does not have|do not have)[^\n]{0,40}\b(?:access|permission)[^\n]{0,80}\bmodel\b/.test(s)) return 'model_permission';
    if(cause==='auth')return diagnostic?.authAmbiguous===true?'access_unknown':'auth';
    if(c.startsWith('launch_')&&Object.hasOwn(launchReasons,c.slice(7)))return 'launch';
    if (c==='cli_turn_incomplete'||s.includes('ede_diagnostic')) return 'diagnostic';
    if (c==='model_timeout'||s.includes('모델 변경 응답을 확인하지 못해')) return 'model_timeout';
    if (c==='model_rejected'||s.includes('모델 변경이 거절')) return 'model_rejected';
    if (s.includes('authentication_failed')||s.includes('인증을 확인하지 못했')||s.includes('failed to authenticate')||s.includes('oauth session expired')||s.includes('invalid authentication credentials')||s.includes('not logged in')) return 'auth';
    if (s.includes('cli 준비 응답이 60초')) return 'timeout';
    if (s.includes('claude code를 찾지 못했')||s.includes('기존 터미널의 claude 실행 명령을 확인하지 못했')) return 'not_found';
    if (s.includes('필요한 대화 연결 기능이 없습니다')) return 'unsupported';
    if (s.includes('cli 연결이 종료되었')||s.includes('cli 연결이 종료됐')) return 'closed';
    return 'generic';
  }
  let current=null;
  const node=id=>document.getElementById(id);
  function resolveFailure(message, code, diagnostic){
    // The CLI can reject one model during an otherwise valid connection.
    const kind=classify(message,code,diagnostic);
    const explicit=String(code||'').replace(/^launch_/,'');
    const category=kind==='model_permission'||kind==='model_not_found'?kind:
      connectionCause(explicit)?explicit:diagnostic?.category||explicit;
    return {category,kind:Object.hasOwn(launchReasons,category)?'launch':kind};
  }
  function update(message, code, owner, diagnostic){
    const {category,kind}=resolveFailure(message,code,diagnostic);
    const launch=kind==='launch';
    const specific=connectionCause(category);
    const guide=launch?classify(message):null;
    const startup=diagnostic?.startupProfile;
    const observed=startup?.stage==='launcher_profile'&&['profile_parse','profile_load'].includes(startup.category);
    const next=message?{kind,guide,owner:owner||null,
      diagnostic:(launch||specific&&diagnostic)?{...diagnostic,category}:observed?{startupProfile:startup}:null}:null;
    const dialog=node('error-help-dialog');
    if(dialog?.open && (!next || !current || next.kind!==current.kind || next.owner!==current.owner || diagnosticSummary(next.diagnostic)!==diagnosticSummary(current.diagnostic)))dialog.close();
    current=next;
  }
  // Only fixed public manual routes. Do not put the error, local paths or tokens in a URL.
  function manualLink(kind){
    const recovery=['launch','not_found','unsupported','auth','access_unknown','missing_session','missing_chat',
      'model_permission','model_not_found','timeout','closed'].includes(kind);
    const link=document.createElement('a');
    link.className='text-button';
    link.href=recovery?'/manual/guide#powershell-recovery':'/manual/guide#claude-error-help';
    link.target='_blank';link.rel='noopener noreferrer';
    link.textContent=recovery?'PowerShell 연결 점검과 화면 멈춤 복구 방법':'오류별 해결 방법';
    link.append(materialIcon('book-open'));
    return link;
  }
  function open(show){
    if(!current)return;
    const d=current.diagnostic;
    const launchCauses={cli_initialize:'업무에 저장된 대화를 불러오는 과정이나 폴더의 시작 후크, MCP 연결에서 문제가 생겼을 수 있어요.',
      profile_parse:'파일의 문법이나 PowerShell이 문자를 읽는 방식에 따라 시작 설정을 불러오지 못할 수 있어요.',
      config_root:'설정 폴더를 찾을 수 없어요. ‘자동 찾기로 연결되지 않을 때 → Claude 위치 직접 지정’에서 폴더를 다시 선택하고 ‘점검 후 적용’을 누르세요.',
      profile_load:'시작 설정에서 참조하는 파일이나 명령이 이 환경에서 제공되는지 확인하세요.',
      function_changed:'터미널을 열 때마다 다른 함수가 만들어지거나 서로 다른 프로필을 사용했을 수 있어요.',
      command_not_found:'앱과 평소 터미널이 서로 다른 시작 설정이나 실행 경로를 쓸 수 있어요.'};
    const related=d&&(d.category==='cli_options'&&current.guide==='unsupported'?'unsupported':
      d.category==='command_not_found'?'not_found':d.category==='cli_initialize'&&current.guide==='timeout'?'timeout':null);
    const launchHelp=current.kind==='launch'&&[related?entries[related][0]:'Claude 실행 환경을 확인해 주세요',launchReasons[d.category],
      [d.encodingHint==='utf8_without_bom'?'이 파일은 UTF-8로 읽었을 때 문법 검사를 통과했어요. 평소 사용하는 PowerShell에서 점검해 보세요.':launchCauses[d.category]||'사용 중인 Claude 실행 버전과 연결에 필요한 옵션을 확인해 주세요.'],
      [d.category==='cli_initialize'?'업무에서 발생했다면 아래의 ‘실행 환경 확인’을 열고 ‘현재 업무 연결 확인’을 눌러 보세요.'
         :'아래의 실행 환경 확인을 열고 ‘자동으로 찾기’를 누르세요. 찾은 환경을 확인한 뒤 적용할 수 있어요.',
       ...(related?entries[related][3]:[]),
       '도움이 필요하면 진단 요약을 복사해 담당자에게 전달하세요.']];
    const helpKind=current.kind==='missing_session'&&shellControls?.context()?.taskKind==='chat'?'missing_chat':current.kind;
    const [title,summary,causes,actions,note]=launchHelp||entries[helpKind], dialog=node('error-help-dialog');
    const comparePaths=current.kind==='auth'||current.kind==='access_unknown';
    node('error-launch-details').hidden=!d&&!comparePaths;
    node('error-launch-summary').hidden=node('error-launch-copy').hidden=!d;
    node('error-launch-open').textContent=comparePaths?'실행 환경 자동 확인':'실행 환경 확인';
    node('error-launch-summary').textContent=diagnosticSummary(d);
    node('error-help-title').textContent=title;node('error-help-summary').textContent=summary;
    const visibleActions = node('recovery-settings-file')?.hidden === false
      ? actions : actions.filter(step => step !== editModelSettings);
    for(const [id,values] of [['error-help-causes',causes],['error-help-actions',visibleActions]]){
      const list=node(id);list.replaceChildren(...values.map(value=>{const li=document.createElement('li');li.textContent=value;return li;}));
    }
    const footer=node('error-help-note');footer.textContent=note||'안내를 확인한 뒤 필요한 작업을 직접 선택해 주세요.';
    footer.append(document.createElement('br'),manualLink(helpKind));
    if(!dialog.open){show();node('error-help-close').focus({preventScroll:true});}
  }
  function bindShell(controls){
    shellControls=controls;
    const panel=node('claude-shell-panel'), select=node('claude-shell-choice'), status=node('claude-shell-status');
    const check=node('claude-shell-check'), apply=node('claude-shell-apply'), copy=node('claude-shell-copy');
    const test=node('claude-shell-test-connection'), testHint=node('claude-shell-test-hint'), testStatus=node('claude-shell-test-status');
    const report=node('claude-shell-diagnostic');
    const reportDetails=node('claude-shell-report'), applyRow=node('claude-shell-apply-row');
    const paths=node('claude-shell-paths');
    const configDir=node('claude-config-dir'), executable=node('claude-executable');
    const configPick=node('claude-config-pick'), executablePick=node('claude-executable-pick');
    const configClear=node('claude-config-clear'), executableClear=node('claude-executable-clear');
    const discover=node('claude-shell-discover'), stopDiscovery=node('claude-shell-discover-stop');
    const testResponse=node('claude-shell-test-response');
    const discoveryStatus=node('claude-shell-discover-status'), candidates=node('claude-shell-candidates');
    const shellNames={default:'앱 기본 환경',windows:'Windows PowerShell 5.1',pwsh:'PowerShell 7'};
    const needsModelChoice=state=>state==='model_permission'||state==='model_not_found';
    let saved=null, busy=false, dialogGeneration=0, available={}, stopFinding=false;
    const candidateButtons=[];
    let testRevision=0;
    function clearTest(){
      testRevision++;
      testStatus.textContent='';
    }
    function testUnavailable(c){
      if(c.demo)return '체험 화면에서는 업무 연결을 확인할 수 없어요.';
      if(c.taskKind!=='work'||!c.taskId)return '업무를 선택하면 연결 준비도 확인할 수 있어요.';
      if(!c.trusted)return '이 업무의 폴더를 신뢰한 뒤 연결을 확인할 수 있어요.';
      if(isEdited())return '변경한 환경을 적용한 뒤 업무 연결을 확인하세요.';
      return '';
    }
    node('settings-dialog').addEventListener('close',()=>{
      clearTest();dialogGeneration++;stopFinding=true;panel.open=false;candidateButtons.length=0;candidates.replaceChildren();candidates.hidden=true;
      discoveryStatus.textContent='';stopDiscovery.hidden=true;testResponse.checked=false;
    });
    const pathValue=input=>input.value.trim().replace(/^"([^"]+)"$/,'$1');
    function isEdited(){
      return saved&&(select.value!==saved.choice||pathValue(configDir)!==saved.configDir||pathValue(executable)!==saved.executable);
    }
    const lock=()=>{
      select.disabled=busy||!saved;
      testResponse.disabled=discover.disabled=select.disabled;
      const reason=testUnavailable(controls.context());
      test.disabled=select.disabled||!!reason;
      testHint.textContent=reason||'저장한 환경으로 업무 연결을 확인해요. 질문은 보내지 않으며 폴더의 후크와 MCP가 실행될 수 있어요.';
      for(const control of [check,configDir,executable,configPick,executablePick,configClear,executableClear])control.disabled=select.disabled;
      for(const button of candidateButtons)button.disabled=select.disabled;
      configClear.hidden=!configDir.value;
      executableClear.hidden=!executable.value;
      apply.disabled=select.disabled||!isEdited();
      applyRow.hidden=!isEdited();
    };
    function finish(generation){
      busy=false;lock();
      // A closed/reopened settings dialog must not retain an old read or apply result.
      if(generation!==dialogGeneration&&panel.open&&node('settings-dialog').open)panel.ontoggle();
    }
    function showSaved(config){
      saved={choice:config.choice,configDir:config.configDir||'',executable:config.executable||''};
      select.value=saved.choice;configDir.value=saved.configDir;executable.value=saved.executable;
      node('claude-shell-custom').hidden=!saved.configDir&&!saved.executable;
      node('claude-config-current').textContent=config.runtime?.configRoot||'아직 확인하지 못했어요.';
      node('claude-executable-current').textContent=config.runtime?.entry||'아직 확인하지 못했어요.';
    }
    function showReport(d){
      report.textContent=diagnosticSummary(d);
      copy.hidden=report.hidden=!report.textContent;
      reportDetails.hidden=!report.textContent;
      if(!report.textContent)reportDetails.open=false;
    }
    async function copyReport(value){
      if(!value)return;
      try{await navigator.clipboard.writeText(value);controls.toast('진단 요약을 복사했어요.');}
      catch{controls.toast('복사할 수 없어요. 표시된 진단 내용을 선택해 복사하세요.');}
    }
    panel.ontoggle=async()=>{
      if(!panel.open){clearTest();stopFinding=true;testResponse.checked=false;return;}
      if(busy)return;
      if(controls.context().demo){status.textContent='실행 환경 점검은 실제 앱 연결에서 사용할 수 있어요.';return;}
      const generation=dialogGeneration;
      busy=true;lock();showReport(null);status.textContent='설정을 불러오고 있어요.';
      try{
        const config=await controls.api('/api/claude-shell');
        if(generation!==dialogGeneration)return;
        available=config.available||{};
        for(const option of select.options)option.disabled=config.available?.[option.value]===false;
        showSaved(config);
        status.textContent='';
      }catch{if(generation===dialogGeneration){saved=null;status.textContent='설정을 불러올 수 없어요. 이 항목을 닫았다 다시 열어 주세요.';}}
      finally{finish(generation);}
    };
    // Explicit only. Discovery and the lightweight executable check never start a workspace.
    test.onclick=async()=>{
      const ctx={...controls.context()}, generation=dialogGeneration, revision=testRevision;
      if(busy||!saved||!panel.open||!node('settings-dialog').open||testUnavailable(ctx))return;
      const currentTest=()=>{
        const now=controls.context();
        return revision===testRevision&&generation===dialogGeneration&&panel.open&&node('settings-dialog').open&&
          now.taskId===ctx.taskId&&now.selectionGeneration===ctx.selectionGeneration&&!testUnavailable(now);
      };
      busy=true;lock();showReport(null);status.textContent='';
      testStatus.textContent='현재 업무의 Claude 연결을 확인하고 있어요…';
      let fresh=false;
      try{
        const result=await controls.api('/api/claude-shell/test-connection',{id:ctx.taskId});
        if(!currentTest())return;
        if(result?.ok!==true||typeof result.alreadyConnected!=='boolean'){
          testStatus.textContent='업무 연결 확인 결과를 받지 못했어요.';
        }else if(result.alreadyConnected){
          testStatus.textContent='이 업무는 이미 연결돼 있어요. 기존 연결을 유지하고 새 연결은 검사하지 않았어요.';
        }else{
          testStatus.textContent='업무 연결 준비를 확인하고 점검용 연결을 닫았어요. 대화 복원과 로그인, 모델 권한은 질문할 때 최종 확인해요.';
          fresh=true;
        }
      }catch(err){
        if(!currentTest())return;
        const {category,kind}=resolveFailure(err.message,err.code,err.diagnostic);
        const reason=Object.hasOwn(launchReasons,category)?launchReasons[category]:null;
        testStatus.textContent=kind==='missing_session'?'Claude가 원래 세션 기록을 찾지 못했어요. 설정을 닫고 업무 화면에 ‘기록으로 새 대화’가 표시되면 이어갈 수 있어요.'
          :kind==='access_unknown'?'거절 사유가 명확하지 않아요. 선택한 모델의 사용 권한과 로그인 상태를 확인하세요.'
          :kind==='auth'?'Claude에서 인증 실패를 알려 왔어요. 평소 쓰던 실행 환경과 로그인 상태를 확인하세요.'
          :kind==='model_permission'||kind==='model_not_found'?entries[kind][1]
          :err.code==='stop_cleanup_unverified'?'연결 종료를 확인하지 못했어요. 종료 상태를 먼저 확인하세요.'
          :reason||(!err.code&&err.httpStatus===400&&err.message)||'업무 연결 준비를 확인하지 못했어요. 현재 업무 상태를 확인하세요.';
        showReport((connectionCause(category)||reason)?{...err.diagnostic,category}:err.diagnostic);
        controls.probeFailure?.(err,ctx);
      }finally{
        if(!currentTest())testStatus.textContent='';
        finish(generation);
      }
      if(fresh&&currentTest())controls.probeSuccess?.(ctx);
    };
    async function probe(checkOnly, candidateChoice=null, checkedReply=null){
      if(busy||!saved||!checkOnly&&candidateChoice===null&&!isEdited())return;
      const generation=dialogGeneration;
      clearTest();busy=true;lock();showReport(null);status.textContent='Claude 실행을 확인하고 있어요…';
      try{
        const result=await controls.api('/api/claude-shell',{choice:candidateChoice||select.value,checkOnly,
          configDir:candidateChoice===null?pathValue(configDir):'',executable:candidateChoice===null?pathValue(executable):'',
          ...(checkedReply?{verifiedRuntime:checkedReply.key}:{})});
        if(generation!==dialogGeneration)return;
        showReport(result.diagnostic);
        if(checkOnly){
          status.textContent='Claude 실행을 확인했어요. 로그인과 모델 권한은 질문을 보낼 때 확인해요.';
        }else{
          showSaved(result);
          discoveryStatus.textContent='';
          status.textContent=needsModelChoice(checkedReply?.state)
            ?'저장했어요. 새 연결에서 질문을 보내기 전에 입력창 아래에서 사용 권한이 있는 모델을 선택하세요.'
            :'저장했어요. 새 연결부터 적용돼요. 진행 중인 업무는 계속됩니다.';
          try{await controls.applied();}catch{status.textContent+=' 앱을 다시 열면 저장한 설정이 표시돼요.';}
        }
        if(result.chatSupported===false)status.textContent+=' 이 버전에서는 일반 대화에 필요한 기능을 확인하지 못했어요.';
      }catch(err){
        if(generation!==dialogGeneration)return;
        status.textContent=err.message||launchReasons[err.diagnostic?.category]||'실행 환경을 확인할 수 없어요.';
        showReport(err.diagnostic);
      }finally{finish(generation);}
    }
    function addCandidate(choice, result, failure, response=null){
      const card=document.createElement('section');card.className='shell-candidate';
      const verified=response?.state==='verified';
      const needsModel=needsModelChoice(response?.state);
      const heading=document.createElement('div');heading.className='shell-candidate-heading';
      const title=document.createElement('strong');title.textContent=shellNames[choice];heading.append(title);
      const description=document.createElement('p');
      if(result){
        const supported=result.chatSupported!==false;
        if(verified)card.setAttribute('data-verified','');
        if(needsModel)card.setAttribute('data-needs-model','');
        description.textContent=response?.message||(supported?'실행 확인됨':'업무 실행 확인됨. 일반 대화에 필요한 기능은 확인하지 못했어요.');
        if(!response||verified||needsModel||response.state==='unsupported'){
          const button=document.createElement('button');button.type='button';button.className='quiet-button';
          button.textContent='이 환경 사용';
          button.setAttribute('aria-label',shellNames[choice]+' 사용');
          button.onclick=()=>probe(false,choice,verified||needsModel?response:null);candidateButtons.push(button);heading.append(button);
        }
        card.append(heading,description);
        const details=document.createElement('details'), summary=document.createElement('summary');
        summary.textContent='찾은 위치 보기';details.append(summary);
        const runtime=result.checkedRuntime||{};
        for(const [label,value] of [['설정 폴더',runtime.configRoot],['실행 명령',runtime.entry]]){
          const line=document.createElement('p'), name=document.createElement('span'), path=document.createElement('samp');
          name.textContent=label;path.textContent=typeof value==='string'?value:'확인하지 못했어요.';
          if(label==='실행 명령'&&result.diagnostic?.commandType==='Function')path.textContent='claude (PowerShell 함수)';
          line.className='shell-current-path';line.append(name,path);details.append(line);
        }
        card.append(details);
      }else{
        // Only fixed guidance is shown; a shell can print private profile content.
        description.textContent=launchReasons[failure?.diagnostic?.category]||'실행을 확인하지 못했어요.';
        card.append(heading,description);
      }
      if(verified)candidates.prepend(card);else candidates.append(card);
      candidates.hidden=false;lock();
    }
    async function discoverShells(){
      if(busy||!saved)return;
      const generation=dialogGeneration;
      const choices=Object.keys(shellNames).filter(choice=>available[choice]===true);
      const withReply=testResponse.checked, tried=new Set();
      const canceled=()=>stopFinding||generation!==dialogGeneration||!panel.open||(withReply&&!node('settings-dialog').open);
      if(!choices.length){discoveryStatus.textContent='확인할 환경이 없어요. ‘자동 찾기로 연결되지 않을 때’를 펼치세요.';return;}
      clearTest();busy=true;stopFinding=false;candidateButtons.length=0;candidates.replaceChildren();candidates.hidden=true;
      stopDiscovery.hidden=false;stopDiscovery.disabled=false;lock();showReport(null);status.textContent='';
      let found=0, verified='', needsModel=false, uncertain=false;
      try{
        // One explicit search only. Do not retry a request with an unknown outcome.
        for(const choice of choices){
          if(canceled())break;
          discoveryStatus.textContent=shellNames[choice]+(withReply?' 실행과 기본 모델 응답 확인 중…':' 확인 중…');
          let result;
          try{
            result=await controls.api('/api/claude-shell',{choice,checkOnly:true,configDir:'',executable:'',
              ...(withReply?{testResponse:true,skipRuntimes:[...tried]}:{})});
          }catch(err){
            if(canceled())break;
            addCandidate(choice,null,err);
            if(withReply&&(err.transportFailure||err.httpStatus>=500||!Object.hasOwn(launchReasons,err.diagnostic?.category))){
              uncertain=true;break;
            }
            if(err.transportFailure)break;
            continue;
          }
          if(canceled())break;
          found++;
          const response=withReply?result?.responseCheck:null;
          if(withReply&&(!/^[a-f0-9]{64}$/.test(response?.key)||
              (!needsModelChoice(response?.state)&&!['verified','uncertain','failed','unsupported','skipped'].includes(response?.state)))){
            uncertain=true;break;
          }
          addCandidate(choice,result,null,response);
          if(!withReply)continue;
          tried.add(response.key);
          if(response.state==='verified'){verified=shellNames[choice];break;}
          if(needsModelChoice(response.state))needsModel=true;
          if(response.state==='uncertain'){uncertain=true;break;}
        }
        if(generation===dialogGeneration){
          discoveryStatus.textContent=canceled()?'찾기를 중지했어요. 설정은 바뀌지 않았어요.'
            :verified?verified+'에서 응답을 확인했어요. 적용하려면 ‘이 환경 사용’을 누르세요.'
            :uncertain?'응답 여부를 확인할 수 없어 추가 요청을 멈췄어요. 설정은 바뀌지 않았어요.'
            :!found?'찾지 못했어요. ‘자동 찾기로 연결되지 않을 때’를 펼치세요.'
            :needsModel?'연결은 됐지만 기본 모델을 사용할 수 없어요. ‘이 환경 사용’을 누른 뒤 다른 모델을 선택하세요.'
            :withReply?'기본 모델 응답을 확인한 환경이 없어요. 아래 결과를 확인하세요.'
            :'‘이 환경 사용’을 누르세요. 인증과 모델 권한은 질문할 때 확인해요.';
        }
      }finally{testResponse.checked=false;stopDiscovery.hidden=true;finish(generation);}
    }
    discover.onclick=discoverShells;
    stopDiscovery.onclick=()=>{stopFinding=true;stopDiscovery.disabled=true;discoveryStatus.textContent='진행 중인 확인을 마치고 중지해요.';};
    function edited(){
      clearTest();showReport(null);
      status.textContent=isEdited()?'점검 후 적용을 누르면 이후 새 연결에 사용해요.':'현재 사용 중인 설정이에요.';
      lock();
    }
    function bindPathField(input,pick,clear,kind,commandId){
      input.oninput=edited;
      clear.onclick=()=>{input.value='';edited();input.focus();};
      pick.onclick=async()=>{
        if(busy||!saved)return;
        const generation=dialogGeneration;
        busy=true;lock();
        try{
          const result=await controls.api('/api/pick',{kind});
          if(generation!==dialogGeneration||!panel.open||!node('settings-dialog').open||result.status==='cancel')return;
          if(result.status!=='success'||result.paths?.length!==1)throw Error('경로 하나를 선택해 주세요.');
          input.value=result.paths[0];edited();
        }catch(err){if(generation===dialogGeneration)status.textContent=err.message||'선택 창을 열 수 없어요. 경로를 직접 입력해 주세요.';}
        finally{finish(generation);}
      };
      node(commandId+'-copy').onclick=async()=>{
        try{await navigator.clipboard.writeText(node(commandId).textContent);controls.toast('명령을 복사했어요. PowerShell에 붙여넣고 Enter를 누르세요.');}
        catch{node('claude-path-commands').open=true;node(commandId).scrollIntoView({block:'nearest'});controls.toast('아래 명령을 직접 선택해 복사하세요.');}
      };
    }
    select.onchange=edited;
    bindPathField(configDir,configPick,configClear,'claude-config','claude-config-command');
    bindPathField(executable,executablePick,executableClear,'claude-executable','claude-executable-command');
    check.onclick=()=>probe(true);apply.onclick=()=>probe(false);
    copy.onclick=()=>copyReport(report.textContent);
    node('error-launch-copy').onclick=()=>copyReport(node('error-launch-summary').textContent);
    node('error-launch-open').onclick=()=>{
      node('error-help-dialog').close();if(!node('settings-dialog').open)controls.openSettings();
      panel.open=true;
      if(current?.kind==='auth'||current?.kind==='access_unknown'){
        discover.focus({preventScroll:true});panel.scrollIntoView({block:'start'});
      }else{panel.querySelector('summary').focus();}
    };
  }
  return {classify,update,open,bindShell};
})();
