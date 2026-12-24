"use strict";
// One transient pane. Local replies never become Claude messages or completion receipts.
globalThis.WorkspaceChatTools = (() => {
  const prompt = $("prompt"), composer = $("composer"), endpoint = "/api/session/side-question";
  const launcher = el("button",null,"ax-aside-launch");
  launcher.append(materialIcon("quick-ask"),el("span","빠른 질문"));
  launcher.type = "button";
  launcher.title = "빠른 질문  /btw\n진행 중인 작업을 멈추지 않고 따로 물어봅니다.";
  launcher.setAttribute("aria-expanded","false");
  launcher.setAttribute("aria-controls","ax-chat-tools");
  $("composer-input-hints").querySelector(".composer-trigger-hints").append(launcher);
  const pane = el("section",null,"ax-chat-tools");
  pane.id = "ax-chat-tools";
  pane.hidden = true;
  pane.setAttribute("role","region");
  pane.setAttribute("aria-labelledby","ax-chat-tools-title");
  document.body.append(pane);
  let view = null;
  // The panel can unmount at any time. Retain only the latest submitted question
  // per task, without retaining nodes, file contents or chat history on disk.
  const questions = new Map(), questionLimit = 10;
  const status = el("span",null,"ax-aside-status");
  status.setAttribute("aria-live","polite");
  launcher.append(status);
  const labels = {
    "ax-help":"업무 채팅에서 쓸 수 있는 기능", btw:"빠른 질문으로 따로 묻기",
    tasks:"백그라운드 작업과 서브에이전트 모아보기", branch:"업무 분기", recap:"현재 업무를 한 줄로 요약",
    export:"화면의 질문과 답변을 확인하고 복사", memory:"적용된 지침 파일 확인",
    autocompact:"대화 자동 압축 기준 확인",
    status:"Claude Code 실행 환경 확인",
    goal:"조건을 만족할 때까지 작업", loop:"일정 간격으로 요청 반복", verify:"개발한 앱의 실행 검증",
    ultracode:"복잡한 작업을 나눠 처리하는 설정", "add-dir":"추가 작업 폴더 권한 안내",
    diff:"요청으로 달라진 파일 확인", rewind:"과거 답변에서 다시 시작하는 방법",
    invisible:"붙여넣은 내용의 숨은 문자 확인", "mcp-skills":"MCP 서버의 스킬 지원 범위",
    "earlier-results":"백그라운드 작업의 앞선 답변 확인"
  };
  const tips = {
    "ax-help":"명령어와 단축키를 검색하고 사용법을 확인합니다. 목록에서 명령을 펼쳐도 실행되지 않아요.",
    btw:"업무와 별도로 글로만 답해요. 파일은 읽거나 만들 수 없어요. 창을 닫아도 같은 업무에서 답변을 다시 볼 수 있어요.",
    tasks:"/tasks로 백그라운드 작업과 Claude가 결과를 기다리는 서브에이전트를 확인하세요. 목록이 비면 ‘최근 완료한 작업 보기’에서 현재 업무의 마지막 서브에이전트 작업을 펼칠 수 있어요. ‘요청 보기’는 원래 질문으로 이동합니다. 개별 중지는 지원되는 작업에만 표시됩니다.",
    branch:"/branch로 상단 ‘업무 분기’와 같은 선택 창을 엽니다. ‘요약으로 분기 (Handoff)’는 핵심 내용만, ‘대화 그대로 분기 (Branch)’는 마지막 답변까지 이어받아요. 특정 답변까지만 가져오려면 답변에 마우스를 올리고 책갈피 옆 ‘여기서 분기’ 아이콘을 누르세요.",
    recap:"/recap으로 현재 세션의 한 줄 요약을 요청합니다. 지원 여부를 확인할 수 없으면 최근 답변을 발췌해 보여 드립니다.",
    export:"/export로 이 업무 화면에 남은 최근 메시지 150개에서 질문과 답변을 확인하고 복사할 수 있어요. 첨부와 도구 기록은 제외합니다.",
    memory:"Claude가 답변할 때 참고하는 작업 규칙과 작성 방식이 담긴 파일입니다. 상단 컨텍스트 사용량에서 ‘적용 지침’을 펼치면 현재 연결이 알려 준 파일을 확인할 수 있어요. 여기서 파일을 수정하지는 않습니다.",
    autocompact:"/autocompact만 입력하면 현재 모델이 대화를 자동으로 압축하는 기준을 확인해요. 상단에 표시하는 모델 전체 용량과 다를 수 있어요.\n/autocompact 500k처럼 값을 넣으면 Claude 사용자 설정에 저장돼요. /autocompact auto로 모델 기본값을 복원할 수 있어요. 지금 압축하려면 /compact를 쓰세요.",
    status:"계정과 실행 환경을 확인합니다. ‘터미널’로 표시되면 Claude Code 터미널에서 /status를 입력하세요. AX에서는 설정의 환경 확인을 이용할 수 있어요.",
    goal:"예시  /goal 검토표의 누락 항목이 없을 때까지 확인해 줘\n여러 차례 실행될 수 있어요. 목표는 Claude Code 2.1.354부터 최대 8,000자이며 이전 버전은 4,000자로 제한될 수 있어요. 실행 한도에 도달했다면 목표를 달성했는지 확인하세요. 중단할 때는 /goal clear를 사용하세요.",
    loop:"예시  /loop 10m 진행 파일을 확인해 줘\n현재 Claude 세션에서 반복합니다. 앱에서 관리할 일정은 ‘실행 예약’을 사용하세요. 같은 작업을 두 곳에 등록하지 마세요.",
    verify:"예시  /verify 로그인 화면의 취소 동작을 검증해 줘\n개발 프로젝트를 빌드하고 실행해 동작을 확인하는 스킬입니다. 문서 검토는 확인할 기준을 적어 일반 요청으로 보내세요.",
    ultracode:"Ultracode는 여러 단계의 작업을 나눠 처리하는 Claude 설정입니다. Effort와 별개이고 모델과 조직 정책에 따라 달라집니다. 지원 환경의 원본 Claude Code에서 /effort를 열어 설정하세요. 여기서는 설정을 바꾸지 않습니다.",
    "add-dir":"폴더 추가는 파일 수정 권한까지 넓힐 수 있어요. 필요한 문서만 참고할 때는 ‘자료 추가’를 사용하세요. 별도 업무라면 원하는 폴더로 새 업무를 만들고 신뢰 범위를 확인하세요. 폴더 권한은 변경하지 않았습니다.",
    diff:"/diff로 최근 요청의 변경 파일을 확인하세요. 폴더에서 감지한 변경에는 다른 프로그램에서 수정한 파일도 포함될 수 있어요. 변경 전 기록이 있는 텍스트 파일은 내용을 비교할 수 있습니다.",
    rewind:"답변에 마우스를 올리고 책갈피 옆 ‘여기서 분기’ 아이콘을 누르면 그 답변까지의 대화 기록으로 새 업무를 시작해요. 파일과 외부 처리 결과는 되돌리지 않습니다.",
    invisible:"/invisible 뒤에 확인할 문장을 붙여 넣으세요. 방향 제어 문자와 일부 폭 없는 문자를 이 화면에서만 검사합니다. 한글과 이모지를 포함한 원문은 수정하지 않습니다.",
    "mcp-skills":"기존 MCP 연결은 /mcp, 설치한 스킬은 /skills에서 확인하세요. MCP 서버가 직접 제공하는 스킬은 현재 AX의 Claude 실행 방식에서 사용할 수 없습니다.",
    "earlier-results":"백그라운드 작업이 추가로 답변한 경우 원래 업무의 요청 기록과 후속 답변을 확인하세요. /tasks로 실행 중인 작업을 찾을 수 있습니다. earlier_results는 일괄 JSON 출력용 항목입니다."
  };
  const native = new Set(["recap","goal","loop","verify","autocompact","status"]);
  const excluded=/^\/fast(?:\s|$)/i;
  const excludedNotice="AX Workspace에서는 /fast 명령을 사용할 수 없어요.";
  function button(label,fn,cls="quiet-button") {
    const b=el("button",label,cls);
    b.type="button";b.onclick=fn;return b;
  }
  function current(v) {
    return v===view && !appClosed && !pendingSelection && v.id===active?.id &&
      v.epoch===selectionGeneration && v.workspace===active?.workspace && !isGeneralChat() && !secondaryViewOpen();
  }
  function position() {
    if (!view) return;
    const box=composer.getBoundingClientRect();
    const w=Math.min(view.wide?560:464,innerWidth-24);
    pane.style.width=w+"px";
    const anchor=!view.wide && !launcher.hidden ? launcher.getBoundingClientRect?.() : null;
    const left=anchor?.width ? Math.max(box.left,Math.min(box.right-w,anchor.left+anchor.width/2-w/2)) : box.right-w;
    pane.style.left=Math.round(Math.max(12,Math.min(innerWidth-w-12,left)))+"px";
    const y=Math.max(Math.min(innerHeight-12,box.top-8),Math.min(innerHeight-12,340));
    pane.style.bottom=(innerHeight-y)+"px";
    pane.style.maxHeight=Math.min(y-12,innerHeight*0.72)+"px";
  }
  function close() {
    const old=view;
    if (!old) return;
    view=null;
    old.resize?.disconnect();
    window.removeEventListener("resize",position);
    pane.hidden=true;pane.replaceChildren();
    launcher.setAttribute("aria-expanded","false");
  }
  function forget(id) {
    const job=questions.get(id);
    questions.delete(id);
    if(view?.side && view.id===id)close();
    if(job?.state==="waiting" && !appClosed)void cancelRequest(job).catch(()=>{});
    if(active?.id===id)showStatus();
  }
  function showStatus(){
    const job=questions.get(active?.id);
    if(launcher.dataset.state===(job?.state||""))return;
    const label=({waiting:"답변 중",stopping:"중지 중",done:"답변 완료",stopped:"중지됨",error:"확인 필요"})[job?.state]||"";
    if(status.textContent!==label)status.textContent=label;
    status.hidden=!label;
    launcher.dataset.state=job?.state||"";
    launcher.title="빠른 질문  /btw\n"+(label?label+"  다시 열어 확인하세요.":"진행 중인 작업을 멈추지 않고 따로 물어봅니다.");
  }
  function sync() {
    launcher.hidden=!active || isGeneralChat() || boot.demo || !active.trusted;
    if (view && (!current(view) || (view.side && launcher.hidden))) close();
    const job=questions.get(active?.id);
    if(job && (launcher.hidden || job.workspace!==active.workspace ||
      (job.session && active.sessionId && job.session!==active.sessionId)))forget(job.id);
    showStatus();
  }
  function begin(title,wide=false,shortcut="") {
    close();globalThis.WorkspaceComposer?.close();globalThis.WorkspaceInlineControls?.close();
    const v=view={id:active.id,workspace:active.workspace,epoch:selectionGeneration,wide};
    const heading=el("h3",title);heading.id="ax-chat-tools-title";
    if(shortcut)heading.append(el("span"," ("+shortcut+")","ax-aside-shortcut"));
    pane.dataset.mode=wide?"command":"question";
    const dismiss=button("",()=>{close();prompt.focus({preventScroll:true});},"icon-button");
    dismiss.append(materialIcon("close"));
    dismiss.setAttribute("aria-label","닫기");
    const head=el("div",null,"ax-aside-head");
    head.append(materialIcon(wide?"terminal":"quick-ask"),heading,dismiss);pane.append(head);pane.hidden=false;pane.scrollTop=0;
    position();window.addEventListener("resize",position);
    if(globalThis.ResizeObserver){v.resize=new ResizeObserver(position);v.resize.observe(composer);}
    return v;
  }
  function editDraft(value) {
    prompt.value=value;saveDraft();globalThis.WorkspaceDraftPersistence?.changed(active?.id||homeDraftKey());
    prompt.focus({preventScroll:true});prompt.setSelectionRange(value.length,value.length);
    globalThis.WorkspaceComposer?.close();
  }
  function insert(v,answer) {
    if(!current(v)||prompt.disabled||prompt.readOnly||sending||choiceSubmission||globalThis.WorkspaceUpgrade?.isLocked())return;
    const before=prompt.value===v.command?"":prompt.value;
    const text=(before.trim()?before+"\n\n":"")+answer;
    if(text.length>(prompt.maxLength>0?prompt.maxLength:32000))return toast("입력 한도를 넘어 추가하지 못했어요. 답변의 일부만 복사해 주세요.");
    close();editDraft(text);
  }
  function questionPanel(command) {
    const v=begin("빠른 질문",false,"/btw");
    v.command=command;v.side=true;
    launcher.setAttribute("aria-expanded","true");
    const intro=el("p","업무 중 따로 묻고 글로 답을 받아요. 파일 조회, 생성, 수정은 지원하지 않아요.","ax-aside-intro");
    intro.id="ax-aside-intro";pane.append(intro);
    return v;
  }
  function cancelRequest(job){
    return api(endpoint,{id:job.id,action:"cancel",requestId:job.request});
  }
  function refreshJob(job){
    if(questions.get(job.id)!==job)return;
    sync();
    if(view?.job===job && current(view))renderJob(view,job,pane.contains(document.activeElement));
  }
  async function stop(job){
    if(job.state!=="waiting"||questions.get(job.id)!==job)return;
    job.state="stopping";refreshJob(job);
    try{
      await cancelRequest(job);
    }catch{
      if(job.state!=="stopping"||questions.get(job.id)!==job)return;
      job.state="waiting";
      job.warning="중지 요청을 확인하지 못했어요. 다시 시도해 주세요.";
      refreshJob(job);
    }
  }
  function renderJob(v,job,focus){
    v.job=job;
    const waiting=job.state==="waiting"||job.state==="stopping";
    pane.dataset.mode=waiting?"waiting":"answer";
    const question=el("p",job.question,"ax-aside-hint");
    const message=el("div",waiting?(job.state==="stopping"?"질문을 중지하고 있어요.":"답변 작성 중… 창을 닫아도 계속돼요."):job.message,"ax-aside-text");
    message.setAttribute("role","status");
    const actions=el("div",null,"ax-aside-actions");
    const dismiss=button("닫기",()=>{close();prompt.focus({preventScroll:true});});
    let target=dismiss;
    if(waiting){
      const cancel=button("질문 중지",()=>stop(job));
      cancel.disabled=job.state==="stopping";
      actions.append(cancel,dismiss);
    }else{
      const again=button("새 질문",()=>openSide("",null,true));
      if(job.state==="done"){
        target=button("입력창에 넣기",()=>insert(v,job.message),"primary-button");
      }else{
        target=button("질문 수정",()=>openSide(job.question,job.command,true,job.source),"primary-button");
      }
      actions.append(again,target);
    }
    pane.replaceChildren(pane.firstElementChild,pane.querySelector(".ax-aside-intro"),question,message,actions);
    if(waiting && job.warning)pane.insertBefore(el("p",job.warning,"ax-aside-hint"),actions);
    if(focus)target.focus({preventScroll:true});
  }
  async function submitQuestion(job){
    try{
      const r=await api(endpoint,{id:job.id,action:"ask",requestId:job.request,source:job.source,question:job.question});
      if(r.id!==job.id||r.requestId!==job.request||typeof r.answer!=="string"||!r.answer.trim())
        throw new Error("빠른 질문의 답변을 확인하지 못했어요.");
      job.message=r.answer;job.state="done";
    }catch(err){
      job.message=err.message;job.state=job.state==="stopping" && err.message==="빠른 질문을 취소했습니다."?"stopped":"error";
    }
    refreshJob(job);
  }
  async function openSide(question="",command=null,fresh=false,preferred=null) {
    if(!active||pendingSelection||isGeneralChat()||appClosed)return;
    sync();
    const last=questions.get(active.id);
    if(last && (last.state==="waiting"||last.state==="stopping"||(!fresh&&(!question||question.trim()===last.question)))){
      renderJob(questionPanel(last.command),last,true);
      return;
    }
    const v=questionPanel(command);
    const choice=el("select"), input=el("textarea");
    choice.id="ax-aside-source";choice.setAttribute("aria-label","참고할 완료 답변");choice.disabled=true;
    input.rows=3;input.maxLength=3000;input.value=question;
    input.placeholder="무엇이 궁금하세요?";
    input.setAttribute("aria-label","빠른 질문 내용");
    const hint=el("p","완료된 답변을 확인하고 있어요.","ax-aside-hint");
    const actions=el("div",null,"ax-aside-actions");
    const ask=button("질문하기",send,"primary-button");
    ask.disabled=true;
    actions.append(button("닫기",()=>{close();prompt.focus();}),ask);
    const label=el("label","참고할 답변");label.htmlFor=choice.id;
    const source=el("div",null,"ax-aside-source"),field=el("div",null,"ax-aside-field");
    source.append(label,choice);field.append(input,actions);
    hint.id="ax-aside-notice";input.setAttribute("aria-describedby","ax-aside-intro ax-aside-notice");
    pane.append(source,field,hint);
    input.focus({preventScroll:true});
    function update(){
      ask.disabled=!!v.job||choice.disabled||!input.value.trim()||input.value.length>3000;
    }
    input.oninput=update;
    input.onkeydown=e=>{
      if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229&&!e.repeat){
        e.preventDefault();if(!ask.disabled)send();
      }
    };
    try{
      const r=await api(endpoint,{id:v.id,action:"sources"});
      if(!current(v)||r.id!==v.id)return;
      for(const row of r.sources)choice.add(new Option((row.clipped?"[앞부분] ":"")+row.label,row.key));
      choice.add(new Option("답변 없이 질문만 보내기",""));
      if(preferred!==null)choice.value=r.sources.some(row=>row.key===preferred)?preferred:"";
      globalThis.WorkspaceAppearance?.enhanceSelect?.(choice);
      choice.disabled=false;
      hint.textContent="질문과 선택한 답변만 AI에 보내며 토큰을 사용해요. 대화 기록에는 남지 않아요.";
      update();
    }catch(err){if(current(v))hint.textContent=err.message;}
    function send(){
      if(!current(v)||v.job||ask.disabled||!input.value.trim())return;
      if([...questions.values()].some(j=>j.state==="waiting"||j.state==="stopping")){
        hint.textContent="다른 업무의 빠른 질문이 끝난 뒤에 질문해 주세요.";return;
      }
      const job={id:v.id,workspace:v.workspace,session:active.sessionId,command,question:input.value.trim(),
        source:choice.value,state:"waiting",request:Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,"0")).join("")};
      questions.delete(v.id);questions.set(v.id,job);
      if(questions.size>questionLimit)questions.delete(questions.keys().next().value);
      showStatus();renderJob(v,job,true);
      void submitQuestion(job);
    }
  }
  function reported(name) {
    const connection=active?.connection;
    const aliases=connection?.commandAliases;
    const target=aliases&&Object.hasOwn(aliases,name)?aliases[name]:name;
    if(!connection?.connected||connection.reported?.commands!==true||!Array.isArray(connection.slashCommands))return false;
    let found=false;
    for(const item of connection.slashCommands){
      const value=typeof item==="string"?item:item?.name;
      if(typeof value!=="string"||value.replace(/^\//,"")!==target)continue;
      if(item?.supported===false)return false;
      found=true;
    }
    return found;
  }
  function blockedCommand(raw){
    const connection=active?.connection;
    if(excluded.test(raw.trim()))return excludedNotice;
    if(!connection?.connected||isGeneralChat())return "";
    const token=raw.trim().match(/^\/([\w][\w.:-]{0,199})(?:\s+([\s\S]*))?$/u);
    if(!token)return "";
    const name=token[1].toLowerCase();
    const target=Object.hasOwn(connection.commandAliases||{},name)?connection.commandAliases[name]:name;
    if(connection.terminalSlashCommands?.includes(target)||connection.terminalSlashCommands?.includes(name))
      return "이 명령은 Claude Code 터미널에서만 사용할 수 있어요.";
    if(target==="fast")return excludedNotice;
    if(connection.reported?.commands!==true||!Array.isArray(connection.slashCommands))
      return "현재 연결에서 지원하는 명령 목록을 확인하지 못했어요.";
    if(!reported(token[1])&&(token[1]===name||!reported(name)))
      return "현재 연결에서 이 명령을 지원하지 않아 전송하지 않았어요.";
    return "";
  }
  function shownRows(){
    const rows=(active.messages||[]).slice(-150);
    const cut=rows.findLastIndex(m=>m.workspaceDetached || (m.role==="user" && /^\s*\/(?:clear|new|reset)(?:\s|$)/i.test(m.text)));
    return rows.slice(cut+1).filter(m=>["user","assistant"].includes(m.role)&&!m.pending&&!m.interrupted&&m.text?.trim());
  }
  function commandType(name){
    if(native.has(name)&&active?.connection?.connected&&active.connection.terminalSlashCommands?.includes(name))return "터미널";
    if(native.has(name)&&reported(name))return "Claude";
    if(name==="status")return "터미널";
    return ["ax-help","btw","tasks","branch","export","memory","diff","invisible","recap"].includes(name)?"앱":"안내";
  }
  function commandReference(){
    return Object.entries(labels).map(([name,label])=>({name,label,type:commandType(name),tip:commandTip(name)}));
  }
  function commandTip(name){
    if(name==="loop")return "/proactive도 같은 명령이에요.\n"+tips.loop;
    if(name==="rewind")return "/undo와 /checkpoint도 같은 안내를 열어요.\n"+tips.rewind;
    return tips[name]||"";
  }
  function helpList(){
    close();
    openShortcutReference("commands");
  }
  function localAnswer(name,arg,reference) {
    const help=arg==="--help";
    let text=commandTip(name)||reference?.tip||"",copy=false;
    if(!help&&name==="clear"){
      text="아직 초기화할 대화가 없어요. 첫 요청부터 새 대화로 시작합니다.";
    }else if(!help&&name==="branch"&&!arg){
      text=(busyStates.has(active.state)?"진행 중인 요청이 끝나면 업무를 분기할 수 있어요.":"분기할 수 있는 대화 기록이 있는 업무에서 다시 시도해 주세요.")+"\n\n"+text;
    }else if(!help&&name==="memory"){
      const names=globalThis.WorkspaceProductivityActions?.instructionNames?.()||[];
      text=(names.length?"현재 적용 지침\n"+names.join("\n"):"현재 연결에서 적용 지침 목록을 확인하지 못했어요.")+"\n\n"+tips.memory;
    }else if(!help&&name==="diff"){
      const latest=active.lastRunId;
      const lines=[];
      if(latest&&active.trusted)for(const list of [active.artifacts,active.observedChanges]){
        for(const row of list||[]){
          if(row.runId!==latest||!row.name||lines.length>=20)continue;
          const what=row.change==="deleted"?"삭제":row.change==="created"?"생성":"변경";
          lines.push(what+"   "+row.name+(row.attribution==="observed"?"  (폴더에서 감지)":""));
        }
      }
      text=(lines.length?"최근 요청의 파일 변경 (최대 20개)\n"+lines.join("\n"):"최근 요청에서 확인된 파일 변경이 없어요.")+"\n\n"+tips.diff;
    }else if(!help&&name==="export"){
      const rows=shownRows();
      text=rows.map(m=>(m.role==="user"?"나":"AX Workspace")+"\n"+m.text).join("\n\n");
      copy=!!text;
      if(!text)text="현재 화면에 복사할 대화가 없어요.";
    }else if(!help&&name==="recap"){
      const answer=shownRows().findLast(m=>m.role==="assistant"&&!m.backgroundReply&&(!busyStates.has(active.state)||m.runId!==active.lastRunId));
      text=answer?"최근 답변 발췌\n"+answer.text.trim().replace(/\s+/g," ").slice(0,320):"아직 발췌할 완료 답변이 없어요.";
    }else if(!help&&name==="invisible"&&arg){
      const matches=[...arg.matchAll(/[\u00ad\u061c\u200b\u200e\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]/gu)];
      text=matches.length?"확인할 문자 "+matches.length+"개\n"+matches.slice(0,16).map(m=>
        (m.index+1)+"번째   U+"+m[0].codePointAt(0).toString(16).padStart(4,"0").toUpperCase()).join("\n")+
        (matches.length>16?"\n처음 16개 위치만 표시합니다.":""):"검사 대상인 숨은 문자가 없습니다.";
    }
    const v=begin("/"+name+"   "+(labels[name]||reference.label),true);
    const type=commandType(name);
    if(native.has(name)&&type!=="터미널")
      pane.append(el("p",type==="Claude"?"현재 Claude 연결의 명령 목록에 있습니다.":"현재 연결에서 실행 지원을 확인하지 못해 로컬 안내를 표시합니다.","ax-aside-hint"));
    if(copy)pane.append(el("p","최근 메시지 150개 이내의 질문과 답변입니다. 파일을 저장하거나 전송하지 않았습니다.","ax-aside-hint"));
    const body=el("div",text,"ax-aside-text");body.setAttribute("role","status");pane.append(body);
    if(copy)pane.append(button("대화 복사",async()=>{
      if(!current(v))return;
      try{await navigator.clipboard.writeText(text);if(current(v))toast("대화를 복사했습니다.");}
      catch{if(current(v))toast("원하는 부분을 선택해 복사해 주세요.");}
    }));
    if(help){
      const back=button("명령 목록",()=>{if(current(v))helpList();});
      pane.append(back);back.focus({preventScroll:true});
    }else if(native.has(name)&&type!=="터미널"&&!active.connection?.connected&&!busyStates.has(active.state)&&!boot.demo)
      pane.append(button("연결 확인",()=>{if(current(v)){close();void globalThis.WorkspaceComposer?.prepareConnection();}}));
  }
  function localCommand(raw){
    const match=/^\/([a-z][a-z-]*)(?:\s+([\s\S]*))?$/i.exec(raw.trim());
    if(!match)return null;
    const typed=match[1].toLowerCase(),arg=match[2]||"";
    const name=["undo","checkpoint"].includes(typed)?"rewind":typed==="proactive"?"loop":typed;
    if(!Object.hasOwn(labels,name)){
      // A first-turn reset can arrive before the CLI supplies a session ID.
      // Do not relax identity checks or claim that a reset was acknowledged.
      if(["clear","reset","new"].includes(name)&&!arg&&active?.state==="idle"&&!active.sessionId&&!active.connection?.sessionId&&
          !active.branch&&!active.handoff&&!active.lastRunId&&!active.messages?.length&&!active.pendingRunId)
        return {name:"clear",arg,reference:findCommandReference("clear")};
      // In particular, /clear --help must not reset the current conversation.
      const reference=arg==="--help"&&findCommandReference(name);
      return reference?{name,arg,reference}:null;
    }
    // CLI-discovered actions retain the existing send, trust, approval and queue paths.
    if(native.has(name)&&reported(typed)&&!blockedCommand(raw)&&arg!=="--help")return null;
    return {name,arg};
  }
  function handle(raw){
    if(view && !view.side)close();
    if(appClosed||pendingSelection)return false;
    if(!isGeneralChat()&&excluded.test(raw.trim())){
      globalThis.WorkspaceComposer?.close();
      toast(excludedNotice);return true;
    }
    const command=localCommand(raw);
    if(!command||(isGeneralChat()&&command.name!=="ax-help"))return false;
    const {name,arg}=command;
    if(name==="ax-help"){
      if(prompt.value===raw && (!arg||arg==="--help"))editDraft("");
      helpList();
      return true;
    }
    if(!active){toast("먼저 명령을 사용할 업무를 선택해 주세요.");return true;}
    if(name==="branch"&&!arg&&globalThis.WorkspaceProductivityActions?.canOpenBranch?.()){
      close();
      if(prompt.value===raw)editDraft("");
      WorkspaceProductivityActions.openBranch();
      return true;
    }
    if(name==="btw"&&arg!=="--help"){
      if(arg.length>3000){toast("빠른 질문은 3,000자까지 입력해 주세요.");return true;}
      void openSide(arg,raw);return true;
    }
    if(name==="tasks"&&!arg&&globalThis.WorkspaceBackgroundTasks?.openOverview){
      close();globalThis.WorkspaceComposer?.close();WorkspaceBackgroundTasks.openOverview();
    }else localAnswer(name,arg,command.reference);
    if(prompt.value===raw && (!arg||arg==="--help")){
      const focus=pane.contains(document.activeElement)?document.activeElement:null;
      editDraft("");focus?.focus({preventScroll:true});
    }
    return true;
  }
  function suggest(query,rows){
    if(!active||isGeneralChat())return rows;
    const prefix=query.toLowerCase();
    // Keep one row per AX shortcut, even when the CLI also names that command.
    const names=new Set(prefix?Object.keys(labels).filter(n=>n.startsWith(prefix)):["btw","tasks","ax-help"]);
    const existing=[];
    const shortcuts=[];
    for(const row of rows){
      const name=row.invocation.replace(/^\//,"").toLowerCase();
      if(name==="fast"||row.aliasFor==="fast")continue;
      if(native.has(name)&&row.supported===false){
        existing.push({...row,description:labels[name],
          axKind:commandType(name)==="터미널"?"터미널":"안내"});
        names.delete(name);continue;
      }
      if(!Object.hasOwn(labels,name)){existing.push(row);continue;}
      if(commandType(name)==="Claude"){
        // Preserve the CLI's support checks and the original spelling.
        existing.push(name==="autocompact"?{...row,description:labels[name]}:row);
        names.delete(name);
      }else names.add(name);
    }
    for(const name of names){
      const axKind=commandType(name);
      shortcuts.push({id:"ax-"+name,label:"/"+name,invocation:"/"+name,
        description:labels[name],supported:true,source:"ax",axKind});
    }
    // Reserve space for local actions without changing the first CLI suggestion on "/".
    const split=prefix?0:Math.min(existing.length,2);
    const merged=[...existing.slice(0,split),...shortcuts,...existing.slice(split)];
    const exact=merged.findIndex(row=>row.invocation.toLowerCase()==="/"+prefix);
    if(exact>0)merged.unshift(...merged.splice(exact,1));
    return merged.slice(0,40);
  }
  launcher.onclick=()=>{if(view?.side)close();else void openSide();};
  document.addEventListener("keydown",e=>{
    if(!view||e.key!=="Escape"||e.isComposing||e.keyCode===229||document.querySelector("dialog[open]"))return;
    e.preventDefault();e.stopPropagation();close();prompt.focus({preventScroll:true});
  },true);
  sync();
  function isLocal(query){
    const name=query.toLowerCase();
    return name==="fast"||Object.hasOwn(labels,name)&&(!native.has(name)||commandType(name)==="터미널");
  }
  return {sync,close,forget,handle,suggest,openSide,isLocal,localCommand,commandReference,blockedCommand};
})();
