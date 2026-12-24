"use strict";
const $ = id => document.getElementById(id);
const key = new URLSearchParams(location.hash.slice(1)).get("token");
if (key) { sessionStorage.setItem("workspaceToken", key); history.replaceState(null, "", "/"); }
const token = sessionStorage.getItem("workspaceToken") || "";
let active = null, sessions = [], attachments = [], pollController = null, boot = {}, started = null, previewPath = null;
const latestSessionTitles = new Map();

// Full session reads, background attention and active events may finish in any
// order. Retain just the newest versioned title, independently for each task.
function reconcileSessionTitle(item) {
  if (!item || !item.id) return false;
  const known = latestSessionTitles.get(item.id);
  const versioned = Number.isSafeInteger(item.titleRevision) && item.titleRevision >= 0 && typeof item.title === "string";
  if (versioned && (!known || item.titleRevision > known.revision)) {
    latestSessionTitles.set(item.id, {title:item.title, revision:item.titleRevision});
    return false;
  }
  if (!known || (item.title === known.title && item.titleRevision === known.revision)) return false;
  const changed = item.title !== known.title;
  item.title = known.title; item.titleRevision = known.revision;
  return changed;
}
function applySessionTitle(next, row) {
  if (!row || row.id !== next?.id || typeof next.title !== "string" ||
      !Number.isSafeInteger(next.titleRevision) || next.titleRevision < 0) return false;
  reconcileSessionTitle(next);
  const headingChanged = active?.id === row.id && reconcileSessionTitle(active);
  const rowChanged = reconcileSessionTitle(row);
  if (headingChanged) taskHeader();
  return rowChanged || headingChanged;
}
let elapsedOwner = null;
let selectionGeneration = 0, sending = false, appClosed = false, quitting = false;
let pendingSelection=null;
// Navigation modes never change a session's execution profile. Each mode keeps
// only small navigation metadata; messages and connections remain shared.
const modeKey="ax.workspace.mode.v1";
let currentMode="work",chatCreation=null;
const modeViews={chat:{selected:null,search:"",taskSearch:""},work:{selected:null,search:"",taskSearch:""}};
try{const saved=JSON.parse(localStorage.getItem(modeKey)||"null");if(saved){currentMode=saved.mode==="chat"?"chat":"work";for(const kind of ["chat","work"])if(typeof saved[kind]?.selected==="string")modeViews[kind].selected=saved[kind].selected;}}catch(_){}
const sessionKind=item=>item?.kind==="chat"?"chat":"work";
const isGeneralChat=()=>currentMode==="chat";
const homeDraftKey=()=>isGeneralChat()?"home:chat":"home";
const visibleSessions=()=>sessions.filter(item=>sessionKind(item)===currentMode);
function persistMode(){try{localStorage.setItem(modeKey,JSON.stringify({mode:currentMode,chat:{selected:modeViews.chat.selected},work:{selected:modeViews.work.selected}}));}catch(_){} }
function updateModeNavigation(){
  const chat=isGeneralChat(),app=document.querySelector(".app");app.classList.toggle("chat-mode",chat);app.dataset.mode=currentMode;
  const cleanup=$("chat-cleanup-note");if(cleanup){cleanup.hidden=!chat||!boot.chatCleanup?.pendingCount&&!boot.chatCleanup?.warning;cleanup.textContent=boot.chatCleanup?.message||boot.chatCleanup?.warning||"삭제한 대화의 사용 중인 파일을 다음 실행 때 다시 정리합니다.";}
  for(const mode of ["chat","work"]){const button=$("mode-"+mode);if(!button)continue;button.setAttribute("aria-pressed",String(currentMode===mode));const background=sessions.filter(row=>sessionKind(row)===mode);const waiting=background.reduce((sum,row)=>sum+(globalThis.WorkspaceAttention?.countFor(row.id)||0),0),running=background.filter(row=>busyStates.has(row.state)).length;const badge=button.querySelector(".mode-state");if(!badge)continue;badge.hidden=!(waiting||running);badge.textContent=waiting?String(waiting):String(running);badge.classList.toggle("needs-response",!!waiting);badge.setAttribute("aria-label",waiting?`응답 필요 ${waiting}개`:`진행 중 ${running}개`);}
  if(!$("new-chat").querySelector("span")||app.dataset.presentedMode===currentMode)return;app.dataset.presentedMode=currentMode;
  $("new-chat").querySelector("span").textContent=chat?"새 대화":"새 업무";$("new-chat").setAttribute("aria-label",chat?"새 대화":"새 업무");$("new-chat").title=chat?"새 대화":"새 업무";
  $("home-button").setAttribute("aria-label",chat?"AX Workspace · 대화 홈":"AX Workspace · 업무 홈");$("home-button").title=chat?"대화 홈으로 이동":"업무 홈으로 이동";
  $("session-search").placeholder=chat?"대화 찾기":"업무 찾기";$("session-search").setAttribute("aria-label",chat?"대화 검색":"업무 검색");
  document.querySelector(".sidebar-label>span").textContent=chat?"최근 대화":"업무 목록";$("sessions").setAttribute("aria-label",chat?"최근 대화":"업무 폴더와 최근 업무");$("sidebar-panel").setAttribute("aria-label",chat?"대화 탐색":"업무 탐색");
  $("prompt").placeholder=chat?"궁금한 내용을 물어보세요.":"하고 싶은 일을 적어주세요.";
  document.querySelector(".composer-shortcut-note").textContent=chat?"Enter 보내기 · Shift+Enter 줄바꿈":"Enter 보내기 · Shift+Enter 줄바꿈 · Shift+Tab 모드 전환";
  $("tasks-open").textContent=chat?"전체 대화 보기":"전체 업무 보기";
  document.querySelector(".recent-heading h3").textContent=chat?"최근 대화":"최근 진행 업무";
  $("tasks-title").textContent=chat?"전체 대화":"전체 업무";$("task-search").placeholder=chat?"대화 이름으로 검색":"업무 이름이나 저장 위치로 검색";$("task-search").setAttribute("aria-label",chat?"전체 대화 검색":"전체 업무 검색");
  $("tasks-empty").textContent=chat?"찾는 대화가 없어요. 이름을 다시 확인해 주세요.":"찾는 업무가 없어요. 이름이나 저장 위치를 다시 확인해 주세요.";
  $("conversation").setAttribute("aria-label",chat?"일반 대화":"업무 대화");$("task-title").title=chat?"대화 이름 변경":"업무 이름 변경";$("task-title").setAttribute("aria-label",$("task-title").title);
  $("chat-file-input").accept=(boot.chatAttachmentPolicy?.extensions||[]).join(",");
  const demoText=$("demo-banner").querySelector("span");if(demoText)demoText.textContent=chat?"화면 체험 중 · 실제 AI에는 요청하지 않습니다. 첨부 사본의 읽기 범위만 확인합니다.":"화면 체험 중 · 가상의 업무로 둘러보세요. 실제 AI 실행이나 자료 읽기는 하지 않습니다.";
  const heading=document.querySelector(".welcome-copy h2"),intro=document.querySelector(".welcome-copy>p");
  if(chat){heading.replaceChildren(document.createTextNode("편하게 물어보세요."));intro.textContent="궁금한 점을 묻거나, 첨부한 자료로 대화하세요. 원본 파일을 바꾸거나 프로그램을 실행하지 않아요.";}
  else{heading.replaceChildren(document.createTextNode("하고 싶은 일에"),el("br"),el("span","집중하세요."));intro.replaceChildren(document.createTextNode("자료를 고르고, 원하는 일을 말해 주세요."),el("br"),document.createTextNode("시작부터 결과까지 함께할게요."));}
  globalThis.WorkspaceLayout?.refresh();
}
async function switchMode(mode){
  if(!["chat","work"].includes(mode)||appClosed)return;
  if(mode===currentMode){globalThis.WorkspaceCapabilities?.close();globalThis.WorkspaceExtensions?.close();return;}
  saveDraft();modeViews[currentMode]={selected:active?.id||null,search:$("session-search").value,taskSearch:$("task-search").value};
  // Clear the old view before changing its home-draft namespace.
  showHome();currentMode=mode;syncTaskOperations();$("session-search").value=modeViews[mode].search;$("task-search").value=modeViews[mode].taskSearch;
  restoreDraft(homeDraftKey());globalThis.WorkspaceDraftPersistence?.viewed?.(homeDraftKey());persistMode();updateModeNavigation();taskHeader();renderSessions();renderConnection(null);setStatus("idle");
  const selected=modeViews[mode].selected;
  if(selected&&sessions.some(row=>row.id===selected&&sessionKind(row)===mode)){try{await selectSession(selected);}catch(e){toast(e.message);}}
  $("prompt").focus({preventScroll:true});
}
async function ensureChatSession(){
  if(!isGeneralChat())return null;if(active)return active;
  if(chatCreation)return chatCreation;
  const ticket=selectionGeneration;
  chatCreation=(async()=>{saveDraft();const draft=drafts.get("home:chat"),item=await api("/api/create",{kind:"chat"});sessions.unshift(item);if(draft)drafts.set(item.id,draft);renderSessions();
    if(currentMode!=="chat"||ticket!==selectionGeneration||appClosed)return null;
    saveDraft();const latest=drafts.get("home:chat");if(latest)drafts.set(item.id,latest);
    const selectedGeneration=selectionGeneration+1;
    try{if(!await selectSession(item.id,{keepDraft:true}))return null;}
    catch(err){
      // Selection advances the view generation before its lookup. Preserve
      // the owned error context, but never revive it after user navigation.
      if(currentMode==="chat"&&!active&&!appClosed&&selectionGeneration===selectedGeneration)
        err.chatCreationContext={id:null,selection:selectionGeneration};
      throw err;
    }
    saveDraft();drafts.delete("home:chat");return active?.id===item.id?item:null;
  })();try{return await chatCreation;}finally{chatCreation=null;}
}
globalThis.WorkspaceModes={kind:()=>currentMode,isChat:isGeneralChat,switch:switchMode,ensureChat:ensureChatSession};
let shutdownState = null, shutdownIssues = [], checkingShutdown = false;
const stopStates = new Map(), stopRequests = new Map();
let stopNoticeOwner = null, requestErrorOwner = null;
function stopState(item=active){return item?(stopStates.get(item.id)?.state??item.stopState??null):null;}
function stopBlocked(){return stopRequests.has(active?.id)||["stopping","failed"].includes(stopState());}
function cleanupRetryable(item=active){return item?(stopStates.get(item.id)?.cleanupRetryable??item.cleanupRetryable)===true:false;}
function applyStopState(value,id=active?.id){
  if(!id||!value||!Object.prototype.hasOwnProperty.call(value,"stopState"))return false;
  const state=["stopping","failed","stopped"].includes(value.stopState)?value.stopState:null;
  const previous=stopStates.get(id);
  if(state===null&&previous?.state==="stopping"&&stopRequests.has(id))return false;
  stopStates.set(id,{state,cleanupRetryable:value.cleanupRetryable===true,revision:(previous?.revision||0)+1});
  if(active?.id===id){active.stopState=state;active.cleanupRetryable=value.cleanupRetryable===true;if(typeof value.connectionStopped==="boolean")active.connectionStopped=value.connectionStopped;if(value.connectionStopped===true&&active.connection)active.connection={...active.connection,connected:false};}
  return true;
}
function renderStopFeedback(){
  if(appClosed)return;
  if(stopState()==="failed")error("이전 작업의 중지를 확인하지 못했어요. 작성한 요청은 그대로 보관했습니다. 중지 상태를 정리한 뒤 직접 다시 보내 주세요.","stop");
  else if(stopNoticeOwner)error("");
}
let managedRootChoice = null, folderChoiceGeneration = 0, folderContext = null, trustedFolderScope = null;
let previewContext = null, previewGeneration = 0, previewData = null;
let attachmentPicking = false, pathInputContext = null;
let choiceView = null, choiceSubmission = null, modelChanging = false, permissionChanging = false, effortChanging = false, connectionPreparing = false;
// An HTTP acknowledgement belongs to its task, not whichever task is visible
// when it arrives. Keep the existing UI flags as a projection of that owner.
const taskOperations = new Map();
const taskOperationOwner = () => active?.id || homeDraftKey();
function syncTaskOperations(){
  const operations=taskOperations.get(taskOperationOwner());
  sending=operations?.has("send")||false;
  choiceSubmission=operations?.get("choice")?.value||null;
  modelChanging=operations?.has("model")||false;
  permissionChanging=operations?.has("permission")||false;
  effortChanging=operations?.has("effort")||false;
  connectionPreparing=operations?.has("prepare")||false;
}
function beginTaskOperation(kind,id=taskOperationOwner(),value=true){
  const operation={id,kind,value},operations=taskOperations.get(id)||new Map();
  operations.set(kind,operation);taskOperations.set(id,operations);syncTaskOperations();return operation;
}
function endTaskOperation(operation){
  const operations=taskOperations.get(operation.id);
  if(operations?.get(operation.kind)===operation){operations.delete(operation.kind);if(!operations.size)taskOperations.delete(operation.id);}
  syncTaskOperations();
  globalThis.WorkspaceRecovery?.changed?.();
}
const hasTaskOperations = () => taskOperations.size>0;
let sessionSyncAvailability=null, sessionSyncProbeGeneration=0, sessionSyncProbePending=null;
function renderSessionSync(){
  const button=$("session-sync"),note=$("session-sync-note"),owner=active?.id;
  const pending=!!(owner&&taskOperations.get(owner)?.has("session-sync"));
  button.hidden=!owner||!active?.sessionId||sessionSyncAvailability?.owner!==owner||sessionSyncAvailability?.available!==true||busyStates.has(active?.state)||secondaryViewOpen()||appClosed;
  button.disabled=pending||busyStates.has(active?.state)||stopBlocked()||sending||!!choiceSubmission||modelChanging||permissionChanging||effortChanging||connectionPreparing||connectionRestarting()||!!globalThis.WorkspaceUpgrade?.isLocked();
  $("session-sync-label").textContent=pending?"확인 중…":"대화 내용 불러오기";
  if(note.dataset.owner!==owner||note.dataset.runId!==(active?.lastRunId||""))note.hidden=true;
}
// One asynchronous check when this conversation is selected. If it is busy,
// defer that same check until it becomes idle; do not start a polling timer.
function startSessionSyncProbe(){
  const generation=++sessionSyncProbeGeneration;
  const note=$("session-sync-note");
  if(note.dataset.kind==="probe"){note.hidden=true;delete note.dataset.kind;}
  sessionSyncAvailability=null;sessionSyncProbePending=null;renderSessionSync();
  if(!active?.id||appClosed)return;
  sessionSyncProbePending={owner:active.id,ticket:selectionGeneration,generation};
  runPendingSessionSyncProbe();
}
function runPendingSessionSyncProbe(){
  const probe=sessionSyncProbePending;
  if(!probe)return;
  if(appClosed||probe.generation!==sessionSyncProbeGeneration||active?.id!==probe.owner||selectionGeneration!==probe.ticket){sessionSyncProbePending=null;return;}
  if(busyStates.has(active.state)||active.state==="stopping"||stopBlocked()||taskOperations.get(probe.owner)?.has("session-sync"))return;
  sessionSyncProbePending=null;
  const nativeId=active.sessionId;
  if(!nativeId)return;
  // A queued follow-up can start between the idle event and this response.
  // Selection identity alone does not make a result current within one task.
  const runId=active.lastRunId||null,state=active.state,seq=active.seq;
  const current=()=>probe.generation===sessionSyncProbeGeneration&&active?.id===probe.owner&&active?.sessionId===nativeId&&selectionGeneration===probe.ticket&&!appClosed
    &&(active.lastRunId||null)===runId&&active.state===state&&active.seq===seq&&!busyStates.has(active.state)&&!stopBlocked();
  api("/api/session/import-status",{id:probe.owner}).then(result=>{
    if(!current())return;
    sessionSyncAvailability=result.deferred===true?null:{owner:probe.owner,available:result.available===true};
    renderSessionSync();
    // Reuse only this selection's verified transcript. Never overwrite a newer live reading.
    if(!result.deferred&&!result.available&&sessionKind(active)==="work"&&["idle","done"].includes(active.state)&&
       !active.contextCompacted&&!active.pendingRunId&&!hasContextUsage(active.contextUsage)&&
       (!result.sessionId||result.sessionId===nativeId)&&(!result.lastRunId||result.lastRunId===runId)&&
       hasContextUsage(result.contextUsage)){
      active.contextUsage=result.contextUsage;
      globalThis.WorkspaceProductivityActions?.update();
    }
  }).catch(()=>{
    if(current()){
      sessionSyncAvailability=null;renderSessionSync();
    }
  });
}
function sessionSyncNotice(owner,message,failed=false,kind="import"){
  if(active?.id!==owner||appClosed)return;
  const note=$("session-sync-note");note.dataset.owner=owner;note.dataset.runId=active.lastRunId||"";
  note.dataset.error=String(failed);note.dataset.kind=kind;note.textContent=message;note.hidden=false;
}
async function syncExternalSession(){
  const owner=active?.id,ticket=selectionGeneration,run=active?.lastRunId;
  const current=()=>active?.id===owner&&selectionGeneration===ticket&&active.lastRunId===run&&!appClosed;
  if(!owner||$("session-sync").hidden||$("session-sync").disabled)return;
  const operation=beginTaskOperation("session-sync",owner);
  $("session-sync-note").hidden=true;setStatus(active.state);
  try{
    const result=await api("/api/session/import-updates",{id:owner});
    if(!current())return;
    if(result.added>0){
      if(!Number.isSafeInteger(result.session?.seq))throw Error("불러온 대화를 확인하지 못했어요. 업무를 다시 선택해 주세요.");
      if(result.session.seq>=(active.seq||0))restoreEventSnapshot(result.session,owner);
    }
    sessionSyncAvailability=null;
    const message=result.added>0?`다른 곳에서 이어 쓴 대화 ${result.added}개를 불러왔어요.`:"새로 불러올 대화가 없어요.";
    sessionSyncNotice(owner,[message,...(result.warnings||[])].join(" "));
  }catch(error){if(current())sessionSyncNotice(owner,error.message||"대화 내용을 불러오지 못했어요. 기존 내용은 유지됩니다.",true);}
  finally{endTaskOperation(operation);if(active?.id===owner&&!appClosed)setStatus(active.state);}
}
$("session-sync").onclick=syncExternalSession;
const restartingConnections = new Map(), pendingRequestAnswers = new Map();
function connectionRestarting(){return !!active&&(restartingConnections.has(active.id)||active.connection?.restarting===true);}
globalThis.WorkspaceConnectionRestart={isCurrent:connectionRestarting,isAny:()=>restartingConnections.size>0,refreshControls:updateRestartControls};
const answeredChoices = new Set(), renderedQueuedRequests = new Set();
const drafts = globalThis.WorkspaceDraftPersistence?.createMap()||new Map(), streaming = new Map();
const fileRefreshRequests = new Map();
const hiddenSessionIds = new Set(), hidingSessionIds = new Set();
const modalStack = [];
let pendingConfirmation = null;
const busyStates = new Set(["starting", "running", "approval", "question"]);
const statusLabels = {idle:"준비됐어요. 원하는 일을 알려 주세요", starting:"기존 업무 환경에 연결하고 있어요", running:"업무를 진행하고 있어요", stopping:"중지 요청을 처리하고 있어요. 작성 중인 내용은 유지됩니다", approval:"실행 전 확인이 필요해요", question:"다음 단계에 필요한 답변을 기다려요", done:"요청을 마쳤어요. 결과를 확인하거나 이어서 요청하세요", error:"잠시 멈췄어요. 연결 상태를 확인해 주세요", stopped:"작업을 멈췄어요. 이미 변경된 파일은 유지됩니다"};
const stateNames = {idle:"대기", starting:"준비 중", running:"진행 중", stopping:"중지 중", approval:"승인 대기", question:"답변 대기", done:"응답 완료", error:"확인 필요", stopped:"중지"};
function el(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;}
function basename(path=""){return String(path).split(/[\\/]/).filter(Boolean).pop()||path;}
function markViewTransition(id){const node=$(id);node.dataset.motionStep=node.dataset.motionStep==="a"?"b":"a";}
function showDialog(id){const dialog=$(id);for(let i=modalStack.length-1;i>=0;i--)if(!modalStack[i].open||modalStack[i]===dialog)modalStack.splice(i,1);if(id==="tasks-dialog")renderAllSessions();dialog.showModal();modalStack.push(dialog);}
function toast(text){
  const notice=$("toast"),dialog=[...modalStack].reverse().find(item=>item.open);
  clearTimeout(toast.timer);clearTimeout(toast.hideTimer);
  notice.classList.remove("is-dismissing");notice.textContent=text;notice.hidden=false;notice.classList.toggle("in-dialog",!!dialog);
  if(dialog){dialog.prepend(notice);}
  else {const composer=$("composer");if(composer.parentNode)composer.parentNode.insertBefore(notice,composer);else document.body.append(notice);}
  toast.timer=setTimeout(()=>notice.classList.add("is-dismissing"),2820);
  toast.hideTimer=setTimeout(()=>notice.hidden=true,3000);
}
function confirmWorkspaceExit(){
  const busy=sessions.some(row=>busyStates.has(row.state)||row.state==="stopping")||busyStates.has(active?.state)||active?.choice;
  return confirmAction({
    title:busy?"작업 중인 내용이 있습니다. 그래도 종료할까요?":"앱을 완전히 종료할까요?",
    message:busy?"작성 중인 초안을 저장한 뒤\n진행 중인 작업과 승인 대기, 연결을 모두 종료합니다."
      :"작성 중인 초안을 저장한 뒤\n진행 중인 작업과 연결을 종료합니다.",
    confirmLabel:"완전 종료", exit:true
  });
}
function confirmAction({title,message,confirmLabel="확인",cancelLabel="취소",danger=false,archiveDelete=false,exit=false,returnFocus=document.activeElement}){
  // A second click cannot reuse an approval for a different action.
  if(pendingConfirmation)return Promise.resolve(false);
  const dialog=$("action-dialog");
  dialog.classList.toggle("archived-task-delete-confirm",archiveDelete);
  dialog.classList.toggle("exit-confirm",exit);
  dialog.querySelector(".dialog-symbol use")?.setAttribute("href",exit?"#i-power":"#i-check");
  $("action-title").textContent=title;$("action-message").textContent=message;
  if(exit)$("action-message").append(el("span","저장된 대화와 파일은 유지됩니다.\n앱이 꺼져 있는 동안 예약은 실행되지 않습니다.","exit-note"));
  $("action-confirm").textContent=confirmLabel;$("action-confirm").classList.toggle("danger-button",danger);
  $("action-cancel").textContent=cancelLabel;
  dialog.returnValue="";
  pendingConfirmation=new Promise(resolve=>{
    dialog.oncancel=event=>{event.preventDefault();dialog.close("cancel");};
    dialog.onclose=()=>{
      const accepted=dialog.returnValue==="confirm";pendingConfirmation=null;dialog.onclose=dialog.oncancel=null;
      const current=document.activeElement,owner=returnFocus?.closest?.("dialog");
      // Native dialog.close() normally restores focus itself. Do not restore it
      // again after the caller has opened another dialog or selected an input.
      const needsReturn=!current||current===document.body||!current.isConnected||current.closest?.("dialog")===dialog;
      if(needsReturn&&returnFocus?.isConnected&&!returnFocus.disabled&&!returnFocus.closest?.("[hidden],[inert]")&&(!owner||owner.open))returnFocus.focus({preventScroll:true});
      resolve(accepted);
    };
    $("action-cancel").onclick=$("action-close").onclick=()=>dialog.close("cancel");
    $("action-confirm").onclick=()=>dialog.close("confirm");
    showDialog("action-dialog");$("action-cancel").focus();
  });
  return pendingConfirmation;
}
function restoreConnectionError(item){
  if(boot.error)error(boot.error,null,null,boot.launchDiagnostic);
  else error(item?.displayError||"","request",item?.displayFailure?.code,item?.displayFailure?.diagnostic);
}
function error(text,kind=null,code=null,diagnostic=null){
  if(["workspace_missing","resume_session_not_found","cli_recovery_failed"].includes(code))
    globalThis.WorkspaceRecovery?.failure({code},active?.id);
  else if(code)globalThis.WorkspaceRecovery?.connectionChanged?.(active?.id);
  stopNoticeOwner=kind==="stop"?active?.id:null;
  requestErrorOwner=text&&kind==="request"&&active?{id:active.id,runId:active.lastRunId}:null;
  globalThis.WorkspaceErrorHelp?.update(text,code,active?.id,diagnostic);
  $("error-message").textContent=text||"";$("error-banner").hidden=!text||appClosed;$("recovery-actions").hidden=!text||appClosed;
  const modelIssue=["model_permission","model_not_found","model_rejected","access_unknown"].includes(globalThis.WorkspaceErrorHelp?.classify(text,code,diagnostic));
  const showModelActions=Boolean(text&&active&&modelIssue&&!appClosed&&kind!=="stop");
  $("recovery-model").hidden=!showModelActions;
  const settingsFile=$("recovery-settings-file");
  settingsFile.hidden=!showModelActions||boot.demo===true;
  settingsFile.dataset.sessionId=settingsFile.hidden?"":active.id;
  $("connection-settings").hidden=kind==="stop";
  const label=kind==="stop"?(cleanupRetryable()?"중지 다시 시도":"Claude Code 재시작"):"연결 다시 확인",button=$("reconnect");
  if(button.lastChild?.nodeType===3)button.lastChild.textContent=label;else button.textContent=label;
}
$("recovery-model").onclick=()=>{if(appClosed||$("recovery-model").hidden||!active)return;globalThis.WorkspaceInlineControls?.open("model");};
$("recovery-settings-file").onclick=async()=>{
  const button=$("recovery-settings-file"), id=active?.id, selection=selectionGeneration;
  if(appClosed||boot.demo||pendingSelection||!id||button.hidden||button.disabled||button.dataset.sessionId!==id)return;
  const stillCurrent=()=>!appClosed&&!pendingSelection&&!button.hidden&&active?.id===id&&selectionGeneration===selection;
  button.disabled=true;
  try{
    await api("/api/open-claude-settings",{id});
    if(stillCurrent())toast("Claude 사용자 설정 파일을 열었어요. 수정 후 저장하고 이 연결의 Claude Code를 재시작해 주세요.");
  }catch(err){
    if(stillCurrent())toast(err.message||"Claude 설정 파일을 열 수 없어요.");
  }finally{
    button.disabled=false;
  }
};
$("error-help-open").onclick=()=>{if(appClosed||$("error-banner").hidden)return;globalThis.WorkspaceErrorHelp?.open(()=>showDialog("error-help-dialog"));};
$("error-help-close").onclick=$("error-help-done").onclick=()=>$("error-help-dialog").close();
async function api(path,data,signal,capacityRetried=false){
  if(appClosed&&data!==undefined&&!["/api/quit","/api/ui-health"].includes(path))throw new Error("앱 종료를 진행 중이에요. 위의 종료 안내를 확인해 주세요.");
  const requestSelection=selectionGeneration, catalogContext=globalThis.WorkspaceCapabilities?.capacityContext?.(data?.id);
  const shellCheck=path==="/api/claude-shell"&&data?.checkOnly===true;
  const finish=shellCheck?null:globalThis.WorkspaceUpgrade?.begin(path,data!==undefined);
  try{
    const options={headers:{Authorization:`Bearer ${token}`},signal};
    if(data!==undefined){options.method="POST";options.headers["Content-Type"]="application/json";options.body=JSON.stringify(data);}
    let response;try{response=await fetch(path,options);}catch(e){if(e.name==="AbortError")throw e;const failure=new Error("앱 연결을 확인할 수 없어요. ‘연결 다시 확인’을 눌러 주세요. 요청을 자동으로 다시 보내지는 않습니다.");failure.transportFailure=true;throw failure;}
    let value;try{value=await response.json();}catch(e){e.httpStatus=response.status;if(response.ok&&e.name==="TypeError")e.transportFailure=true;throw e;}
    if(!response.ok&&value.code==="connection_capacity_wait"&&value.replacement&&!capacityRetried&&data?.automatic!==true){
      const proposal=value.replacement;
      const stillCurrent=()=>!appClosed&&!signal?.aborted&&selectionGeneration===requestSelection&&
        (catalogContext?catalogContext===globalThis.WorkspaceCapabilities?.capacityContext?.(data.id):active?.id===data.id);
      if(!stillCurrent())throw new Error("화면이 바뀌어 연결 교체를 취소했어요. 입력한 내용은 유지됩니다.");
      const connected=proposal.connectedAt?` · ${new Date(proposal.connectedAt*1000).toLocaleTimeString("ko-KR",{hour:"2-digit",minute:"2-digit"})} 연결`:"";
      const accepted=await confirmAction({title:"새 업무를 연결할까요?",danger:true,confirmLabel:"기존 작업 중지 후 연결",
        message:`현재 ${proposal.limit}개 업무가 연결되어 있어요.\n가장 오래 연결된 ‘${proposal.title}’의 연결을 종료하고 ‘${proposal.targetTitle}’를 연결합니다.\n현재 상태: ${stateNames[proposal.state]||"연결됨"}${connected}\n\n진행 중인 요청은 중지됩니다. 대화와 이미 저장된 파일은 유지되며, 해당 업무의 이어 할 일과 예약은 일시정지됩니다.`});
      if(!accepted||!stillCurrent()){const cancelled=new Error("연결 교체를 취소했어요. 입력한 내용과 첨부파일은 유지됩니다.");cancelled.code="connection_replacement_cancelled";throw cancelled;}
      return await api(path,{...data,replacementToken:proposal.token},signal,true);
    }
    if(!response.ok){const failure=new Error(value.error||"연결을 확인해 주세요.");failure.code=value.code;failure.diagnostic=value.diagnostic;failure.httpStatus=response.status;if(value.connection)failure.connection=value.connection;for(const field of ["stopState","cleanupRetryable","connectionStopped","referenceId","canReview","resultFile"])if(Object.prototype.hasOwnProperty.call(value,field))failure[field]=value[field];if(path==="/api/upgrade")failure.upgrade=value.upgrade;if(Array.isArray(value.shutdownIssues))failure.shutdownIssues=value.shutdownIssues;for(const field of ["closing","closed","shutdownState"])if(Object.prototype.hasOwnProperty.call(value,field))failure[field]=value[field];throw failure;}return value;
  }finally{finish?.();}
}
function applyRunTiming(value){
  if(!active||!value)return;
  if(value.runId&&value.runId!==active.lastRunId){active.lastRunId=value.runId;active.runStartedAt=null;started=null;}
  if(Object.prototype.hasOwnProperty.call(value,"runStartedAt"))active.runStartedAt=value.runStartedAt;
}
function renderElapsed(){
  const text=!appClosed&&["question","approval"].includes(active?.state)?"응답 대기":started!==null?`${Math.max(0,Math.floor((Date.now()-started)/1000))}초`:"";
  if($("elapsed").textContent!==text)$("elapsed").textContent=text;
}
function syncElapsed(busy,runId){
  const owner=active?`${active.id}:${runId||active.lastRunId||""}`:null,stamp=active?.runStartedAt;
  // The accepted request owns this timestamp. Navigation, progress messages
  // and approval waits must not start a new clock for the same request.
  if(!busy)started=null;
  else if(Number.isFinite(stamp)&&stamp>0)started=stamp*1000;
  else if(started===null||elapsedOwner!==owner)started=Date.now();
  elapsedOwner=busy?owner:null;renderElapsed();
}
function setStatus(state,label,runId){
  const recordReading=requestReadingAnchor();
  updateFileRefreshButton();
  const stopping=stopState()==="stopping"||stopRequests.has(active?.id),stopFailed=stopState()==="failed";
  if(stopping){state="stopping";label=stopRequests.get(active?.id)?.disconnect?"업무 연결을 종료하고 있어요. 작성 중인 내용은 유지됩니다":statusLabels.stopping;}else if(stopFailed){state="error";label="작업 중지 확인이 필요해요";}
  if(active)active.state=state;globalThis.WorkspaceSessionImport?.render();const busy=!appClosed&&(busyStates.has(state)||stopping),running=!appClosed&&(state==="starting"||state==="running"||stopping);
  const compacting=contextCompacting();
  if(compacting)label="대화 내용을 압축하고 있어요…";
  else if((state==="done"||state==="idle")&&!label&&active?.sessionId&&!active.pendingRunId){
    const compact=compactRequests.get(active);
    if(compact?.sessionId===active.sessionId&&compact.runId===active.lastRunId)label=compact.resultLabel;
  }
  if(busy){sessionSyncAvailability=null;const note=$("session-sync-note");if(note.dataset.kind==="probe")note.hidden=true;}
  globalThis.WorkspaceProductivityActions?.update();
  $("status-text").textContent=appClosed?shutdownLabel():label||(isGeneralChat()?({idle:"궁금한 점을 물어보세요",starting:"대화를 준비하고 있어요",running:"답변을 작성하고 있어요",done:"답변을 마쳤어요",stopped:"답변을 중지했어요. 같은 대화에서 이어갈 수 있어요"}[state]||statusLabels[state]):statusLabels[state])||"진행 상태를 확인하고 있어요";$("status").classList.toggle("busy",running);$("status").dataset.state=appClosed?"stopped":state;globalThis.WorkspaceToolActivity?.statusChanged(state,$("status-text").textContent,runId);
  globalThis.WorkspaceProgressView?.currentRun(runId||active?.lastRunId);
  const choosing=!!choiceSubmission&&choiceSubmission.sessionId===active?.id,dispatching=!!globalThis.WorkspaceWorkflow?.isSubmitting();
  $("send").hidden=false;$("send").disabled=(busy&&isGeneralChat())||stopping||stopFailed||!!globalThis.WorkspaceWorkflow?.isSubmitting()||!!globalThis.WorkspaceAttachments?.isUploading()||sending||!!choiceSubmission||modelChanging||permissionChanging||active?.connection?.permissionModeChangePending===true||effortChanging||connectionPreparing||connectionRestarting()||!!boot.error||appClosed;$("stop").hidden=!busy;$("stop").disabled=stopping||connectionRestarting()||appClosed;for(const card of $("requests").children)card.inert=stopBlocked()||connectionRestarting()||appClosed;$("task-title").disabled=!active||busy||appClosed;$("task-pin").disabled=!active||appClosed;
  if(compacting||(active&&taskOperations.get(active.id)?.has("session-sync")))$("send").disabled=true;
  $("prompt").readOnly=sending||choosing||dispatching||appClosed;$("attach").disabled=sending||choosing||attachmentPicking||appClosed;
  globalThis.WorkspaceBookmarkReferences?.sync();
  if(sending||choosing||appClosed)globalThis.WorkspaceComposer?.close();
  syncElapsed(busy,runId);if(active){const row=sessions.find(s=>s.id===active.id);if(row&&row.state!==state){row.state=state;renderSessions();}}updateModelControls();updatePermissionControls();renderWorkspaceChoice();renderVerification();globalThis.WorkspaceInlineControls?.render();globalThis.WorkspaceWorkflow?.render();
  updateRestartControls();renderStopFeedback();renderRequestRecovery();renderSessionSync();
  syncRequestRecords();restoreRequestReadingAnchor(recordReading);
  // poll() commits the event sequence after handleEvent()/setStatus(). Check
  // after that commit (and the rest of this batch), never against its old seq.
  if(sessionSyncProbePending)Promise.resolve().then(runPendingSessionSyncProbe);
  globalThis.WorkspaceAppUpdates?.contextChanged();
}
setInterval(renderElapsed,1000);
function when(ts,formats={}){
  if(!ts)return "";
  const date=new Date(ts*1000);
  if(!Number.isFinite(date.getTime()))return date.toString();
  formats.today??=new Date().toDateString();
  if(date.toDateString()===formats.today){
    formats.time??=new Intl.DateTimeFormat("ko-KR",{hour:"2-digit",minute:"2-digit"});
    return formats.time.format(date);
  }
  formats.date??=new Intl.DateTimeFormat("ko-KR",{month:"short",day:"numeric"});
  return formats.date.format(date);
}
let sessionDragId=null, sessionOrderSaving=false, sessionPointerDrag=null;
function orderedSessions(){
  const order=boot.sessionOrder||{},ranks=new Map((order.ids||[]).map((id,index)=>[id,index]));
  return [...sessions].sort((a,b)=>Number(!!b.pinned)-Number(!!a.pinned)||
    (order.manual?(Number(ranks.has(a.id))-Number(ranks.has(b.id))||
      (ranks.has(a.id)?ranks.get(a.id)-ranks.get(b.id):(b.created||0)-(a.created||0))):
      (b.updated||b.created||0)-(a.updated||a.created||0))||a.id.localeCompare(b.id));
}
function recentWorkActivity(item){
  for(const value of [item.lastActivityAt,item.updated,item.created])if(typeof value==="number"&&Number.isFinite(value)&&value>0)return value;
  return 0;
}
function clearSessionDrop(){for(const id of ["sessions","home-recents","all-sessions"])for(const row of $(id).children){row.classList.remove("drop-before","drop-after","drop-folder");row.classList.toggle("dragging",!!sessionPointerDrag?.active&&row.dataset.sessionId===sessionDragId);}}
function focusSessionHandle(id,container){const row=[...$(container).children].find(row=>row.dataset.sessionId===id);row?.querySelector(".session-drag")?.focus();row?.scrollIntoView({block:"nearest"});}
function sessionDragArea(container){
  const rect=container.getBoundingClientRect(),area={left:Math.max(0,rect.left),top:Math.max(0,rect.top),right:Math.min(globalThis.innerWidth||Infinity,rect.right),bottom:Math.min(globalThis.innerHeight||Infinity,rect.bottom)};
  for(let node=container;node;node=node.parentElement){const style=globalThis.getComputedStyle?.(node)||{},bounds=node.getBoundingClientRect();
    if(/auto|scroll|hidden|clip/.test(style.overflowX||"")){area.left=Math.max(area.left,bounds.left);area.right=Math.min(area.right,bounds.right);}
    if(/auto|scroll|hidden|clip/.test(style.overflowY||"")){area.top=Math.max(area.top,bounds.top);area.bottom=Math.min(area.bottom,bounds.bottom);}
  }return area;
}
function sessionDragTarget(drag){
  const container=$(drag.container),area=sessionDragArea(container),{x,y}=drag;
  if(x<area.left||x>area.right||y<area.top||y>area.bottom||area.right<=area.left||area.bottom<=area.top)return null;
  const hit=document.elementFromPoint(x,y);if(!hit||!container.contains(hit))return null;
  const groups=globalThis.WorkspaceSessionGroups;
  const folderTarget=drag.container==="sessions"?groups?.dropTarget(container,hit,y,drag.id):null;
  if(folderTarget)return folderTarget;
  if(hit.closest(".task-group-header"))return null;
  let row=hit.closest(".session-row");
  if(!row||row.parentElement!==container){
    // Small gaps between cards still expose the nearest visible insertion edge.
    row=[...container.children].filter(candidate=>candidate.dataset.sessionId).map(candidate=>{
      const bounds=candidate.getBoundingClientRect();return {candidate,distance:y<bounds.top?bounds.top-y:y>bounds.bottom?y-bounds.bottom:0,bounds};
    }).filter(value=>value.bounds.bottom>area.top&&value.bounds.top<area.bottom&&value.distance<=12)
      .sort((a,b)=>a.distance-b.distance)[0]?.candidate;
  }
  const source=sessions.find(item=>item.id===drag.id),target=sessions.find(item=>item.id===row?.dataset.sessionId);
  if(!source||!target||source.id===target.id||!!source.pinned!==!!target.pinned||groups&&groups.groupFor(source.id)!==groups.groupFor(target.id))return null;
  const bounds=row.getBoundingClientRect();return {row,id:target.id,position:y<bounds.top+bounds.height/2?"before":"after"};
}
function paintSessionDrag(drag){clearSessionDrop();drag.target=sessionDragTarget(drag);drag.target?.row.classList.add(drag.target.kind==="folder"?"drop-folder":"drop-"+drag.target.position);drag.target?.header?.classList.add("drop-folder");}
function scrollSessionDrag(drag){
  if(sessionPointerDrag!==drag||!drag.active)return;drag.frame=null;
  if(!$(drag.container).contains(document.elementFromPoint(drag.x,drag.y)))return;
  const area=sessionDragArea($(drag.container));if(drag.x<area.left||drag.x>area.right||drag.y<area.top||drag.y>area.bottom)return;
  const edge=Math.min(36,(area.bottom-area.top)/4),step=drag.y<area.top+edge?-12:drag.y>area.bottom-edge?12:0;if(!step)return;
  for(let node=$(drag.container);node;node=node.parentElement){const style=globalThis.getComputedStyle?.(node)||{};
    if(!/auto|scroll/.test(style.overflowY||"")||node.scrollHeight<=node.clientHeight+1)continue;
    const before=node.scrollTop;node.scrollTop=Math.max(0,Math.min(node.scrollHeight-node.clientHeight,before+step));
    if(node.scrollTop!==before){paintSessionDrag(drag);drag.frame=requestAnimationFrame(()=>scrollSessionDrag(drag));return;}
  }
}
function isEarlierPointerEvent(event,startedAt){return Number.isFinite(startedAt)&&Number.isFinite(event?.timeStamp)&&event.timeStamp<startedAt;}
function finishSessionDrag(event,cancel=false,{handle=null,superseded=false}={}){
  const drag=sessionPointerDrag;if(!drag||(handle&&handle!==drag.handle)||(event?.pointerId!==undefined&&event.pointerId!==drag.pointerId)||isEarlierPointerEvent(event,drag.startedAt))return;
  // A previous capture can be lost after the same pointer has started again.
  // Its loss must not cancel capture already acquired by the current press.
  if(event?.type==="lostpointercapture"&&drag.handle.hasPointerCapture?.(drag.pointerId))return;
  if(drag.active)event?.preventDefault?.();
  if(Number.isFinite(event?.clientX)&&Number.isFinite(event?.clientY)){drag.x=event.clientX;drag.y=event.clientY;}
  const target=!cancel&&drag.active?sessionDragTarget(drag):null;
  const outsideTitle=!drag.reorder&&Number.isFinite(event?.clientX)&&!drag.handle.contains(document.elementFromPoint(drag.x,drag.y));
  if(drag.active||cancel||outsideTitle)drag.handle.suppressSessionClick=true;
  sessionPointerDrag=null;sessionDragId=null;if(drag.frame!==null)globalThis.cancelAnimationFrame?.(drag.frame);
  globalThis.removeEventListener?.("blur",drag.cancel);
  try{if(drag.handle.hasPointerCapture(drag.pointerId))drag.handle.releasePointerCapture(drag.pointerId);}catch(_){}
  // Keep the title connected until the browser dispatches its ordinary click.
  if(!drag.active)return;
  clearSessionDrop();
  // Do not replace the newly pressed row or move focus back to the old grip.
  if(superseded){queueSessionListRender();return;}
  renderSessions();
  if(target?.kind==="folder")return globalThis.WorkspaceSessionGroups.move(drag.id,target.groupId);
  if(target)return moveSession(drag.id,target.id,target.position,drag.container);
  focusSessionHandle(drag.id,drag.container);
}
function cancelSupersededSessionDrag(event){
  if(event.isPrimary===false||event.button!==0||!sessionPointerDrag||isEarlierPointerEvent(event,sessionPointerDrag.startedAt))return;
  finishSessionDrag(null,true,{superseded:true});
}
function startSessionDrag(event,item,handle,container,reorder=true){
  cancelSupersededSessionDrag(event);
  if(handle.disabled||sessionOrderSaving||globalThis.WorkspaceSessionGroups?.isSaving()||globalThis.WorkspaceSessionGroups?.isDragging()||appClosed||boot.sessionOrder?.warning||hidingSessionIds.has(item.id)||sessionPointerDrag||event.isPrimary===false||event.button!==0)return;
  const drag={id:item.id,handle,container,reorder,pointerId:event.pointerId,startedAt:Number.isFinite(event.timeStamp)?event.timeStamp:null,startX:event.clientX,startY:event.clientY,x:event.clientX,y:event.clientY,active:false,target:null,frame:null};
  drag.cancel=()=>{if(sessionPointerDrag===drag)finishSessionDrag(null,true);};sessionPointerDrag=drag;sessionDragId=item.id;
  try{handle.setPointerCapture(event.pointerId);}catch(_){sessionPointerDrag=null;sessionDragId=null;return;}
  handle.focus({preventScroll:true});globalThis.addEventListener?.("blur",drag.cancel);
}
function moveSessionDrag(event){
  const drag=sessionPointerDrag;if(!drag||event.pointerId!==drag.pointerId||!drag.reorder||isEarlierPointerEvent(event,drag.startedAt))return;
  drag.x=event.clientX;drag.y=event.clientY;
  if(!drag.active&&Math.hypot(drag.x-drag.startX,drag.y-drag.startY)<6)return;
  drag.active=true;drag.handle.suppressSessionClick=true;event.preventDefault();paintSessionDrag(drag);
  if(drag.frame===null)drag.frame=requestAnimationFrame(()=>scrollSessionDrag(drag));
}
async function moveSession(id,targetId,position,container="sessions"){
  if(sessionOrderSaving||globalThis.WorkspaceSessionGroups?.isSaving()||globalThis.WorkspaceSessionGroups?.isDragging()||appClosed||boot.sessionOrder?.warning)return false;
  const rows=orderedSessions(),source=rows.find(row=>row.id===id),target=rows.find(row=>row.id===targetId);
  const groups=globalThis.WorkspaceSessionGroups;
  if(!source||!target||id===targetId||!!source.pinned!==!!target.pinned||groups&&groups.groupFor(id)!==groups.groupFor(targetId))return false;
  const previous=boot.sessionOrder,ids=rows.filter(row=>row.id!==id).map(row=>row.id);
  ids.splice(ids.indexOf(targetId)+(position==="after"?1:0),0,id);
  sessionOrderSaving=true;boot.sessionOrder={manual:true,ids,warning:null};renderSessions();
  try{const result=await api("/api/session/reorder",{id,targetId,position});boot.sessionOrder=result.sessionOrder;toast("업무 순서를 저장했어요.");return true;}
  catch(e){boot.sessionOrder=previous;toast(e.message);return false;}
  finally{
    const focused=document.activeElement,dialog=[...modalStack].reverse().find(item=>item.open);
    const restore=(!dialog||dialog===$(container).closest?.("dialog"))&&(!focused||focused===document.body||!focused.isConnected||
      (focused.classList?.contains("session-drag")&&focused.closest?.(".session-row")?.dataset.sessionId===id));
    sessionOrderSaving=false;renderSessions();if(restore)focusSessionHandle(id,container);
  }
}
function sessionRow(item,button,container){
  const row=el("div",null,"session-row"+(container==="home-recents"?" recent-row":""));row.dataset.sessionId=item.id;
  const chronological=container==="home-recents"&&!isGeneralChat();
  const handle=el("button",null,"session-drag"),grip=el("span",null,"session-drag-grip");
  handle.type="button";handle.hidden=chronological;
  if(!chronological){
  handle.draggable=false;handle.setAttribute("aria-keyshortcuts","Alt+ArrowUp Alt+ArrowDown");
  handle.title=container==="sessions"&&globalThis.WorkspaceSessionGroups?"끌어서 순서 변경·폴더로 이동 · Alt+↑/↓":"끌어서 순서 변경 · Alt+↑/↓";grip.setAttribute("aria-hidden","true");handle.append(grip);
  handle.onpointerdown=event=>startSessionDrag(event,item,handle,container);handle.onpointermove=moveSessionDrag;
  handle.onpointerup=event=>finishSessionDrag(event,false,{handle});handle.onpointercancel=event=>finishSessionDrag(event,true,{handle});
  handle.onlostpointercapture=event=>finishSessionDrag(event,true,{handle});
  handle.onkeydown=event=>{if(event.key==="Escape"&&sessionPointerDrag){event.preventDefault();finishSessionDrag(null,true);return;}if(!event.altKey||event.ctrlKey||event.metaKey||event.shiftKey||event.isComposing||!["ArrowUp","ArrowDown"].includes(event.key))return;
    event.preventDefault();const visible=new Set([...$(container).children].map(row=>row.dataset.sessionId)),groups=globalThis.WorkspaceSessionGroups,group=orderedSessions().filter(other=>visible.has(other.id)&&!!other.pinned===!!item.pinned&&(!groups||groups.groupFor(other.id)===groups.groupFor(item.id))),index=group.findIndex(other=>other.id===item.id),target=group[index+(event.key==="ArrowUp"?-1:1)];
    if(target)return moveSession(item.id,target.id,event.key==="ArrowUp"?"before":"after",container);};
  // Titles remain ordinary buttons. Only the grip owns pointer capture and
  // drag state; the document press tracker keeps a title stable while polling.
  button.draggable=false;button.classList.add("session-title-button");
  button.title=(button.title?button.title+"\n":"")+"클릭하여 열기 · 순서 이동은 옆 손잡이를 끌어주세요";
  button.onkeydown=handle.onkeydown;
  }else{
    button.draggable=false;button.classList.add("session-title-button");
    button.title=(button.title?button.title+"\n":"")+"클릭하여 열기";
  }
  const pin=el("button",null,"session-pin"),icon=el("span",null,"session-pin-icon");pin.type="button";icon.setAttribute("aria-hidden","true");pin.append(icon);
  pin.onclick=async()=>{try{await updateSession(item.id,{pinned:!item.pinned});}catch(e){toast(e.message);}finally{const focused=document.activeElement;if(!focused||focused===document.body||!focused.isConnected||focused===pin){const next=[...$(container).children].find(row=>row.dataset.sessionId===item.id);next?.querySelector(".session-pin")?.focus({preventScroll:true});}}};
  const remove=el("button",null,"session-remove");remove.type="button";remove.title=sessionKind(item)==="chat"?"대화 삭제":"목록에서 삭제";
  const removeIcon=el("span",null,"session-remove-icon");removeIcon.setAttribute("aria-hidden","true");remove.append(removeIcon);
  remove.onclick=()=>hideSession(item.id,remove);
  const rename=el("button",null,"session-rename");rename.type="button";rename.title="이름 변경";
  const renameIcon=document.createElementNS?.("http://www.w3.org/2000/svg","svg")||el("svg"),use=document.createElementNS?.("http://www.w3.org/2000/svg","use")||el("use");renameIcon.classList.add("icon");renameIcon.setAttribute("aria-hidden","true");use.setAttribute("href","#i-edit");renameIcon.append(use);rename.append(renameIcon);
  rename.onclick=()=>openRename(item);
  row.append(handle,button,rename,pin,remove);
  row.updateControls=next=>{
    item=next;
    const saving=sessionOrderSaving||globalThis.WorkspaceSessionGroups?.isSaving()||globalThis.WorkspaceSessionGroups?.isDragging()||appClosed;
    handle.disabled=chronological||!!(saving||boot.sessionOrder?.warning);
    if(!chronological)handle.setAttribute("aria-label",`${item.title} 순서 이동. Alt와 위 또는 아래 방향키로 이동`);
    rename.disabled=appClosed;rename.setAttribute("aria-label",`${item.title} 이름 변경`);
    pin.disabled=!!saving;pin.title=item.pinned?"고정 해제":"상단에 고정";
    pin.setAttribute("aria-label",`${item.title} ${item.pinned?"고정 해제":"고정"}`);pin.setAttribute("aria-pressed",String(!!item.pinned));
    remove.disabled=!!(saving||hidingSessionIds.has(item.id));remove.setAttribute("aria-label",`${item.title} ${remove.title}`);
  };
  row.updateControls(item);
  return row;
}
async function hideSession(id,returnFocus){
  const item=sessions.find(row=>row.id===id);if(!item||hidingSessionIds.has(id)||appClosed)return false;
  const container=["sessions","home-recents","all-sessions"].find(name=>[...$(name).children].some(row=>row.querySelector(".session-remove")===returnFocus))||"sessions";
  const position=[...$(container).children].filter(row=>row.dataset.sessionId).findIndex(row=>row.dataset.sessionId===id);
  const needsReturn=()=>{const current=document.activeElement;return !current||current===document.body||!current.isConnected||current.closest?.(".session-row")?.dataset.sessionId===id;};
  const focusNeighbor=()=>{const rows=[...$(container).children].filter(row=>row.dataset.sessionId),row=rows[Math.min(Math.max(0,position),rows.length-1)];const next=row?.querySelector(container==="home-recents"?".recent-card":".session")||$(container==="all-sessions"?"tasks-close":"new-chat");next.focus({preventScroll:true});};
  const chat=sessionKind(item)==="chat";
  const accepted=await confirmAction(chat?{title:"대화를 삭제할까요?",message:`‘${item.title}’의 앱 기록과 전용 저장공간·첨부 사본을 삭제합니다. 직접 선택한 원본 파일은 남습니다. 진행 중인 답변은 중지합니다. Claude 자체 세션 기록은 별도로 보관될 수 있습니다.`,confirmLabel:"대화 삭제",danger:true,returnFocus}:{title:"업무 목록에서 삭제할까요?",message:`‘${item.title}’을 앱 목록에서만 지웁니다. Claude 대화 기록과 작업 폴더의 파일은 그대로 남아요. 보관한 업무의 초안은 자동 저장하지 않아요. 진행 중인 작업이나 남은 이어 할 일·실행 예약이 있으면 먼저 정리해 주세요.`,confirmLabel:"목록에서 삭제",returnFocus});
  if(!accepted||hidingSessionIds.has(id)||appClosed)return false;
  hidingSessionIds.add(id);renderSessions();
  try{
    if(chat)await globalThis.WorkspaceDraftPersistence?.flush();
    const result=await api(chat?"/api/session/delete":"/api/session/hide",{id,confirmed:true});hiddenSessionIds.add(id);
    if(!chat){globalThis.WorkspaceChatTools?.forget?.(id);globalThis.WorkspaceDraftPersistence?.archive(id);}
    latestSessionTitles.delete(id);sessions=sessions.filter(row=>row.id!==id);
    if(boot.sessionOrder?.ids)boot.sessionOrder.ids=boot.sessionOrder.ids.filter(value=>value!==id);
    const restore=needsReturn();
    if(active?.id===id){showHome();if(restore){if(container==="all-sessions"&&$("tasks-dialog").open)focusNeighbor();else $("home-button").focus({preventScroll:true});}}
    else{renderSessions();if(restore)focusNeighbor();}
    if(chat){globalThis.WorkspaceDraftPersistence?.forget(id);globalThis.WorkspaceAttachments?.forgetSession(id);globalThis.WorkspaceShortcuts?.afterSend(id);if(modeViews.chat.selected===id)modeViews.chat.selected=null;if(result.cleanupPending)boot.chatCleanup={pendingCount:1,message:result.message||"삭제한 대화의 사용 중인 파일을 다음 실행 때 다시 정리합니다."};persistMode();updateModeNavigation();}
    globalThis.WorkspaceAttention?.refresh?.();toast(chat?(result.message||(result.cleanupPending?"대화는 삭제했어요. 사용 중인 첨부 사본은 다음 실행 때 다시 정리합니다.":"대화와 전용 저장공간을 삭제했어요. 원본 파일은 유지됩니다.")):"업무 목록에서 삭제했어요. 대화 기록과 파일은 보존했습니다.");return true;
  }catch(e){toast(e.message);return false;}
  finally{hidingSessionIds.delete(id);renderSessions();}
}
// Keep identical rows connected through pointerup, click, keyboard focus and polling.
function reconcileRows(container,rows){
  const retained=new Set(rows),focus=document.activeElement;
  const press=pressedListButton;
  if(press?.list===container&&press.mode===currentMode){
    // Insertions and removals above a pressed title can move it just as sorting
    // can. Defer structure while its own row is still eligible to open.
    if(rows.some(row=>row.contains?.(press.button))){
      if(rows.length!==container.children.length||rows.some((row,index)=>container.children[index]!==row))press.orderPending=true;
      return;
    }
    cancelSessionListPress(press);
  }
  for(const node of [...container.children])if(!retained.has(node))node.remove();
  rows.forEach((row,index)=>{
    const next=container.children[index];
    if(next===row)return;
    if(!next)container.append(row);
    else if(container.moveBefore&&row.parentElement===container)container.moveBefore(row,next);
    else {
      const restore=focus&&row.contains?.(focus);
      container.insertBefore(row,next);
      if(restore&&document.activeElement===document.body)focus.focus({preventScroll:true});
    }
  });
}
function listSessionRow(item,container,existing,formats){
  const sidebar=container==="sessions",recent=container==="home-recents",chat=isGeneralChat();
  const activity=recent&&!chat?recentWorkActivity(item):item.updated||item.created;
  const unread=globalThis.WorkspaceResultReceipts?.unread(item)===true,waiting=sidebar?(globalThis.WorkspaceAttention?.countFor(item.id)||0):0;
  const opening=pendingSelection?.id===item.id;
  const fingerprint=JSON.stringify([item.title,item.workspace,item.state,activity,!!item.pinned,item.id===active?.id,opening,unread,waiting,chat,sessionOrderSaving,!!globalThis.WorkspaceSessionGroups?.isSaving(),appClosed,!!boot.sessionOrder?.warning,hidingSessionIds.has(item.id),item.backgroundTasksRevision,item.backgroundTasksMetadataOnly,item.backgroundUnread,globalThis.WorkspaceBackgroundTasks?.records(item)]);
  if(existing?.sessionFingerprint===fingerprint)return existing;
  if(existing&&pressedListButton?.list===$(container)&&pressedListButton.button===existing.children[1]){
    // Preserve the original text node hit by pointerdown as well as its button.
    // Action controls still receive current disabled/pinned state immediately.
    existing.updateControls(item);pressedListButton.orderPending=true;return existing;
  }
  const dateLabel=when(activity,formats);
  const button=existing?.children[1]||el("button");
  button.type="button";button.className=recent?"recent-card":sidebar?"session":"session all-session";
  button.classList.add("session-title-button");
  button.classList.toggle("active",sidebar&&item.id===active?.id);button.classList.toggle("session-unread",unread);
  button.setAttribute("aria-current",item.id===active?.id?"page":"false");
  button.setAttribute("aria-busy",String(opening));
  const status=opening?"여는 중…":`${stateNames[item.state]||(sidebar?"이어하기":"대기")}${waiting?` · 응답 대기 ${waiting}`:""}${unread?" · 새 결과 있음":""}`;
  button.setAttribute("aria-label",`${item.title} · ${status}`);
  const title=el("strong",item.title,"session-title");
  if(sidebar){
    const mark=el("span",null,"session-state-mark");mark.setAttribute("aria-hidden","true");
    const backgroundState=globalThis.WorkspaceBackgroundTasks?.status(item);
    if(opening)mark.append(el("span",status,"session-opening"));
    else if(waiting)mark.append(el("span",String(waiting),"session-attention"));
    else if(busyStates.has(item.state)||item.state==="error"||unread||backgroundState){const dot=el("span",null,"session-state-dot");dot.dataset.state=busyStates.has(item.state)||item.state==="error"?item.state:backgroundState||"unread";mark.append(dot);}
    const background=globalThis.WorkspaceBackgroundTasks?.badge(item);
    button.replaceChildren(title,...(background?[background]:[]),...(background&&!mark.children.length?[]:[mark]));
    const backgroundSummary=globalThis.WorkspaceBackgroundTasks?.summary(item);
    if(backgroundSummary)button.setAttribute("aria-label",`${item.title} · ${status} · ${backgroundSummary}`);
    button.title=`${item.title}\n${status} · ${dateLabel}${chat?"":"\n"+item.workspace}`;
  }else if(recent){
    const meta=el("span",`${chat?"일반 대화":basename(item.workspace)} · ${dateLabel}`,"recent-meta"),state=el("span",status,"recent-status");
    state.dataset.state=item.state||"idle";
    if(chat)button.replaceChildren(el("span",item.pinned?"고정한 대화":"이어서 하기","recent-kicker"),title,meta,state);
    else button.replaceChildren(title,meta,state);
    button.title=chat?item.title:`${item.title}\n${item.workspace}\n${dateLabel}`;
  }else{
    const meta=el("span",null,"session-meta");
    meta.dataset.state=item.state||"idle";
    meta.append(el("time",dateLabel),el("span",status));
    button.classList.toggle("all-chat",chat);
    if(chat)button.replaceChildren(title,meta);
    else{
      // Clip the beginning of a long path without reordering its drive or punctuation.
      const path=el("span",null,"all-session-path"),location=el("bdi",item.workspace);
      location.dir="ltr";path.append(location);
      button.replaceChildren(title,path,meta);
    }
    const details=[item.title,chat?null:item.workspace,status,dateLabel].filter(Boolean);
    if(item.pinned)details.unshift(chat?"고정한 대화":"고정한 업무");
    button.title=details.join("\n");
    button.setAttribute("aria-label",details.join(", "));
  }
  let row=existing;
  if(!row){
    button.onclick=async()=>{
      if(pendingSelection?.id===item.id)return;
      try{
        const selected=selectSession(item.id),ticket=selectionGeneration;
        if(!await selected||ticket!==selectionGeneration)return;
        if(container==="all-sessions")$("tasks-dialog").close();
        else if(sidebar&&globalThis.WorkspaceLayout?.snapshot().sidebarOverlay)globalThis.WorkspaceLayout.closeSidebar();
      }catch(e){if(container==="all-sessions")toast(e.message);else error(e.message);}
    };
    row=sessionRow(item,button,container);
  }else{button.title+=recent&&!chat?"\n클릭하여 열기":"\n클릭하여 열기 · 순서 이동은 옆 손잡이를 끌어주세요";row.updateControls(item);}
  if(sidebar)globalThis.WorkspaceSessionTooltip?.decorate(button,item,{status,dateLabel});
  row.sessionFingerprint=fingerprint;return row;
}
function sessionRowsById(container){return new Map([...$(container).children].filter(row=>row.dataset.sessionId).map(row=>[row.dataset.sessionId,row]));}
// A touch click can be retargeted after its original row disappears.
// Accept keyboard activation normally and bind pointer activation to the original control.
let pressedListButton=null,sessionListRenderTimer=null;
function queueSessionListRender(){
  if(sessionListRenderTimer!==null)return;
  sessionListRenderTimer=setTimeout(()=>{sessionListRenderTimer=null;if(!appClosed)renderSessions();},0);
}
function matchesSessionListPress(event,press){return press?.id===event.pointerId&&!isEarlierPointerEvent(event,press.startedAt);}
function releaseSessionListPress(press){
  if(!press?.list)return;
  press.list=null;
  // Native click follows pointerup, before the next task. Never replay it.
  if(press.orderPending)queueSessionListRender();
}
document.addEventListener("pointerdown",event=>{
  if(event.isPrimary===false||event.button!==0)return;
  if(isEarlierPointerEvent(event,pressedListButton?.startedAt))return;
  cancelSupersededSessionDrag(event);
  cancelSessionListPress(pressedListButton);
  const button=event.target.closest?.("button");
  pressedListButton=button?.closest("#sessions,#home-recents,#all-sessions,#queue-list,#schedule-list,#inline-queue-list,.path-picker-list,#results-list,#files,.run-results,#requests")
    ?{button,id:event.pointerId,startedAt:Number.isFinite(event.timeStamp)?event.timeStamp:null,x:event.clientX,y:event.clientY,pressed:button.getAttribute("aria-pressed"),cancelled:false,released:false,
      list:button.closest("#sessions,#home-recents,#all-sessions"),mode:currentMode}:null;
  if(pressedListButton&&button.classList.contains("path-picker-row"))button.setPointerCapture(event.pointerId);
},true);
function cancelSessionListPress(press=pressedListButton){
  // An old gesture's deferred cleanup must not cancel the next press.
  if(press&&press===pressedListButton){press.cancelled=true;releaseSessionListPress(press);}
}
document.addEventListener("pointercancel",event=>{if(matchesSessionListPress(event,pressedListButton))cancelSessionListPress();},true);
globalThis.addEventListener?.("blur",()=>cancelSessionListPress());
document.addEventListener("gotpointercapture",event=>{
  const press=pressedListButton;
  if(matchesSessionListPress(event,press)&&press.button.contains(event.target))press.captured=true;
},true);
document.addEventListener("lostpointercapture",event=>{
  const press=pressedListButton;
  if(matchesSessionListPress(event,press)&&press.captured&&!press.released&&press.button.contains(event.target)&&!press.button.hasPointerCapture?.(press.id))cancelSessionListPress(press);
},true);
document.addEventListener("keydown",event=>{
  if(event.key==="Escape"&&!event.isComposing&&event.keyCode!==229)cancelSessionListPress();
},true);
document.addEventListener("pointerover",event=>{
  const press=pressedListButton;
  // Chromium can retarget from the title text to its capturing button just
  // before pointerup, with buttons already zero. That click still belongs here.
  if(press?.list&&event.buttons===0&&matchesSessionListPress(event,press)&&!press.button.contains(event.target))cancelSessionListPress();
},true);
document.addEventListener("pointerup",event=>{
  const press=pressedListButton;
  if(!matchesSessionListPress(event,press))return;
  press.released=true;
  releaseSessionListPress(press);
  if((press.button.classList.contains("session-title-button")||Math.hypot(event.clientX-press.x,event.clientY-press.y)>8)&&!press.button.contains(document.elementFromPoint(event.clientX,event.clientY)))press.cancelled=true;
},true);
document.addEventListener("click",event=>{
  if(!event.detail||!pressedListButton)return;
  if(isEarlierPointerEvent(event,pressedListButton.startedAt)){event.preventDefault();event.stopImmediatePropagation();return;}
  const press=pressedListButton;pressedListButton=null;releaseSessionListPress(press);
  if(press.cancelled||!press.button.isConnected||event.target.closest?.("button")!==press.button||press.pressed!==press.button.getAttribute("aria-pressed")){
    event.preventDefault();event.stopImmediatePropagation();
  }
},true);
function renderSessions(){
  globalThis.WorkspaceBackgroundTasks?.refreshOverview?.();
  if(pressedListButton?.list&&(!pressedListButton.button.isConnected||pressedListButton.mode!==currentMode||appClosed))cancelSessionListPress();
  if(sessionDragId||globalThis.WorkspaceSessionGroups?.isDragging()){
    if(pressedListButton?.list)pressedListButton.orderPending=true;
    return;
  }
  sessions=sessions.filter(item=>!hiddenSessionIds.has(item.id));
  for (const item of sessions) reconcileSessionTitle(item);
  if (reconcileSessionTitle(active)) taskHeader();
  const groups=globalThis.WorkspaceSessionGroups,query=$("session-search").value.trim().toLocaleLowerCase(),items=orderedSessions().filter(s=>sessionKind(s)===currentMode).filter(s=>(s.title+" "+s.workspace).toLocaleLowerCase().includes(query)||groups?.matches(s,query));
  const sidebar=$("sessions"),rows=sessionRowsById("sessions"),sidebarRows=[],recents=sessionRowsById("home-recents"),homeRows=[];
  const focused=document.activeElement,focusedGroup=focused?.closest?.(".task-group-header")||focused?.closest?.(".task-group-overflow");
  if(boot.sessionOrder?.warning)sidebarRows.push(el("p",boot.sessionOrder.warning,"sidebar-empty"));
  const formats={};
  const createSidebarRow=item=>listSessionRow(item,"sessions",rows.get(item.id),formats);
  const grouped=groups&&!isGeneralChat()?groups.render(items,createSidebarRow,query,{children:sidebarRows,append:node=>sidebarRows.push(node)}):false;
  if(!groups||isGeneralChat())for(const item of items)sidebarRows.push(createSidebarRow(item));
  if(!items.length&&!grouped)sidebarRows.push(el("p",query?(isGeneralChat()?"찾는 대화가 없어요":"찾는 업무가 없어요"):(isGeneralChat()?"시작한 대화가 여기에 모여요":"시작한 업무가 여기에 모여요"),"sidebar-empty"));
  reconcileRows(sidebar,sidebarRows);
  if(focusedGroup&&!focused.isConnected){
    const replacement=sidebarRows.find(node=>node.dataset.groupId===focusedGroup.dataset.groupId&&node.className===focusedGroup.className);
    replacement?.children[[...focusedGroup.children].indexOf(focused)]?.focus({preventScroll:true});
  }
  const homeItems=isGeneralChat()?items:[...items].sort((a,b)=>recentWorkActivity(b)-recentWorkActivity(a)||a.id.localeCompare(b.id));
  let recentPage=homeItems.slice(0,isGeneralChat()?4:6);
  const press=pressedListButton;
  if(press?.list===$("home-recents")&&press.mode===currentMode){
    // A background completion may push the pressed card out of the first six.
    // Other removals must not evict a card that is itself still eligible.
    const eligible=new Map(items.map(item=>[item.id,item])),pressedId=press.button.closest(".session-row")?.dataset.sessionId;
    if(eligible.has(pressedId)&&!recentPage.some(item=>item.id===pressedId)){
      press.orderPending=true;
      const limit=recentPage.length,retained=[...recents.keys()].filter(id=>eligible.has(id));
      recentPage=retained.map(id=>eligible.get(id));
      for(const item of homeItems)if(recentPage.length<limit&&!retained.includes(item.id))recentPage.push(item);
    }
  }
  for(const item of recentPage)homeRows.push(listSessionRow(item,"home-recents",recents.get(item.id),formats));
  if(!items.length){
    if(isGeneralChat()){
      const empty=el("div",null,"chat-recents-empty"),copy=el("div");
      copy.append(el("strong",query?"찾는 대화가 없어요":"우리의 첫 대화를 기다리고 있어요"),el("p",query?"검색어를 바꾸어 다시 찾아보세요.":"시작한 대화는 여기에 모여요. 언제든 이어갈 수 있어요."));
      empty.append(el("span","···","chat-recents-empty-mark"),copy);homeRows.push(empty);
    }else homeRows.push(el("p",query?"검색어를 바꾸어 다시 찾아보세요.":"업무를 시작하면 최근 진행한 순서로 여기에 표시돼요.","empty-recents"));
  }
  reconcileRows($("home-recents"),homeRows);
  $("tasks-open").hidden=!visibleSessions().length;updateModeNavigation();globalThis.WorkspaceMessageSearch?.sync();if($("tasks-dialog").open)renderAllSessions();globalThis.WorkspaceCapabilities?.contextChanged();
}
function renderAllSessions(){
  if(globalThis.WorkspaceMessageSearch?.showingResults())return;
  const query=$("task-search").value.trim().toLocaleLowerCase(),items=orderedSessions().filter(s=>sessionKind(s)===currentMode).filter(s=>(s.title+" "+s.workspace).toLocaleLowerCase().includes(query)||globalThis.WorkspaceSessionGroups?.matches(s,query));
  const rows=sessionRowsById("all-sessions");$("tasks-empty").hidden=!!items.length;
  const formats={};
  reconcileRows($("all-sessions"),items.map(item=>listSessionRow(item,"all-sessions",rows.get(item.id),formats)));
}
// Untrusted model text becomes text nodes only, never HTML or remote content.
function inlineText(parent,text){const pattern=/(`[^`\n]+`|\*\*[^*\n]+\*\*)/g;let pos=0;for(const match of text.matchAll(pattern)){parent.append(document.createTextNode(text.slice(pos,match.index)));const code=match[0][0]==="`";parent.append(el(code?"code":"strong",match[0].slice(code?1:2,code?-1:-2)));pos=match.index+match[0].length;}parent.append(document.createTextNode(text.slice(pos)));}
function renderText(parent,text,options={}){
  if(globalThis.WorkspaceRichContent?.render(parent,text,{sessionId:active?.id,workspace:active?.workspace,workspaceDetached:options.workspaceDetached===true}))return;
  parent.replaceChildren();const lines=String(text||"").split(/\r?\n/),cells=line=>line.trim().replace(/^\||\|$/g,"").split("|").map(s=>s.trim());let i=0;
  while(i<lines.length){const line=lines[i];if(!line.trim()){i++;continue;}
    if(/^```/.test(line)){const pre=el("pre"),code=el("code");i++;const block=[];while(i<lines.length&&!/^```/.test(lines[i]))block.push(lines[i++]);code.textContent=block.join("\n");pre.append(code);parent.append(pre);if(i<lines.length)i++;continue;}
    if(i+1<lines.length&&line.includes("|")&&/^\s*\|?\s*:?-{3,}/.test(lines[i+1])){const wrap=el("div",null,"message-table"),table=el("table"),head=el("tr");for(const value of cells(line)){const th=el("th");inlineText(th,value);head.append(th);}const thead=el("thead");thead.append(head);table.append(thead);i+=2;const body=el("tbody");while(i<lines.length&&lines[i].includes("|")&&lines[i].trim()){const tr=el("tr");for(const value of cells(lines[i++])){const td=el("td");inlineText(td,value);tr.append(td);}body.append(tr);}table.append(body);wrap.append(table);parent.append(wrap);continue;}
    const heading=line.match(/^#{1,4}\s+(.+)$/);if(heading){const h=el("h3");inlineText(h,heading[1]);parent.append(h);i++;continue;}
    if(/^\s*(?:[-*]|\d+\.)\s+/.test(line)){const list=el(/^\s*\d+\./.test(line)?"ol":"ul");while(i<lines.length&&/^\s*(?:[-*]|\d+\.)\s+/.test(lines[i])){const li=el("li");inlineText(li,lines[i++].replace(/^\s*(?:[-*]|\d+\.)\s+/,""));list.append(li);}parent.append(list);continue;}
    const p=el("p");inlineText(p,line);parent.append(p);i++;
  }
}
function streamKey(data){return `${data.messageId}:${data.index||0}`;}
const MESSAGE_TEXT_LIMIT=100000,CONVERSATION_MESSAGE_LIMIT=150,CONVERSATION_TEXT_LIMIT=500000;
function messageTruncation(article,truncated){
  let note=article.querySelector(".message-truncated");
  if(truncated&&!note){note=el("small","긴 답변의 앞부분만 표시해요. 이 화면의 표시 제한은 Claude 대화 기록을 변경하지 않아요.","message-interrupted message-truncated");article.append(note);}
  else if(!truncated)note?.remove();
}
function renderBoundedMessageText(body,text,role,options={},afterRender=null){
  if(globalThis.WorkspaceStream?.deferSelected?.(body,text,next=>renderBoundedMessageText(body,next,role,options,afterRender)))return true;
  if(globalThis.WorkspaceRichContent?.render(body,text,{sessionId:active?.id,workspace:active?.workspace,role,workspaceDetached:options.workspaceDetached===true})){afterRender?.(text.length);return false;}
  // Markup-dense responses stay plain text. This avoids creating tens
  // of thousands of table/list/inline nodes from a bounded but pathological reply.
  let marks=0;const pattern=/\n|\||\*\*|`/g;while(marks<=600&&pattern.exec(text))marks++;
  body.setAttribute("style",marks>600?"white-space:pre-wrap":"");
  body.textContent="";
  if(marks>600){body.replaceChildren();body.textContent=text;}else renderText(body,text,options);
  afterRender?.(text.length);return false;
}
// Inline evidence shares the message display budget, but cannot establish
// that its original request is still in the visible transcript.
function isRequestEvidence(node){
  return node.classList.contains("tool-activity-card")||node.classList.contains("execution-card")||node.classList.contains("run-results");
}
function isRequestMessage(node){
  return node.classList.contains("message")&&!isRequestEvidence(node);
}
function canPlaceRequestEvidence(runId,restoring,children){
  // Live events may precede acknowledgement of the pending user message.
  if(!restoring&&(!runId||!active?.lastRunId||runId===active.lastRunId))return true;
  if(runId&&runId===active?.lastRunId&&(busyStates.has(active.state)||active.state==="stopping"))return true;
  let hasMessages=false;
  for(const node of children)if(isRequestMessage(node)){
    if((node.dataset.runId||"")===(runId||""))return true;
    hasMessages=true;
  }
  return !hasMessages; // Legacy sessions can have only tool or file evidence.
}
function boundConversation(keep,updateHistory=true){
  const conversation=$("conversation"),articles=[...conversation.children].filter(node=>node.classList.contains("message"));
  let total=articles.reduce((sum,node)=>sum+Number(node.dataset.messageSize||0),0),count=articles.length,removed=false;
  const over=()=>count>CONVERSATION_MESSAGE_LIMIT||total>CONVERSATION_TEXT_LIMIT;
  const expiredRuns=new Set();
  const discard=node=>{
    if(isRequestMessage(node)&&node.dataset.runId)expiredRuns.add(node.dataset.runId);
    total-=Number(node.dataset.messageSize||0);count--;node.remove();for(const [key,value]of streaming)if(value===node)streaming.delete(key);removed=true;
  };
  // Keep ongoing text and the pending user submission while completed history
  // expires first. Approval/choice controls live outside this conversation node.
  for(const node of articles)if(over()&&node!==keep&&!node.classList.contains("streaming")&&!node.classList.contains("pending"))discard(node);
  if(over())for(const node of articles){
    if(!over())break;
    if(node===keep||node.classList.contains("pending")||!node.parentElement&&!node.parent)continue;
    // Many simultaneous text blocks can otherwise bypass the aggregate bound.
    // Retain each live block's identity and bounded prefix whenever possible.
    const old=node.dataset.streamText||"",excess=Math.max(0,total-CONVERSATION_TEXT_LIMIT),length=Math.max(0,old.length-excess);
    if(old.length&&length<old.length){node.dataset.streamText=old.slice(0,length);node.dataset.streamTruncated="true";node.dataset.messageSize=String(length);renderStreamBody(node.querySelector(".message-body"),node.dataset.streamText,0,true);total-=old.length-length;messageTruncation(node,true);}
    if(count>CONVERSATION_MESSAGE_LIMIT)discard(node);
  }
  if(removed&&!conversation.querySelector(".conversation-limit"))conversation.prepend(el("p","최근 대화 일부만 표시하고 있어요. 표시 범위는 최대 150개 메시지·50만 자이며 Claude 기록은 변경하지 않아요.","message-interrupted conversation-limit"));
  if(removed){
    if(expiredRuns.size){
      const remaining=[...conversation.children];
      for(const node of remaining)if(isRequestMessage(node))expiredRuns.delete(node.dataset.runId);
      for(const node of remaining)if(expiredRuns.has(node.dataset.runId)&&isRequestEvidence(node))node.remove();
    }
    globalThis.WorkspaceRequestTiming?.prune();
    syncRequestRecords();
    globalThis.WorkspaceExecutionView?.syncActivityVisibility?.();
    globalThis.WorkspaceProgressView?.activityChanged?.();
  }
  if(updateHistory&&Array.isArray(active?.messages)){
    const messages=active.messages.slice(-CONVERSATION_MESSAGE_LIMIT).map(message=>typeof message.text==="string"&&message.text.length>MESSAGE_TEXT_LIMIT?{...message,text:message.text.slice(0,MESSAGE_TEXT_LIMIT),uiTruncated:true}:message);
    const size=message=>String(message.text||"").length+(Array.isArray(message.files)?message.files:[]).reduce((sum,path)=>sum+String(path).length,0);
    let characters=messages.reduce((sum,message)=>sum+size(message),0);while(messages.length>1&&characters>CONVERSATION_TEXT_LIMIT)characters-=size(messages.shift());
    active.messages=messages;
  }
  globalThis.WorkspaceStream?.pruneSelected?.();
}
function renderAttachmentReads(article,rows){
  article.querySelector(".attachment-read-notices")?.remove();article.querySelector(".attachment-read-heading")?.remove();
  if(!Array.isArray(rows)||!rows.length)return;
  const list=el("ul",null,"attachment-read-notices");list.setAttribute("aria-label","첨부 자료 읽기 범위");
  for(const row of rows.slice(0,12)){const entry=el("li");entry.dataset.status=String(row.status||"unknown");entry.append(el("strong",String(row.name||"첨부 자료").slice(0,240)),el("span",String(row.message||"읽기 범위를 확인하지 못했어요.").slice(0,1000)));list.append(entry);}
  article.append(el("p","읽기 범위","attachment-read-heading"),list);
}
function requestReadingAnchor(){
  const area=$("work-area"),conversation=$("conversation");
  if(!area||globalThis.WorkspaceStream?.isFollowing?.()!==false)return null;
  const frame=area.getBoundingClientRect?.();if(!frame)return null;
  for(const host of [...conversation.children]){
    if(!host.classList.contains("request-record-slot")||!host.querySelector("details")?.open)continue;
    let node=host.querySelector(".progress-scroll")||host,rect=node.getBoundingClientRect?.();
    if(rect&&(rect.bottom<=frame.top||rect.top>=frame.bottom)){node=host.querySelector(".progress-summary")||host;rect=node.getBoundingClientRect?.();}
    if(rect&&rect.bottom>frame.top&&rect.top<frame.bottom)return {node,top:rect.top,area,sessionId:active?.id};
  }
  return null;
}
function restoreRequestReadingAnchor(anchor){
  if(!anchor||anchor.sessionId!==active?.id||!anchor.node.isConnected)return;
  const top=anchor.node.getBoundingClientRect?.().top;
  if(Number.isFinite(top)&&Math.abs(top-anchor.top)>.5)anchor.area.scrollTop+=top-anchor.top;
}
function requestRecordFor(runId){
  return runId?[...$("conversation").children].find(node=>node.classList.contains("request-record-slot")&&node.dataset.runId===runId):null;
}
function syncRequestRecordLayout(runId){
  const conversation=$("conversation");
  // Keep the reader itself connected and stationary in DOM order. New or late
  // activity belongs before its existing reader, never after a later request.
  for(const host of [...conversation.children]){
    if(!host.classList.contains("request-record-slot")||runId&&host.dataset.runId!==runId)continue;
    const children=[...conversation.children],index=children.indexOf(host);
    for(const node of children.slice(index+1))if(node.dataset.runId===host.dataset.runId&&!node.classList.contains("request-record-slot")&&!node.classList.contains("request-timing"))conversation.insertBefore(node,host);
  }
}
function appendRequestMessage(article){
  const conversation=$("conversation"),footer=requestRecordFor(article.dataset.runId);
  if(footer)conversation.insertBefore(article,footer);else conversation.append(article);
}
function mountRequestRecord(article){
  if(!globalThis.WorkspaceProgressView?.mountRequest)return null;
  const runId=article?.dataset.runId,conversation=$("conversation");
  if(!runId||!isRequestMessage(article)||article.parentElement!==conversation&&article.parent!==conversation)return null;
  let host=requestRecordFor(runId);
  if(!host){
    host=el("section",null,"request-record-slot");host.dataset.runId=runId;host.setAttribute("aria-label","이번 요청 기록");
    const last=[...conversation.children].filter(node=>node.dataset.runId===runId&&!node.classList.contains("request-timing")).at(-1)||article;
    conversation.insertBefore(host,last.nextSibling);
  }
  globalThis.WorkspaceProgressView?.mountRequest?.(runId,host);syncRequestRecordLayout(runId);return host;
}
function syncRequestRecords(){
  const reading=requestReadingAnchor(),conversation=$("conversation"),requests=[],seen=new Set();
  for(const article of [...conversation.children])if(isRequestMessage(article)&&article.dataset.runId&&!seen.has(article.dataset.runId)){
    seen.add(article.dataset.runId);const host=mountRequestRecord(article);if(host)requests.push({runId:article.dataset.runId,host});
  }
  for(const node of [...conversation.children])if(node.classList.contains("request-record-slot")&&!seen.has(node.dataset.runId))node.remove();
  globalThis.WorkspaceProgressView?.syncRequests?.(requests);
  globalThis.WorkspaceRequestTiming?.sync();globalThis.WorkspaceBackgroundTasks?.sync();restoreRequestReadingAnchor(reading);
}
function messageObservedAt(article,message){
  globalThis.WorkspaceMessageTargets?.mount(article,message);
  globalThis.WorkspaceAnswerBranch?.mount(article,message);
  const time=message?.createdAt;
  if(typeof time==="number"&&Number.isFinite(time)&&time>0&&time<1e12)article.dataset.createdAt=String(time);
  globalThis.WorkspaceToolActivity?.messageRendered?.(article,message);
}
function mountMessage(message){
  const recordReading=requestReadingAnchor();
  if(!message.backgroundReply&&!message.background)globalThis.WorkspaceStream?.finish(message);
  const raw=String(message.text||""),text=raw.slice(0,MESSAGE_TEXT_LIMIT),truncated=!!message.uiTruncated||raw.length>MESSAGE_TEXT_LIMIT;
  const messageOptions={workspaceDetached:message.workspaceDetached===true};
  const sk=streamKey(message),existing=message.messageId&&!message.backgroundReply&&!message.background?streaming.get(sk):null;
  if(existing){
    const previousSize=Number(existing.dataset.messageSize||0);
    const deferred=renderBoundedMessageText(existing.querySelector(".message-body"),text,message.role,messageOptions,length=>{existing.dataset.messageSize=String(length);});
    // A normalized final reply can be shorter than the selected live text.
    // Account for that still-visible text until its deferred replacement runs.
    existing.dataset.messageSize=String(deferred?Math.max(previousSize,text.length):text.length);
    existing.classList.remove("streaming");delete existing.dataset.streamText;delete existing.dataset.streamTruncated;
    if(message.runId)existing.dataset.runId=message.runId;streaming.delete(sk);messageTruncation(existing,truncated);messageObservedAt(existing,message);mountRequestRecord(existing);restoreRequestReadingAnchor(recordReading);return existing;
  }
  const article=el("article",null,`message ${message.role}`),fileText=Array.isArray(message.files)?message.files.slice(0,12).map(basename).join(" · "):"";article.dataset.messageSize=String(text.length+fileText.length);const label=el("div",message.role==="user"?"나":"AX Workspace","message-label");if(message.backgroundReply||message.background)label.append(el("span","백그라운드 작업 결과","message-external-source"));if(message.source==="claude")label.append(el("span","다른 곳에서 이어 쓴 대화","message-external-source"));article.append(label);const body=el("div",null,"message-body");if(message.role!=="user" || !(globalThis.WorkspaceBookmarkReferences?.renderSent(body,text,messageOptions)||globalThis.WorkspaceRowDrafts?.renderSent?.(body,text)))renderBoundedMessageText(body,text,message.role,messageOptions);article.append(body);if(fileText){if(globalThis.WorkspaceRichContent&&!message.pending)WorkspaceRichContent.files(article,message.files,{sessionId:active?.id,workspace:active?.workspace,...messageOptions});else article.append(el("div",fileText,"message-files"));}if(message.role==="user"){renderAttachmentReads(article,message.attachmentReads);article.dataset.navPreview=(text.slice(0,120).replace(/\s+/g," ").trim()||fileText||"첨부 자료 요청").slice(0,120);}article.dataset.runId=message.runId||"";messageTruncation(article,truncated);appendRequestMessage(article);mountRequestRecord(article);messageObservedAt(article,message);restoreRequestReadingAnchor(recordReading);return article;
}
function renderMessage(message){
  const article=mountMessage(message);
  boundConversation(article);
  if(article.dataset.runId)globalThis.WorkspaceRequestTiming?.sync(article.dataset.runId);
  return article;
}
function restoreConversation(snapshot,acknowledged=-1,pending=null){
  const partials=Array.isArray(snapshot.streams)?snapshot.streams:[];
  // Once mounted, the streaming nodes own the prefix. Don't replay it on a
  // later restore or append it to the durable message list.
  delete active.streams;
  const renderPartials=index=>{
    for(const part of partials)if(part.afterMessage===index){
      applyDelta(part);
      if(!part.interrupted)continue;
      const key=streamKey(part),node=streaming.get(key);
      if(node){
        node.classList.remove("streaming");
        node.append(el("small",snapshot.state==="stopped"?"중지 전까지 받은 내용":"연결 중단 전까지 받은 내용","message-interrupted"));
        streaming.delete(key);
      }
    }
  };
  if(partials.length)renderPartials(-1);
  restoreSavedMessages(snapshot.messages,acknowledged,pending,partials.length?renderPartials:null);
}
function restoreSavedMessages(messages,acknowledged=-1,pending=null,afterMessage=null){
  let characters=0,article=null;
  messages.forEach((message,index)=>{
    if(index===acknowledged){
      pending.dataset.recoveredConfirmed="true";pending.dataset.recoveredRunId=message.runId;pending.dataset.runId=message.runId;
      globalThis.WorkspaceMessageTargets?.mount(pending,message);
      $("conversation").append(pending);mountRequestRecord(pending);article=pending;
    }else{
      // Recovery can interleave live fragments and completed messages. Those
      // fragments share the live eviction rules and must retain their order.
      article=afterMessage?renderMessage(message):mountMessage(message);
    }
    if(message.requestId)renderedQueuedRequests.add(message.requestId);
    if(afterMessage){afterMessage(index);return;}
    // A saved transcript starts with an empty view. Track its size as it is
    // mounted and only rescan during the loop if eviction becomes necessary.
    characters+=Number(article.dataset.messageSize||0);
    if(index>=CONVERSATION_MESSAGE_LIMIT||characters>CONVERSATION_TEXT_LIMIT)boundConversation(article,false);
  });
  if(!afterMessage&&article)boundConversation(article);
  syncRequestRecords();
}
function renderStreamBody(body,text,previousLength=0,force=false){
  const apply=next=>{
    const textNode=body.firstChild;
    if(!globalThis.WorkspaceRichContent?.streamChart?.(body,next,previousLength)){
      if(textNode?.nodeType===3&&body.childNodes.length===1&&textNode.length===previousLength)textNode.appendData(next.slice(previousLength));
      else body.textContent=next;
    }
  };
  if(!globalThis.WorkspaceStream?.deferSelected?.(body,text,apply,force))apply(text);
}
function finishInterruptedBody(body,text){
  const options={sessionId:active?.id,workspace:active?.workspace};
  const apply=next=>{
    // A chart fence may have arrived while this body was selected, before the
    // rich renderer saw it. Reconcile that latest text before finishing charts.
    renderStreamBody(body,next,0,true);
    globalThis.WorkspaceRichContent?.finishChartStream?.(body,next,options);
  };
  if(!globalThis.WorkspaceStream?.deferSelected?.(body,text,apply))apply(text);
}
function applyDelta(data){
  const recordReading=requestReadingAnchor();
  const sk=streamKey(data);let article=streaming.get(sk);
  if(!article){article=renderMessage({role:"assistant",text:"",runId:data.runId,createdAt:data.createdAt});article.classList.add("streaming");article.dataset.streamText="";streaming.set(sk,article);}
  if(data.runId)article.dataset.runId=data.runId;
  const old=article.dataset.streamText||"",incoming=String(data.text||""),available=Math.max(0,MESSAGE_TEXT_LIMIT-old.length);
  const addition=article.dataset.streamTruncated==="true"?"":incoming.slice(0,available);
  if(addition)article.dataset.streamText=old+addition;
  if(data.uiTruncated||incoming.length>available)article.dataset.streamTruncated="true";
  article.dataset.messageSize=String(article.dataset.streamText.length);
  // Streaming text stays plain until the final message. Append to its existing
  // text node instead of replacing a growing response on every small fragment.
  renderStreamBody(article.querySelector(".message-body"),article.dataset.streamText,old.length);
  messageTruncation(article,article.dataset.streamTruncated==="true");
  // Delta events do not mutate active.messages; its bounds are enforced when
  // complete messages arrive. Keep visible streaming bounds on every fragment.
  boundConversation(article,false);restoreRequestReadingAnchor(recordReading);
}
function renderDelta(data){if(globalThis.WorkspaceStream)WorkspaceStream.enqueue(data,applyDelta);else applyDelta(data);}
function renderConnection(info){
  refreshCommandReference();
  updateRestartControls();
  const connected=info && info.connected!==false;
  const names=list=>(Array.isArray(list)?list:[]).map(x=>typeof x==="string"?x:x?.name||x?.id||"이름 미제공").join(", ");
  $("settings-runtime").textContent=boot.runtime?`실행 위치: ${boot.runtime.entry}\n설정 위치: ${boot.runtime.configRoot}`:"실행 위치를 아직 확인하지 않았어요.";
  $("settings-status").textContent=boot.demo?"화면 체험 연결 · 실제 AI 호출 없음":boot.error?"기존 Claude 연결 확인이 필요해요":connected?"이 업무의 Claude 연결이 확인됐어요":info?.idleReleased?"연결 대기 · 요청하면 같은 대화로 자동 연결해요":info?"이전 연결이 종료됐어요. 다음 요청에서 다시 연결합니다":"실행 파일 확인 완료 · 실제 응답은 업무를 시작한 뒤 확인합니다";
  $("connection-badge").textContent=boot.demo?"화면 체험":boot.error?"연결 확인 필요":connected?(isGeneralChat()?"대화 연결됨":"업무 연결됨"):info?.idleReleased?"연결 대기":info?(isGeneralChat()?"대화 연결 종료":"업무 연결 종료"):"Claude 실행 준비됨";
  $("connection-badge").title=boot.demo?"실제 Claude를 호출하지 않는 체험 화면입니다.":boot.error?"설정에서 Claude 실행 환경을 확인해 주세요.":connected?"선택한 업무의 Claude 연결이 활성화되어 있습니다.":info?"다음 요청을 보내면 이 업무에 다시 연결합니다.":"Claude 실행 파일을 확인했습니다. 업무를 시작하거나 ‘스킬과 기능’에서 업무 폴더를 선택하면 해당 업무에 연결합니다.";
  $("diagnostics").textContent=info?`현재 모델: ${info.model||"미제공"}\n사용 가능한 스킬: ${names(info.skills)||"CLI 목록 미제공"}\n연결된 기능(MCP): ${(info.mcp||[]).map(x=>`${x.name}: ${x.status}`).join(", ")||"CLI 목록 미제공"}\n플러그인: ${names(info.plugins)||"CLI 목록 미제공"}`:"업무를 시작하면 현재 모델과 연결된 기능(MCP)을 표시해요.";renderConnectionOptions();updateModelControls();updatePermissionControls();globalThis.WorkspaceInlineControls?.render();globalThis.WorkspaceSessionImport?.render();updateRestartControls();
}
function connectionLocked(){return !active||stopBlocked()||busyStates.has(active.state)||sending||!!choiceSubmission||modelChanging||permissionChanging||active.connection?.permissionModeChangePending===true||effortChanging||connectionPreparing||connectionRestarting()||appClosed;}
function permissionConnectionLocked(){
  return !active||stopBlocked()||sending||!!choiceSubmission||modelChanging||permissionChanging||active.connection?.permissionModeChangePending===true||effortChanging||connectionPreparing||connectionRestarting()||appClosed||quitting||!!pendingConfirmation||!!globalThis.WorkspaceUpgrade?.isLocked()
    ||(busyStates.has(active.state)&&(active.connection?.connected!==true||active.connection?.capabilities?.setPermissionModeWhileRunning!==true));
}
function controlRestoreState(){const value=active?.connection?.controlRestore;return value?.status==="needs_input"&&value.canSend===false?value:null;}
function controlRestoreIssues(){const issues=controlRestoreState()?.issues;return (Array.isArray(issues)?issues:[]).filter(issue=>issue&&["model","effort","permissionMode"].includes(issue.control));}
function hasControlRestoreIssue(control){return controlRestoreIssues().some(issue=>issue.control===control);}
function modelOptions(){return (Array.isArray(active?.connection?.availableModels)?active.connection.availableModels:[]).slice(0,100).map(item=>typeof item==="string"?{value:item,displayName:item}:item).filter(item=>item&&typeof item.value==="string"&&item.value);}
function permissionOptions(){const rows=(Array.isArray(active?.connection?.availablePermissionModes)?active.connection.availablePermissionModes:[]).filter(item=>item&&["manual","default","plan","acceptEdits","auto","bypassPermissions"].includes(item.value)&&(item.value!=="bypassPermissions"||active.connection.bypassPermissions?.available===true));return rows.filter(item=>item.value!=="manual"||!rows.some(row=>row.value==="default"));}
function permissionOptionValue(mode,rows=permissionOptions()){if(mode==="manual"||mode==="default")return rows.find(row=>row.value==="default")?.value||rows.find(row=>row.value==="manual")?.value||mode;return mode;}
function permissionNotice(){return [active?.permissionDefaultNotice,active?.permissionPreferenceNotice].filter(value=>typeof value==="string"&&value).join(" ");}
function applyPermissionNotices(session){if(!active||!session)return;for(const name of ["permissionDefaultNotice","permissionPreferenceNotice"])if(name in session)active[name]=String(session[name]||"");}
function effortOptions(){return (Array.isArray(active?.connection?.availableEfforts)?active.connection.availableEfforts:[]).filter(item=>item&&["low","medium","high","xhigh","max"].includes(item.value));}
function renderConnectionOptions(){
  if(!$("model-select")||!$("permission-mode-select"))return;
  const model=$("model-select"),previousModel=model.value;model.replaceChildren();const custom=el("option","직접 입력");custom.value="";model.append(custom);
  const seen=new Set();for(const item of modelOptions()){if(seen.has(item.value))continue;seen.add(item.value);const option=el("option",item.displayName||item.value);option.value=item.value;model.append(option);}model.value=seen.has(previousModel)?previousModel:"";
  globalThis.WorkspaceAppearance?.enhanceSelect?.(model);
  $("model-list-note").textContent=seen.size?"현재 연결이 제공한 모델 목록입니다. 사용할 모델 이름을 직접 입력할 수도 있어요.":"연결에서 모델 목록을 제공하지 않았어요. 연결에서 사용할 모델 이름을 직접 입력할 수 있어요.";
  const mode=$("permission-mode-select"),previousMode=mode.value;mode.replaceChildren();const inherit=el("option","기존 설정 사용");inherit.value="";mode.append(inherit);
  for(const item of permissionOptions()){const option=el("option",item.displayName||item.value);option.value=item.value;mode.append(option);}mode.value=permissionOptions().some(item=>item.value===previousMode)?previousMode:"";
  globalThis.WorkspaceAppearance?.enhanceSelect?.(mode);
}
function updateModelControls(){if(!$("model-apply"))return;const capable=!!active?.connection?.capabilities?.setModel,disabled=connectionLocked()||!capable;$("model-apply").disabled=disabled;$("model-reset").disabled=disabled||(!active?.modelOverride&&!hasControlRestoreIssue("model"));$("model-input").disabled=disabled;$("model-select").disabled=disabled;$("model-message").textContent=modelChanging?"모델 변경을 확인하고 있어요.":!active?"업무를 시작하면 이 대화에서 사용할 모델을 확인할 수 있어요.":!capable?"현재 연결에서 모델 변경을 확인하지 못했어요. 기존 모델을 그대로 사용합니다.":busyStates.has(active.state)?"진행 중인 요청이 끝나면 모델을 바꿀 수 있어요.":`현재: ${active.connection?.model||"기존 모델"} · 이 연결에만 적용하며 Claude 기본 설정은 바꾸지 않아요.`;}
function updatePermissionControls(){
  if(!$("permission-mode-select"))return;
  const info=active?.connection,capable=info?.capabilities?.setPermissionMode===true,locked=permissionConnectionLocked();
  $("permission-mode-select").disabled=$("permission-mode-apply").disabled=locked||!capable;
  $("permission-mode-reset").disabled=locked||(!info?.permissionModeOverride&&!hasControlRestoreIssue("permissionMode"))||info?.permissionModeResetAvailable===false||(busyStates.has(active?.state)&&info?.permissionModeResetRequiresReconnect===true);
  const current=permissionOptions().find(item=>item.value===permissionOptionValue(info?.permissionMode)),selected=permissionOptions().find(item=>item.value===$("permission-mode-select").value);
  $("permission-mode-detail").textContent=selected?.description||"기존 Claude 설정을 사용합니다. 개인 설정과 회사 정책은 변경하지 않아요.";
  $("permission-mode-message").textContent=permissionChanging||info?.permissionModeChangePending===true?"승인 모드 변경을 확인하고 있어요.":!active?"업무 연결 후 현재 승인 모드를 확인할 수 있어요.":busyStates.has(active.state)&&info?.capabilities?.setPermissionModeWhileRunning!==true?"진행 중인 요청이 끝나면 승인 모드를 바꿀 수 있어요.":!capable?"현재 연결은 승인 모드 변경을 제공하지 않아요. 기존 승인 흐름을 유지합니다.":`현재: ${current?.displayName||info?.permissionMode||"미확인"}${info?.permissionModeOverride?" · 이 연결에서 선택":" · 기존 설정 상속"}${info?.permissionModeSupport==="unverified"?" · 선택 시 CLI 적용 응답 확인":""}${busyStates.has(active.state)?" · 작업 중에도 변경할 수 있어요. 대기 중인 확인 요청은 직접 응답해 주세요.":""}`;
  if(permissionNotice())$("permission-mode-message").textContent+=` ${permissionNotice()}`;
  $("permission-mode-reset-note").textContent=info?.permissionModeResetRequiresReconnect?"기존 설정으로 돌아가면 이 연결을 닫고 다음 요청에서 기존 설정을 다시 불러옵니다.":"이 업무에 적용합니다. 같은 앱에서 다시 연결하면 선택을 이어갑니다.";
}
function applyConnectionState(value){
  if(!active)return;const state=value?.session?.connection||value?.connection||value;
  if(!state||typeof state!=="object")return;
  applyPermissionNotices(value?.session||value);
  active.connection=active.connection||{};
  for(const name of ["model","modelOverride","availableModels","effort","effortOverride","availableEfforts","effortSupport","effortSource","effortChangeRequiresReconnect","effortResetRequiresReconnect","effortResetAvailable","capabilities","permissionMode","permissionModeLabel","permissionModeSource","permissionModeCycle","permissionModeOverride","availablePermissionModes","permissionModeSupport","permissionModeResetRequiresReconnect","permissionModeResetAvailable","permissionModeChangePending","connected","controlRestore"])if(name in state)active.connection[name]=state[name];
  if("modelOverride" in state)active.modelOverride=state.modelOverride;else if("modelOverride" in value)active.modelOverride=value.modelOverride;
}
function renderRequestRecovery(){
  const box=$("request-recovery"),sid=active?.id,run=active?.lastRunId;
  const records=[...(active?.executions||[]),...(active?.toolActivity||[])];
  const interrupted=records.some(row=>row.runId===run&&row.state==="interrupted");
  const terminal=(active?.messages||[]).some(row=>row.runId===run&&["done","stopped","error"].includes(row.runTiming?.status))||active?.resultReceipt?.runId===run;
  const show=!!run&&active?.state==="idle"&&!terminal&&(active.pendingRunId===run||interrupted);
  box.hidden=!show||appClosed;
  if(box.hidden){box.replaceChildren();delete box.dataset.runId;return;}
  if(box.dataset.runId===`${sid}:${run}`)return;
  box.replaceChildren();box.dataset.runId=`${sid}:${run}`;
  const copy=el("div",null,"request-recovery-copy");
  copy.append(el("strong","이전 요청의 완료 기록을 확인하지 못했어요"),el("p","대화와 파일을 확인한 뒤 계속 요청해 주세요. 이전 요청은 자동으로 다시 보내지 않습니다."));
  const actions=el("div",null,"request-recovery-actions"),progress=el("button","이번 요청 기록 보기","text-button");progress.type="button";
  progress.onclick=()=>{if(active?.id===sid)globalThis.WorkspaceProgressView?.open(run);};actions.append(progress);
  if(!isGeneralChat()){const files=el("button","자료에서 파일 확인","text-button");files.type="button";files.onclick=()=>{if(active?.id===sid){setPanel("sources");globalThis.WorkspaceLayout?.openInspector();refreshFiles("");}};actions.append(files);}
  box.append(copy,actions);
}
function renderVerification(){
  if(isGeneralChat()){$("verification-status").hidden=true;return;}
  const value=active?.verification,labels={checking:"결과 확인 중", "needs-review":"결과 확인 필요",unverified:"결과 미확인"},box=$("verification-status");
  box.hidden=!value||!labels[value.state];box.replaceChildren();
  if(box.hidden)return;box.dataset.state=value.state;box.append(el("strong",labels[value.state]),el("span",value.message||"요청 종료와 결과 검증은 별도로 확인합니다."));
}
function renderWorkspaceChoice(){
  const choice=active?.choice,container=$("workspace-choice"),key=active&&choice?`${active.id}:${choice.id}`:"";
  if(!choice||choice.schemaVersion!==1||choice.kind!=="html-report-style"||choice.responseMode!=="next-user-message"||!Array.isArray(choice.options)||answeredChoices.has(key)){
    container.replaceChildren();container.hidden=true;choiceView=null;return;
  }
  container.hidden=false;
  if(choiceView?.key!==key){
    container.replaceChildren();const card=el("section",null,"request workspace-choice-card");card.dataset.choiceId=choice.id;
    card.append(el("span","CHOOSE YOUR STYLE","request-kicker"),el("h3",choice.question||"보고서 디자인을 선택해 주세요."));
    const grid=el("div",null,"workspace-choice-grid"),buttons=[];
    for(const option of choice.options){if(!option||typeof option.id!=="string")continue;const button=el("button",null,"workspace-choice-option");button.type="button";button.append(el("strong",option.label||option.id));if(option.description)button.append(el("span",option.description));button.onclick=()=>submitWorkspaceChoice({optionId:option.id},key);buttons.push(button);grid.append(button);}
    card.append(grid);let input=null,custom=null;
    if(choice.allowCustom===true){const label=el("label","다른 의견이나 요청","choice-custom-label");input=el("input");input.type="text";input.maxLength=2000;input.setAttribute("aria-label","보고서 디자인 직접 입력");input.placeholder="원하는 디자인을 직접 입력하세요";custom=el("button","직접 입력한 답변 보내기","quiet-button");custom.type="button";custom.onclick=()=>submitWorkspaceChoice({text:input.value.trim()},key);input.onkeydown=event=>{if(event.key==="Enter"){event.preventDefault();custom.onclick();}};const row=el("div",null,"choice-custom-row");row.append(input,custom);card.append(label,row);buttons.push(custom);}
    const note=el("p",null,"choice-state-note");note.setAttribute("role","status");card.append(note);container.append(card);choiceView={key,sessionId:active.id,choiceId:choice.id,card,buttons,input,note};
  }
  const pending=choiceSubmission?.key===key,ready=["idle","done"].includes(active.state)&&!sending&&!choiceSubmission&&!modelChanging&&!permissionChanging&&!effortChanging&&!connectionPreparing&&!connectionRestarting()&&!appClosed;
  for(const button of choiceView.buttons)button.disabled=!ready;if(choiceView.input)choiceView.input.disabled=!ready;
  choiceView.note.textContent=pending?"선택한 답변을 보내고 있어요.":ready?"선택한 내용은 이 업무의 다음 요청으로 전달합니다.":"현재 응답이 끝나면 선택할 수 있어요.";
}
async function submitWorkspaceChoice(answer,expectedKey){
  const view=choiceView;if(!view||view.key!==expectedKey||active?.id!==view.sessionId||active?.choice?.id!==view.choiceId||answeredChoices.has(view.key)||!["idle","done"].includes(active.state)||sending||choiceSubmission||modelChanging||permissionChanging||effortChanging||connectionPreparing||connectionRestarting()||appClosed)return;
  if("text" in answer&&!answer.text)return toast("답변을 입력하거나 위의 디자인을 선택해 주세요.");
  if(!active.trusted){chooseFolder(true);$("folder-form").dataset.afterTrust="choice";return toast("업무 폴더를 다시 확인한 뒤 디자인을 선택해 주세요.");}
  const sid=view.sessionId,ticket=selectionGeneration,operation=beginTaskOperation("choice",sid,view);setStatus(active.state);error("");
  // Reserve the message position without displaying an unacknowledged answer.
  const anchor=el("article",null,"message user");anchor.hidden=true;anchor.dataset.previousRunId=active.lastRunId||"";anchor.dataset.choiceId=view.choiceId;$("conversation").append(anchor);
  try{
    const response=await api("/api/choice",{id:sid,choiceId:view.choiceId,...answer});answeredChoices.add(view.key);
    if(active?.id===sid&&selectionGeneration===ticket){
      const message=[...(response.session?.messages||[])].reverse().find(item=>item.role==="user");
      if(message&&anchor.dataset.recoveredConfirmed!=="true"){anchor.hidden=false;globalThis.WorkspaceMessageTargets?.mount(anchor,message);anchor.append(el("div","나","message-label"));const body=el("div",null,"message-body");renderText(body,message.text);anchor.append(body);anchor.dataset.navPreview=String(message.text||"선택한 답변").slice(0,120).replace(/\s+/g," ").trim();globalThis.WorkspaceConversationNav?.refresh();}else anchor.remove();
      if(active.choice?.id===view.choiceId)active.choice=null;renderWorkspaceChoice();
    }
  }catch(e){anchor.remove();if(active?.id===sid&&selectionGeneration===ticket)error(e.message);}
  finally{endTaskOperation(operation);if(active?.id===sid){setStatus(active.state);renderAttachments();}}
}
function composerText(forDraft=false){
  const input=$("prompt").value;
  const text=globalThis.WorkspaceRowDrafts?.compose?.(input) ?? input;
  return globalThis.WorkspaceBookmarkReferences?.compose(text,forDraft) ?? text;
}
function writeComposerText(text){
  text=globalThis.WorkspaceBookmarkReferences?.restore(text) ?? text;
  $("prompt").value = globalThis.WorkspaceRowDrafts?.restore?.(text) ?? text;
}
function styleQuotedDraft(){const input=$("prompt");input.classList.toggle("with-row-citation",input.value.includes("〔표 인용 "));globalThis.WorkspaceRowDrafts?.syncNotice?.(input);}
function saveDraft(){
  styleQuotedDraft();
  const id=active?.id||homeDraftKey(),text=composerText(true);
  // An untouched placeholder during startup is not a request to clear the saved row.
  if(!text&&!attachments.length&&!drafts.has(id)&&globalThis.WorkspaceDraftPersistence?.isReady?.()===false)return;
  drafts.set(id,{text,attachments:[...attachments]});
}
function insertChatStarter(text){
  if(appClosed||!isGeneralChat()||active||globalThis.WorkspaceUpgrade?.isLocked())return false;
  const input=$("prompt"),previous=input.value,next=previous.trim()?`${previous}\n\n${text}`:text;
  if(!text||next.length>(input.maxLength>0?input.maxLength:32000)){toast("작성 중인 내용이 길어 예시를 추가하지 못했어요. 입력 내용은 그대로 유지됩니다.");return false;}
  // Starters prepare a draft only. Existing text and attachment copies remain intact.
  input.value=next;saveDraft();globalThis.WorkspaceDraftPersistence?.changed(homeDraftKey());
  input.focus({preventScroll:true});input.setSelectionRange?.(next.length,next.length);
  if(previous.trim())toast("작성 중인 내용 뒤에 예시를 추가했어요. 다듬은 뒤 보내 주세요.");
  return true;
}
function restoreDraft(id){const draft=drafts.get(id||homeDraftKey()), text=draft?.text||"";writeComposerText(text);styleQuotedDraft();attachments=[...(draft?.attachments||[])];renderAttachments();}
function pendingUserMessageIndex(next,pending,operation){
  if(!pending)return -1;
  const submitted=operation?.message;
  const confirmedRun=pending.dataset.recoveredRunId,text=submitted?.text??composerText().trim(),files=submitted?.files??attachments;
  const matches=message=>message.role==="user"&&message.text===text&&JSON.stringify(message.files||[])===JSON.stringify(files);
  // The original request may already be done and a queued follow-up running.
  // Keep the submission's immutable run boundary, even when the server trims
  // old history to 150 messages; array positions and lastRunId can both move.
  if(operation?.previousRunIds){
    const ownedRun=confirmedRun||next.messages.find(message=>message.runId&&!operation.previousRunIds.has(message.runId))?.runId;
    return ownedRun?next.messages.findIndex(message=>message.runId===ownedRun&&matches(message)):-1;
  }
  for(let index=next.messages.length-1;index>=0;index--){const message=next.messages[index];if(message.role!=="user")continue;
    const ownedRun=confirmedRun?message.runId===confirmedRun:message.runId&&message.runId===next.lastRunId&&message.runId!==pending.dataset.previousRunId;
    if(ownedRun&&matches(message))return index;
    if(!confirmedRun)break;
  }
  return -1;
}
function secondaryViewOpen(){return !!globalThis.WorkspaceCapabilities?.isOpen()||!!globalThis.WorkspaceExtensions?.isOpen?.();}
async function copyClaudeResumeCommand(){
  if(!active||appClosed||secondaryViewOpen())return;
  const owner=active.id,nativeId=active.sessionId;
  if(!nativeId){toast("Claude 세션이 아직 없어요. 첫 요청을 보낸 뒤 다시 확인해 주세요.");return;}
  if(typeof nativeId!=="string"||!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(nativeId)){
    toast("Claude 세션 ID를 확인하지 못했어요. 연결을 확인한 뒤 다시 시도해 주세요.");return;
  }
  try{
    if(!globalThis.navigator?.clipboard?.writeText)throw new Error("clipboard unavailable");
    await globalThis.navigator.clipboard.writeText(`claude --resume "${nativeId}"`);
    if(active?.id===owner&&!appClosed&&!secondaryViewOpen())toast("Claude 이어가기 명령을 복사했어요.");
  }catch(_){if(active?.id===owner&&!appClosed&&!secondaryViewOpen())toast("복사하지 못했어요. 클립보드 권한을 확인한 뒤 다시 시도해 주세요.");}
}
$('session-id-copy').onclick=copyClaudeResumeCommand;
function taskHeader(){
  globalThis.WorkspaceChatTools?.sync();
  globalThis.WorkspaceBookmarkReferences?.sync();
  reconcileSessionTitle(active);
  globalThis.WorkspaceResultReceipts?.changed();renderSessionSync();
  // Keep the task mounted for background events; only its view is suspended.
  const catalog=secondaryViewOpen();
  $("session-id-copy").hidden=!active||catalog;
  $("task-view").hidden=!active||catalog;
  globalThis.WorkspaceBackgroundReceipts?.changed();
  $("workspace-summary").hidden=catalog||isGeneralChat();
  $("open-workspace-folder").hidden=!active?.workspace||sessionKind(active)!=="work"||catalog;
  $("open-workspace-folder").disabled=!!boot.demo||appClosed;
  updateRestartControls();globalThis.WorkspaceSessionImport?.render();globalThis.WorkspaceProductivityActions?.update();$("chat-title").textContent=globalThis.WorkspaceExtensions?.isOpen?.()?globalThis.WorkspaceExtensions.title():globalThis.WorkspaceCapabilities?.isOpen()?"스킬과 기능":active?.title||(isGeneralChat()?"일반 대화":"업무 홈");$("chat-title").title=$("chat-title").textContent;$("task-title").hidden=$("task-pin").hidden=!active||catalog;$("task-pin").setAttribute("aria-pressed",String(!!active?.pinned));$("task-pin").setAttribute("aria-label",active?.pinned?"업무 고정 해제":"업무 고정");$("task-pin").title=$("task-pin").getAttribute("aria-label");$("workspace-summary").textContent=active?basename(active.workspace):"자료와 결과를 한곳에서 관리해요";$("workspace-summary").title=active?.workspace||"새 업무 공간 선택";$("folder-name").textContent=active?basename(active.workspace):"업무 공간";$("folder-name").title=$("folder-name").textContent;$("folder-path").textContent=active?.workspace||"시작할 때 새 공간을 만들거나 기존 폴더를 선택하세요.";$("home-button").setAttribute("aria-current",active||secondaryViewOpen()?"false":"page");document.querySelector(".app").classList.toggle("task-open",!!active);updateModeNavigation();}
function setPendingSelection(request){
  if(request)globalThis.WorkspaceChatTools?.close();
  pendingSelection=request;
  if(request)globalThis.WorkspaceProductivityActions?.closeContextPanel?.();
  else if(active?.contextPending)globalThis.WorkspaceProductivityActions?.update?.(false);
  globalThis.WorkspaceBackgroundReceipts?.changed();
  const status=$("selection-status"),item=request&&sessions.find(row=>row.id===request.id);
  status.textContent=request?(item?`‘${item.title}’ 여는 중…`:"대화를 여는 중…"):"";
  status.hidden=!request;
  $("task-view").setAttribute("aria-busy",String(!!request));
  for(const node of [$("task-view"),document.querySelector(".composer-wrap"),document.querySelector(".topbar-context"),$("source-panel"),$("results-panel"),$("result-explorer"),$("restart-connection"),$("workspace-button"),$("progress-open")])if(node)node.inert=!!request;
}
function cancelPendingSessionSelection(){
  const request=pendingSelection;if(!request)return;
  // A new-task dialog keeps the current task. Invalidate even an HTTP reply
  // that ignores abort, then resume the view suspended by selectSession.
  selectionGeneration++;request.controller.abort();setPendingSelection(null);renderSessions();
  resumeSessionView(request);
}
function resumeSessionView(request){
  if(!active||appClosed)return;
  resumeInspector(request.interruptedPanels);
  globalThis.WorkspaceResultReceipts?.resume(request.receiptView);
  pollController=new AbortController();poll(active.id,active.seq||0,pollController.signal);
}
async function selectSession(id,{keepDraft=false,canActivate=null}={}){
  if(appClosed)return false;
  if(hiddenSessionIds.has(id))throw new Error("목록에서 삭제한 항목입니다. 보관한 업무는 설정 > 보관한 업무에서 복원할 수 있어요.");
  if(hidingSessionIds.has(id))throw new Error("업무 목록을 정리하고 있습니다. 잠시 기다려 주세요.");
  globalThis.WorkspaceRecovery?.reset();
  if(!keepDraft)saveDraft();
  const ticket=++selectionGeneration,receiptView=pendingSelection?.receiptView||globalThis.WorkspaceResultReceipts?.reset();
  const interruptedPanels=pendingSelection?.interruptedPanels||new Set(fileRefreshRequests.keys());
  pendingSelection?.controller.abort();
  if(pollController)pollController.abort();
  const request={id,receiptView,interruptedPanels,controller:new AbortController()};
  closePreview();setPendingSelection(request);cancelFileRefreshes();renderSessions();
  let item;
  try{item=await api(`/api/session?id=${encodeURIComponent(id)}`,undefined,request.controller.signal);}catch(e){
    if(ticket!==selectionGeneration)return false;setPendingSelection(null);renderSessions();resumeSessionView(request);globalThis.WorkspaceRecovery?.selected();throw e;
  }
  if(pendingSelection===request)setPendingSelection(null);
  if(ticket!==selectionGeneration||appClosed)return false;
  if((canActivate&&!canActivate(item))||hiddenSessionIds.has(id)||hidingSessionIds.has(id)){renderSessions();resumeSessionView(request);return false;}
  const readingTop=active?.id===id?$("work-area").scrollTop:null;
  // Keep the current conversation, streaming buffers and controls intact
  // until the target is available. A removed inbox entry must not interrupt
  // the running task or erase the draft when its request fails.
  globalThis.WorkspaceCapabilities?.close();
  globalThis.WorkspaceExtensions?.close();
  globalThis.WorkspaceRichContent?.reset();globalThis.WorkspaceExecutionView?.reset();globalThis.WorkspaceRequestTiming?.reset();globalThis.WorkspaceToolActivity?.reset();globalThis.WorkspaceBackgroundTasks?.reset();
  globalThis.WorkspaceComposer?.contextChanged();globalThis.WorkspaceStream?.reset();globalThis.WorkspaceProductivityActions?.contextChanged();globalThis.WorkspaceWorkflow?.contextChanged();
  globalThis.WorkspaceDraftPersistence?.resume(id);
  resetInspector();
  streaming.clear();globalThis.WorkspaceBackgroundTasks?.reconcile(item);active=item;currentMode=sessionKind(item);syncTaskOperations();modeViews[currentMode].selected=item.id;persistMode();updateModeNavigation();applyStopState(item);globalThis.WorkspaceRichContent?.reset(id);globalThis.WorkspaceExecutionView?.reset(id);globalThis.WorkspaceRequestTiming?.reset(id);globalThis.WorkspaceToolActivity?.reset(id);globalThis.WorkspaceBackgroundTasks?.reset(id);globalThis.WorkspaceProgressView?.reset(id,item.progress,item.lastRunId);if(readingTop!==null)globalThis.WorkspaceStream?.pause();started=null;restoreConnectionError(item);
  const pendingSend=taskOperations.get(id)?.get("send"),acknowledged=pendingUserMessageIndex(item,pendingSend?.pending,pendingSend);
  restoreCompactRequest(item,pendingSend,acknowledged);
  if(pendingSend){pendingSend.viewOwner=item;pendingSend.messageIndex=item.messages.length;}
  globalThis.WorkspaceProgressView?.preserveReadingPositions?.();
  $("conversation").replaceChildren();$("requests").replaceChildren();renderedQueuedRequests.clear();
  restoreConversation(active,acknowledged,pendingSend?.pending);
  if(pendingSend?.pending&&acknowledged<0)$("conversation").append(pendingSend.pending);
  globalThis.WorkspaceExecutionView?.restore(active.executions,active.artifacts,active.observedChanges);globalThis.WorkspaceToolActivity?.restore(active.toolActivity,active.runActivity);globalThis.WorkspaceBackgroundTasks?.restore();globalThis.WorkspaceRequestTiming?.restore(active.messages);syncRequestRecords();(active.requests||[]).forEach(renderRequest);$("welcome").hidden=true;$("conversation").hidden=false;if(!active.handoff&&!active.messages.length&&!active.toolActivity?.length&&!pendingSend?.pending)$("conversation").append(el("p",isGeneralChat()?"대화가 준비됐어요. 질문하거나 자료를 첨부해 주세요.":"업무 공간이 준비됐어요. 자료를 선택하거나 바로 요청해 보세요.","conversation-empty"));
  if(readingTop!==null)$("work-area").scrollTop=readingTop;
  globalThis.WorkspaceResultReceipts?.viewReady();taskHeader();startSessionSyncProbe();markViewTransition("task-view");if(!keepDraft)restoreDraft(id);globalThis.WorkspaceDraftPersistence?.viewed?.(id);renderConnection(active.connection);setStatus(active.state);renderSessions();refreshInspector();globalThis.WorkspaceStream?.changed();globalThis.WorkspaceWorkflow?.refresh();revealRequest($("requests").children[0]);void globalThis.WorkspaceDesktop?.presence?.();pollController=new AbortController();poll(id,active.seq||0,pollController.signal);globalThis.WorkspaceRecovery?.selected();return true;
}
function showHome(clear=false){if(appClosed)return;globalThis.WorkspaceRecovery?.reset();if(pendingSelection){pendingSelection.controller.abort();setPendingSelection(null);}globalThis.WorkspaceRichContent?.reset();globalThis.WorkspaceExecutionView?.reset();globalThis.WorkspaceRequestTiming?.reset();globalThis.WorkspaceToolActivity?.reset();globalThis.WorkspaceBackgroundTasks?.reset();globalThis.WorkspaceProgressView?.reset();globalThis.WorkspaceCapabilities?.close();globalThis.WorkspaceExtensions?.close();globalThis.WorkspaceComposer?.contextChanged();globalThis.WorkspaceStream?.reset();globalThis.WorkspaceProductivityActions?.contextChanged();globalThis.WorkspaceWorkflow?.contextChanged();closePreview();saveDraft();selectionGeneration++;cancelFileRefreshes();if(pollController)pollController.abort();active=null;startSessionSyncProbe();syncTaskOperations();started=null;streaming.clear();if(clear)drafts.delete(homeDraftKey());restoreDraft(homeDraftKey());globalThis.WorkspaceDraftPersistence?.viewed?.(homeDraftKey());$("welcome").hidden=false;$("conversation").hidden=true;$("requests").replaceChildren();$("files").replaceChildren();$("file-count").textContent="0";$("results-list").replaceChildren();$("result-count").textContent="0";$("empty-results").hidden=false;taskHeader();restoreConnectionError(null);setStatus("idle");renderConnection(null);renderSessions();markViewTransition("welcome");void globalThis.WorkspaceDesktop?.presence?.();}
function restoreEventSnapshot(next,id){
  if(!next||next.id!==id||active?.id!==id||!Array.isArray(next.messages)||!Array.isArray(next.requests)||!Number.isSafeInteger(next.seq))throw new Error("대화 화면의 복원 정보를 확인하지 못했어요. 업무를 다시 선택해 주세요.");
  const area=$("work-area"),conversation=$("conversation"),top=area.scrollTop;
  const following=globalThis.WorkspaceStream?.isFollowing?.()??(area.scrollHeight-top-area.clientHeight<120);
  const oldMessages=[...conversation.children].filter(node=>node.classList.contains("message"));
  const areaTop=area.getBoundingClientRect?.().top??0;
  const anchor=oldMessages.find(node=>(node.getBoundingClientRect?.().bottom??-1)>areaTop);
  const anchorText=anchor?.querySelector(".message-body")?.textContent?.slice(0,160),anchorRun=anchor?.dataset.runId;
  const anchorOffset=anchor?.getBoundingClientRect?.().top-areaTop;
  // Keep pending POST callbacks attached to their original bubble. The same
  // snapshot may already contain that user message before its POST returns.
  const pending=oldMessages.filter(node=>node.classList.contains("pending")||node.hidden&&choiceSubmission);
  const pendingUser=pending.find(node=>node.classList.contains("pending"));
  const pendingSend=taskOperations.get(id)?.get("send");
  const acknowledged=pendingUser&&sending?pendingUserMessageIndex(next,pendingUser,pendingSend):-1;
  if(pendingSend){pendingSend.viewOwner=active;pendingSend.messageIndex=next.messages.length;}
  const pendingChoice=pending.find(node=>node.hidden&&node.dataset.choiceId);
  const latestUser=[...next.messages].reverse().find(message=>message.role==="user");
  if(pendingChoice&&latestUser?.runId&&latestUser.runId===next.lastRunId&&latestUser.runId!==pendingChoice.dataset.previousRunId&&next.choice?.id!==pendingChoice.dataset.choiceId)pendingChoice.dataset.recoveredConfirmed="true";
  globalThis.WorkspaceStream?.reset();if(!following)globalThis.WorkspaceStream?.pause();
  if(secondaryViewOpen())globalThis.WorkspaceStream?.suspend();
  globalThis.WorkspaceRichContent?.reset(id);globalThis.WorkspaceExecutionView?.reset(id);globalThis.WorkspaceRequestTiming?.reset(id);globalThis.WorkspaceToolActivity?.reset(id);globalThis.WorkspaceBackgroundTasks?.reset(id);
  globalThis.WorkspaceProgressView?.preserveReadingPositions?.();
  streaming.clear();globalThis.WorkspaceBackgroundTasks?.reconcile(next);Object.assign(active,next);applyStopState(next);conversation.replaceChildren();renderedQueuedRequests.clear();
  // The optional confirmation must come from this snapshot, never from
  // a property retained by Object.assign when a later reply omits it.
  restoreCompactRequest(active,pendingSend,acknowledged,next.contextCompacted===true);
  restoreConversation(next,acknowledged,pendingUser);
  for(const node of pending)if(node!==pendingUser||acknowledged<0)conversation.append(node);
  globalThis.WorkspaceExecutionView?.restore(active.executions,active.artifacts,active.observedChanges);globalThis.WorkspaceToolActivity?.restore(active.toolActivity,active.runActivity);globalThis.WorkspaceBackgroundTasks?.restore();globalThis.WorkspaceRequestTiming?.restore(active.messages);syncRequestRecords();
  // A surviving approval is the same form, including typed answers, scope,
  // in-flight submission and keyboard focus. Only expired cards are removed.
  const requestIds=new Set(next.requests.map(request=>request.id));
  for(const card of [...$("requests").children])if(!requestIds.has(card.dataset.requestId))card.remove();
  next.requests.forEach(renderRequest);
  globalThis.WorkspaceProgressView?.metadata(next.progress);renderConnection(next.connection);setStatus(next.state,next.statusLabel,next.lastRunId);
  if(next.displayError||next.state!=="error")restoreConnectionError(next);
  taskHeader();renderSessions();refreshInspector();globalThis.WorkspaceWorkflow?.refresh();globalThis.WorkspaceStream?.changed();
  if(!following){
    const replacement=[...conversation.children].find(node=>node.dataset.runId===anchorRun&&node.querySelector(".message-body")?.textContent?.slice(0,160)===anchorText);
    area.scrollTop=replacement&&Number.isFinite(anchorOffset)?area.scrollTop+replacement.getBoundingClientRect().top-areaTop-anchorOffset:top;
  }
  globalThis.WorkspaceResultReceipts?.viewReady();
}
async function poll(id,after,signal){
  const generation=selectionGeneration;
  const current=()=>!appClosed&&!signal.aborted&&active?.id===id&&selectionGeneration===generation;
  const now=()=>globalThis.performance?.now?.()??Date.now();
  let failures=0;
  while(current()){
    let receiving=true;
    try{
      const result=await api(`/api/events?id=${encodeURIComponent(id)}&cancelOnDisconnect=1&after=${after}`,undefined,signal);
      receiving=false;failures=0;
      if(!current())return;
      if(result.recovery){
        if(result.recovery.session?.seq!==result.seq)throw new Error("대화 화면의 복원 순서를 확인하지 못했어요. 업무를 다시 선택해 주세요.");
        restoreEventSnapshot(result.recovery.session,id);after=result.seq;active.seq=after;continue;
      }
      let sliceStart=now(),handled=0;
      for(const event of result.events){
        if(!current())return;
        // Another window may have refreshed this conversation while the poll
        // was in flight. Never replay events already included in that snapshot.
        if(event.seq<=active.seq){after=Math.max(after,active.seq);continue;}
        if(event.type==="history_synced"){
          const next=await api(`/api/session?id=${encodeURIComponent(id)}`,undefined,signal);
          if(!current())return;
          if(!Number.isSafeInteger(next.seq)||next.seq<event.seq)throw new Error("불러온 대화의 순서를 확인하지 못했어요. 업무를 다시 선택해 주세요.");
          if(next.seq>=(active.seq||0))restoreEventSnapshot(next,id);
          ++sessionSyncProbeGeneration;sessionSyncProbePending=null;sessionSyncAvailability=null;renderSessionSync();after=active.seq;continue;
        }
        handleEvent(event);after=event.seq;active.seq=after;
        // A slow machine may receive hundreds of tool/status records at once.
        // Preserve their order but give pointer, keyboard and paint tasks a turn
        // between small slices; a resolved Promise alone would not do that.
        if(++handled>=16||now()-sliceStart>=8){
          await new Promise(resolve=>setTimeout(resolve,0));
          if(!current())return;
          handled=0;sliceStart=now();
        }
      }
    }catch(e){
      if(e.name==="AbortError"||!current())return;
      const transient=receiving&&(e.transportFailure===true||(e.httpStatus>=500&&e.httpStatus<=599));
      if(transient&&failures<4){
        // Retry only this read, from its last delivered sequence. Never replay
        // a prompt, reconnect Claude, or retry auth/session/validation failures.
        const delay=250*(2**failures++);
        await new Promise(resolve=>{
          let timer;
          const finish=()=>{clearTimeout(timer);signal.removeEventListener?.('abort',finish);resolve();};
          timer=setTimeout(finish,delay);signal.addEventListener?.('abort',finish,{once:true});
          if(signal.aborted)finish();
        });
        continue;
      }
      error(e.message);return;
    }
  }
}
function handleEvent(event){
  if(event.type==="background_result")return;
  if(event.type==="context_usage"||event.type==="context_unavailable"){
    const d=event.data;
    if(!["idle","done"].includes(active?.state)||sessionKind(active)!=="work"||active.pendingRunId||
       !d?.sessionId||d.sessionId!==active.sessionId||!d.runId||d.runId!==active.lastRunId)return;
    // Only an explicitly pending turn can receive its first reading or a failed lookup.
    const pending=active.contextPending===true&&!hasContextUsage(active.contextUsage)&&!active.contextCompacted;
    if(event.type==="context_unavailable"){
      if(!pending)return;
    }else{
      if(!hasContextUsage(d.contextUsage))return;
      const expected=d.previousUsedTokens??d.contextUsage.usedTokens;
      if(!pending&&(!hasContextUsage(active.contextUsage)||active.contextUsage.usedTokens!==expected||
         active.contextUsage.windowTokens!==d.contextUsage.modelWindowTokens))return;
      active.contextUsage=d.contextUsage;
    }
    active.contextPending=false;
    globalThis.WorkspaceProductivityActions?.update();
    return;
  }
  if(event.type==="background_assistant"){
    const data=event.data||{};if(!active)return;
    const messageKey=data.messageId?JSON.stringify([data.connectionGeneration||"",data.runId||"",data.messageId,data.index||0]):null;
    if(messageKey&&[...$("conversation").children].some(node=>node.dataset.backgroundMessageKey===messageKey))return;
    const reading=requestReadingAnchor();
    const article=renderMessage({role:"assistant",...data,runId:data.runId||null,backgroundReply:true});
    if(messageKey)article.dataset.backgroundMessageKey=messageKey;
    syncRequestRecordLayout();globalThis.WorkspaceBackgroundTasks?.sync();restoreRequestReadingAnchor(reading);globalThis.WorkspaceStream?.changed();return;
  }
  if(event.type==="background_tasks"){
    const data=event.data||{};
    globalThis.WorkspaceBackgroundTasks?.applySession({...data,id:data.id||active?.id});
    globalThis.WorkspaceStream?.changed();return;
  }
  if(["commands_changed","conversation_reset"].includes(event.type)&&event.data?.sessionId!==active?.sessionId)return;
  const recordReading=requestReadingAnchor();
  const d=event.data,area=$("work-area"),nearBottom=!globalThis.WorkspaceStream&&area.scrollHeight-area.scrollTop-area.clientHeight<120,sid=active?.id;let newRequest=null;
  // Queued and scheduled turns bypass sendRequest(). Only retire a request
  // banner; stop failures and unrelated settings errors have their own owners.
  if(requestErrorOwner&&requestErrorOwner.id===sid){
    const started=event.type==="queued_user"||event.type==="status"&&["starting","running"].includes(d.state);
    if((started&&d.runId&&d.runId!==requestErrorOwner.runId)||event.type==="result")error("");
  }
  if(event.type==="conversation_reset"||(event.type==="result"&&d.contextCompacted===true)){
    active.contextNoticeShown=active.contextCriticalNoticeShown=false;
    globalThis.WorkspaceProductivityActions?.resetContextNotices?.();
  }
  if(event.type==="result"){
    active.contextCompacted=d.contextCompacted===true;
    active.contextAutoCompacted=active.contextCompacted&&d.contextAutoCompacted===true;
    active.contextUsage=hasContextUsage(d.contextUsage)?d.contextUsage:null;
    active.contextPending=d.contextPending===true&&!!d.sessionId&&!!d.lastRunId&&!active.contextUsage&&d.contextCompacted!==true;
    const compact=compactRequests.get(active);
    // A successful CLI turn may still contain "No messages to compact".
    // Only an observed boundary on this turn confirms actual compaction.
    if(compact?.runId&&d.lastRunId&&compact.runId!==d.lastRunId)compactRequests.delete(active);
    else if(compact&&!compact.resultLabel){
      compact.runId=d.lastRunId||active.lastRunId;
      compact.sessionId=d.sessionId||active.sessionId;
      compact.resultLabel=d.contextCompacted===true?compactDoneLabel:"압축 요청이 끝났어요. 압축 결과를 확인해 주세요.";
    }
  }
  else if(event.type==="connected" || event.type==="conversation_reset" || event.type==="model_changed" || event.type==="error" ||
          (event.type==="status" && ["starting","stopped","error"].includes(d.state))) {
    if(event.type==="error"||event.type==="conversation_reset"||(event.type==="status"&&d.state!=="starting"))
      compactRequests.delete(active);
    active.contextUsage=null;
    active.contextPending=false;
    if(event.type!=="connected"||active.sessionId!==d.sessionId)active.contextAutoCompacted=active.contextCompacted=false;
    if(event.type==="model_changed")globalThis.WorkspaceProductivityActions?.update();
  }
  if(Array.isArray(d.observedChanges)){
    active.observedChanges=d.observedChanges;if(Array.isArray(d.artifacts))active.artifacts=d.artifacts;
    globalThis.WorkspaceExecutionView?.syncResults?.(d.lastRunId||d.runId||active.lastRunId,active.artifacts||[],active.observedChanges);
  }
  if(event.type==="results_changed"){refreshResults();return;}
  if(event.type==="title_updated"){
    if(d?.id===sid && applySessionTitle(d,sessions.find(item=>item.id===sid)||active))renderSessions();
    return;
  }
  if(["status","queued_user","request","request_closed"].includes(event.type)){
    if(event.type==="queued_user"||(event.type==="status"&&d.state!=="done"))active.contextPending=false;
    const compact=compactRequests.get(active);
    if(event.type==="queued_user"||(compact&&d.runId&&(compact.resultLabel||(compact.runId&&compact.runId!==d.runId))))
      compactRequests.delete(active);
    else if(compact&&d.runId)compact.runId=d.runId;
    applyRunTiming(d);
  }
  if(["connected","connection_restart_finished","status","permission_mode_changed","control_restore_changed"].includes(event.type))applyPermissionNotices(d);
  if(["status","error","result"].includes(event.type)){
    // A result already on the wire cannot cancel an explicit stop intent.
    const staleTerminal=stopState()==="stopping"&&event.type!=="status"&&d.stopState==null;
    if(!staleTerminal){const changed=applyStopState(d)||(event.type==="status"&&d.state==="stopped"&&applyStopState({stopState:"stopped"}));if(changed&&!stopBlocked())renderConnection(active.connection);}
  }
  if(event.type==="connection_idle"){
    active.connection=d.connection||null;renderConnection(active.connection);globalThis.WorkspaceCapabilities?.contextChanged(true);return;
  }
  if(event.type==="connection_restart_finished"){
    active.connection=d.connection||null;if(d.connection&&"modelOverride" in d.connection)active.modelOverride=d.connection.modelOverride;
    renderConnection(active.connection);setStatus(d.state||active.state);globalThis.WorkspaceComposer?.connectionChanged();globalThis.WorkspaceCapabilities?.contextChanged(true);globalThis.WorkspaceWorkflow?.refresh();return;
  }
  if(event.type==="progress_changed"){active.progress=d.progress;globalThis.WorkspaceProgressView?.metadata(d.progress);globalThis.WorkspaceToolActivity?.detailsChanged?.(d.progress);globalThis.WorkspaceStream?.changed();return;}
  if(event.type==="run_activity"){globalThis.WorkspaceToolActivity?.runActivity(d);globalThis.WorkspaceStream?.changed();return;}
  if(event.type==="tool_activity"||event.type==="execution"||Array.isArray(d.toolActivity))globalThis.WorkspaceStream?.flush();
  if(Array.isArray(d.toolActivity))for(const record of d.toolActivity)globalThis.WorkspaceToolActivity?.render(record);
  if(event.type==="queued_user"&&!renderedQueuedRequests.has(d.requestId)){if(d.requestId)renderedQueuedRequests.add(d.requestId);const message={role:"user",text:d.text,files:d.files||[],requestId:d.requestId,runId:d.runId,entryId:d.entryId};active.messages=active.messages||[];active.messages.push(message);$("conversation").querySelector(".conversation-empty")?.remove();renderMessage(message);}
  if(["assistant","assistant_delta"].includes(event.type)){$("conversation").querySelector(".conversation-empty")?.remove();event.type==="assistant"?renderMessage({role:"assistant",...d}):renderDelta(d);}
  if(event.type==="status"){if(["stopped","error"].includes(d.state))globalThis.WorkspaceStream?.flush();if(d.state==="starting")active.verification=null;if(["stopped","error"].includes(d.state))active.choice=null;if(d.runId)active.lastRunId=d.runId;setStatus(d.state,d.label,d.runId);if(d.connection){active.connection=d.connection;if("modelOverride" in d.connection)active.modelOverride=d.connection.modelOverride;renderConnection(d.connection);}if(d.state==="stopped"){$("requests").replaceChildren();for(const node of streaming.values()){finishInterruptedBody(node.querySelector(".message-body"),node.dataset.streamText);node.classList.remove("streaming");node.append(el("small","중지 전까지 받은 내용","message-interrupted"));}streaming.clear();refreshInspector(true);}else if(d.state==="error")refreshInspector();}
  if(event.type==="connected"){
    globalThis.WorkspaceRecovery?.connectionChanged?.(active?.id);
    // A CLI initialized event is live even on older runtimes that omitted this
    // field. An explicit false still wins during connection cleanup.
    if(d.sessionId&&d.sessionId===active.sessionId&&sessionKind(active)==="work"&&["idle","done"].includes(active.state)&&
       !active.pendingRunId&&(!d.lastRunId||d.lastRunId===active.lastRunId)&&(!d.runId||d.runId===active.lastRunId)){
      active.contextUsage=hasContextUsage(d.contextUsage)?d.contextUsage:null;
      active.contextPending=d.contextPending===true&&!!active.lastRunId&&!active.contextUsage&&!active.contextCompacted;
    }
    active.connection={connected:true,...d};active.modelOverride=d.modelOverride||null;active.sessionId=d.sessionId;renderConnection(active.connection);globalThis.WorkspaceComposer?.connectionChanged();
    globalThis.WorkspaceProductivityActions?.update();
    const compact=compactRequests.get(active);
    if(compact?.resultLabel&&compact.sessionId!==active.sessionId){compactRequests.delete(active);setStatus(active.state);}
  }
  if(event.type==="commands_changed"&&active.connection&&d.sessionId===active.sessionId&&Array.isArray(d.slashCommands)){
    active.connection.slashCommands=d.slashCommands;
    active.connection.commandAliases=d.commandAliases||{};
    if(Array.isArray(d.terminalSlashCommands))active.connection.terminalSlashCommands=d.terminalSlashCommands;
    active.connection.reported={...active.connection.reported,commands:true};
    refreshCommandReference();
    globalThis.WorkspaceComposer?.connectionChanged();globalThis.WorkspaceCapabilities?.contextChanged(true);
  }
  if(event.type==="conversation_reset"){
    globalThis.WorkspaceChatTools?.forget?.(active.id);
    active.sessionId=null;if(active.connection)active.connection.sessionId=null;
    delete active.branch;delete active.handoff;
    globalThis.WorkspaceProductivityActions?.contextChanged();
  }
  if(["model_changed","permission_mode_changed","effort_changed","control_restore_changed"].includes(event.type)){applyConnectionState(d);renderConnection(active.connection);}
  if(event.type==="verification"){active.verification=d;renderVerification();}
  if(event.type==="choice"){if(!answeredChoices.has(`${active.id}:${d.id}`))active.choice=d;renderWorkspaceChoice();globalThis.WorkspaceToolActivity?.sync();}
  if(event.type==="choice_closed"){const id=d.id||d.choiceId;answeredChoices.add(`${active.id}:${id}`);if(active.choice?.id===id)active.choice=null;renderWorkspaceChoice();globalThis.WorkspaceToolActivity?.sync();}
  if(event.type==="request"){newRequest=renderRequest(d);setStatus(d.tool==="AskUserQuestion"?"question":"approval");}
  if(event.type==="request_closed"){for(const n of $("requests").children)if(n.dataset.requestId===d.id)n.remove();if(d.state)setStatus(d.state);else if(!$("requests").children.length&&busyStates.has(active?.state))setStatus("running");}
  if(event.type==="execution")globalThis.WorkspaceExecutionView?.render(d);
  if(event.type==="tool_activity"){ $("conversation").querySelector(".conversation-empty")?.remove();globalThis.WorkspaceToolActivity?.render(d); }
  if(event.type==="result"){if(d.lastRunId)active.lastRunId=d.lastRunId;if(d.branch)active.branch=d.branch;if(d.sessionId)active.sessionId=d.sessionId;active.verification=d.verification||(["needs-review","unverified"].includes(active.verification?.state)?active.verification:{state:"unverified",message:"요청은 끝났지만 결과 검증 상태는 확인하지 못했습니다."});setStatus(stopState()==="stopped"?"stopped":"done");refreshInspector(true);if(d.budgetWarning)toast(d.budgetWarning);refreshSessionMeta();}if(event.type==="artifacts")refreshResults(true);
  if(event.type==="error"){globalThis.WorkspaceStream?.flush();error(d.message,"request",d.code,d.diagnostic);active.choice=null;setStatus("error");if("resumeSessionId" in d)active.sessionId=d.resumeSessionId;$("requests").replaceChildren();for(const node of streaming.values()){finishInterruptedBody(node.querySelector(".message-body"),node.dataset.streamText);node.classList.remove("streaming");node.append(el("small","연결 중단 전까지 받은 내용","message-interrupted"));}streaming.clear();refreshInspector();}if(event.type==="notice")toast(d.message);
  if(d.runTiming)globalThis.WorkspaceRequestTiming?.render(d.runTiming);
  syncRequestRecordLayout();globalThis.WorkspaceRequestTiming?.sync();restoreRequestReadingAnchor(recordReading);
  if(Object.prototype.hasOwnProperty.call(d,"resultReceipt"))globalThis.WorkspaceResultReceipts?.completed(d.resultReceipt);
  else if(event.type==="assistant")globalThis.WorkspaceResultReceipts?.changed({content:true});
  if(["queue_changed","schedule_changed","dispatch_changed","result","status"].includes(event.type))globalThis.WorkspaceWorkflow?.refresh();
  // Text/progress chunks cannot change the catalog's folder or connection context.
  if(["connected","model_changed","error","status","request","request_closed","result"].includes(event.type))
    globalThis.WorkspaceCapabilities?.contextChanged(["connected","model_changed","error"].includes(event.type)||(event.type==="status"&&d.state==="stopped"));
  if(globalThis.WorkspaceStream){if(["assistant","queued_user","request","request_closed","result","choice","choice_closed","execution","tool_activity","verification","status","error"].includes(event.type))WorkspaceStream.changed();}
  else if(newRequest)revealRequest(newRequest);
  else if(!["request","tool_activity"].includes(event.type)&&nearBottom&&!$("requests").children.length&&!secondaryViewOpen())requestAnimationFrame(()=>{if(active?.id===sid&&!$("requests").children.length&&!secondaryViewOpen())area.scrollTop=area.scrollHeight;});
}
function revealRequest(card){
  if(!card)return;const sid=active?.id;
  requestAnimationFrame(()=>{if(active?.id===sid&&[...$("requests").children].includes(card)&&!secondaryViewOpen())card.scrollIntoView({block:"nearest",inline:"nearest"});});
}
function sessionMetadata(item){reconcileSessionTitle(item);globalThis.WorkspaceBackgroundTasks?.reconcile(item);const metadata={kind:sessionKind(item),runtimeProfile:item.runtimeProfile,stopState:item.stopState,cleanupRetryable:item.cleanupRetryable,connectionStopped:item.connectionStopped,id:item.id,title:item.title,...(item.titleRevision!==undefined?{titleRevision:item.titleRevision}:{}),workspace:item.workspace,connectionState:item.connection?.connected?"live":item.connection?"last-seen":item.connectionState||"unavailable",created:item.created,updated:item.updated,...(item.lastActivityAt!==undefined?{lastActivityAt:item.lastActivityAt}:{}),pinned:item.pinned,state:item.state,artifactCount:item.artifactCount??item.artifacts?.length??0,resultReceipt:item.resultReceipt||null,...(Array.isArray(item.backgroundTasks)?{backgroundTasks:item.backgroundTasks,agentTasks:item.agentTasks||[],backgroundTasksRevision:item.backgroundTasksRevision,backgroundTasksMetadataOnly:item.backgroundTasksMetadataOnly===true,backgroundUnread:item.backgroundUnread}:{})};return globalThis.WorkspaceResultReceipts?.mergeSession(metadata)||metadata;}
async function refreshSessionMeta(){if(!active)return;const id=active.id;try{const next=await api(`/api/session?id=${encodeURIComponent(id)}`);globalThis.WorkspaceBackgroundTasks?.applySession(next,{render:false});sessions=sessions.map(s=>s.id===id?sessionMetadata(next):s);if(active?.id===id){applyPermissionNotices(next);
      const operation=taskOperations.get(id)?.get("send"),index=pendingUserMessageIndex(next,operation?.pending,operation);
      if(index>=0){const message=next.messages[index];operation.pending.dataset.runId=message.runId;operation.pending.dataset.recoveredRunId=message.runId;operation.message.runId=message.runId;globalThis.WorkspaceMessageTargets?.mount(operation.pending,message);mountRequestRecord(operation.pending);}
      globalThis.WorkspaceRequestTiming?.restore(next.messages);
      active.updated=next.updated;if(next.lastActivityAt!==undefined)active.lastActivityAt=next.lastActivityAt;active.artifactCount=next.artifactCount;active.title=next.title;active.titleRevision=next.titleRevision;if(isGeneralChat()){const latest=[...(next.messages||[])].reverse().find(row=>row.role==="user"),article=[...$("conversation").querySelectorAll(".message.user")].at(-1);if(article&&latest)renderAttachmentReads(article,latest.attachmentReads);}globalThis.WorkspaceProgressView?.metadata(next.progress);taskHeader();}renderSessions();}catch(e){toast(e.message);}}
function approvalSummary(request){
  const input=request.input||{},tool=request.tool||"업무 도구",target=input.file_path||input.path||input.notebook_path;
  const known={Read:["자료를 읽습니다","선택한 자료의 내용을 확인하는 요청이에요."],Write:["파일에 내용을 저장합니다","같은 이름의 파일이 있으면 기존 내용이 바뀔 수 있어요."],Edit:["파일 내용을 수정합니다","아래 변경 전후와 대상 파일을 확인해 주세요."],MultiEdit:["파일의 여러 부분을 수정합니다","대상 파일과 상세 변경 내용을 확인해 주세요."],Glob:["파일을 찾습니다","조건에 맞는 파일 경로를 찾는 요청이에요."],Grep:["자료 안에서 내용을 찾습니다","검색 조건에 맞는 내용을 확인하는 요청이에요."]};
  const [title,description]=known[tool]||[tool==="Bash"?"업무 명령을 실행합니다":"연결된 도구를 사용합니다","파일 변경이나 외부 연결이 포함될 수 있어요. 제공된 설명과 실행 원문을 확인해 주세요."];
  const box=el("div",null,"approval-summary");box.append(el("strong",title),el("p",description));if(target){const row=el("div",null,"approval-target"),path=el("small",String(target));path.tabIndex=0;path.setAttribute("aria-label","대상 파일 전체 경로");row.append(el("span","대상 파일"),el("strong",basename(target)),path);box.append(row);}
  if(typeof input.command==="string"&&input.command){const command=el("div",null,"approval-command"),code=el("pre",input.command);code.tabIndex=0;code.setAttribute("aria-label","실행 명령 전체");command.append(el("span","실행 명령"),code);box.append(command);}
  const explanation=request.description||input.description;if(explanation){const description=el("p","도구가 제공한 설명: "+explanation,"approval-description");description.tabIndex=0;box.append(description);}
  if(typeof request.decisionReason==="string"&&request.decisionReason){const reason=el("div",null,"approval-reason"),copy=el("p",request.decisionReason);copy.tabIndex=0;reason.append(el("strong","확인이 필요한 이유"),copy);box.append(reason);}
  if(request.matchedAskRule&&typeof request.matchedAskRule==="object"){const rule=el("details",null,"approval-detail approval-ask-rule"),data=request.matchedAskRule,raw=el("pre",[data.source,data.toolName,data.ruleContent].filter(value=>typeof value==="string"&&value).join(" · "));raw.tabIndex=0;raw.setAttribute("aria-label","승인 규칙 전체");rule.append(el("summary","기존 승인 규칙에 따라 확인이 필요해요"),raw);box.append(rule);}
  if(tool==="Edit"&&typeof input.old_string==="string"&&typeof input.new_string==="string"){const diff=el("details",null,"approval-detail approval-change-detail"),changes=el("div",null,"approval-diff");diff.append(el("summary","변경 전후 확인"));for(const [label,value,cls]of [["변경 전",input.old_string,"change-before"],["변경 후",input.new_string,"change-after"]]){const block=el("section",null,cls);block.tabIndex=0;block.setAttribute("aria-label",label+" 전체");block.append(el("h4",label),el("pre",value));changes.append(block);}diff.append(changes);box.append(diff);}
  const details=el("details",null,"approval-detail approval-input-detail"),raw=el("pre",JSON.stringify(input,null,2));raw.tabIndex=0;raw.setAttribute("aria-label","도구 입력 원문 전체");details.append(el("summary","실행 원문과 세부 내용"),raw);box.append(details);return box;
}
function renderRequest(request){
  if([...$("requests").children].some(n=>n.dataset.requestId===request.id))return;const card=el("section",null,"request approval-request");card.dataset.requestId=request.id;const questions=request.tool==="AskUserQuestion"?request.input?.questions:null,header=el("div",null,"request-header"),body=el("div",null,"request-body"),selection=el("p",questions?"모든 질문에 답변해 주세요.":"이번만 허용","request-selection"),tool=el("span",questions?`${questions.length||1}개 질문`:request.tool||"업무 도구","request-kicker");tool.title=request.tool||"업무 도구";header.append(el("h3",questions?"어떻게 진행할까요?":"실행 전 확인"),tool);body.tabIndex=0;body.setAttribute("role","region");body.setAttribute("aria-label",questions?"질문과 답변 선택":"실행 내용과 승인 범위");card.append(header,body);const fields=[],permissionInputs=[];let pending=false;
  if(Array.isArray(questions)&&questions.length){for(const [i,q]of questions.entries()){const field=el("fieldset");field.append(el("legend",q.question));const inputs=[];for(const option of q.options||[]){const label=el("label",null,"option"),input=el("input");input.type=q.multiSelect?"checkbox":"radio";input.name=`${request.id}-${i}`;input.value=option.label;const copy=el("span",option.label);if(option.description)copy.append(el("small",option.description));label.append(input,copy);field.append(label);inputs.push(input);}const custom=el("input");custom.type="text";custom.placeholder="직접 답변 입력";custom.setAttribute("aria-label",q.question+" 직접 입력");field.append(custom);fields.push({q,inputs,custom});body.append(field);}}
  else {
    body.append(approvalSummary(request));const scopes=new Set(["session","localSettings","projectSettings","userSettings"]),choices=Array.isArray(request.permissionChoices)?request.permissionChoices.filter(choice=>choice&&typeof choice.id==="string"&&choice.id&&scopes.has(choice.destination)&&(choice.destination==="session"||typeof choice.description==="string"&&choice.description.trim())):[];
    if(choices.length){const scopesDetail=el("details",null,"approval-detail approval-scopes"),scopeSummary=el("summary","승인 범위: 이번만 허용"),field=el("fieldset",null,"permission-scope-options");field.append(el("legend","승인 범위 선택"));
      for(const choice of [{id:"",label:"이번만 허용",rules:[]},...choices]){const label=el("label",null,"option"),input=el("input"),name=choice.label||"이 연결에서 허용";input.type="radio";input.name=`permission-${request.id}`;input.value=choice.id;input.checked=!choice.id;permissionInputs.push(input);const copy=el("span",name);
        input.onchange=()=>{if(input.checked){selection.textContent=name;selection.title=name;scopeSummary.textContent="승인 범위: "+name;}};
        if(choice.id){copy.append(el("small",choice.description||"현재 Claude 연결에만 적용합니다. 새 연결에는 이어지지 않아요."));for(const rule of (Array.isArray(choice.rules)?choice.rules:[])){copy.append(el("code",`${rule.toolName||"도구"} · ${rule.ruleContent||"이 도구 전체"}`,"permission-rule"));}}else copy.append(el("small","이번 요청만 허용하고 승인 규칙은 저장하지 않습니다."));label.append(input,copy);field.append(label);}scopesDetail.append(scopeSummary,field);body.append(scopesDetail);
    }else selection.textContent="이번 요청에만 적용됩니다.";
  }
  const actions=el("div",null,"request-actions"),deny=el("button",questions?"답변하지 않기":"거절","quiet-button"),allow=el("button",questions?"답변하고 계속":"확인하고 승인","send-button");deny.type=allow.type="button";const sid=active.id;
  async function answer(yes){if(pending||pendingSelection||connectionRestarting()||active?.id!==sid||![...$("requests").children].includes(card)||appClosed)return;const answers={};if(yes&&questions){for(const field of fields){const values=field.inputs.filter(n=>n.checked).map(n=>n.value);if(field.custom.value.trim()){if(!field.q.multiSelect)values.length=0;values.push(field.custom.value.trim());}if(!values.length)return toast("각 질문의 답변을 선택하거나 입력해 주세요.");answers[field.q.question]=values.join(", ");}}const permissionChoiceId=yes&&!questions?permissionInputs.find(input=>input.checked)?.value:"";pending=true;pendingRequestAnswers.set(sid,(pendingRequestAnswers.get(sid)||0)+1);updateRestartControls();allow.disabled=deny.disabled=true;for(const input of permissionInputs)input.disabled=true;try{await api("/api/respond",{id:sid,requestId:request.id,allow:yes,answers,...(permissionChoiceId?{permissionChoiceId}:{})});}catch(e){if(active?.id===sid&&[...$("requests").children].includes(card)){error(e.message);pending=false;allow.disabled=deny.disabled=false;for(const input of permissionInputs)input.disabled=false;}}finally{const remaining=(pendingRequestAnswers.get(sid)||1)-1;if(remaining)pendingRequestAnswers.set(sid,remaining);else pendingRequestAnswers.delete(sid);updateRestartControls();}}
  deny.onclick=()=>answer(false);allow.onclick=()=>answer(true);actions.append(deny,allow);const footer=el("div",null,"request-footer");footer.append(selection,actions);card.append(footer);$("requests").append(card);return card;
}
function renderAttachments(){globalThis.WorkspaceComposer?.close();globalThis.WorkspaceAttachments?.renderNote();$("attachments").replaceChildren();for(const path of attachments){const chip=el("span",null,"attachment");chip.title=path;chip.append(el("span",basename(path)));if(globalThis.WorkspaceAttachments?.isCopy(path))chip.append(el("small","복사본","attachment-copy"));const remove=el("button","×");remove.type="button";remove.setAttribute("aria-label",basename(path)+" 첨부 취소");remove.disabled=sending||!!choiceSubmission;remove.onclick=()=>{if(sending||choiceSubmission)return;attachments=attachments.filter(p=>p!==path);globalThis.WorkspaceComposer?.removeFileReference(path);renderAttachments();saveDraft();};chip.append(remove);$("attachments").append(chip);}}
let inspectorSelection = null;
function userSelectedInspectorPanel() {
  return inspectorSelection?.generation === selectionGeneration && inspectorSelection.id === active?.id ? inspectorSelection.panel : null;
}
function rememberInspectorPanel(panel = $("results-tab").getAttribute("aria-selected") === "true" ? "results" : "sources") {
  if (active) inspectorSelection = {id:active.id, generation:selectionGeneration, panel};
}
function setPanel(panel, {user = false} = {}) {
  if (user) { globalThis.WorkspaceResultExplorer?.close(); rememberInspectorPanel(panel); }
  $("source-panel").hidden = panel !== "sources"; $("results-panel").hidden = panel !== "results";
  $("files-tab").setAttribute("aria-selected",String(panel === "sources"));
  $("results-tab").setAttribute("aria-selected",String(panel === "results"));
}
function updateFileRefreshButton(){
  const button=$("refresh-files"),busy=fileRefreshRequests.size>0;
  button.disabled=!active||appClosed||!!pendingSelection||busy;button.setAttribute("aria-busy",String(busy));
  button.title=busy?"자료와 결과를 새로고침하고 있어요":"자료와 결과 새로고침";
}
function cancelFileRefreshes(){for(const request of fileRefreshRequests.values())request.controller.abort();fileRefreshRequests.clear();updateFileRefreshButton();}
function resetInspector(){
  const files=$("files"),results=$("results-list");
  files.materialView=results.resultView=null;
  delete results.dataset.sessionId;delete results.dataset.runId;
  files.replaceChildren();results.replaceChildren();
  files.scrollTop=results.scrollTop=0;
  $("file-count").textContent=$("result-count").textContent="0";
  $("empty-results").hidden=true;
  inspectorSelection=null;
  materialLocation={id:null,generation:-1,directory:""};
}
function resumeInspector(interrupted){
  // Only the retained controls advance to the new selection. HTTP requests
  // keep their original generation and cannot publish a late snapshot.
  const files=$("files"),results=$("results-list");
  if(files.materialView?.id===active.id)files.materialView.generation=selectionGeneration;
  if(results.dataset.sessionId===active.id&&results.resultView)results.resultView.generation=selectionGeneration;
  if(materialLocation.id===active.id)materialLocation.generation=selectionGeneration;
  if(inspectorSelection?.id===active.id)inspectorSelection.generation=selectionGeneration;
  globalThis.WorkspaceExecutionView?.resume?.(active.id);
  updateFileRefreshButton();
  if(interrupted?.has("files"))refreshFiles();
  if(interrupted?.has("results"))refreshResults();
}
function inspectorNotice(kind,failed=false){
  const sources=kind==="files",list=sources?$("files"):$("results-list");
  if(sources?list.materialView:list.resultView)return;
  const subject=sources?"자료를":"결과를";
  const note=el("div",subject+(failed?" 불러오지 못했어요. ":" 불러오고 있어요…"),sources?"material-list-note":"result-observation");
  note.setAttribute("role","status");
  if(failed){
    const retry=el("button","다시 시도","text-button"),owner=active.id;
    retry.type="button";
    retry.onclick=()=>{if(list.firstChild===note&&active?.id===owner)return sources?refreshFiles():refreshResults();};
    note.append(retry);
  }
  if(!sources)$("empty-results").hidden=true;
  list.replaceChildren(note);
}
// One active request per panel; selection generations also cover A -> B -> A.
function beginFileRefresh(kind){
  if(!active||appClosed||pendingSelection)return null;
  inspectorNotice(kind);
  fileRefreshRequests.get(kind)?.controller.abort();
  const request={id:active.id,generation:selectionGeneration,controller:new AbortController()};
  fileRefreshRequests.set(kind,request);updateFileRefreshButton();return request;
}
function currentFileRefresh(kind,request){return !appClosed&&active?.id===request.id&&selectionGeneration===request.generation&&fileRefreshRequests.get(kind)===request&&!request.controller.signal.aborted;}
function finishFileRefresh(kind,request){if(fileRefreshRequests.get(kind)===request)fileRefreshRequests.delete(kind);updateFileRefreshButton();}
function refreshInspector(reveal=false){if(isGeneralChat())return Promise.resolve([]);return Promise.all([refreshFiles(),refreshResults(reveal)]);}
function emptyFileList(){
  const card=el("div",null,"empty-files file-list-empty"),heading=el("div",null,"file-list-empty-heading"),mark=el("span",null,"file-list-empty-icon");
  const icon=document.createElementNS?.("http://www.w3.org/2000/svg","svg")||el("svg"),use=document.createElementNS?.("http://www.w3.org/2000/svg","use")||el("use");
  icon.classList.add("icon");icon.setAttribute("aria-hidden","true");use.setAttribute("href","#i-folder");icon.append(use);mark.append(icon);
  heading.append(mark,el("strong","표시할 자료가 없어요"));card.append(heading,el("p","다른 위치의 파일은 ‘자료 추가’로 첨부하세요."));return card;
}
let materialLocation={id:null,generation:-1,directory:""};
function materialIcon(name){
  const icon=document.createElementNS?.("http://www.w3.org/2000/svg","svg")||el("svg"),use=document.createElementNS?.("http://www.w3.org/2000/svg","use")||el("use");
  icon.classList.add("icon");icon.setAttribute("aria-hidden","true");use.setAttribute("href","#i-"+name);icon.append(use);return icon;
}
async function refreshFiles(directory){
  if(isGeneralChat())return;
  const request=beginFileRefresh("files");if(!request)return;
  const {id,generation}=request;
  if(materialLocation.id!==id||materialLocation.generation!==generation)materialLocation={id,generation,directory:""};
  if(typeof directory==="string")materialLocation.directory=directory;
  const selected=materialLocation.directory;
  try{
    const result=await api(`/api/files?id=${encodeURIComponent(id)}${selected?"&directory="+encodeURIComponent(selected):""}`,undefined,request.controller.signal);
    if(!currentFileRefresh("files",request))return;
    const location=typeof result.directory==="string"?result.directory:selected;
    materialLocation.directory=location;
    const files=$("files"),next=[];
    if(files.materialView?.id!==id||files.materialView.generation!==generation||files.materialView.location!==location){
      files.materialView={id,generation,location,entries:new Map()};files.scrollTop=0;
    }
    const view=files.materialView,entries=new Map();
    const valid=()=>currentFileLocation(id,view.generation)&&files.materialView===view&&materialLocation.directory===location;
    $("file-count").textContent=result.files.length;
    if(location){
      if(!view.nav){
      const nav=el("div",null,"material-location"),back=el("button","← 상위 폴더","text-button"),home=el("button","업무 폴더","text-button"),label=el("span",location);
      back.type=home.type="button";back.setAttribute("aria-label","상위 폴더로 이동");back.title="한 단계 위 폴더로 이동";home.title="업무 폴더의 처음 위치로 이동";label.title=location;
      back.onclick=()=>{if(valid())return refreshFiles(location.split("/").slice(0,-1).join("/"));};
      home.onclick=()=>{if(valid())return refreshFiles("");};nav.append(back,home,label);view.nav=nav;
      }
      next.push(view.nav);
    }
    if(!result.files.length)next.push(view.empty ||= emptyFileList());
    for(const file of result.files){
      const key=file.kind+":"+file.path;
      if(view.entries.has(key)){const row=view.entries.get(key);entries.set(key,row);next.push(row);continue;}
      const folder=file.kind==="directory",button=el("button",null,"file"),ext=(file.name.split(".").pop()||"FILE").toUpperCase(),badge=el("span",folder?null:ext.slice(0,4),"file-extension");
      button.type="button";if(folder)badge.append(materialIcon("folder"));
      button.append(badge,el("span",file.name,"file-name"));button.title=file.path;
      globalThis.WorkspaceAttachments?.makeDraggable(button,file.path,id);
      button.onclick=()=>{if(!valid()||!button.isConnected)return;if(folder)return refreshFiles(file.relativePath);return preview(file.path,{opener:button}).catch(e=>{if(valid())error(e.message);});};
      if(folder){
        const row=el("div",null,"material-folder-row"),open=el("button",null,"icon-button material-open");
        open.type="button";open.append(materialIcon("arrow"));open.title=file.name+" 폴더 열기";open.setAttribute("aria-label",open.title);open.onclick=button.onclick;
        row.append(button,open);entries.set(key,row);next.push(row);
      }else {entries.set(key,button);next.push(button);}
    }
    if(result.limited||result.errors)next.push(view.note ||= el("p","목록 일부만 확인했어요. 필요한 자료는 @ 검색이나 자료 추가로 선택해 주세요.","material-list-note"));
    view.entries=entries;reconcileRows(files,next);
  }catch(e){
    if(e.name!=="AbortError"&&currentFileRefresh("files",request)){
      globalThis.WorkspaceRecovery?.failure(e,id);toast(e.message);
      if(selected){materialLocation.directory="";return refreshFiles("");}
      if($("files").materialView?.location){
        $("files").materialView=null;$("file-count").textContent="0";
      }
      inspectorNotice("files",true);
    }
  }finally{finishFileRefresh("files",request);}
}
function currentFileLocation(id,generation){return !appClosed&&active?.id===id&&selectionGeneration===generation;}
async function refreshResults(reveal=false){
  if(isGeneralChat())return;const request=beginFileRefresh("results");if(!request)return;const {id}=request;
  try{
    const result=await api(`/api/results?id=${encodeURIComponent(id)}`,undefined,request.controller.signal);if(!currentFileRefresh("results",request))return;
    active.artifacts=result.artifacts||[];active.observedChanges=result.observedChanges||[];
    if(globalThis.WorkspaceExecutionView?.syncResults)WorkspaceExecutionView.syncResults(result.lastRunId,result.artifacts,result.observedChanges);
    else globalThis.WorkspaceExecutionView?.results(result.lastRunId,result.artifacts);
    globalThis.WorkspaceRequestTiming?.sync(result.lastRunId);
    const list=$("results-list"),run=result.lastRunId||"";
    if(list.dataset.sessionId!==id||list.dataset.runId!==run||list.resultView?.generation!==request.generation){
      list.resultView={generation:request.generation,nodes:new Map()};list.replaceChildren();
    }
    list.dataset.sessionId=id;list.dataset.runId=run;
    const view=list.resultView, keep=new Set(), next=[];
    const current=()=>currentFileLocation(id,view.generation)&&list.resultView===view;
    function reuse(key,build){
      keep.add(key);
      if(!view.nodes.has(key))view.nodes.set(key,build());
      return view.nodes.get(key);
    }
    const matching=(result.artifacts||[]).filter(file=>file.runId===result.lastRunId&&file.attribution!=="observed"),items=globalThis.WorkspaceExecutionView?.orderFiles?.(matching)||matching;
    const observed=(result.observedChanges||[]).filter(file=>file.attribution==="observed");
    const primary=globalThis.WorkspaceExecutionView?.primaryFiles?.(items)||items.slice(0,6);
    $("result-count").textContent=items.length;$("empty-results").hidden=items.length>0||observed.length>0||!!result.observation?.limited||!!result.observation?.errors;
    function fileCard(file){
      const card=el("article",null,"result-card"),heading=el("div",null,"result-file-heading"),name=file.name||basename(file.path),extension=(name.match(/\.([a-z0-9]{1,8})$/i)?.[1]||"FILE").toUpperCase(),kind=el("span",extension,"result-file-type"),meta=el("div",null,"result-meta-row");
      const deleted=file.change==="deleted";
      const changeBadge=el("span",deleted?"삭제된 파일":file.change==="created"?"새로 확인한 파일":"변경된 파일","result-change file-change-badge");changeBadge.dataset.change=file.change;
      kind.setAttribute("aria-hidden","true");heading.append(kind,el("strong",name,"result-file-name"));meta.append(changeBadge,el("span",when(file.observedAt),"result-meta"));card.append(heading,meta);card.title=file.path;if(!deleted)globalThis.WorkspaceAttachments?.makeDraggable(card,file.path,id);
      const actions=el("div",null,"result-actions"),open=el("button","미리보기","quiet-button"),external=el("button","기본 앱에서 열기","text-button"),folder=el("button","폴더에서 보기","text-button"),follow=el("button","이 결과로 요청","text-button"),context=()=>({sessionId:id,path:file.path,generation:view.generation});
      const valid=()=>current()&&card.isConnected;
      open.onclick=()=>{if(valid())preview(file.path,{opener:open,changeRunId:file.runId}).catch(e=>{if(valid())error(e.message);});};external.onclick=()=>{if(valid())return openFileAction("open",context());};folder.onclick=()=>{if(valid())return openFileAction("reveal",context());};external.disabled=folder.disabled=!!boot.demo;external.hidden=!/\.(?:md|txt|csv|tsv|html?|pdf|pptx|docx|xlsx?|png|jpe?g|webp|zip)$/i.test(file.path);folder.hidden=false;
      follow.onclick=()=>{if(!valid())return;const added=globalThis.WorkspaceAttachments?.addPath(file.path,{id,generation:view.generation,kind:"work"});if(added==="added"||added==="duplicate")$("prompt").focus();if(added==="added")toast("요청할 자료에 추가했어요. 원하는 수정 내용을 입력하세요.");};
      if(!deleted)actions.append(open);
      if(["tool","confirmed"].includes(file.attribution)&&file.runId){
        const compare=el("button","변경 내용 보기","text-button");compare.type="button";
        compare.onclick=()=>{if(valid())return globalThis.WorkspaceProductivityActions?.openChanges({sessionId:id,runId:run,path:file.path,opener:compare});};
        actions.append(compare);
      }
      if(deleted)actions.append(folder);else actions.append(external,folder,follow);
      card.append(actions);if(deleted)card.append(el("p","삭제된 파일이에요. 저장된 변경 내용을 보거나 파일이 있던 위치를 탐색기에서 확인하세요.","external-file-note"));else if(/\.html?$/i.test(file.path))card.append(el("p","기본 앱에서 열면 원본의 스크립트와 외부 연결이 동작할 수 있어요.","external-file-note"));return card;
    }
    const cardFor=(file,place)=>reuse(place+JSON.stringify([file.path,file.change,file.attribution,file.observedAt]),()=>fileCard(file));
    if(items.length>primary.length)next.push(reuse("label",()=>el("p","먼저 확인할 파일","run-results-label")));
    for(const file of primary)next.push(cardFor(file,"primary:"));
    if(items.length>primary.length){
      const detail=reuse("more",()=>{const node=el("details",null,"run-results-more result-files-more");node.open=false;node.append(el("summary"),el("div",null,"results-list"));return node;});
      detail.children[0].textContent=`전체 변경 파일 ${items.length}개 보기`;
      detail.ontoggle=()=>{if(detail.open&&list.resultView===view)reconcileRows(detail.children[1],items.map(file=>cardFor(file,"all:")));};
      if(detail.open)detail.ontoggle();else reconcileRows(detail.children[1],[]);
      next.push(detail);
    }
    if(items.some(file=>!["tool","confirmed"].includes(file.attribution)))next.push(reuse("legacy",()=>el("p","이전 버전에서 폴더 전체를 비교한 기록이에요. 같은 폴더의 다른 업무에서 바꾼 파일도 있을 수 있어요.","result-observation")));
    if(observed.length&&globalThis.WorkspaceExecutionView?.observedCard){
      const section=WorkspaceExecutionView.observedCard(observed,{sessionId:id,previous:view.nodes.get("observed"),
        current});
      if(section){keep.add("observed");view.nodes.set("observed",section);next.push(section);}
    }
    if(result.observation?.limited||result.observation?.errors)next.push(reuse("limited",()=>{
      const note=el("div",null,"result-observation"),browse=el("button","자료에서 폴더 확인","text-button");
      browse.type="button";browse.onclick=()=>{if(current()){setPanel("sources");refreshFiles("");}};
      note.append(el("p","일부 하위 폴더나 파일은 확인하지 못했어요. 자료에서 폴더를 열어 확인할 수 있어요."),browse);return note;
    }));
    if(result.availability?.limited||result.availability?.errors)next.push(reuse("availability",()=>el("p","일부 파일의 현재 상태를 확인하지 못했어요. 잠시 후 새로고침해 주세요.","result-observation")));
    reconcileRows(list,next);
    for(const key of view.nodes.keys())if(!keep.has(key))view.nodes.delete(key);
    if(reveal&&items.length&&!userSelectedInspectorPanel()&&!globalThis.WorkspaceResultExplorer?.isOpen())setPanel("results");
  }catch(e){if(e.name!=="AbortError"&&currentFileRefresh("results",request)){inspectorNotice("results",true);toast(e.message);}}finally{finishFileRefresh("results",request);}
}
let previewRequest = null;
let htmlPreviewRender = null;
let projectPreview = null;
// Remember the explicit web choice only; never keep document/asset bodies here.
const htmlProjectChoices = new Map();
function htmlProjectKey(context) { return context.sessionId + "\n" + context.path; }
function rememberHtmlProjectChoice(mode) {
  if (!previewContext) return;
  const key = htmlProjectKey(previewContext);
  htmlProjectChoices.delete(key);
  if (mode === "web") htmlProjectChoices.set(key, true);
  while (htmlProjectChoices.size > 24) htmlProjectChoices.delete(htmlProjectChoices.keys().next().value);
}
function releaseProjectPreview(record = projectPreview) {
  if (!record) return;
  if (projectPreview === record) projectPreview = null;
  record.cancelled = true;
  if (record.frame) {
    record.frame.src = "about:blank";
    record.frame.remove();
    record.frame = null;
  }
  if (record.previewId && !record.released) {
    record.released = true;
    // A late open reply still owns a lease even after its UI has disappeared.
    // Let that reply arrive so it can be closed instead of abandoning its ID.
    void api("/api/project-preview/close", {id:record.context.sessionId,previewId:record.previewId}).catch(() => {});
  }
}
function clearPreview() {
  previewRequest?.abort(); previewRequest = null;
  releaseProjectPreview();
  globalThis.WorkspaceHtmlPreview?.close();
  previewGeneration++; previewContext = null; previewPath = null; previewData = null; htmlPreviewRender = null;
  $("preview-content").replaceChildren(); $("preview-modes").hidden = true;
  $("preview-changes").hidden = true; $("preview-changes").onclick = null;
  if ($("preview-dialog").open) $("preview-dialog").close();
}
function closePreview(){
  globalThis.WorkspaceResultExplorer?.close();
  clearPreview();
}
function isMarkdownPreview(data) {
  return data?.kind === "text" && (data.language === "markdown" || /\.(?:md|markdown)$/i.test(data.name));
}
function renderSourcePreview(content, data, language) {
  if (globalThis.WorkspaceRichContent) WorkspaceRichContent.code(content,data.text,language,{lineNumbers:true});
  else content.append(el("pre",data.text,"preview-source"));
}
function renderMarkdownPreview(source = true) {
  if (!previewContext || !currentFileLocation(previewContext.sessionId,previewContext.generation) ||
      !isMarkdownPreview(previewData)) return;
  const content = $("preview-content");
  content.replaceChildren(); content.scrollTop = 0;
  $("preview-screen").setAttribute("aria-pressed",String(source));
  $("preview-code").setAttribute("aria-pressed",String(!source));
  if (source) renderSourcePreview(content,previewData,"markdown");
  else {
    const doc = el("div",null,"message-body preview-text");
    renderText(doc,previewData.text);
    content.append(doc);
  }
  if (previewData.truncated) content.append(el("p","긴 파일의 앞부분만 표시합니다.","composer-note"));
}
async function renderProjectHtmlPreview(content, data, render) {
  const record = {context:{...previewContext},previewId:null,frame:null,cancelled:false,released:false};
  projectPreview = record;
  const current = () => projectPreview === record && !record.cancelled && htmlPreviewRender === render &&
    currentFileLocation(record.context.sessionId,record.context.generation);
  const loading = el("p","웹 화면을 불러오고 있어요.","composer-note");
  loading.setAttribute("role","status");content.append(loading);render.first=loading;
  try {
    const result = await api("/api/project-preview/open", {id:record.context.sessionId,path:record.context.path});
    if (typeof result?.id === "string") record.previewId = result.id;
    if (!current()) {releaseProjectPreview(record);return;}
    if (!record.previewId || !/^\/project-preview\/[A-Za-z0-9_-]{20,128}\//.test(String(result.url || "")))
      throw new Error("웹 미리보기 연결을 확인할 수 없어요.");
    const frame = el("iframe");record.frame=frame;
    frame.title=data.name + " 웹 미리보기";frame.className="html-preview html-project-preview";
    frame.setAttribute("sandbox","allow-scripts");frame.setAttribute("referrerpolicy","no-referrer");
    frame.setAttribute("allow","camera 'none'; microphone 'none'; geolocation 'none'; clipboard-read 'none'; clipboard-write 'none'");
    loading.textContent=result.message || "같은 프로젝트의 스타일, 이미지와 동작을 함께 확인합니다.";
    frame.src=result.url;content.append(frame);
  } catch (err) {
    if (!current()) return;
    releaseProjectPreview(record);
    const notice=el("div",null,"preview-static-notice");
    notice.setAttribute("role","status");
    notice.append(el("strong","웹 화면을 열 수 없어요."),el("p",err.message || "화면 또는 코드에서 파일을 확인하거나 기본 앱에서 열어 주세요."));
    const screen=el("button","화면으로 보기","text-button"),open=el("button","기본 앱에서 열기","text-button");
    screen.type=open.type="button";screen.onclick=()=>renderHtmlPreview("screen");
    open.onclick=()=>openFileAction("open",record.context);notice.append(screen,open);
    content.replaceChildren(notice);render.first=notice;render.mode="web-error";
  }
}
function renderHtmlPreview(mode="screen"){
  if(!previewContext||!currentFileLocation(previewContext.sessionId,previewContext.generation)||previewData?.kind!=="html")return;
  const data=previewData,code=mode==="code"&&typeof data.text==="string",content=$("preview-content");
  const web=mode==="web"&&!boot.demo&&data.webPreviewAvailable!==false;
  const displayMode=code?"code":web?"web":data.scriptOnly&&mode!=="static"?"notice":"screen";
  // Preserve the active document (and its scroll position) when its current
  // tab is selected again. Recreating srcdoc reparses the entire HTML file.
  if(htmlPreviewRender?.data===data&&htmlPreviewRender.mode===displayMode&&
      htmlPreviewRender.first&&htmlPreviewRender.first===content.firstChild)return;
  htmlPreviewRender=null;releaseProjectPreview();rememberHtmlProjectChoice(web?"web":"screen");
  globalThis.WorkspaceHtmlPreview?.close();content.replaceChildren();content.scrollTop=0;content.classList.toggle("html-preview-screen",!code);content.classList.toggle("html-preview-code",code);
  $("preview-screen").setAttribute("aria-pressed",String(!code&&!web));$("preview-web").setAttribute("aria-pressed",String(web));$("preview-code").setAttribute("aria-pressed",String(code));
  if(web){
    const render={data,mode:displayMode,first:null};htmlPreviewRender=render;
    void renderProjectHtmlPreview(content,data,render);return;
  }
  if(code){
    renderSourcePreview(content,data,"html");
    if(data.truncated)content.append(el("p","코드는 앞 100,000자까지 표시합니다. 전체 내용은 메모장에서 열어 확인하세요.","composer-note"));
  }else if(data.scriptOnly && mode!=="static"){
    const notice=el("div",null,"preview-static-notice");
    notice.append(el("strong","미리볼 본문을 찾지 못했어요."),
      el("p",data.webPreviewAvailable===false ? (data.webPreviewReason || "이 파일은 기본 앱에서 원본을 열어 확인해 주세요.") :
        "웹으로 보면 같은 프로젝트의 스타일, 이미지와 동작을 함께 확인할 수 있어요."));
    if(!boot.demo&&data.webPreviewAvailable!==false){const web=el("button","웹으로 보기","quiet-button");web.type="button";web.onclick=()=>renderHtmlPreview("web");notice.append(web);}
    const show=el("button","정적 화면 확인","text-button");show.type="button";show.onclick=()=>renderHtmlPreview("static");
    notice.append(show);content.append(notice);
  }else{
    const frame=el("iframe");frame.title=data.name;frame.className="html-preview";
    frame.setAttribute("sandbox","");frame.setAttribute("referrerpolicy","no-referrer");frame.srcdoc=data.html;
    content.append(el("p",data.message,"composer-note"));
    if(globalThis.WorkspaceHtmlPreview)WorkspaceHtmlPreview.mount(content,frame,data.html);else content.append(frame);
  }
  htmlPreviewRender={data,mode:displayMode,first:content.firstChild};
}
async function withResultFileAccess(request,{id,current,signal,opener=document.activeElement}){
  // Only explicit file actions opt into this flow. Background images and other
  // API readers must never prompt for, or silently acquire, file access.
  if(!current()||signal?.aborted)return null;
  try{return await request();}catch(error){
    const file=error.resultFile;
    if(error.code!=="external_result_confirmation_required"||!file||
        typeof file.token!=="string"||!file.token||typeof file.path!=="string"||!file.path)throw error;
    if(!current()||signal?.aborted)return null;
    const accepted=await confirmAction({title:"작업 폴더 밖의 결과 파일",confirmLabel:"이 파일 열기",returnFocus:opener,
      message:`${file.path}\n\n현재 선택한 업무에서 이 파일 하나만 열도록 허용합니다. 같은 폴더의 다른 파일이나 폴더까지 허용하지는 않습니다.`});
    if(!accepted||!current()||signal?.aborted)return null;
    await api("/api/result-file-access",{id,token:file.token},signal);
    if(!current()||signal?.aborted)return null;
    // A changed file or rejected grant must not cause another confirmation loop.
    return await request();
  }
}
async function openFileAction(action,context=previewContext){
  if(!context||appClosed||pendingSelection||active?.id!==context.sessionId||
      (context.generation!==undefined&&context.generation!==selectionGeneration))
    return toast("이 파일을 선택한 업무에서 다시 열어 주세요.");
  if(boot.demo)return;
  const generation=selectionGeneration,ticket=previewGeneration;
  const current=()=>currentFileLocation(context.sessionId,generation)&&!pendingSelection&&ticket===previewGeneration;
  try{await withResultFileAccess(()=>api("/api/open",{id:context.sessionId,path:context.path,action}),{id:context.sessionId,current});}
  catch(e){if(current())toast(e.message);}
}
function previewFileActions(path,{directory=false,unavailable=false}={}) {
  // Keep source files separate from documents: a default association may run code.
  const canOpen = /\.(?:md|txt|csv|tsv|html?|pdf|pptx|docx|xlsx?|png|jpe?g|webp|zip)$/i.test(path);
  const open = $("open-file");
  open.hidden = !!boot.demo || directory || (!canOpen && !unavailable);
  open.disabled = !canOpen;
  open.title = canOpen ? "" : "이 파일은 폴더에서 사용할 앱을 선택해 열어 주세요.";
  $("reveal-file").hidden = !!boot.demo || directory;
  $("open-text-file").hidden = unavailable || !!boot.demo || directory || !/\.(md|txt|csv|tsv|html?)$/i.test(path);
  $("external-html-note").hidden = unavailable || !/\.html?$/i.test(path);
}
function previewUnavailable(path) {
  previewPath = path;
  previewData = {kind:"unavailable",name:basename(path)};
  $("preview-modes").hidden = true;
  $("preview-changes").hidden = true; $("preview-changes").onclick = null;
  $("preview-dialog").dataset.previewKind = $("preview-body").dataset.previewKind = "unavailable";
  $("preview-title").textContent = $("preview-title").title = previewData.name;
  const card = el("section",null,"preview-unavailable"), mark = el("span",null,"preview-unavailable-icon");
  const copy = el("div",null,"preview-unavailable-copy");
  card.setAttribute("role","status"); mark.setAttribute("aria-hidden","true"); mark.append(materialIcon("doc"));
  const canOpen = /\.(?:md|txt|csv|tsv|html?|pdf|pptx|docx|xlsx?|png|jpe?g|webp|zip)$/i.test(path);
  copy.append(el("strong","미리보기를 열 수 없어요."),el("p",canOpen ?
    "기본 앱에서 열거나 폴더에서 파일을 확인해 주세요." : "폴더에서 파일을 확인하고, 사용할 앱을 선택해 열어 주세요."));
  card.append(mark,copy); $("preview-content").replaceChildren(card);
  previewFileActions(path,{unavailable:true});
}
function recordedFileChange(path, runId) {
  const windows = /^[a-z]:[\\/]/i.test(active?.workspace || "");
  const normalize = value => {
    const normalized = String(value || "").replaceAll("\\","/");
    return windows ? normalized.toLowerCase() : normalized;
  };
  return [...(active?.artifacts || [])].reverse().find(file => ["tool","confirmed"].includes(file.attribution) && file.runId &&
    (!runId || file.runId === runId) && normalize(file.path) === normalize(path));
}
async function preview(path, {view, opener = document.activeElement, referenceReview, changeRunId} = {}) {
  if (!active || appClosed || pendingSelection) return;
  closePreview();
  const id = active.id, generation = selectionGeneration, ticket = previewGeneration;
  const current = () => currentFileLocation(id, generation) && !pendingSelection && ticket === previewGeneration;
  const content = $("preview-content"), body = $("preview-body"), dialog = $("preview-dialog");
  const explorer = globalThis.WorkspaceResultExplorer;
  const useExplorer = !!explorer && !isGeneralChat();
  const controller = new AbortController();
  previewRequest = controller;
  previewContext = {sessionId:id, generation, path, docked:useExplorer};
  $("preview-modes").hidden = true;
  for (const action of ["open-file","reveal-file","open-text-file","external-html-note","preview-changes"]) $(action).hidden = true;
  dialog.classList.remove("html-preview-dialog"); body.classList.remove("is-html");
  content.classList.remove("html-preview-screen","html-preview-code");
  if (useExplorer) {
    const normalized = String(path).replaceAll("\\","/");
    const root = String(active.workspace || "").replaceAll("\\","/").replace(/\/+$/,"") + "/";
    const inTask = normalized.toLowerCase().startsWith(root.toLowerCase());
    const location = inTask ? normalized.slice(root.length).split("/").slice(0,-1).join("/") : normalized.split("/").slice(-2,-1).join("");
    explorer.openCustom({title:basename(path), location, node:body, opener, onClose:() => {
      dialog.append(body);
      if (ticket === previewGeneration) clearPreview();
    }});
    content.append(el("p","파일을 불러오고 있어요.","composer-note"));
  }
  let data;
  try {
    data = await withResultFileAccess(
      () => api(`/api/preview?id=${encodeURIComponent(id)}&path=${encodeURIComponent(path)}`, undefined, controller.signal),
      {id,current,signal:controller.signal,opener});
    if(data===null){if(current())closePreview();return;}
  } catch (err) {
    if (!current() || controller.signal.aborted) return;
    previewUnavailable(path);
    if (!useExplorer) showDialog("preview-dialog");
    return;
  } finally {
    if (previewRequest === controller) previewRequest = null;
  }
  if (!current()) return;
  previewPath = path; previewData = data;
  dialog.classList.toggle("html-preview-dialog",data.kind === "html");
  body.classList.toggle("is-html",data.kind === "html");
  dialog.dataset.previewKind = body.dataset.previewKind = data.kind;
  $("preview-title").textContent = $("preview-title").title = data.name;
  content.replaceChildren(); content.scrollTop = 0;
  const markdown = isMarkdownPreview(data);
  $("preview-modes").hidden = (!markdown && data.kind !== "html") || typeof data.text !== "string";
  $("preview-web").hidden = data.kind !== "html" || !!boot.demo;
  $("preview-web").disabled = data.webPreviewAvailable === false;
  $("preview-web").title = data.webPreviewAvailable === false ? (data.webPreviewReason || "이 파일은 기본 앱에서 열어 확인해 주세요.") : "같은 프로젝트의 스타일, 이미지와 동작을 함께 보기";
  $("preview-modes").setAttribute("aria-label",markdown ? "Markdown 보기 방식" : "HTML 보기 방식");
  $("preview-screen").textContent = markdown ? "원문" : "화면";
  $("preview-code").textContent = markdown ? "문서" : "코드";
  if (data.kind === "image") {
    const img = el("img");
    img.onerror = () => { if (current() && previewData === data) previewUnavailable(path); };
    img.src = data.data; img.alt = data.name; content.append(img);
  } else if (data.kind === "html") renderHtmlPreview(htmlProjectChoices.has(htmlProjectKey(previewContext))?"web":"screen");
  else if (data.kind === "table" && globalThis.WorkspaceRichContent) {
    let repairStatus;
    if (referenceReview && useExplorer) {
      const details = el("details",null,"row-repair-original");
      const oldValues=el("div");if(!WorkspaceRowDrafts.renderSent(oldValues,referenceReview.old)) oldValues.textContent=referenceReview.old;details.append(el("summary","교체할 기존 인용"),oldValues);
      repairStatus = el("p",referenceReview.legacy ? "기존 행 인용을 교체할 행의 셀을 누르세요." : "최신 표에서 교체할 범위를 선택해 주세요.","row-repair-status");
      repairStatus.setAttribute("role","status");
      content.append(details,repairStatus);
    }
    if (explorer && useExplorer) explorer.showTable(content, data, {view, sessionId:id, path, reviewingReference:!!referenceReview, legacyRowReview:referenceReview?.legacy, current, addRow:globalThis.WorkspaceRowDrafts && (async row => {
      if (!current()) return;
      const added = referenceReview ? await WorkspaceRowDrafts.replace(referenceReview,row,repairStatus) :
        await WorkspaceRowDrafts.add({sessionId:id,path,name:data.name,...row});
      if (added && row.isCurrent()) {
        if (referenceReview || $("explorer-dialog").open) {
          const closeOverlay = $("explorer-dialog").open && globalThis.WorkspaceLayout?.snapshot?.().inspectorOverlay;
          closePreview();
          if (closeOverlay) WorkspaceLayout.closeInspector({focus:false});
        }
        (referenceReview?.input || $("prompt")).focus();
        if (referenceReview) toast("선택한 범위의 최신 값으로 교체했어요.");
      }
    })});
    else WorkspaceRichContent.table(content,{...data,totalRows:data.rowCount,caption:data.name});
  } else if (markdown) renderMarkdownPreview();
  else if (data.kind === "code") {
    renderSourcePreview(content,data,data.language);
    if (data.truncated) content.append(el("p","긴 파일의 앞부분만 표시합니다.","composer-note"));
  } else if (data.kind === "text") {
    const text = el("div",null,"message-body preview-text"); renderText(text,data.text); content.append(text);
  } else content.append(el("p",data.message));
  previewFileActions(path,{directory:!!data.directory});
  const change = !isGeneralChat() && recordedFileChange(path,changeRunId);
  if (change && globalThis.WorkspaceProductivityActions?.openChanges) {
    const button = $("preview-changes");
    button.hidden = false;
    button.onclick = () => {
      if (!current() || !button.isConnected) return;
      const popup = explorer?.isPopup?.() === true;
      return WorkspaceProductivityActions.openChanges({sessionId:id,runId:change.runId,path,opener:button,popup});
    };
  }
  if (!useExplorer) showDialog("preview-dialog");
}
function folderScope(){
  const resume=$("folder-form").dataset.resume==="yes",managed=!resume&&$("folder-mode-new").checked;
  const path=managed?managedRootChoice||boot.managedWorkspaceRoot||"":$("folder-input").value.trim();
  return JSON.stringify([resume,managed,path,resume?active?.id:null,resume?active?.workspace:null]);
}
function clearFolderTrust(){trustedFolderScope=null;$("trust").checked=false;}
function folderLocationChanged(){if(trustedFolderScope!==folderScope())clearFolderTrust();}
function folderMode(){const managed=$("folder-mode-new").checked;$("folder-existing-fields").hidden=managed;$("folder-new-fields").hidden=!managed;$("folder-input").required=!managed;$("new-workspace-location").textContent=managedRootChoice||boot.managedWorkspaceRoot||boot.workspaceLocationError||"저장 위치를 선택해 주세요.";$("managed-location-note").textContent="이 위치 아래에 이번 업무 전용 폴더를 만듭니다. 기존 업무는 이동하지 않아요.";}
function chooseFolder(resume=false,{fresh=false}={}){if(appClosed)return;if(resume&&globalThis.WorkspaceRecovery?.needsRecovery()){void WorkspaceRecovery.open();return;}if(isGeneralChat())return ensureChatSession();folderContext={id:active?.id||null,generation:selectionGeneration,fresh};$("import-open").hidden=resume;$("folder-title").textContent=resume?"이전 업무 폴더에서 이어갈까요?":"새 업무를 시작해 볼까요?";$("folder-description").textContent=resume?"기존 대화와 폴더를 그대로 사용합니다. 이 폴더의 Claude 설정·후크·MCP 실행을 확인해 주세요.":"업무를 시작할 폴더를 고르세요.";$("folder-dialog").setAttribute("aria-label",resume?"기존 업무 폴더 확인":"새 업무 시작");$("confirm-folder-label").textContent=resume?"확인하고 이어가기":"업무 시작";folderChoiceGeneration++;$("confirm-folder").disabled=false;$("confirm-folder").setAttribute("aria-busy","false");managedRootChoice=null;$("folder-input").value=(!fresh&&active?.workspace)||boot.defaultWorkspace||"";clearFolderTrust();$("folder-form").dataset.resume=resume?"yes":"no";$("folder-form").dataset.afterTrust=resume&&globalThis.WorkspaceRecovery?.awaitingTrust()?"recovery":"";$("folder-input").readOnly=resume;$("browse-folder").disabled=resume;$("choose-managed").disabled=resume;$("folder-mode-new").disabled=$("folder-mode-existing").disabled=resume;$("folder-mode-new").checked=!resume;$("folder-mode-existing").checked=resume;$("task-name").value=resume?active.title:"";$("task-name").disabled=resume;folderMode();showDialog("folder-dialog");globalThis.WorkspaceInputRecovery?.watch();}
async function submit({steer=false}={}){
  if(pendingSelection || (steer && (isGeneralChat() || !busyStates.has(active?.state))))return;
  if(contextCompacting()||(active&&taskOperations.get(active.id)?.has("session-sync")))return;
  if(sending||choiceSubmission||modelChanging||permissionChanging||active?.connection?.permissionModeChangePending===true||effortChanging||connectionPreparing||globalThis.WorkspaceConnectionRestart?.isCurrent()||globalThis.WorkspaceAttachments?.isUploading()||globalThis.WorkspaceWorkflow?.isSubmitting()||appClosed)return;
  if(globalThis.WorkspaceStop?.blocked()){saveDraft();toast(stopState()==="failed"?"중지 상태를 정리한 뒤 다시 보내 주세요. 작성한 요청은 유지됩니다.":"현재 작업의 중지가 끝난 뒤 다시 보내 주세요. 작성한 요청은 유지됩니다.");return;}
  if(!composerText().trim())return $("prompt").focus();
  if(globalThis.WorkspaceChatTools?.handle($("prompt").value))return;
  if(globalThis.WorkspaceBookmarkReferences?.canSend()===false)return;
  if(!isGeneralChat()&&/^\/(?:skills?|plugin|mcp)(?:\s|$)/i.test($("prompt").value.trim())){
    if(globalThis.WorkspaceCustomizations)await WorkspaceCustomizations.handleCommand($("prompt").value);
    else toast("설정 화면을 불러오지 못했어요. 작성한 명령은 유지됩니다.");
    return;
  }
  if(!isGeneralChat()&&/^\/(?:model|effort|permissions|allowed-tools)(?:\s|$)/iu.test($("prompt").value.trim())){
    if(globalThis.WorkspaceInlineControls)await WorkspaceInlineControls.handleCommand($("prompt").value);
    else toast("Effort 선택 화면을 불러오지 못했어요. 앱을 다시 열어 주세요. 요청은 전송하지 않았습니다.");
    return;
  }
  if(busyStates.has(active?.state)){if(isGeneralChat()){saveDraft();toast("답변이 끝난 뒤 보내 주세요. 작성한 내용은 유지됩니다.");return;}if(globalThis.WorkspaceWorkflow)return WorkspaceWorkflow.send(steer?"steer":"enqueue");return;}
  if(!active){if(isGeneralChat()){try{if(!await ensureChatSession())return;}catch(e){error(e.message);return;}}else return chooseFolder();}if(!isGeneralChat()&&!active.trusted)return chooseFolder(true);
  if(controlRestoreState()){
    saveDraft();
    if(globalThis.WorkspaceInlineControls)await WorkspaceInlineControls.recover();
    else toast("전송 전에 모델·Effort·승인 모드 선택을 확인해 주세요. 작성한 요청은 유지됩니다.");
    return;
  }
  if(!isGeneralChat()&&globalThis.WorkspaceComposer?.beforeSubmit()===false)return;
  const draftText=composerText(true);
  return sendRequest(composerText().trim(),[...attachments],draftText);
}
// Only live session views retain a compact indicator. A full snapshot can
// rebuild an in-flight command without keeping a separate task history.
const compactRequests=new WeakMap();
const compactDoneLabel="대화 압축을 마쳤어요";
function contextCompacting(){
  const request=active&&compactRequests.get(active);
  return !!request&&!request.resultLabel&&!appClosed&&["idle","done","starting","running"].includes(active.state);
}
function isCompactCommand(message){
  return message?.role==="user"&&!message.files?.length&&/^\/compact(?:\s|$)/u.test(message.text);
}
function restoreCompactRequest(item,send,acknowledged,confirmed=item.contextCompacted===true){
  // POST can be acknowledged while metadata refresh still owns the send
  // operation. A newer snapshot already contains the authoritative run.
  if(acknowledged<0&&send?.compact&&(!item.lastRunId||send.previousRunIds.has(item.lastRunId))){
    compactRequests.set(item,send.compact);return;
  }
  compactRequests.delete(item);
  if(isGeneralChat()||!item.lastRunId)return;
  const completed=(item.state==="done"||item.state==="idle")&&!item.pendingRunId&&confirmed&&item.sessionId&&
    (!item.connection?.sessionId||item.connection.sessionId===item.sessionId);
  if(!completed&&!["starting","running"].includes(item.state))return;
  const command=item.messages?.find(message=>message.role==="user"&&message.runId===item.lastRunId);
  if(isCompactCommand(command))compactRequests.set(item,completed
    ? {runId:item.lastRunId,sessionId:item.sessionId,resultLabel:compactDoneLabel}
    : {runId:item.lastRunId});
}
function hasContextUsage(sample){
  return Number.isSafeInteger(sample?.usedTokens)&&sample.usedTokens>0&&
    Number.isSafeInteger(sample.windowTokens)&&sample.windowTokens>=sample.usedTokens;
}
function canRunContextCommand(){
  return !!active?.sessionId&&sessionKind(active)==="work"&&!isGeneralChat()&&
    !secondaryViewOpen()&&!boot.demo&&!boot.error&&active.trusted===true&&active.branch?.status!=="pending"&&
    (active.state==="done"||(active.state==="idle"&&!active.pendingRunId))&&!active.choice&&!$("requests").children.length&&
    !pendingSelection&&!pendingConfirmation&&!quitting&&!connectionLocked()&&!controlRestoreState()&&
    !contextCompacting()&&!taskOperations.has(active.id)&&!hidingSessionIds.has(active.id)&&
    !attachmentPicking&&!globalThis.WorkspaceAttachments?.isUploading()&&!globalThis.WorkspaceWorkflow?.isSubmitting()&&
    !globalThis.WorkspaceUpgrade?.isLocked()&&!globalThis.WorkspaceProductivityActions?.isContinuing?.(active.id);
}
function canRequestContextUsage(){
  return !!(active?.lastRunId||active?.messages?.length)&&!active.pendingRunId&&!hasContextUsage(active.contextUsage)&&
    canRunContextCommand()&&!globalThis.WorkspaceChatTools?.blockedCommand?.("/context");
}
function requestContextUsage(){
  if(!canRequestContextUsage()||document.querySelector("dialog[open]"))return false;
  return sendRequest("/context",[],null);
}
function canCompactContext(){
  return hasContextUsage(active?.contextUsage)&&canRunContextCommand()&&!globalThis.WorkspaceChatTools?.blockedCommand?.("/compact");
}
function compactContext(){
  if(!canCompactContext())return false;
  return sendRequest("/compact",[],null);
}
async function sendRequest(text,files,draftText){
  const owner=active,sid=active.id,ticket=selectionGeneration,stopRevision=globalThis.WorkspaceStop?.revision(active.id)||0;
  const operation=beginTaskOperation("send",sid),isSentDraft=draft=>!!draft&&draft.text===draftText&&JSON.stringify(draft.attachments||[])===JSON.stringify(files);
  const message={role:"user",text,files};
  if(!isGeneralChat()&&isCompactCommand(message)){
    operation.compact={};
    compactRequests.set(owner,operation.compact);
  }else compactRequests.delete(owner);
  setStatus(active.state);renderAttachments();error("");
  $("conversation").querySelector(".conversation-empty")?.remove();
  const pending=renderMessage({role:"user",text,files,pending:true});pending.classList.add("pending");pending.dataset.previousRunId=active.lastRunId||"";pending.querySelector(".message-label").textContent="전송 중";globalThis.WorkspaceStream?.jump();
  Object.assign(operation,{pending,message,viewOwner:owner,messageIndex:owner.messages?.length||0,
    previousRunIds:new Set([owner.lastRunId,...(owner.messages||[]).map(message=>message.runId)].filter(Boolean))});
  try{
    const submitted=await api("/api/send",{id:sid,text,attachments:files,trusted:active.trusted});
    if(submitted?.entryId){operation.message.entryId=submitted.entryId;globalThis.WorkspaceMessageTargets?.mount(pending,operation.message);}
    const messageOwner=operation.viewOwner;messageOwner.messages=messageOwner.messages||[];
    if(pending.dataset.recoveredConfirmed!=="true")messageOwner.messages.splice(operation.messageIndex,0,operation.message);
    pending.classList.remove("pending");pending.querySelector(".message-label").textContent="나";if(active?.id===sid&&globalThis.WorkspaceRichContent&&files.length){pending.querySelector(".message-files")?.remove();WorkspaceRichContent.files(pending,files,{sessionId:sid,workspace:active.workspace});}
    // Toolbar commands have no submitted draft, even if the user has
    // typed the same command. Do not consume their files or shortcut stash.
    if(draftText!==null){
      if(isSentDraft(drafts.get(sid)))drafts.delete(sid);
      if(active?.id===sid&&isSentDraft({text:composerText(true),attachments})){
        writeComposerText("");attachments=[];renderAttachments();globalThis.WorkspaceInputKeys?.reset();
      }
      globalThis.WorkspaceShortcuts?.afterSend(sid);
    }
    if(active?.id===sid)await refreshSessionMeta();
    // Keep the existing event cursor and streamed text. Re-selecting here could
    // discard partial messages received before the POST acknowledgement.
  }catch(e){
    if(operation.compact&&!operation.compact.runId&&!operation.compact.resultLabel&&
       pending.dataset.recoveredConfirmed!=="true"&&compactRequests.get(operation.viewOwner)===operation.compact)
      compactRequests.delete(operation.viewOwner);
    if(pending.dataset.recoveredConfirmed==="true"){pending.classList.remove("pending");pending.querySelector(".message-label").textContent="나";}else pending.remove();
    if(globalThis.WorkspaceStop?.handleFailure(e,sid,stopRevision)){
      if(active?.id===sid&&selectionGeneration===ticket&&!appClosed)saveDraft();
    }else if(e.code==="control_restore_required"&&globalThis.WorkspaceInlineControls){
      if(active?.id===sid&&selectionGeneration===ticket&&!appClosed){
        if(e.connection)applyConnectionState(e.connection);
        saveDraft();WorkspaceInlineControls.restoreFailure(e.message);renderConnection(active.connection);
      }
    }else if(active?.id===sid&&selectionGeneration===ticket&&!appClosed){
      if (globalThis.WorkspaceRowDrafts?.showStale?.(e,sid)) saveDraft();
      else if(e.code==="connection_replacement_cancelled")toast(e.message);else error(e.message,"request",e.code,e.diagnostic);
    }
  }finally{endTaskOperation(operation);if(active?.id===sid){setStatus(active.state);renderAttachments();}}
}
$("composer").onsubmit=e=>{e.preventDefault();submit();};$("prompt").onkeydown=e=>{
  if(e.defaultPrevented||e.isComposing||e.keyCode===229||
     globalThis.WorkspaceShortcuts?.priority(e)||globalThis.WorkspaceComposer?.keydown(e)||
     globalThis.WorkspaceInlineControls?.keydown(e)||globalThis.WorkspaceShortcuts?.keydown(e)){
    globalThis.WorkspaceInputKeys?.cancelUp?.();return;
  }
  if(globalThis.WorkspaceInputKeys?.keydown(e))return;
  if(e.key==="Enter"&&!e.ctrlKey&&!e.metaKey&&!e.altKey&&!e.shiftKey){e.preventDefault();if(!e.repeat)return submit();}
};
$("folder-form").onsubmit=async e=>{
  if(e.submitter?.value!=="ok")return;
  e.preventDefault();
  const form=$("folder-form"),dialog=$("folder-dialog"),button=e.submitter;
  const origin=folderContext;
  if(!dialog.open||appClosed||!origin||origin.id!==(active?.id||null)||origin.generation!==selectionGeneration)return;
  if(!$("trust").checked||button.disabled)return;
  if(trustedFolderScope!==folderScope()){
    clearFolderTrust();toast("업무 위치가 바뀌었어요. 폴더를 다시 확인하고 신뢰를 선택해 주세요.");$("trust").focus();return;
  }
  const resume=form.dataset.resume==="yes",afterTrust=form.dataset.afterTrust,label=$("confirm-folder-label").textContent;
  const trustContext={id:active?.id,generation:selectionGeneration,folderGeneration:folderChoiceGeneration};
  const sameDialog=()=>trustContext.folderGeneration===folderChoiceGeneration&&dialog.open&&!appClosed;
  button.disabled=true;button.setAttribute("aria-busy","true");$("confirm-folder-label").textContent=resume?"폴더 확인 중…":"업무 생성 중…";
  try{
    if(resume){
      await api("/api/trust",{id:trustContext.id,trusted:true});
      if(!sameDialog()||active?.id!==trustContext.id||selectionGeneration!==trustContext.generation)return;
      active.trusted=true;
    }else{
      const draft=origin.fresh?{text:"",attachments:[]}:{text:composerText(),attachments:[...attachments]},managed=$("folder-mode-new").checked;
      if(managed&&!managedRootChoice&&!boot.managedWorkspaceRoot)throw Error("새 업무를 저장할 위치를 먼저 선택해 주세요.");
      const item=await api("/api/create",{workspace:managed?undefined:$("folder-input").value,managed,managedRoot:managed?managedRootChoice||undefined:undefined,title:$("task-name").value.trim()||undefined,trusted:true});
      sessions.unshift(item);drafts.set(item.id,draft);renderSessions();
      if(!sameDialog()||selectionGeneration!==trustContext.generation)return;
      $("confirm-folder-label").textContent="업무 여는 중…";
      try{if(!await selectSession(item.id,{canActivate:sameDialog})||!sameDialog())return;}
      catch(e){
        if(sameDialog()&&(active?.id||null)===origin.id&&selectionGeneration===trustContext.generation+1){
          dialog.close();toast("업무는 만들어졌지만 열지 못했어요. 목록에서 다시 선택해 주세요. "+e.message);
        }
        throw e;
      }
      if(!origin.id)drafts.delete("home");
    }
    dialog.close();
    if(afterTrust==="choice"){renderWorkspaceChoice();toast("폴더 확인을 마쳤어요. 원하는 디자인을 선택해 주세요.");}
    else if(afterTrust==="commands")await globalThis.WorkspaceComposer?.prepareConnection();
    else if(afterTrust==="schedule")globalThis.WorkspaceWorkflow?.openEditor("schedule");
    else if(afterTrust==="workflow")await globalThis.WorkspaceWorkflow?.resumeAfterTrust(trustContext);
    else if(afterTrust==="controls")await globalThis.WorkspaceInlineControls?.resumeAfterTrust();
    else if(afterTrust==="recovery"){globalThis.WorkspaceRecovery?.selected();toast("폴더 신뢰를 확인했어요. 작성한 요청을 직접 보내 주세요.");}
    else if($("prompt").value.trim())await submit();
  }catch(e){if(sameDialog()){toast(e.message);if(e.code==="workspace_missing"){dialog.close();globalThis.WorkspaceRecovery?.failure(e,trustContext.id);}}}
  finally{if(trustContext.folderGeneration===folderChoiceGeneration){button.disabled=false;button.setAttribute("aria-busy","false");$("confirm-folder-label").textContent=label;}}
};
$("trust").onchange=()=>{trustedFolderScope=$("trust").checked?folderScope():null;};
$("folder-input").oninput=folderLocationChanged;
$("folder-mode-new").onchange=$("folder-mode-existing").onchange=()=>{folderLocationChanged();folderMode();};
async function browseWorkspace(managed){const button=$(managed?"choose-managed":"browse-folder"),label=button.textContent,ticket=folderChoiceGeneration;button.disabled=true;button.textContent="선택 창 열림…";try{const initial=managed?managedRootChoice||boot.defaultWorkspace:$("folder-input").value||boot.defaultWorkspace;const options={kind:"folder",initialDirectory:initial||undefined};const d=await (globalThis.WorkspacePathPicker?WorkspacePathPicker.open(options):api("/api/pick",options));if(ticket!==folderChoiceGeneration||!$("folder-dialog").open)return;if(d.paths.length){if(managed){managedRootChoice=d.paths[0];folderMode();}else $("folder-input").value=d.paths[0];clearFolderTrust();}}catch(e){toast(e.message);}finally{button.textContent=label;button.disabled=$("folder-form").dataset.resume==="yes";if($("folder-dialog").open&&ticket===folderChoiceGeneration)button.focus();}}
$("browse-folder").onclick=()=>browseWorkspace(false);
$("choose-managed").onclick=()=>browseWorkspace(true);
$("attach").onclick=async()=>{if(attachmentPicking||sending||choiceSubmission||appClosed)return;if(isGeneralChat()){$("chat-file-input").click();return;}const ticket=selectionGeneration,sid=active?.id||null;attachmentPicking=true;$("attach").disabled=true;try{toast("파일 선택 창을 열고 있어요.");const options={kind:"files",initialDirectory:active?.workspace||boot.defaultWorkspace,existingPaths:[...attachments]};const d=await (globalThis.WorkspacePathPicker?WorkspacePathPicker.open(options):api("/api/pick",{kind:"files"}));if(ticket!==selectionGeneration||sid!==(active?.id||null)||appClosed)return;attachments=[...new Set([...attachments,...d.paths])].slice(0,12);renderAttachments();saveDraft();}catch(e){if(ticket===selectionGeneration&&sid===(active?.id||null))error(e.message);}finally{attachmentPicking=false;setStatus(active?.state||"idle");}};
$("path-form").onsubmit=e=>{if(appClosed||e.submitter?.value!=="ok")return;if(!pathInputContext||pathInputContext.id!==(active?.id||null)||pathInputContext.generation!==selectionGeneration)return;const p=$("path-input").value.trim().replace(/^"|"$/g,"");if(p)attachments=[...new Set([...attachments,p])].slice(0,12);renderAttachments();saveDraft();$("path-input").value="";};
$("tasks-open").onclick=()=>{$("task-search").value="";showDialog("tasks-dialog");$("task-search").focus();};$("tasks-close").onclick=()=>$("tasks-dialog").close();$("task-search").oninput=renderAllSessions;$("tasks-dialog").onclose=()=>{if(!$("tasks-dialog").open)$("all-sessions").replaceChildren();};
$("new-chat").onclick=()=>{if(!isGeneralChat()){cancelPendingSessionSelection();return chooseFolder(false,{fresh:true});}showHome(true);modeViews[currentMode].selected=null;persistMode();$("prompt").focus();};$("home-button").onclick=event=>{event.preventDefault();showHome();modeViews[currentMode].selected=null;persistMode();};$("session-search").oninput=()=>{modeViews[currentMode].search=$("session-search").value;renderSessions();};
$("mode-chat").onclick=()=>switchMode("chat");$("mode-work").onclick=()=>switchMode("work");
$("chat-file-input").onchange=event=>{const files=[...event.target.files];event.target.value="";void globalThis.WorkspaceAttachments?.uploadFiles(files);};
$("choose-folder").onclick=$("workspace-button").onclick=$("workspace-summary").onclick=()=>{if(active&&sessionKind(active)==="work"&&globalThis.WorkspaceRecovery)return WorkspaceRecovery.open({fallback:true});return chooseFolder(!!active);};
$("open-workspace-folder").onclick=async()=>{
  if(!active?.workspace||sessionKind(active)!=="work"||appClosed||pendingSelection||boot.demo||secondaryViewOpen())return;
  const id=active.id,generation=selectionGeneration;
  try{await api("/api/open-workspace-folder",{id});}
  catch(err){if(currentFileLocation(id,generation)){toast(err.message);globalThis.WorkspaceRecovery?.failure(err,id);}}
};
document.querySelectorAll(".task-card,[data-prompt].prompt-shortcut").forEach(button=>button.onclick=()=>{if(appClosed)return;$("prompt").value=button.dataset.prompt;$("prompt").focus();});
document.querySelectorAll(".chat-starter[data-chat-prompt]").forEach(button=>button.onclick=()=>insertChatStarter(button.dataset.chatPrompt));
function handleStopFailure(failure,id=active?.id,revision=stopStates.get(id)?.revision||0){
  if(!["stop_in_progress","stop_cleanup_unverified"].includes(failure.code))return false;
  const latest=stopStates.get(id);
  // An older rejected send must not overwrite a newer confirmed stop event.
  if(latest&&latest.revision!==revision&&!["stopping","failed"].includes(latest.state)){
    if(active?.id===id)toast("중지가 끝났어요. 작성한 요청을 직접 다시 보내 주세요.");
    return true;
  }
  applyStopState({stopState:failure.code==="stop_in_progress"?"stopping":"failed",cleanupRetryable:failure.cleanupRetryable===true,connectionStopped:failure.connectionStopped},id);
  if(active?.id===id&&!appClosed){if(failure.connection){active.connection=failure.connection;renderConnection(active.connection);}if(failure.code==="stop_in_progress")error("");setStatus(active.state);}
  return true;
}
async function requestStop({disconnect=false}={}){
  if(!active||appClosed||connectionRestarting()||stopRequests.has(active.id)||stopState()==="stopping")return;
  if(stopState()==="failed"?!cleanupRetryable():!disconnect&&!busyStates.has(active.state))return;
  const owner=active,id=owner.id,previousState=owner.state;
  saveDraft();stopRequests.set(id,{disconnect});applyStopState({stopState:"stopping"},id);
  const revision=stopStates.get(id).revision;
  error("");setStatus("stopping");renderConnection(owner.connection);
  try{
    const result=await api("/api/stop",{id,...(disconnect?{disconnect:true}:{})});
    // The response can precede a later stop event on the network. Keep the
    // newest lifecycle evidence and never resume or resend a user request.
    if(result.session&&(stopStates.get(id)?.revision||0)===revision){
      applyStopState(result.session,id);
      if(active?.id===id){if(result.session.connection!==undefined)active.connection=result.session.connection;if(result.session.state)active.state=result.session.state;}
    }
    if(active?.id===id&&!appClosed)toast(disconnect?"업무 연결의 종료를 요청했어요. 대화와 작성 중인 내용은 유지됩니다.":"답변 중지를 요청했어요. 완료 안내 후 같은 대화에서 이어서 보내세요. 이미 변경된 파일은 유지됩니다.");
  }catch(failure){
    if(!handleStopFailure(failure,id,revision)){
      // A failed acknowledgement is not proof that the stop failed. Read
      // once to recover its state; this never opens a connection or sends work.
      try{
        const item=await api(`/api/session?id=${encodeURIComponent(id)}`);
        if((stopStates.get(id)?.revision||0)===revision){
          applyStopState(Object.prototype.hasOwnProperty.call(item,"stopState")?item:{stopState:null},id);
          if(active?.id===id){active.state=item.state||previousState;if(item.connection!==undefined)active.connection=item.connection;}
        }
        if(active?.id===id&&!appClosed&&!stopBlocked())toast(failure.message);
      }catch(_){if((stopStates.get(id)?.revision||0)===revision)applyStopState({stopState:"failed",cleanupRetryable:false},id);}
    }
  }finally{
    stopRequests.delete(id);
    if(active?.id===id&&!appClosed){setStatus(active.state);renderConnection(active.connection);}
  }
}
globalThis.WorkspaceStop={request:requestStop,blocked:stopBlocked,handleFailure:handleStopFailure,revision:id=>stopStates.get(id)?.revision||0};
$("stop").onclick=requestStop;
$("refresh-files").onclick=()=>refreshInspector();$("files-tab").onclick=()=>setPanel("sources",{user:true});$("results-tab").onclick=()=>setPanel("results",{user:true});
// Panel visibility is owned by layout.js, including compact viewports.
$("close-preview").onclick=closePreview;$("preview-dialog").oncancel=closePreview;$("open-file").onclick=()=>openFileAction("open");$("reveal-file").onclick=()=>openFileAction("reveal");$("open-text-file").onclick=()=>openFileAction("text");
$("preview-dialog").onclose=()=>{if(!$("preview-dialog").open&&!previewContext?.docked&&previewData)closePreview();};
$("preview-screen").onclick=()=>isMarkdownPreview(previewData) ? renderMarkdownPreview(true) : renderHtmlPreview("screen");
$("preview-web").onclick=()=>renderHtmlPreview("web");
$("preview-code").onclick=()=>isMarkdownPreview(previewData) ? renderMarkdownPreview(false) : renderHtmlPreview("code");
$("help").onclick=()=>showDialog("help-dialog");$("close-help").onclick=()=>$("help-dialog").close();
// Read-only reference. Never start a connection, run a command or query a folder.
let shortcutsReturnFocus=null,referenceTab="commands",lastShortcutQuery=null;
const referenceSearch={commands:"",keys:""};
const normalizeReference=value=>String(value||"").normalize("NFKC").toLocaleLowerCase().replace(/[\s+→·_-]+/gu,"");
function commandReferenceRows(){
  // ChatTools owns the / menu's actual routing and help. Add the separate
  // settings handlers in submit() and common commands sent through Claude.
  const extras=globalThis.WorkspaceChatTools?.commandReference?.()||[];
  const connection=active?.connection;
  const claude=(name,label,tip)=>{
    const reason=globalThis.WorkspaceChatTools?.blockedCommand?.("/"+name);
    if(reason)return {name,label,tip:reason+"\n"+tip,type:"안내"};
    if(connection?.connected&&connection.reported?.commands===true)return {name,label,tip,type:"Claude"};
    return {name,label,tip:"전송 전에 현재 연결에서 지원하는지 확인해요.\n"+tip,type:"확인 전"};
  };
  const app=(name,label,tip)=>({name,label,tip,type:"앱"});
  return [
    ...extras.filter(row=>["btw","tasks","branch"].includes(row.name)),
    app("skills","스킬 관리","/skills 또는 /skill로 설치한 스킬을 확인하고 켜거나 끌 수 있어요."),
    app("plugin","플러그인 관리","설치된 플러그인을 확인하고 적용 범위를 선택해요."),
    app("mcp","MCP 연결 확인","연결된 서버와 도구를 확인해요. 로그인이 필요한 서버는 원본 Claude Code에서 인증하세요."),
    claude("context","컨텍스트 사용량 확인","현재 대화가 모델의 컨텍스트를 얼마나 사용하는지 확인해요. 상단의 컨텍스트 사용량에서도 볼 수 있어요."),
    claude("compact","현재 대화 압축","긴 대화를 요약해 같은 업무에서 계속합니다. /compact 뒤에 꼭 남길 내용을 적을 수 있어요."),
    app("model","모델 선택","현재 연결에서 제공하는 모델을 선택합니다. 사용 권한은 계정에 따라 달라요."),
    app("effort","사고 수준 선택","모델이 지원하는 사고 수준을 선택해요. /effort high처럼 값을 함께 입력할 수도 있습니다."),
    app("permissions","승인 모드 선택","/allowed-tools로도 열 수 있어요. 도구 실행에 적용할 승인 방식을 선택해요. 지원되는 모드는 연결에 따라 달라요."),
    claude("usage","Claude 사용량 확인","/cost 또는 /stats로도 사용량을 확인할 수 있어요. 비용과 실행 시간은 연결에 따라 달라요. 컨텍스트 사용량은 /context로 확인하세요."),
    claude("clear","대화 컨텍스트 초기화","/reset과 /new도 기존 대화의 맥락을 비웁니다. 이전 내용을 유지하려면 먼저 새 업무를 만드세요."),
    ...extras.filter(row=>!["btw","tasks","branch"].includes(row.name))
  ];
}
function findCommandReference(name){
  const aliases={skill:"skills","allowed-tools":"permissions",cost:"usage",stats:"usage",new:"clear",reset:"clear",proactive:"loop",undo:"rewind",checkpoint:"rewind"};
  const primary=Object.hasOwn(aliases,name)?aliases[name]:name;
  return commandReferenceRows().find(row=>row.name===primary);
}
function refreshCommandReference(){
  if(referenceTab!=="commands"||!$("shortcuts-dialog").open)return;
  const list=$("commands-list");
  let changed=false;
  for(const [index,row] of commandReferenceRows().entries()){
    const {name,label,type,tip}=row;
    let details=list.children[index];
    if(!details){
      details=el("details");details.dataset.command=name;
      const summary=el("summary",null,"ax-command");
      summary.append(el("code","/"+name),el("span",label),el("small",type));
      details.append(summary,el("p",tip||"업무 채팅에서 /ax-help를 입력하면 이 목록을 열 수 있어요."));
      list.append(details);
    }
    if(details.dataset.type===type&&details.querySelector("p").textContent===tip)continue;
    details.dataset.type=type;
    details.querySelector("small").textContent=type;
    details.querySelector("p").textContent=tip;
    details.dataset.search=normalizeReference("/"+name+" "+label+" "+type+" "+tip);
    changed=true;
  }
  if(changed){lastShortcutQuery=null;filterShortcutReference();}
}
function filterShortcutReference(){
  const query=normalizeReference($("shortcuts-search").value);
  const key=referenceTab+":"+query;
  if(key===lastShortcutQuery)return;
  const commands=referenceTab==="commands";
  let visible=0,total=0;
  function filterRow(row,text){
    const hidden=!!query&&!text.includes(query);
    if(row.hidden!==hidden)row.hidden=hidden;
    total++;if(!hidden)visible++;
  }
  if(commands){
    for(const row of $("commands-list").children)filterRow(row,row.dataset.search);
  }else{
    for(const group of $("shortcuts-list").querySelectorAll("[data-shortcut-group]")){
      const title=group.querySelector("h3")?.textContent||"",before=visible;
      for(const row of group.querySelectorAll("[data-shortcut-row]"))filterRow(row,query?normalizeReference(title+" "+row.textContent):"");
      group.hidden=visible===before;
    }
    $("shortcuts-differences").hidden=!!query;
  }
  $("shortcuts-empty").hidden=visible>0;
  if(!visible)$("shortcuts-empty").textContent=commands?"일치하는 명령어가 없어요. 업무 채팅에 /를 입력하면 연결된 스킬도 찾을 수 있어요.":"일치하는 단축키가 없어요. 키 이름이나 기능으로 찾아보세요.";
  $("shortcuts-count").textContent=query?total+"개 중 "+visible+"개 표시":total+"개";
  $("shortcuts-scroll").scrollTop=0;
  lastShortcutQuery=key;
}
function selectReferenceTab(tab,focus=false){
  const search=$("shortcuts-search"),commands=tab==="commands";
  referenceSearch[referenceTab]=search.value;
  referenceTab=tab;
  for(const key of ["commands","keys"]){
    const selected=tab===key;
    $(key+"-tab").setAttribute("aria-selected",String(selected));
    $(key+"-tab").tabIndex=selected?0:-1;
    $(key+"-panel").hidden=$(key+"-note").hidden=!selected;
  }
  $("shortcuts-description").textContent=commands?"항목을 펼치면 실행하지 않고 사용법을 확인할 수 있어요.":"채팅 입력과 화면 이동에 사용하는 키를 확인하세요.";
  $("commands-note").textContent=isGeneralChat()?"명령어는 업무 채팅에서 사용하세요. 일반 대화에서도 /ax-help로 이 목록을 열 수 있어요.":"‘앱’은 여기서 열리고 ‘안내’와 ‘터미널’은 설명만 보여 줍니다. ‘Claude’와 ‘확인 전’은 전송됩니다. ‘확인 전’은 지원 여부가 확인되지 않았어요.";
  search.value=referenceSearch[tab];
  search.placeholder=commands?"명령어나 기능으로 검색":"키 이름이나 기능으로 검색";
  search.setAttribute("aria-label",commands?"명령어 검색":"단축키 검색");
  search.setAttribute("aria-controls",commands?"commands-list":"shortcuts-list");
  if(commands)refreshCommandReference();
  filterShortcutReference();
  if(focus)$(tab+"-tab").focus({preventScroll:true});
}
function openShortcutReference(tab="commands"){
  if(appClosed)return;
  if(!$("shortcuts-dialog").open){
    globalThis.WorkspaceComposer?.close();globalThis.WorkspaceInlineControls?.close();
    globalThis.WorkspaceLayout?.dismissOverlays?.();
    shortcutsReturnFocus=document.activeElement;
    referenceSearch.keys=referenceSearch.commands=$("shortcuts-search").value="";
    showDialog("shortcuts-dialog");
  }
  selectReferenceTab(tab);
  $("shortcuts-title").focus({preventScroll:true});
}
$("shortcuts-open").onclick=()=>openShortcutReference("commands");
for(const tab of ["commands","keys"]){
  $(tab+"-tab").onclick=()=>selectReferenceTab(tab,true);
  $(tab+"-tab").onkeydown=event=>{
    if(event.isComposing||event.keyCode===229||event.altKey||event.ctrlKey||event.metaKey||event.shiftKey)return;
    if(!["ArrowLeft","ArrowRight","Home","End"].includes(event.key))return;
    event.preventDefault();event.stopPropagation();
    selectReferenceTab(event.key==="Home"?"commands":event.key==="End"?"keys":tab==="commands"?"keys":"commands",true);
  };
}
$("shortcuts-search").oninput=filterShortcutReference;
$("shortcuts-search").onkeydown=event=>{
  if(event.key==="Escape"&&!event.isComposing&&event.keyCode!==229){
    event.preventDefault();event.stopPropagation();$("shortcuts-dialog").close();
  }
};
$("shortcuts-close").onclick=()=>$("shortcuts-dialog").close();
$("shortcuts-dialog").onclose=()=>{
  $("commands-list").replaceChildren();
  const target=shortcutsReturnFocus;shortcutsReturnFocus=null;
  const owner=target?.closest?.("dialog");
  if(target?.isConnected&&!target.disabled&&!target.closest?.("[hidden],[inert]")&&(!owner||owner.open))target.focus();
  else if(!appClosed)$("shortcuts-open").focus();
};
let extensionWarningElement;
function renderExtensionWarning(){
  const warnings=boot.extensionWarnings;
  if(!Array.isArray(warnings)||!warnings.some(value=>typeof value==="string"&&value)){
    extensionWarningElement?.remove();extensionWarningElement=null;return;
  }
  if(extensionWarningElement)return;
  const container=$("settings-dialog").querySelector(".dialog-scroll-body");if(!container)return;
  extensionWarningElement=el("p","일부 추가 기능을 불러오지 못했어요. 해당 확장 설치 파일로 다시 설치한 뒤 앱을 다시 열어 주세요. 기존 채팅과 업무는 계속 사용할 수 있어요.","settings-status");
  extensionWarningElement.id="extension-install-warning";extensionWarningElement.setAttribute("role","status");
  container.prepend(extensionWarningElement);
}
function openSettings(){renderExtensionWarning();$("hide-window").hidden=boot.window?.hideSupported!==true;renderConnection(active?.connection);showDialog("settings-dialog");globalThis.WorkspaceAppUpdates?.settingsOpened();}
globalThis.WorkspaceErrorHelp?.bindShell?.({
  api:(...args)=>api(...args), toast, openSettings,
  context:()=>({version:boot.workspaceVersion,build:boot.buildIdentity,root:boot.appRoot,demo:boot.demo,
    taskId:active?.id,taskKind:active&&sessionKind(active),trusted:active?.trusted===true,selectionGeneration}),
  probeFailure:(err,ctx)=>{
    if(appClosed||quitting||pendingSelection||ctx.taskId!==active?.id||ctx.selectionGeneration!==selectionGeneration)return;
    if(["resume_session_not_found","cli_authentication","model_permission","model_not_found"].includes(err.code))
      error(err.message,null,err.code,err.diagnostic);
    else globalThis.WorkspaceRecovery?.connectionChanged?.(ctx.taskId);
  },
  probeSuccess:ctx=>{
    if(!appClosed&&!pendingSelection&&ctx.taskId===active?.id&&ctx.selectionGeneration===selectionGeneration)
      globalThis.WorkspaceRecovery?.connectionChanged?.(ctx.taskId);
  },
  applied:async()=>{
    const previousError=boot.error;
    const next=await api("/api/bootstrap");
    boot=next;
    if(previousError&&$("error-message").textContent===previousError)error("");
    renderConnection(active?.connection);
    setStatus(active?.state||"idle");
  }
});
$("settings-open").onclick=$("connection-settings").onclick=openSettings;$("settings-close").onclick=()=>$("settings-dialog").close();
$("settings-dialog").onclose=()=>{globalThis.WorkspaceAppUpdates?.settingsClosed();globalThis.WorkspaceExtensionImport?.settingsClosed();};
function restartConnectionLocked(allowedDialog=null,item=active){
  return !item||stopState(item)==="stopping"||stopRequests.has(item?.id)||boot.demo||appClosed||quitting||restartingConnections.has(item?.id)||item?.connection?.restarting===true||connectionPreparing||sending||!!choiceSubmission||modelChanging||permissionChanging||effortChanging||nativeOpening||attachmentPicking||pendingRequestAnswers.has(item?.id)||!!pendingConfirmation||!!globalThis.WorkspaceAttachments?.isUploading()||!!globalThis.WorkspaceWorkflow?.isSubmitting()||!!globalThis.WorkspaceComposer?.waitForPreparation?.()||!!globalThis.WorkspaceInlineControls?.waitForPreparation?.()||!!globalThis.WorkspaceCapabilities?.isPreparing?.(item?.id)||modalStack.some(dialog=>dialog.open&&dialog!==$("settings-dialog")&&dialog!==allowedDialog);
}
function updateRestartControls(){
  const restarting=connectionRestarting(),blocked=restartConnectionLocked(),top=$("restart-connection"),settings=$("settings-restart-connection");
  top.hidden=!active||secondaryViewOpen();top.disabled=settings.disabled=!!blocked;
  $("native").disabled=appClosed||nativeOpening||stopBlocked();
  $("settings-disconnect").disabled=!!blocked||stopRequests.has(active?.id)||active?.connectionStopped===true||(!active?.connection&&!cleanupRetryable());
  const label=restarting?"Claude Code를 다시 연결하고 있어요":boot.demo?"체험 화면에서는 Claude Code를 재시작하지 않습니다":active?`Claude Code 재시작 · ${active.title||"현재 업무"}`:"업무를 선택하면 Claude Code를 재시작할 수 있어요";
  top.title=label;top.setAttribute("aria-label",label);top.setAttribute("aria-busy",String(restarting));settings.setAttribute("aria-busy",String(restarting));
  $("connection-restart-message").textContent=restarting?"현재 업무의 Claude Code를 다시 연결하고 있어요. 작성 중인 입력은 유지됩니다.":!active?"먼저 재시작할 업무를 선택해 주세요.":boot.demo?"체험 화면에서는 실제 Claude Code를 실행하지 않습니다.":`적용 업무: ${active.title||"현재 업무"} · 다른 업무의 연결과 개인 설정은 유지됩니다.`;
  $("settings-refresh").disabled=appClosed||stopBlocked()||restartingConnections.size>0||connectionPreparing;
  $("reconnect").disabled=appClosed||stopState()==="stopping"||stopRequests.has(active?.id)||restartingConnections.size>0||connectionPreparing;
  if(appClosed){$("connection-badge").textContent=shutdownLabel();$("connection-badge").title="종료가 끝날 때까지 새 작업과 연결 변경을 진행하지 않습니다.";$("settings-status").textContent=shutdownLabel();}
  else if(stopBlocked()){$("connection-badge").textContent=stopState()==="failed"?"중지 확인 필요":"중지 처리 중";$("connection-badge").title="작성한 요청은 유지됩니다. 중지 상태를 확인한 뒤 직접 다시 보내 주세요.";$("settings-status").textContent=$("connection-badge").title;}
  else if(restarting){$("connection-badge").textContent="Claude 재시작 중";$("connection-badge").title=label;$("settings-status").textContent="현재 업무의 Claude Code를 다시 연결하고 있어요.";}
}
function applyRestartSession(item){
  if(!item||item.id!==active?.id)return;
  // The snapshot cursor replaces any old-child events still waiting in a poll.
  // Input and attachment drafts stay in place throughout this refresh.
  if(pollController)pollController.abort();
  globalThis.WorkspaceStream?.reset();globalThis.WorkspaceExecutionView?.reset(item.id);globalThis.WorkspaceRequestTiming?.reset(item.id);globalThis.WorkspaceToolActivity?.reset(item.id);globalThis.WorkspaceBackgroundTasks?.reset(item.id);
  streaming.clear();globalThis.WorkspaceBackgroundTasks?.reconcile(item);active=item;currentMode=sessionKind(item);syncTaskOperations();modeViews[currentMode].selected=item.id;persistMode();updateModeNavigation();applyStopState(item);started=null;choiceView=null;
  restoreCompactRequest(item);
  globalThis.WorkspaceProgressView?.preserveReadingPositions?.();
  $("conversation").replaceChildren();$("requests").replaceChildren();renderedQueuedRequests.clear();
  restoreSavedMessages(item.messages||[]);
  globalThis.WorkspaceExecutionView?.restore(item.executions,item.artifacts,item.observedChanges);globalThis.WorkspaceToolActivity?.restore(item.toolActivity,item.runActivity);globalThis.WorkspaceBackgroundTasks?.restore();globalThis.WorkspaceRequestTiming?.restore(item.messages);globalThis.WorkspaceProgressView?.reset(item.id,item.progress,item.lastRunId);syncRequestRecords();
  for(const request of item.requests||[])renderRequest(request);
  if(!item.handoff&&!item.messages?.length&&!item.toolActivity?.length)$("conversation").append(el("p",isGeneralChat()?"대화가 준비됐어요. 질문하거나 자료를 첨부해 주세요.":"업무 공간이 준비됐어요. 자료를 선택하거나 바로 요청해 보세요.","conversation-empty"));
  sessions=sessions.map(row=>row.id===item.id?sessionMetadata(item):row);taskHeader();renderConnection(item.connection);setStatus(item.state);renderSessions();
  globalThis.WorkspaceWorkflow?.refresh();globalThis.WorkspaceStream?.changed();refreshInspector();
  globalThis.WorkspaceResultReceipts?.viewReady();
  pollController=new AbortController();void poll(item.id,item.seq||0,pollController.signal);
}
async function restartConnection(options={}){
  const custom=options.customizations,item=custom?.item||active;
  if(custom&&(!custom.isCurrent()||custom.id!==item?.id))return null;
  if(restartConnectionLocked(custom?$("customizations-dialog"):null,item))return null;
  const context={id:item.id,generation:selectionGeneration},same=()=>active?.id===context.id&&selectionGeneration===context.generation&&!appClosed;
  const stillCurrent=()=>!appClosed&&(custom?custom.isCurrent()&&selectionGeneration===context.generation:same());
  const confirmStop=()=>confirmAction({title:custom?`‘${item.title||"선택한 업무"}’의 작업을 중지하고 재연결할까요?`:"현재 작업을 중지하고 Claude Code를 재시작할까요?",message:"진행 중인 요청과 응답 대기를 중지합니다. 이미 변경한 파일과 작성 중인 입력은 유지되며, 이전 요청은 자동으로 다시 보내지 않습니다. 이어 할 일과 실행 예약은 일시 정지되며 직접 재개할 수 있어요.",confirmLabel:"중지하고 재시작",danger:true});
  restartingConnections.set(context.id,context);saveDraft();globalThis.WorkspaceComposer?.close();globalThis.WorkspaceInlineControls?.close();setStatus(active?.state||"idle");
  let failure="",response=null;
  try{
    let stopRunning=busyStates.has(item.state)||!!item.requests?.length||!!item.choice||(same()&&!!$("requests").children.length);
    if(custom){
      const accepted=await confirmAction({title:"변경한 설정을 바로 적용할까요?",cancelLabel:"나중에",confirmLabel:stopRunning?"중지하고 적용":"지금 적용",danger:stopRunning,
        message:`설정을 저장했어요. ‘${item.title||"선택한 업무"}’의 Claude Code를 재연결해 새 설정을 불러옵니다. 대화, 파일과 작성 중인 입력은 유지돼요.${stopRunning?"\n진행 중인 요청과 승인·답변 대기는 중지되며, 이전 요청은 자동으로 다시 보내지 않습니다.":""}\n이 업무의 이어 할 일과 실행 예약이 있으면 일시 정지됩니다. 재연결 후 직접 재개해 주세요.\n다른 업무와 터미널의 연결은 유지되며, 변경한 설정은 각 연결을 다시 시작할 때 반영됩니다.`});
      if(!accepted||!stillCurrent())return null;
    }else if(stopRunning&&(!await confirmStop()||!same()))return null;
    if(appClosed||(!custom&&!same()))return null;
    const request=()=>api("/api/restart-connection",{id:context.id,...(stopRunning?{stopRunning:true}:{})});
    try{response=await request();}
    catch(err){
      // A schedule may start between the click and the server check. Only an
      // explicit confirmation authorizes stopping that newly active request.
      if(err.code!=="restart_requires_stop"||stopRunning)throw err;
      if(!stillCurrent())return null;
      if(!await confirmStop()||!stillCurrent())return null;
      stopRunning=true;response=await request();
    }
    if(appClosed||(!custom&&!same()))return null;
    if(response?.ok!==true||response.session?.id!==context.id)throw new Error("재시작 결과를 확인하지 못했어요. 연결 상태를 확인한 뒤 다시 시도해 주세요.");
    globalThis.WorkspaceCustomizations?.connectionRestarted?.(context.id);
    if(custom?.isCurrent())custom.close();
    if(same())applyRestartSession(response.session);
    else {sessions=sessions.map(row=>row.id===context.id?sessionMetadata(response.session):row);renderSessions();}
    globalThis.WorkspaceCapabilities?.contextChanged(true);if(same())error("");
    const success=custom?`‘${item.title||"선택한 업무"}’의 Claude Code를 새 설정으로 다시 연결했어요.`:"현재 업무의 Claude Code를 다시 열었어요.";
    toast(success+(response.workflowPaused?" 이어 할 일과 예약은 일시 정지 상태입니다. 필요한 항목을 직접 재개해 주세요.":" 다음 요청부터 새 연결을 사용합니다."));
    return response;
  }catch(err){
    if(appClosed||(!custom&&!same()))return null;
    failure=err.message||"Claude Code를 다시 연결하지 못했어요. 연결 상태를 확인한 뒤 다시 시도해 주세요.";
    if(custom)failure="설정은 저장했지만 재연결하지 못했어요. "+failure;
    // A failed start may already have stopped the previous child. Refresh only
    // observed state; never pretend that the old connection remains alive.
    try{const updated=await api(`/api/session?id=${encodeURIComponent(context.id)}`);if(same())applyRestartSession(updated);else if(custom){sessions=sessions.map(row=>row.id===context.id?sessionMetadata(updated):row);renderSessions();}}catch{}
    if(same())error(failure,null,err.code,err.diagnostic);toast(failure);
    return {ok:false,error:failure};
  }finally{
    if(restartingConnections.get(context.id)===context)restartingConnections.delete(context.id);
    renderConnection(active?.connection);setStatus(active?.state||"idle");updateRestartControls();
    if(same()){
      if(failure)$("connection-restart-message").textContent=failure;
      globalThis.WorkspaceComposer?.connectionChanged();
    }
  }
}
$("restart-connection").onclick=$("settings-restart-connection").onclick=restartConnection;
async function reconnect(){if(appClosed||stopBlocked()||restartingConnections.size||connectionPreparing||sending||choiceSubmission||modelChanging||permissionChanging||effortChanging)return;const buttons=[$("reconnect"),$("settings-refresh")];buttons.forEach(b=>b.disabled=true);try{const response=await api("/api/reconnect",active?{id:active.id}:{});boot=response;sessions=response.sessions;renderConnection(active?.connection);renderSessions();if(boot.error){error(boot.error,null,null,boot.launchDiagnostic);return;}error("");toast("실행 연결을 다시 확인했어요. 이전 요청은 다시 보내지 않았습니다.");if(active)await selectSession(active.id);else setStatus("idle");}catch(e){error(e.message,null,e.code,e.diagnostic);}finally{buttons.forEach(b=>b.disabled=false);updateRestartControls();}}
$("settings-refresh").onclick=reconnect;$("reconnect").onclick=()=>stopNoticeOwner===active?.id&&stopState()==="failed"?(cleanupRetryable()?requestStop():restartConnection()):reconnect();
$("settings-disconnect").onclick=async()=>{
  if($("settings-disconnect").disabled||restartConnectionLocked())return;
  const context={id:active.id,generation:selectionGeneration},same=()=>active?.id===context.id&&selectionGeneration===context.generation&&!appClosed;
  const busy=busyStates.has(active.state)||!!$("requests").children.length||!!active.requests?.length||!!active.choice;
  if(busy&&!await confirmAction({title:"현재 작업을 중지하고 업무 연결을 종료할까요?",message:"진행 중인 요청을 멈추고 현재 업무의 Claude Code 연결을 종료합니다. 대화, 파일, 작성 중인 입력은 유지되며 이전 요청은 자동으로 다시 보내지 않습니다.",confirmLabel:"중지하고 연결 종료",danger:true}))return;
  if(same())await requestStop({disconnect:true});
};
async function setModel(model){
  if(connectionLocked()||!active?.connection?.capabilities?.setModel)return null;
  const id=active.id,ticket=selectionGeneration,stillCurrent=()=>active?.id===id&&selectionGeneration===ticket&&!appClosed;
  const operation=beginTaskOperation("model",id);setStatus(active.state);let failure="";
  try{
    const response=await api("/api/model",{id,model});if(!stillCurrent())return null;
    applyConnectionState(response);renderConnection(active.connection);
    if($("model-input")){ $("model-input").value=active.modelOverride||"";$("model-select").value=modelOptions().some(item=>item.value===$("model-input").value)?$("model-input").value:""; }
    toast("이 연결의 모델을 변경했어요. 기존 기본 설정은 유지됩니다.");return {ok:true,response};
  }catch(e){if(!stillCurrent())return null;failure=e.message;return {ok:false,error:failure};}
  finally{endTaskOperation(operation);setStatus(active?.state||"idle");if(stillCurrent()&&failure&&$("model-message"))$("model-message").textContent=failure;}
}
if($("model-apply"))$("model-apply").onclick=()=>{const model=$("model-input").value.trim();if(!model)return toast("회사에서 사용할 수 있는 모델 이름을 입력해 주세요.");setModel(model);};if($("model-reset"))$("model-reset").onclick=()=>setModel(null);
if($("model-select"))$("model-select").onchange=()=>{if($("model-select").value)$("model-input").value=$("model-select").value;else $("model-input").focus();};
if($("model-input"))$("model-input").oninput=()=>{$("model-select").value=modelOptions().some(item=>item.value===$("model-input").value)?$("model-input").value:"";};
async function setPermissionMode(mode,{notifySuccess=true}={}){
  if(permissionConnectionLocked()||(!active?.connection?.capabilities?.setPermissionMode&&mode!==null))return null;
  if(mode!==null)mode=permissionOptionValue(mode);
  if(mode===null&&active.connection?.permissionModeResetAvailable===false)return {ok:false,error:"변경 전 승인 모드를 확인하지 못해 복원할 수 없어요. 목록에서 지원하는 모드를 선택해 주세요."};
  if(mode===null&&busyStates.has(active.state)&&active.connection?.permissionModeResetRequiresReconnect===true)return {ok:false,error:"기존 승인 설정으로 돌아가려면 연결을 다시 시작해야 해요. 현재 요청이 끝난 뒤 변경해 주세요."};
  if(mode!==null&&!permissionOptions().some(item=>item.value===mode)){const message="현재 연결이 제공하는 승인 모드를 선택해 주세요.";toast(message);return {ok:false,error:message};}
  const id=active.id,ticket=selectionGeneration,stillCurrent=()=>active?.id===id&&selectionGeneration===ticket&&!appClosed;
  let bypassConfirmed=false;
  if(mode==="bypassPermissions"){
    bypassConfirmed=await confirmAction({title:"⚠ Bypass 모드를 사용할까요?",message:"Claude가 파일 수정과 명령 실행의 승인 확인을 생략합니다. 이 업무 폴더와 연결된 도구를 신뢰할 때만 사용하세요. 기존 거절 규칙·회사 정책은 CLI가 적용합니다. 현재 앱에서 이 업무를 이어가는 동안 적용하며, 개인 기본 설정은 바꾸지 않습니다.",confirmLabel:"위험을 이해하고 Bypass 사용",danger:true});
    if(!bypassConfirmed||!stillCurrent()||permissionConnectionLocked())return null;
  }
  const operation=beginTaskOperation("permission",id);setStatus(active.state,$("status-text").textContent,active.lastRunId);let failure="";
  try{
    const response=await api("/api/permission-mode",{id,mode,...(bypassConfirmed?{bypassConfirmed:true}:{})});if(!stillCurrent())return null;
    applyConnectionState(response);renderConnection(active.connection);if($("permission-mode-select"))$("permission-mode-select").value=active.connection?.permissionModeOverride||"";
    if(notifySuccess)toast(response.reconnectRequired?"다음 요청에서 기존 승인 설정으로 다시 연결합니다.":"이 연결의 승인 모드를 변경했어요. 기존 설정은 유지됩니다.");return {ok:true,response};
  }catch(e){if(!stillCurrent())return null;if(e.connection){applyConnectionState(e.connection);renderConnection(active.connection);}failure=e.message;return {ok:false,error:failure};}
  finally{endTaskOperation(operation);setStatus(active?.state||"idle",$("status-text").textContent,active?.lastRunId);if(stillCurrent()&&failure&&$("permission-mode-message"))$("permission-mode-message").textContent=failure;}
}
if($("permission-mode-select"))$("permission-mode-select").onchange=updatePermissionControls;
if($("permission-mode-apply"))$("permission-mode-apply").onclick=()=>setPermissionMode($("permission-mode-select").value||null);
if($("permission-mode-reset"))$("permission-mode-reset").onclick=()=>setPermissionMode(null);
async function setEffort(effort){
  if(connectionLocked())return null;
  const info=active.connection||{};
  if(effort!==null&&(!info.capabilities?.setEffort||!effortOptions().some(item=>item.value===effort)))return {ok:false,error:"현재 모델에서 지원하는 Effort 값을 선택해 주세요."};
  if(effort===null&&!info.effortOverride&&!hasControlRestoreIssue("effort"))return {ok:true,response:{alreadyInherited:true}};
  if(effort===null&&info.effortResetAvailable===false)return {ok:false,error:"변경 전 Effort를 확인하지 못해 auto로 복원할 수 없어요. 지원하는 수준을 직접 선택해 주세요."};
  const id=active.id,ticket=selectionGeneration,stillCurrent=()=>active?.id===id&&selectionGeneration===ticket&&!appClosed;
  const operation=beginTaskOperation("effort",id);setStatus(active.state);
  try{
    const response=await api("/api/effort",{id,effort});if(!stillCurrent())return null;
    applyConnectionState(response);renderConnection(active.connection);return {ok:true,response};
  }catch(e){return stillCurrent()?{ok:false,error:e.message}:null;}
  finally{endTaskOperation(operation);setStatus(active?.state||"idle");}
}
async function useCurrentControl(control){
  if(connectionLocked()||!controlRestoreIssues().some(issue=>issue.control===control&&issue.canUseCurrent===true))return null;
  const id=active.id,ticket=selectionGeneration,stillCurrent=()=>active?.id===id&&selectionGeneration===ticket&&!appClosed;
  const operation=beginTaskOperation(control==="model"?"model":control==="effort"?"effort":"permission",id);
  setStatus(active.state);
  try{
    const response=await api("/api/control-restore",{id,control,action:"use_current"});if(!stillCurrent())return null;
    applyConnectionState(response);renderConnection(active.connection);return {ok:true,response};
  }catch(e){return stillCurrent()?{ok:false,error:e.message}:null;}
  finally{endTaskOperation(operation);setStatus(active?.state||"idle");}
}
let renameContext=null,renameSaving=false;
function openRename(item=active){if(appClosed||!item||renameSaving)return;reconcileSessionTitle(item);renameContext={id:item.id,initialTitle:item.title,edited:false};const label=sessionKind(item)==="chat"?"대화":"업무";$("rename-dialog").setAttribute("aria-label",label+" 이름 변경");const heading=$("rename-dialog").querySelector("h2"),field=$("rename-dialog").querySelector("label");if(heading)heading.textContent=label+" 이름 바꾸기";if(field)field.textContent=label+" 이름";$("rename-input").value=item.title;$("rename-error").hidden=true;showDialog("rename-dialog");$("rename-input").focus();$("rename-input").select?.();}
$("task-title").onclick=()=>openRename();
$("rename-cancel").onclick=()=>$("rename-dialog").close();
$("rename-dialog").addEventListener("close",()=>{if(!$("rename-dialog").open)renameContext=null;});
$("rename-input").onkeydown=event=>{if(event.key==="Enter"&&(event.isComposing||event.keyCode===229))event.preventDefault();};
$("rename-input").oninput=()=>{if(renameContext)renameContext.edited=true;};
async function updateSession(id,change){
  if(appClosed)return false;
  const pinning=typeof change.pinned==="boolean";
  if(pinning&&(sessionOrderSaving||sessionDragId||globalThis.WorkspaceSessionGroups?.isSaving()||globalThis.WorkspaceSessionGroups?.isDragging()))throw new Error("업무 순서·폴더 변경을 마친 뒤 고정해 주세요.");
  if(pinning){sessionOrderSaving=true;renderSessions();}
  try{const response=await api("/api/session/update",{id,...change}),updated=response.session||response,metadata={id,title:updated.title,titleRevision:updated.titleRevision,pinned:updated.pinned,updated:updated.updated,...(updated.lastActivityAt!==undefined?{lastActivityAt:updated.lastActivityAt}:{})};reconcileSessionTitle(metadata);sessions=sessions.map(s=>s.id===id?{...s,...metadata}:s);if(active?.id===id){Object.assign(active,metadata);taskHeader();}renderSessions();return updated;}
  finally{if(pinning){sessionOrderSaving=false;renderSessions();}}
}
$("rename-form").onsubmit=async event=>{
  event.preventDefault();if(event.submitter?.value==="cancel"||renameSaving||appClosed||!renameContext||!$("rename-dialog").open)return;
  const context=renameContext,title=$("rename-input").value.trim();
  if (!context.edited && title === context.initialTitle &&
      (latestSessionTitles.get(context.id)?.title ?? title) !== context.initialTitle) {
    $("rename-dialog").close();
    return;
  }
  if(!title){$("rename-error").textContent="업무 이름을 입력해 주세요.";$("rename-error").hidden=false;$("rename-input").focus();return;}
  renameSaving=true;$("rename-confirm").disabled=true;$("rename-error").hidden=true;
  try{const result=await updateSession(context.id,{title});if(result!==false&&renameContext===context&&$("rename-dialog").open)$("rename-dialog").close();}
  catch(err){if(renameContext===context){$("rename-error").textContent=err.message;$("rename-error").hidden=false;}}
  finally{renameSaving=false;$("rename-confirm").disabled=false;}
};
$("task-pin").onclick=async()=>{if(appClosed||!active)return;const id=active.id,pinned=!active.pinned;try{await updateSession(id,{pinned});}catch(e){toast(e.message);}};
let nativeOpening=false;
$("native").onclick=async()=>{
  if(isGeneralChat())return toast("원본 Claude Code는 업무 모드에서 열 수 있어요.");
  if(!active)return toast("먼저 업무를 선택해 주세요.");
  if(nativeOpening||appClosed||stopBlocked())return;
  if(busyStates.has(active.state)||sending||modelChanging||permissionChanging||effortChanging||connectionPreparing||connectionRestarting())return toast("진행 중인 요청을 마치거나 중지한 뒤 원본 Claude Code를 열어 주세요.");
  const id=active.id,ticket=selectionGeneration,stillCurrent=()=>active?.id===id&&selectionGeneration===ticket&&!appClosed;
  nativeOpening=true;$("native").disabled=true;saveDraft();
  try{
    await api("/api/stop",{id,disconnect:true});
    const deadline=Date.now()+30000;
    while(stillCurrent()){
      const session=await api(`/api/session?id=${encodeURIComponent(id)}`);
      if(!stillCurrent())return;
      // `connected:false` or a previous stopped task state is not cleanup
      // evidence. The server confirms that the owned child has been reaped.
      if(session.connectionStopped===true){
        await api("/api/native",{id});
        if(stillCurrent())toast("기존 Claude 창을 열었어요. 작성 중인 입력은 앱에 남아 있습니다.");
        return;
      }
      if(Date.now()>=deadline)throw new Error("기존 연결의 종료를 아직 확인하지 못했습니다. 잠시 후 원본 Claude Code 열기를 다시 눌러 주세요.");
      await new Promise(resolve=>setTimeout(resolve,200));
    }
  }catch(e){if(stillCurrent())toast(e.message);}
  finally{nativeOpening=false;$("native").disabled=appClosed||stopBlocked();}
};
$("hide-window").onclick=async()=>{if(appClosed||boot.window?.hideSupported!==true)return;$("hide-window").disabled=true;saveDraft();try{const result=await api("/api/window/hide",{});if(result.hidden!==true)throw Error(result.message||"이 창을 숨길 수 없습니다. 창을 닫아도 업무는 계속됩니다.");$("settings-dialog").close();}catch(e){toast(e.message);}finally{$("hide-window").disabled=false;}};
function shutdownLabel(){return shutdownState==="closed"?"앱 종료 완료":shutdownState==="failed"?"종료 확인 필요":shutdownState==="requested"?"종료 요청 전달됨":"앱을 종료하고 있어요";}
function bootstrapShutdownState(value){return value.closed===true?"closed":value.shutdownState==="failed"?"failed":value.closing===true||value.shutdownState==="closing"?"closing":null;}
function renderShutdown(){
  const state=shutdownState,checking=state==="closing"||state==="requested";
  const text=state==="closed"?"앱 종료가 완료됐어요. 이 창을 닫고 실행기로 다시 열 수 있습니다.":state==="failed"?"일부 업무 연결의 종료를 확인하지 못했어요. 새 작업은 잠시 멈춘 상태이며, 작성 중인 내용은 유지됩니다.":state==="requested"?"종료 요청을 전달했지만 완료는 아직 확인하지 못했어요. 새 작업을 시작하지 않고 종료 상태를 확인할 수 있습니다.":"업무 연결을 정리하고 있어요. 종료 완료를 확인할 때까지 새 작업을 시작하지 않습니다.";
  $("shutdown-banner").hidden=false;$("shutdown-banner").dataset.state=state;
  $("shutdown-title").textContent=shutdownLabel();$("shutdown-text").textContent=text;
  const unverified=shutdownIssues.some(issue=>issue?.code==="descendants_unverified");
  $("shutdown-detail").textContent=state==="failed"&&shutdownIssues.length?(unverified?"연결에서 실행한 일부 작업이 끝났는지 추가 확인이 필요합니다.":"일부 업무 연결을 정리하는 중 문제가 생겼습니다."):"";
  $("shutdown-detail").hidden=!$("shutdown-detail").textContent;
  $("shutdown-retry").hidden=state==="closed";$("shutdown-retry").disabled=quitting||checkingShutdown;
  $("shutdown-retry").textContent=checking?"종료 상태 확인":"종료 다시 시도";
  $("quit").disabled=quitting||checkingShutdown||state!=="failed";
  setStatus(active?.state||"idle");error(text);
}
function enterShutdown(state,issues=[]){
  if(active||composerText()||attachments.length)saveDraft();
  appClosed=true;globalThis.WorkspaceBackgroundTasks?.reset();globalThis.WorkspaceSessionTooltip?.hide();cancelFileRefreshes();shutdownState=state;shutdownIssues=Array.isArray(issues)?issues:[];
  renderSessions();
  $("settings-dialog").close();
  globalThis.WorkspaceCapabilities?.close();
  globalThis.WorkspaceExtensions?.stop();
  globalThis.WorkspaceExtensionImport?.stop();
  globalThis.WorkspaceAttention?.stop();globalThis.WorkspaceRegistration?.stop();globalThis.WorkspaceAppUpdates?.stop();globalThis.WorkspaceReleaseHistory?.stop();globalThis.WorkspaceProgressView?.close();globalThis.WorkspaceProductivityActions?.close();globalThis.WorkspacePalette?.close();globalThis.WorkspaceStream?.reset();globalThis.WorkspaceComposer?.close();globalThis.WorkspaceInlineControls?.close();closePreview();
  if(pollController)pollController.abort();
  for(const id of ["new-chat","choose-folder","open-workspace-folder","workspace-button","workspace-summary","native","hide-window"])$(id).disabled=true;
  renderShutdown();
}
async function requestShutdown(payload={}){
  if(quitting||checkingShutdown||shutdownState==="closed")return;
  const challenge=typeof payload.confirmationId==="string",dialog=$("action-dialog");
  if(!appClosed){
    quitting=true;saveDraft();
    try{if(globalThis.WorkspaceDraftPersistence)await globalThis.WorkspaceDraftPersistence.flush();}
    catch(e){quitting=false;toast("종료 전에 초안 저장을 확인하지 못했어요. 입력을 따로 보관한 뒤 다시 시도해 주세요. "+e.message);return;}
  }
  let recoveryNotice="";quitting=true;
  if(challenge){
    // Keep the live screen intact until the server accepts the one-use choice.
    // A stale confirmation must not leave a running app in shutdown mode.
    saveDraft();$("action-title").textContent="작업을 정리하고 종료하고 있어요";
    $("action-message").textContent="이 앱에서 실행한 작업과 연결을 종료하고 있습니다. 잠시 기다려 주세요.";
    for(const id of ["action-confirm","action-cancel","action-close"])$(id).disabled=true;
    dialog.oncancel=event=>event.preventDefault();showDialog("action-dialog");
  }else enterShutdown("closing",shutdownIssues);
  try{
    const result=await api("/api/quit",payload);
    const state=bootstrapShutdownState(result)||"requested";
    if(challenge)enterShutdown(state,result.shutdownIssues);else shutdownState=state;
    if(Array.isArray(result.shutdownIssues))shutdownIssues=result.shutdownIssues;
  }catch(e){
    if(challenge&&e.code==="quit_confirmation_expired"&&e.closing!==true){
      recoveryNotice="종료 확인 시간이 지났어요. 작업은 그대로입니다. 완전 종료를 다시 선택해 주세요.";
    }else{
      if(challenge)enterShutdown("failed",e.shutdownIssues);else shutdownState="failed";
      if(Array.isArray(e.shutdownIssues))shutdownIssues=e.shutdownIssues;
    }
  }finally{
    if(challenge){dialog.oncancel=null;dialog.close();for(const id of ["action-confirm","action-cancel","action-close"])$(id).disabled=false;}
    quitting=false;if(appClosed)renderShutdown();else setStatus(active?.state||"idle");if(recoveryNotice)toast(recoveryNotice);
  }
}
let nativeQuitConfirmation=null;
let nativeShutdownRequest=null;
function shutdownAfterNativeConfirmation(confirmationId){
  if(typeof confirmationId!=="string"||!/^[a-f0-9]{32}$/.test(confirmationId))return false;
  if(nativeShutdownRequest===confirmationId)return true;
  if(appClosed||quitting||checkingShutdown||nativeShutdownRequest)return false;
  nativeShutdownRequest=confirmationId;
  // The Windows dialog already received consent. Retire any old web question
  // as cancelled; it must never reuse the new one-use server confirmation.
  const previousConfirmation=pendingConfirmation;
  if(previousConfirmation)$("action-dialog").close("cancel");
  nativeQuitConfirmation=null;
  void (async()=>{
    try{
      // Let the old dialog's cancellation settle before showing progress.
      if(previousConfirmation)await previousConfirmation;
      await requestShutdown({confirmed:true,confirmationId});
      // Draft-save failures leave the live app intact. Tell the native waiter
      // that preparation failed instead of relying on an unclickable toast.
      if(!appClosed)await api("/api/quit",{confirmed:false,confirmationId});
    }catch(_){/* The native waiter expires this challenge without closing. */}
    finally{if(nativeShutdownRequest===confirmationId)nativeShutdownRequest=null;}
  })();
  return true; // Delivery only; draft persistence and API acknowledgement follow.
}
function confirmShutdownChallenge(confirmationId){
  if(typeof confirmationId!=="string"||!/^[a-f0-9]{32}$/.test(confirmationId)||appClosed||quitting||nativeShutdownRequest)return false;
  if(nativeQuitConfirmation===confirmationId)return true;
  if(nativeQuitConfirmation||pendingConfirmation)return false;
  nativeQuitConfirmation=confirmationId;
  void (async()=>{
    try{
      const accepted=await confirmWorkspaceExit();
      if(accepted)await requestShutdown({confirmed:true,confirmationId});
      else await api("/api/quit",{confirmed:false,confirmationId});
    }catch(e){toast(e.code==="quit_confirmation_expired"?"종료 확인이 만료됐어요. 작업은 그대로입니다.":"종료 선택을 전달하지 못했어요. 앱 상태를 확인한 뒤 다시 시도해 주세요.");}
    finally{if(nativeQuitConfirmation===confirmationId)nativeQuitConfirmation=null;}
  })();
  return true; // Native ACK confirms only that the dialog is shown.
}
async function checkShutdown(){
  if(quitting||checkingShutdown||shutdownState==="closed")return;
  checkingShutdown=true;renderShutdown();
  try{const result=await api("/api/bootstrap");shutdownState=bootstrapShutdownState(result)||"requested";if(Array.isArray(result.shutdownIssues))shutdownIssues=result.shutdownIssues;}
  catch(_){shutdownState="failed";}
  finally{checkingShutdown=false;renderShutdown();}
}
$("shutdown-retry").onclick=()=>shutdownState==="failed"?requestShutdown():checkShutdown();
$("quit").onclick=async()=>{
  if(quitting||checkingShutdown||shutdownState==="closed")return;
  if(appClosed){if(shutdownState==="failed")await requestShutdown();return;}
  if(!await confirmWorkspaceExit())return;
  await requestShutdown({confirmed:true});
};
// A screen recovery carries only this tab's unsent drafts, never a request to execute.
function captureScreenRecovery(){
  // Empty entries saved by an edit cancel older handoff drafts on retry. A
  // pristine blank input must not erase a saved draft that failed to display.
  if(composerText()||attachments.length)saveDraft();
  const snapshot={...(isGeneralChat()?{mode:"chat"}:{}),sessionId:active?.id||null,drafts:[...drafts].filter(([id,draft])=>globalThis.WorkspaceDraftPersistence?.keepForRecovery(id,draft)!==false).map(([id,draft])=>({id,text:draft.text||"",attachments:[...(draft.attachments||[])]}))};
  const stashes=(globalThis.WorkspaceShortcuts?.exportStashes()||[]).filter(row=>globalThis.WorkspaceDraftPersistence?.isArchived?.(row.id)!==true);if(stashes.length)snapshot.stashes=stashes;
  return snapshot;
}
const recoveryDraftOwners=()=>new Set(["home","home:chat","home:work",...sessions.map(row=>row.id)]);
function captureUpgradeRecovery(){
  const snapshot=captureScreenRecovery();
  // Archived tasks are outside this update's draft recovery. Other drafts must
  // still finish saving before the handoff may close the current app.
  if(!globalThis.WorkspaceDraftPersistence?.isReady?.())return snapshot;
  const owners=recoveryDraftOwners();
  snapshot.drafts=snapshot.drafts.filter(row=>owners.has(row.id));
  if(snapshot.stashes)snapshot.stashes=snapshot.stashes.filter(row=>owners.has(row.id));
  return snapshot;
}
async function restoreScreenRecovery(snapshot,{upgrade=false}={}){
  if(snapshot.stashes?.length&&!globalThis.WorkspaceShortcuts?.restoreStashes)throw new Error("임시 보관한 입력을 복원할 기능을 아직 준비하지 못했어요. 이전 기록은 유지합니다.");
  // Bootstrap may finish after the user has already edited this page. Existing
  // entries, including explicitly empty drafts, take precedence over the handoff.
  if(composerText()||attachments.length)saveDraft();
  const liveDraftIds=new Set(drafts.keys());
  const stashConflicts=globalThis.WorkspaceShortcuts?.restoreStashes(snapshot.stashes||[])||[];
  const owners=recoveryDraftOwners();
  // During an update, inaccessible drafts stay in the recovery record for the
  // user's restore/discard choice, not in the live map captured next time.
  // Screen-only recovery keeps its existing full snapshot behavior.
  for(const row of snapshot.drafts)if((!upgrade||owners.has(row.id))&&!drafts.has(row.id))drafts.set(row.id,{text:row.text,attachments:[...row.attachments]});
  const id=snapshot.sessionId,exists=id&&sessions.some(row=>row.id===id);
  const conflicts=()=>snapshot.drafts.filter(row=>{
    const same=draft=>!!draft&&(draft.text||"")===row.text&&JSON.stringify(draft.attachments||[])===JSON.stringify(row.attachments);
    if(upgrade&&!owners.has(row.id))return !!(row.text||row.attachments.length)&&!(row.id===id&&same(drafts.get(homeDraftKey())));
    if(!same(drafts.get(row.id)))return true;
    if(!row.text&&!row.attachments.length)return false;
    return !["home","home:chat","home:work"].includes(row.id)&&!sessions.some(item=>item.id===row.id)&&!(row.id===id&&same(drafts.get("home")));
  }).map(row=>row.id).concat(stashConflicts);
  if(exists&&!appClosed){
    const selection=selectSession(id,{keepDraft:true}),ticket=selectionGeneration;
    const selected=await selection;
    if(selected===false||active?.id!==id||selectionGeneration!==ticket)return {selectionChanged:true,conflicts:conflicts()};
    restoreDraft(id);return {conflicts:conflicts()};
  }
  // A closing app may still show a read-only home draft for copying. Never
  // display it in a live task's composer, including a newer pending selection.
  if(active||pendingSelection)return {selectionChanged:true,conflicts:conflicts()};
  if(["chat","work"].includes(snapshot.mode)&&snapshot.mode!==currentMode){
    modeViews[snapshot.mode].selected=null;await switchMode(snapshot.mode);
    if(active||pendingSelection||snapshot.mode!==currentMode)return {selectionChanged:true,conflicts:conflicts()};
  }
  if(id&&!liveDraftIds.has(homeDraftKey())){const previous=drafts.get(id)||(upgrade&&snapshot.drafts.find(row=>row.id===id));if(previous)drafts.set(homeDraftKey(),{text:previous.text,attachments:[...previous.attachments]});}
  if(currentMode==="work"&&!drafts.has("home")&&drafts.has("home:work"))drafts.set("home",drafts.get("home:work"));
  restoreDraft(homeDraftKey());return {missingSession:!!id&&!exists,conflicts:conflicts()};
}
function addRecoveredDraft(row){
  if(appClosed||quitting||sending||choiceSubmission||globalThis.WorkspaceAttachments?.isUploading()||globalThis.WorkspaceUpgrade?.isLocked())throw new Error("현재 전송이나 전환이 끝난 뒤 초안을 복원해 주세요.");
  const before=composerText(),recovered=globalThis.WorkspaceBookmarkReferences?.recovered(row.text) ?? row.text;
  const combined=before&&recovered?before+"\n\n"+recovered:before||recovered;
  const seen=new Set(),paths=[...attachments,...row.attachments].filter(path=>{const key=path.replace(/\\/g,"/").toLowerCase();if(seen.has(key))return false;seen.add(key);return true;});
  const policy=isGeneralChat()?boot.chatAttachmentPolicy:boot.attachmentPolicy,max=policy?.maxAttachments||12;
  if(combined.length>($("prompt").maxLength>0?$("prompt").maxLength:32000)||paths.length>max)throw new Error("현재 입력과 합치면 글자 또는 첨부 개수 제한을 넘어요. 필요한 내용을 복사해 나누어 복원해 주세요.");
  writeComposerText(combined);attachments=paths;renderAttachments();saveDraft();
}
globalThis.WorkspaceDraftPersistence?.attach({api,notify:toast,selected:()=>active?.id||homeDraftKey(),
  restoreCurrent:id=>{if(!appClosed&&!composerText()&&!attachments.length&&id===(active?.id||homeDraftKey()))restoreDraft(id);},
  stashes:()=>globalThis.WorkspaceShortcuts?.exportStashes()||[],
  restoreStashes:rows=>{
    if(rows.length&&!globalThis.WorkspaceShortcuts)throw Error("임시 보관한 입력을 불러오지 못했어요.");
    return globalThis.WorkspaceShortcuts?.restoreStashes(rows,{includeArchived:true});
  }});
globalThis.WorkspaceRecovery?.mount({api,toast,showDialog,saveDraft,
  context:()=>active?{id:active.id,workspace:active.workspace,title:active.title,kind:sessionKind(active),generation:selectionGeneration,trusted:active.trusted,hasHistory:active.messages?.some(row=>typeof row.text==="string"&&row.text.trim())===true}:null,
  isClosed:()=>appClosed||quitting,
  isBlocked:()=>!!pendingSelection||sending||!!choiceSubmission||modelChanging||permissionChanging||effortChanging||connectionPreparing||connectionRestarting()||!!globalThis.WorkspaceUpgrade?.isLocked(),
  pick:options=>globalThis.WorkspacePathPicker?WorkspacePathPicker.open(options):api("/api/pick",options),
  originalFolder:()=>chooseFolder(true),
  confirmTrust:()=>{chooseFolder(true);$("folder-form").dataset.afterTrust="recovery";},
  apply:item=>{saveDraft();applyRestartSession(item);error("");},
  applyHandoff:async item=>{
    saveDraft();
    if(!sessions.some(row=>row.id===item.id))sessions.unshift(item);
    renderSessions();
    const matches=target=>target?.id===item.id&&target.workspace===item.workspace&&target.trusted===true;
    if(!await selectSession(item.id,{canActivate:matches}))throw Error("복구한 대화의 폴더를 다시 확인해 주세요.");
  }
});
globalThis.WorkspaceAttachmentStorage?.mount({api,toast,showDialog,isClosed:()=>appClosed});
function forgetArchivedTask(id){
  globalThis.WorkspaceChatTools?.forget?.(id);
  hiddenSessionIds.add(id);latestSessionTitles.delete(id);
  globalThis.WorkspaceDraftPersistence?.forget(id);
  globalThis.WorkspaceAttachments?.forgetSession(id);
  globalThis.WorkspaceShortcuts?.forgetSession(id);
  if(modeViews.work.selected===id){modeViews.work.selected=null;persistMode();}
  // Removing a grouped task advances the server's group revision. A newer
  // refresh or an edit that already finished takes precedence over this read.
  const groups=boot.sessionGroups;
  if(!appClosed&&groups?.assignments?.[id]){
    void api("/api/session-groups").then(next=>{
      if(!appClosed&&boot.sessionGroups===groups&&next.revision>groups.revision)boot.sessionGroups=next;
    }).catch(()=>{}); // Group edits already refresh on a stale revision.
  }
}
globalThis.WorkspaceArchivedTasks?.mount({api,toast,showDialog,confirmAction,isClosed:()=>appClosed,onDelete:forgetArchivedTask,onRestore:async item=>{
  const id=item.session?.id||item.id;
  hiddenSessionIds.delete(id);boot=await api("/api/bootstrap");sessions=boot.sessions;renderSessions();
  $("settings-dialog").close();await selectSession(id);
}});
globalThis.WorkspaceInputRecovery?.attach({
  desktop:()=>boot?.window?.mode==="desktop"&&!boot.demo,
  arm:()=>api("/api/watch-input",{}),
  blankFolder:()=>$("folder-form").dataset.resume==="no"&&!$("task-name").value&&!$("trust").checked&&
    $("folder-mode-new").checked&&!managedRootChoice&&!$("confirm-folder").disabled&&
    !$("choose-managed").disabled&&!$("browse-folder").disabled,
  safe:()=>!pendingSelection&&!chatCreation&&!hasTaskOperations()&&!restartingConnections.size&&!appClosed&&
    !sessionPointerDrag&&!sessionOrderSaving&&!globalThis.WorkspaceSessionGroups?.isDragging()&&!globalThis.WorkspaceSessionGroups?.isSaving()&&!hidingSessionIds.size&&
    !quitting&&!sending&&!choiceSubmission&&!modelChanging&&!permissionChanging&&!effortChanging&&
    !connectionPreparing&&!connectionRestarting()&&!attachmentPicking&&!pendingConfirmation&&
    !globalThis.WorkspaceAttachments?.isUploading()&&!globalThis.WorkspaceWorkflow?.isSubmitting(),
  save:()=>{saveDraft();persistMode();},
  state:()=>{
    const order=(a,b)=>a[0].localeCompare(b[0]);
    const store=globalThis.WorkspaceDraftPersistence;
    const rows=[...drafts].filter(([id,draft])=>store.keepForRecovery(id,draft))
      .map(([id,draft])=>[id,draft.text,draft.attachments]).sort(order);
    const stashes=(globalThis.WorkspaceShortcuts?.exportStashes()||[]).filter(row=>!store.isArchived(row.id))
      .map(row=>[row.id,row.text,row.attachments,row.selectionStart,row.selectionEnd]).sort(order);
    return [currentMode,active?.id||null,composerText(true),attachments,rows,stashes];
  },
  notice:toast
});
globalThis.WorkspaceStartupHealth?.attach({
  report:record=>api("/api/ui-health",record),capture:captureScreenRecovery,restore:restoreScreenRecovery,
  saveBeforeReload:async()=>{
    const store=globalThis.WorkspaceDraftPersistence;
    if(store){
      saveDraft();await store.flush();
      if(store.hasPending())throw Error("pending draft");
    }
  },
  canReload:()=>!hasTaskOperations()&&!restartingConnections.size&&!appClosed&&!quitting&&!sending&&!choiceSubmission&&!modelChanging&&!permissionChanging&&!effortChanging&&!connectionPreparing&&!connectionRestarting()&&!attachmentPicking&&!pendingConfirmation&&!globalThis.WorkspaceAttachments?.isUploading()&&!globalThis.WorkspaceWorkflow?.isSubmitting()
});
globalThis.WorkspaceUpgrade?.attach({
  api:(path,data)=>api(path,data),capture:captureUpgradeRecovery,restore:snapshot=>restoreScreenRecovery(snapshot,{upgrade:true}),
  canCapture:()=>!hasTaskOperations()&&!restartingConnections.size&&!(globalThis.WorkspaceStartupHealth?.snapshot().missing.length)&&!appClosed&&!quitting&&!sending&&!choiceSubmission&&!modelChanging&&!permissionChanging&&!effortChanging&&!connectionPreparing&&!connectionRestarting()&&!attachmentPicking&&!pendingConfirmation&&!sessionOrderSaving&&!sessionPointerDrag&&!hidingSessionIds.size&&!busyStates.has(active?.state)&&(!active?.choice||answeredChoices.has(`${active.id}:${active.choice.id}`))&&!$("requests").children.length&&!globalThis.WorkspaceAttachments?.isUploading()&&!globalThis.WorkspaceWorkflow?.isSubmitting(),
  canStopCapture:()=>!hasTaskOperations()&&!restartingConnections.size&&!(globalThis.WorkspaceStartupHealth?.snapshot().missing.length)&&!appClosed&&!quitting&&!sending&&!choiceSubmission&&!modelChanging&&!permissionChanging&&!effortChanging&&!connectionPreparing&&!connectionRestarting()&&!attachmentPicking&&!pendingConfirmation&&!sessionOrderSaving&&!sessionPointerDrag&&!hidingSessionIds.size&&!globalThis.WorkspaceAttachments?.isUploading()&&!globalThis.WorkspaceWorkflow?.isSubmitting(),
  confirmStopForUpdate:()=>confirmAction({title:"작업을 중지하고 업데이트할까요?",message:"이 앱의 진행 중인 작업과 승인·응답 대기를 중지한 뒤 새 버전으로 다시 시작합니다. 작성 중인 내용과 첨부 자료, 대화·파일·이어 할 일은 보관합니다. 중지한 요청은 자동으로 재실행하지 않습니다.",confirmLabel:"작업 중지 후 업데이트",danger:true}),
  openRecovery:id=>showDialog(id),taskTitle:id=>sessions.find(row=>row.id===id)?.title,addRecoveredDraft,
  confirmRecovery:()=>confirmAction({title:"이전 초안 보관 기록을 지울까요?",message:"이전 창에서 별도로 보관한 초안 기록만 지웁니다. 현재 입력창에 복원한 내용과 작성 중인 내용, 대화·파일은 유지합니다.",confirmLabel:"기록 지우기",danger:true}),
  failed:message=>toast(message),restored:outcome=>toast(outcome?.missingSession?"작성 중이던 내용을 업무 홈에 복원했어요.":"이전 창의 작성 내용과 첨부 자료를 이어서 사용할 수 있어요.")
});
globalThis.WorkspaceProgressView?.attach({api:(path,signal)=>api(path,undefined,signal),
  legacy:(id,runId)=>active?.id===id?(active.toolActivity||[]).filter(row=>!runId||row.runId===runId):[],
  executions:(id,runId)=>active?.id===id?(globalThis.WorkspaceExecutionView?.records?.(runId)||(active.executions||[]).filter(row=>!runId||row.runId===runId)):[],
  isRunning:(id,runId)=>active?.id===id&&active?.lastRunId===runId&&busyStates.has(active?.state)});
globalThis.WorkspaceReleaseHistory?.attach({api:(path,data,signal)=>api(path,data,signal),openDialog:id=>showDialog(id)});
globalThis.WorkspaceRegistration?.attach({api:(path,data)=>api(path,data),openDialog:id=>showDialog(id),isClosed:()=>appClosed||quitting,
  canPrompt:()=>!hasTaskOperations()&&!restartingConnections.size&&!appClosed&&!quitting&&!sending&&!choiceSubmission&&!modelChanging&&!permissionChanging&&!effortChanging&&!connectionPreparing&&!pendingConfirmation&&!busyStates.has(active?.state)&&!globalThis.WorkspaceUpgrade?.isLocked(),
  changed:()=>{globalThis.WorkspaceAppUpdates?.registrationChanged?.();globalThis.WorkspaceAppUpdates?.contextChanged?.();}});

globalThis.WorkspaceAppUpdates?.attach({api:(path,data)=>api(path,data),openDialog:id=>showDialog(id),notify:message=>toast(message),
  canOfferUpdate:()=>!globalThis.WorkspaceRegistration?.hasStartupPrompt()&&!hasTaskOperations()&&!restartingConnections.size&&!appClosed&&!quitting&&!sending&&!choiceSubmission&&!modelChanging&&!permissionChanging&&!effortChanging&&!connectionPreparing&&!connectionRestarting()&&!attachmentPicking&&!pendingConfirmation&&!busyStates.has(active?.state)&&(!active?.choice||answeredChoices.has(`${active.id}:${active.choice.id}`))&&!$("requests").children.length&&!globalThis.WorkspaceAttachments?.isUploading()&&!globalThis.WorkspaceWorkflow?.isSubmitting()});
let extensionImportLoad;
async function extensionImporter(){
  if(!extensionImportLoad)extensionImportLoad=new Promise((resolve,reject)=>{
    const script=document.createElement("script");script.src="/extension-import.js";script.async=true;
    script.onload=resolve;script.onerror=()=>{extensionImportLoad=null;script.remove();reject(Error("확장 가져오기 화면을 불러오지 못했어요. 다시 시도해 주세요."));};
    document.head.append(script);
  });
  await extensionImportLoad;
  if(appClosed)return null;
  if(!globalThis.WorkspaceExtensionImport)throw Error("확장 가져오기 화면을 불러오지 못했어요. 앱을 다시 열어 주세요.");
  globalThis.WorkspaceExtensionImport.attach({api,openDialog:showDialog,isClosed:()=>appClosed,canOpenExternal:extensionExternalAllowed,
    refresh:async()=>{const catalog=await api("/api/extensions");if(appClosed)return;boot.extensions=catalog.extensions;boot.extensionWarnings=catalog.warnings;renderExtensionWarning();await loadExtensions(catalog.extensions,true);}});
  return globalThis.WorkspaceExtensionImport;
}
if($("extension-import-open"))$("extension-import-open").onclick=async()=>{
  if(appClosed||$("extension-import-open").disabled)return;
  $("extension-import-open").disabled=true;
  try{const importer=await extensionImporter();if($("settings-dialog").open)await importer?.open();}
  catch(e){if(!appClosed){$("extension-import-status").textContent=e.message;$("extension-import-status").hidden=false;}}
  finally{$("extension-import-open").disabled=appClosed||!!globalThis.WorkspaceExtensionImport?.isBusy();}
};
let extensionOpenBusy=false,extensionOpenSeen="";
function extensionExternalAllowed(){
  return !appClosed&&!globalThis.WorkspaceUpgrade?.isLocked()&&!pendingConfirmation&&!choiceSubmission&&
    !document.querySelector("dialog[open]")&&
    !(active?.choice&&!answeredChoices.has(`${active.id}:${active.choice.id}`))&&!$("requests").children.length;
}
globalThis.WorkspaceOpenExtension=async notice=>{
  const id=notice?.requestId;
  if(typeof id!=="string"||!id||id.length>64||id===extensionOpenSeen||appClosed||extensionOpenBusy||
      globalThis.WorkspaceExtensionImport?.isBusy()||!extensionExternalAllowed())return;
  extensionOpenBusy=true;
  try{
    const importer=await extensionImporter();
    // Another confirmation may have appeared while the lazy asset loaded.
    if(!extensionExternalAllowed())return;
    if(await importer?.openPending(id))extensionOpenSeen=id;
  }catch(e){extensionOpenSeen=id;if(!appClosed)toast(e.message);}
  finally{extensionOpenBusy=false;}
};
async function openExtensionInstallRequest(result,isCurrent){
  if(appClosed||!isCurrent())return false;
  const opened=await selectSession(result.sessionId,{canActivate:isCurrent});
  if(opened)toast(result.paused?"설치 요청을 보관했어요. 이어 할 일의 안내를 확인한 뒤 이어 실행해 주세요.":"설치 요청을 전달했어요. 진행 중인 작업이 없으면 자동으로 시작합니다.");
  return opened;
}
let extensionsLoad;
function loadExtensions(entries,strict=false){
  // Optional extensions impose no asset request, listener, timer, or layout
  // change on installations that do not contain an extension.
  if(!Array.isArray(entries)||!entries.length||appClosed)return;
  if(!extensionsLoad)extensionsLoad=new Promise((resolve,reject)=>{
    const script=document.createElement("script");script.src="/extensions.js";script.async=true;
    script.onload=resolve;script.onerror=()=>{extensionsLoad=null;script.remove();reject(Error("추가 기능 화면을 불러오지 못했어요. 앱을 다시 열어 주세요."));};
    document.head.append(script);
  });
  return extensionsLoad.then(()=>{
    if(appClosed)return;
    globalThis.WorkspaceExtensions?.mount({extensions:entries,api,uploadFile:async(id,file)=>{
      const response=await fetch(`/api/extensions/${encodeURIComponent(id)}/upload`,{method:'POST',headers:{Authorization:`Bearer ${token}`,'Content-Type':'application/octet-stream','X-File-Name':encodeURIComponent(file.name)},body:file});
      const result=await response.json();if(!response.ok)throw Error(result.error||'파일을 전송하지 못했어요.');return result;
    },openInstallRequest:openExtensionInstallRequest,notify:toast,isClosed:()=>appClosed,
      beforeOpen:()=>{saveDraft();globalThis.WorkspaceCapabilities?.close();if(globalThis.WorkspaceLayout?.snapshot?.()?.miniMode)globalThis.WorkspaceLayout.setMiniMode(false);globalThis.WorkspaceProgressView?.close();globalThis.WorkspaceInlineControls?.close?.({focus:false});globalThis.WorkspaceComposer?.close?.();globalThis.WorkspaceStream?.suspend();},
      viewChanged:opened=>{taskHeader();globalThis.WorkspaceLayout?.refresh();if(!opened)globalThis.WorkspaceStream?.resume();},
      getContext:()=>({sessionId:active?.id||"",kind:isGeneralChat()?"chat":"work",workspace:active?.workspace||"",title:active?.title||""})});
  }).catch(e=>{if(strict)throw e;if(!appClosed)toast(e.message);});
}
async function init(){try{
  // Later deferred scripts own stashes and bookmark references. On a fast
  // loopback connection bootstrap can finish before those scripts execute.
  if(document.readyState==="interactive"&&!globalThis.WorkspaceShortcuts)
    await new Promise(resolve=>document.addEventListener("DOMContentLoaded",resolve,{once:true}));
  boot=await api("/api/bootstrap");globalThis.WorkspaceLayout?.hydrate(boot.layout);globalThis.WorkspaceExecutionMode?.configure({api});globalThis.WorkspaceExecutionMode?.start(boot.executionMode,boot.launcher);globalThis.WorkspaceAppearance?.start(boot.appearance);const shutdown=bootstrapShutdownState(boot);
  // Set the gate before rendering or starting any background integration.
  if(shutdown){appClosed=true;shutdownState=shutdown;}
  sessions=boot.sessions;updateModeNavigation();$("demo-banner").hidden=!boot.demo;renderConnection(null);renderSessions();taskHeader();setPanel("sources");setStatus("idle");
  if(shutdown){enterShutdown(shutdown,boot.shutdownIssues);await globalThis.WorkspaceStartupHealth?.bootstrapReady();return;}
  const startGeneration=selectionGeneration;
  if(composerText()||attachments.length)saveDraft();
  const recovered=await globalThis.WorkspaceDraftPersistence?.load();
  if(recovered?.untouched&&!active&&!pendingSelection&&!appClosed&&selectionGeneration===startGeneration){
    const selected=modeViews[currentMode].selected||(!["home","home:chat","home:work"].includes(recovered.selectedId)&&sessions.some(row=>row.id===recovered.selectedId&&sessionKind(row)===currentMode)?recovered.selectedId:null);
    if(selected&&sessions.some(row=>row.id===selected&&sessionKind(row)===currentMode)){
      const opening=selectSession(selected,{keepDraft:true}),ticket=selectionGeneration;
      if(await opening&&active?.id===selected&&ticket===selectionGeneration&&!appClosed)restoreDraft(selected);
    }
  }
  void loadExtensions(boot.extensions);
  globalThis.WorkspaceLlmUsage?.start({api});globalThis.WorkspaceAttention?.start();if(boot.historyWarning)error(boot.historyWarning);if(boot.visibilityWarning)error(boot.visibilityWarning);if(boot.error)error(boot.error,null,null,boot.launchDiagnostic);await globalThis.WorkspaceStartupHealth?.bootstrapReady();await globalThis.WorkspaceUpgrade?.bootstrap(boot);globalThis.WorkspaceRegistration?.start(boot.appRegistration);globalThis.WorkspaceAppUpdates?.start(boot.appUpdate,boot.appUpdateWarning);
}catch(e){globalThis.WorkspaceStartupHealth?.bootstrapFailed();error(e.message);$("send").disabled=true;}}
document.querySelectorAll('button[value="cancel"]').forEach(b=>b.setAttribute("formnovalidate",""));
init();
