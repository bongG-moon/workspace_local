"use strict";

// Stable request metadata: reported completion times and current state, no polling clocks.
globalThis.WorkspaceRequestTiming = (() => {
  const LIMIT=150, records=new Map(), views=new Map();
  const outcomes={done:"",stopped:"답변 중지",error:"오류로 종료"};
  let sessionId=null;
  const current=()=>sessionId&&sessionId===active?.id;
  function normalize(value){
    if(!value||typeof value.runId!=="string"||!value.runId||value.runId.length>64||
      typeof value.status!=="string"||!Object.prototype.hasOwnProperty.call(outcomes,value.status)||
      !Number.isSafeInteger(value.durationMs)||value.durationMs<0||value.durationMs>=1e12||
      typeof value.startedAt!=="number"||!Number.isFinite(value.startedAt)||value.startedAt<=0||value.startedAt>=1e12||
      typeof value.finishedAt!=="number"||!Number.isFinite(value.finishedAt)||value.finishedAt<=0||value.finishedAt>=1e12)return null;
    // The saved duration uses a monotonic clock. A Windows clock correction
    // can move finishedAt before startedAt without invalidating that duration.
    return {runId:value.runId,startedAt:value.startedAt,finishedAt:value.finishedAt,durationMs:value.durationMs,status:value.status};
  }
  function format(ms){
    if(ms<1000)return "1초 미만";
    const seconds=Math.floor(ms/1000),hours=Math.floor(seconds/3600),minutes=Math.floor(seconds%3600/60),rest=seconds%60;
    return [hours?`${hours}시간`:"",minutes?`${minutes}분`:"",rest?`${rest}초`:""].filter(Boolean).join(" ");
  }
  function reset(id=null){for(const node of views.values())node.remove();records.clear();views.clear();sessionId=id;}
  function forget(id){views.get(id)?.remove();views.delete(id);records.delete(id);}
  const liveLabels={starting:"응답 준비 중",running:"응답 중",stopping:"중지 중",approval:"승인 대기",question:"답변 대기",stopped:"답변 중지",error:"오류로 종료"};
  function sync(runId){
    if(!current())return;
    const reading=typeof requestReadingAnchor==="function"?requestReadingAnchor():null;
    if(typeof syncRequestRecordLayout==="function")syncRequestRecordLayout(runId);
    const conversation=$("conversation"),children=[...conversation.children],anchors=new Map(),slots=new Map();
    globalThis.WorkspaceAnswerBranch?.sync(children,records);
    for(const child of children){
      if((child.classList.contains("assistant")||child.classList.contains("user"))&&child.dataset.runId)anchors.set(child.dataset.runId,child);
      else if(child.classList.contains("request-record-slot"))slots.set(child.dataset.runId,child);
    }
    const ids=new Set([...records.keys(),...views.keys()]);
    if(active?.lastRunId&&liveLabels[active.state])ids.add(active.lastRunId);
    for(const id of ids){
      if(runId&&id!==runId)continue;
      const record=records.get(id),anchor=anchors.get(id),metadata=slots.get(id)?.querySelector(".request-metadata");
      // A live run may announce completion before its real duration arrives.
      // Keep that known state in the same node; restored history with no live
      // metadata still receives neither an invented time nor a guessed state.
      const completedLive=active.state==="done"&&views.get(id)?.dataset.completed==="false";
      const live=!record&&id===active?.lastRunId?liveLabels[active.state]||(completedLive?"응답 완료":""):"";
      if(!anchor||!record&&(!live||!metadata)){
        views.get(id)?.remove();views.delete(id);if(metadata)metadata.hidden=true;continue;
      }
      let footer=views.get(id);
      if(!footer){
        footer=el("span",null,"request-timing");footer.dataset.runId=id;
        const icon=document.createElementNS("http://www.w3.org/2000/svg","svg"),use=document.createElementNS("http://www.w3.org/2000/svg","use");
        icon.setAttribute("class","icon");icon.setAttribute("aria-hidden","true");use.setAttribute("href","#i-clock");icon.append(use);
        footer.append(icon,el("span",null,"request-timing-duration"),el("span",null,"request-timing-outcome"));views.set(id,footer);
      }
      const duration=record?`${format(record.durationMs)} 소요`:live,outcome=record?outcomes[record.status]:"";
      footer.dataset.state=record?.status||active.state;
      footer.dataset.completed=record?"true":"false";
      const label=footer.querySelector(".request-timing-duration"),status=footer.querySelector(".request-timing-outcome");
      if(label.textContent!==duration)label.textContent=duration;
      status.hidden=!outcome;if(status.textContent!==outcome)status.textContent=outcome;
      const icon=footer.querySelector(".icon");if(record)icon.removeAttribute("hidden");else icon.setAttribute("hidden","");
      const explanation=record?"요청 실행부터 종료까지의 시간입니다. 승인·답변 대기를 포함하며, 이어 할 일의 대기 시간은 제외합니다.":live;
      footer.title=explanation;footer.setAttribute("aria-label",record?`${duration}${outcome?` / ${outcome}`:""}. ${explanation}`:live);
      if(metadata){
        if(footer.parentElement!==metadata&&footer.parent!==metadata)metadata.append(footer);
        metadata.hidden=false;
      }else{
        // Older hosts without request readers keep their standalone duration.
        const last=children.filter(node=>node.dataset.runId===id&&!node.classList.contains("request-timing")).at(-1)||anchor;
        if(last.nextSibling!==footer)conversation.insertBefore(footer,last.nextSibling);
      }
    }
    for(const [id,slot]of slots){const metadata=slot.querySelector(".request-metadata");if(metadata&&!views.has(id))metadata.hidden=true;}
    if(typeof restoreRequestReadingAnchor==="function")restoreRequestReadingAnchor(reading);
  }
  function render(value){
    if(!current())return false;const record=normalize(value);if(!record)return false;
    // One terminal snapshot per request. Duplicate delivery must not move a
    // completed duration forward or let a delayed success replace a stop.
    if(!records.has(record.runId))records.set(record.runId,record);
    const message=(active.messages||[]).find(row=>row.runId===record.runId);
    if(message&&!message.runTiming)message.runTiming=records.get(record.runId);
    while(records.size>LIMIT)forget(records.keys().next().value);
    sync(record.runId);return true;
  }
  function restore(messages){
    if(!current())return;
    for(const message of(Array.isArray(messages)?messages:[]).slice(-LIMIT)){
      const record=normalize(message.runTiming);
      if(record&&record.runId===message.runId&&!records.has(record.runId))records.set(record.runId,record);
    }
    while(records.size>LIMIT)forget(records.keys().next().value);
    sync();
  }
  function prune(){
    if(!current())return;
    const retained=new Set([...$("conversation").children].filter(node=>node.classList.contains("message")).map(node=>node.dataset.runId));
    for(const id of views.keys())if(!retained.has(id))forget(id);
  }
  return {reset,render,restore,sync,prune};
})();
