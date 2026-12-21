"use strict";

// CLI task receipts are the only source of background state. A reply promising
// later work, a long tool call, or a foreground result never creates a task.
globalThis.WorkspaceBackgroundTasks = (() => {
  const LIMIT=256, views=new Map();
  const labels={running:"백그라운드 실행 중",completed:"백그라운드 완료",error:"백그라운드 실패",cancelled:"백그라운드 취소",unknown:"백그라운드 상태 미확인"};
  let sessionId=null, frame=null, clock=null, earlier=null;
  const text=(value,length)=>typeof value==="string"?value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g,"").slice(0,length):"";
  const stamp=value=>typeof value==="number"&&Number.isFinite(value)&&value>0&&value<1e12?value:null;
  const setText=(node,value)=>{if(node.textContent!==value)node.textContent=value;};
  const recordKey=record=>JSON.stringify([record.connectionGeneration,record.runId,record.id]);
  const current=()=>sessionId&&active?.id===sessionId&&!appClosed;
  function records(item){
    const unique=new Map();
    for(const value of (Array.isArray(item?.backgroundTasks)?item.backgroundTasks:[]).slice(-LIMIT)){
      if(!value||typeof value!=="object")continue;
      const id=text(value.id||value.taskId,200),runId=text(value.runId,100);
      if(!id)continue;
      const record={id,runId,connectionGeneration:text(value.connectionGeneration||item.backgroundTasksGeneration,200),toolUseId:text(value.toolUseId,200),state:Object.hasOwn(labels,value.state)?value.state:"unknown",description:text(value.description,1000)||"백그라운드 작업",startedAt:stamp(value.startedAt),updatedAt:stamp(value.updatedAt),finishedAt:stamp(value.finishedAt)};
      if(record.state==="running"){
        if(["pending","unconfirmed"].includes(value.stopStatus))record.stopStatus=value.stopStatus;
        else if(typeof value.stopToken==="string"&&/^[a-f0-9]{64}$/.test(value.stopToken))record.stopToken=value.stopToken;
      }
      const receipt=value.completionReceipt;
      if(["completed","error","cancelled"].includes(record.state)&&receipt&&typeof receipt.id==="string"&&/^[a-f0-9]{64}$/.test(receipt.id)&&typeof receipt.seen==="boolean")record.completionReceipt={id:receipt.id,seen:receipt.seen};
      unique.set(recordKey(record),record);
    }
    return [...unique.values()];
  }
  const running=item=>records(item).filter(record=>record.state==="running");
  const count=item=>running(item).length;
  const unread=item=>records(item).filter(record=>record.completionReceipt?.seen===false);
  const unreadCounts=item=>Object.fromEntries(["completed","error","cancelled"].map(state=>[state,Number.isSafeInteger(item?.backgroundUnread?.[state])&&item.backgroundUnread[state]>=0?Math.min(80,item.backgroundUnread[state]):0]));
  const seenIds=items=>new Set(items.flatMap(item=>records(item).filter(record=>record.completionReceipt?.seen).map(record=>record.completionReceipt.id)));
  const preserveSeen=(values,seen)=>values.map(record=>seen.has(record.completionReceipt?.id)?{...record,completionReceipt:{...record.completionReceipt,seen:true}}:record);
  function groups(item){
    const pending=unread(item);
    const result=[{state:"running",records:running(item),heading:amount=>`백그라운드 작업 ${amount}개 실행 중`},
      {state:"completed",records:pending.filter(record=>record.state==="completed"),heading:amount=>`백그라운드 완료 ${amount}개 미확인`},
      {state:"error",records:pending.filter(record=>record.state!=="completed"),heading:amount=>`백그라운드 실패/중단 ${amount}개 미확인`}];
    const counts=unreadCounts(item);
    return result.map(group=>({...group,amount:item?.backgroundTasksMetadataOnly===true?(group.state==="running"?0:group.state==="completed"?counts.completed:counts.error+counts.cancelled):group.records.length})).filter(group=>group.amount);
  }
  const summary=item=>groups(item).map(group=>group.heading(group.amount)).join(" / ");
  // Share the existing task status dot; only running work keeps its own badge.
  function status(item){
    const current=groups(item);
    return current.some(group=>group.state==="error")?"error":current.some(group=>group.state==="completed")?"unread":null;
  }
  function details(item){
    if(item?.backgroundTasksMetadataOnly===true)return groups(item).length?"업무를 열면 백그라운드 작업의 완료 기록을 확인할 수 있어요.":"";
    const currentGroups=groups(item),selected=[...currentGroups.map(group=>group.records[0]),...currentGroups.flatMap(group=>group.records.slice(1))].slice(0,3);
    return selected.map(record=>`${labels[record.state]}: ${record.description.length>160?record.description.slice(0,159)+"…":record.description}`).join("\n");
  }
  function reconcile(item){
    if(!item?.id)return item;
    const candidates=[sessions.find(row=>row.id===item.id),active?.id===item.id?active:null].filter(Boolean);
    const seen=seenIds([item,...candidates]);
    for(const known of candidates)if(Number.isSafeInteger(known.backgroundTasksRevision)&&
      (!Number.isSafeInteger(item.backgroundTasksRevision)||known.backgroundTasksRevision>item.backgroundTasksRevision||
        known.backgroundTasksRevision===item.backgroundTasksRevision&&item.backgroundTasksMetadataOnly===true&&known.backgroundTasksMetadataOnly!==true)){
      item.backgroundTasks=records(known);item.backgroundTasksRevision=known.backgroundTasksRevision;
      item.backgroundTasksMetadataOnly=known.backgroundTasksMetadataOnly===true;item.backgroundUnread=unreadCounts(known);
    }
    if(Array.isArray(item.backgroundTasks))item.backgroundTasks=preserveSeen(records(item),seen);
    return item;
  }
  function icon(chevron=false){
    const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg"),path=document.createElementNS(ns,"path");
    svg.setAttribute("viewBox","0 0 20 20");svg.setAttribute("aria-hidden","true");svg.setAttribute("focusable","false");
    path.setAttribute("d",chevron?"m7 4 6 6-6 6":"M16.1 12.2A6.5 6.5 0 1 1 14.4 5.2 M14.6 2.6v3.7h-3.7");svg.append(path);return svg;
  }
  function badge(item){
    const amount=item?.backgroundTasksMetadataOnly===true?0:count(item);if(!amount)return null;
    const node=el("span",null,"session-background-badge");node.setAttribute("aria-hidden","true");node.dataset.backgroundBadge="running";
    node.append(icon(),el("span",String(amount),"session-background-count"));return node;
  }
  function duration(seconds){
    seconds=Math.max(0,Math.floor(seconds));
    return seconds>=3600?`${Math.floor(seconds/3600)}시간 ${Math.floor(seconds%3600/60)}분`:seconds>=60?`${Math.floor(seconds/60)}분 ${seconds%60}초`:`${seconds}초`;
  }
  function timing(record){
    const end=record.state==="running"?Date.now()/1000:record.finishedAt;
    return record.startedAt&&end&&end>=record.startedAt?duration(end-record.startedAt)+(record.state==="running"?" 경과":""):"";
  }
  function updateRowTime(view){
    setText(view.state,[view.label,timing(view.record)].filter(Boolean).join("  "));
  }
  function updateClock(){
    if(overview?.dialog.open)for(const view of overviewRows.values()){
      if(view.record.state==="running")updateRowTime(view);
    }
    if(!current())return;
    for(const view of views.values()){
      const record=view.record;setText(view.time,timing(record));view.time.hidden=!view.time.textContent;
      const since=record.updatedAt?Math.max(0,Date.now()/1000-record.updatedAt):null;
      const checked=record.state==="running"?`${duration(since)} 전`:new Date(record.updatedAt*1000).toLocaleString("ko-KR");
      setText(view.updated,since===null?"":`마지막 상태 확인 ${checked}`);view.updated.hidden=since===null;
    }
  }
  function syncClock(){
    const running=view=>view.record.state==="running";
    const needed=!document.hidden&&((current()&&[...views.values()].some(running))||
      (overview?.dialog.open&&[...overviewRows.values()].some(running)));
    if(needed&&clock===null)clock=setInterval(updateClock,1000);
    else if(!needed&&clock!==null){clearInterval(clock);clock=null;}
  }
  function reset(id=null){
    globalThis.WorkspaceBackgroundReceipts?.reset();
    if(frame!==null){cancelAnimationFrame(frame);frame=null;}
    if(clock!==null){clearInterval(clock);clock=null;}
    for(const view of views.values())view.card.remove();views.clear();sessionId=id;
    earlier?.remove();earlier=null;
    globalThis.WorkspaceSessionTooltip?.hide();
  }
  function create(record){
    const card=el("section",null,"background-task-card"),detail=el("details"),summary=el("summary"),marker=icon();marker.classList.add("background-task-icon");
    const label=el("span",null,"background-task-label"),separator=el("span",null,"background-task-separator"),name=el("span",null,"background-task-name"),time=el("span",null,"background-task-time"),chevron=icon(true);chevron.classList.add("background-task-chevron");
    summary.append(marker,label,separator,name,time,chevron);
    const content=el("div",null,"background-task-details"),description=el("p"),updated=el("p"),explanation=el("p"),scope=el("p");content.append(description,updated,explanation,scope);detail.append(summary,content);
    const note=el("p",null,"background-task-note");card.append(detail,note);
    const view={card,detail,label,name,time,description,updated,explanation,scope,note,record};
    detail.addEventListener("toggle",()=>{
      if(!detail.open&&view.detachedId&&view.detachedRun!==active?.lastRunId)sync();
    });
    return view;
  }
  function paint(){
    frame=null;if(!current())return;
    const conversation=$("conversation"),children=[...conversation.children].filter(node=>node!==earlier),eligible=records(active);
    const retained=new Set(),anchors=new Map();
    for(const node of children){
      // A file or tool card may extend a visible request, never revive one.
      if(node.dataset.runId&&(isRequestMessage(node)||anchors.has(node.dataset.runId)&&isRequestEvidence(node)))
        anchors.set(node.dataset.runId,node);
    }
    for(const record of eligible){
      // Never attach an old result to the newest request. If history clipped
      // its anchor, keep an unread result accessible without reviving the run.
      const anchor=anchors.get(record.runId);
      const clipped=record.runId&&!anchor,receipt=record.completionReceipt,key=recordKey(record);
      let view=views.get(key);
      // A detached result can stay open while the user is reading it. Never
      // replay seen results or untracked historical snapshots as new notices.
      const detached=!anchor&&["completed","error","cancelled"].includes(record.state);
      const resultId=receipt?.id||record.state;
      if(clipped&&!receipt)continue;
      if(detached&&receipt?.seen!==false){
        if(!view||(receipt&&view.detachedId!==resultId))continue;
        if(view.detachedId===resultId&&view.detachedRun!==active.lastRunId&&!view.detail.open)continue;
      }
      retained.add(key);
      if(!view){view=create(record);views.set(key,view);}view.record=record;
      if(detached&&view.detachedId!==resultId)view.detachedRun=active.lastRunId;
      view.detachedId=detached?resultId:null;
      view.card.dataset.backgroundTaskId=record.id;view.card.dataset.runId=record.runId;view.card.dataset.state=record.state;view.card.dataset.connectionGeneration=record.connectionGeneration;
      if(record.completionReceipt){view.card.dataset.backgroundReceiptId=record.completionReceipt.id;view.card.dataset.backgroundReceiptSeen=String(record.completionReceipt.seen);}
      else{delete view.card.dataset.backgroundReceiptId;delete view.card.dataset.backgroundReceiptSeen;}
      setText(view.label,labels[record.state]);setText(view.name,record.description);setText(view.description,record.description);
      setText(view.scope,record.runId?"":"원래 요청을 확인하지 못한 백그라운드 작업입니다.");view.scope.hidden=!!record.runId;
      setText(view.explanation,record.state==="unknown"?"현재 실행 상태를 확인하지 못했어요.":record.state==="completed"?"백그라운드 작업의 완료를 확인했어요.":record.state==="error"?"백그라운드 작업이 오류로 끝났어요.":record.state==="cancelled"?"백그라운드 작업이 취소됐어요.":"작업 상태가 도착하면 이 기록에 반영됩니다.");
      const canContinue=record.state==="running"&&["idle","done"].includes(active.state)&&!$("send").disabled;
      setText(view.note,canContinue?"작업이 진행되는 동안에도 이 대화에서 다른 요청을 보낼 수 있어요.":"");view.note.hidden=!canContinue;
      if(clipped){
        if(!earlier){
          earlier=el("section",null,"background-earlier-results");
          earlier.append(el("h3","이전 요청의 백그라운드 결과"));
          conversation.append(earlier);
        }
        if(!view.earlierReceipt)earlier.append(view.card);
        view.earlierReceipt=receipt.id;
        continue;
      }
      view.earlierReceipt=null;
      if(!record.runId){
        // Insert once. Later replies must not pull this card down the transcript.
        if(!children.includes(view.card))conversation.append(view.card);
        continue;
      }
      // Multiple tasks in one run stay in receipt order.
      const preceding=[...views.entries()].filter(([other,item])=>other!==key&&retained.has(other)&&item.record.runId===record.runId).at(-1)?.[1].card||anchor;
      if(preceding.nextSibling!==view.card)conversation.insertBefore(view.card,preceding.nextSibling);
    }
    for(const [key,view]of views)if(!retained.has(key)){view.card.remove();views.delete(key);}
    if(earlier&&earlier.children.length===1){earlier.remove();earlier=null;}
    if(views.size)conversation.querySelector(".conversation-empty")?.remove();
    updateClock();syncClock();globalThis.WorkspaceBackgroundReceipts?.changed();
  }
  function sync(){if(current()&&frame===null)frame=requestAnimationFrame(paint);}
  function restore(){sessionId=active?.id||null;sync();}
  function applySession(value,{render=true}={}){
    if(!value||typeof value.id!=="string"||!Array.isArray(value.backgroundTasks))return false;
    const targets=[];const row=sessions.find(item=>item.id===value.id);if(row)targets.push(row);if(active?.id===value.id&&active!==row)targets.push(active);
    const next=preserveSeen(records(value),seenIds(targets)),revision=Number.isSafeInteger(value.backgroundTasksRevision)?value.backgroundTasksRevision:null;let changed=false;
    for(const target of targets){
      if(revision!==null&&Number.isSafeInteger(target.backgroundTasksRevision)&&revision<target.backgroundTasksRevision)continue;
      if(value.backgroundTasksMetadataOnly===true&&Array.isArray(target.backgroundTasks)&&target.backgroundTasksMetadataOnly!==true&&
        (revision===null||Number.isSafeInteger(target.backgroundTasksRevision)&&revision<=target.backgroundTasksRevision))continue;
      if(JSON.stringify(records(target))!==JSON.stringify(next)){target.backgroundTasks=next;changed=true;}
      const metadataOnly=value.backgroundTasksMetadataOnly===true,counts=unreadCounts(value);
      if(target.backgroundTasksMetadataOnly!==metadataOnly||JSON.stringify(target.backgroundUnread)!==JSON.stringify(counts)){
        target.backgroundTasksMetadataOnly=metadataOnly;target.backgroundUnread=counts;changed=true;
      }
      if(revision!==null)target.backgroundTasksRevision=revision;
    }
    if(changed){if(active?.id===value.id)sync();if(render)renderSessions();}
    globalThis.WorkspaceBackgroundReceipts?.changed();
    return changed;
  }
  function acknowledge(id,receiptIds,reply){
    if(typeof id!=="string"||!Array.isArray(receiptIds))return false;
    let changed=reply?.id===id?applySession(reply,{render:false}):false;
    const confirmed=new Set(receiptIds.filter(value=>typeof value==="string"&&/^[a-f0-9]{64}$/.test(value)));
    const targets=[sessions.find(item=>item.id===id),active?.id===id?active:null].filter(Boolean);
    // A reply may predate another task's completion. Merge exact acknowledgements
    // into current records without replacing their newer snapshot or revision.
    for(const target of new Set(targets)){
      const before=records(target),next=preserveSeen(before,confirmed);
      if(JSON.stringify(before)!==JSON.stringify(next)){target.backgroundTasks=next;changed=true;}
    }
    if(changed){if(active?.id===id)sync();renderSessions();}
    globalThis.WorkspaceBackgroundReceipts?.changed();return changed;
  }
  // The overview is a projection of the existing session snapshots. It does
  // not select sessions, fetch transcripts or acknowledge their receipts.
  const overviewRows=new Map(),stopping=new Set();
  let launcher=null,launcherCount=null,overview=null;
  const overviewKey=(id,row)=>JSON.stringify([id,row.connectionGeneration,row.id,row.startedAt]);
  function makeOverview(){
    const dialog=el("dialog",null,"background-overview"),head=el("div",null,"dialog-head");
    dialog.id="background-overview";dialog.setAttribute("aria-labelledby","background-overview-title");
    const title=el("h2","백그라운드 작업"),close=el("button",null,"icon-button");
    close.setAttribute("aria-label","닫기");close.append(materialIcon("close"));
    title.id="background-overview-title";close.type="button";close.onclick=()=>dialog.close();
    const status=el("p",null,"background-overview-status"),list=el("div",null,"background-overview-list");
    status.setAttribute("role","status");head.append(materialIcon("layers"),title,close);dialog.append(head,status,list);document.body.append(dialog);
    dialog.onclose=()=>{
      if(dialog.open)return;
      overviewRows.clear();list.replaceChildren();syncClock();
      globalThis.WorkspaceBackgroundReceipts?.changed();
    };
    return {dialog,status,list};
  }
  function openOverview(){
    if(appClosed||currentMode!=="work")return false;
    overview ||= makeOverview();
    if(!overview.dialog.open){
      overviewRows.clear();overview.list.replaceChildren();
      showDialog(overview.dialog.id);
      globalThis.WorkspaceBackgroundReceipts?.changed();
    }
    refreshOverview();return true;
  }
  async function showRequest(view){
    const {id,record}=view,run=record.runId;
    if(!run||appClosed||!overview.dialog.open)return;
    const missing=()=>toast("원래 요청이 현재 대화의 표시 범위에 없어요.");
    if(active?.id!==id||pendingSelection||secondaryViewOpen()){
      let clipped=false;
      try{
        const opened=await selectSession(id,{canActivate:item=>{
          if(!overview.dialog.open||item.id!==id||sessionKind(item)!=="work")return false;
          clipped=!item.messages?.some(row=>row.role==="user"&&row.runId===run);
          return !clipped;
        }});
        if(!opened){if(clipped)missing();return;}
      }catch(error){if(!appClosed)toast(error.message);return;}
    }
    if(active?.id!==id||!overview.dialog.open||pendingSelection||appClosed)return;
    const target=()=>[...$("conversation").children].find(node=>node.dataset.runId===run&&node.classList.contains("user")&&isRequestMessage(node));
    if(!target()){missing();return;}
    const ticket=selectionGeneration;
    overview.dialog.close();globalThis.WorkspaceStream?.pause();
    requestAnimationFrame(()=>{
      if(appClosed||pendingSelection||selectionGeneration!==ticket||active?.id!==id||secondaryViewOpen()||document.querySelector("dialog[open]"))return;
      const node=target();
      if(!node){missing();return;}
      node.scrollIntoView({block:"center",behavior:"instant"});node.tabIndex=-1;node.focus({preventScroll:true});
      if(!globalThis.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches)
        node.animate?.([{backgroundColor:"var(--accent-tint)"},{backgroundColor:"transparent"}],{duration:1100});
    });
  }
  async function stopOne(view){
    const {id,key,record,stop}=view;
    if(!record.stopToken||stopping.has(key)||appClosed||!overview.dialog.open)return;
    const confirmed=await confirmAction({title:"이 작업만 중지할까요?",danger:true,confirmLabel:"이 작업만 중지",returnFocus:stop,
      message:view.title.textContent+"\n"+record.description+"\n\n같은 업무의 다른 작업은 계속 실행됩니다."});
    if(!confirmed||appClosed||!overview.dialog.open||stopping.has(key)||overviewRows.get(key)!==view||
       view.record.stopToken!==record.stopToken||view.record.state!=="running")return;
    stopping.add(key);refreshOverview();
    try{
      const reply=await api("/api/session/background-stop",{id,taskId:record.id,connectionGeneration:record.connectionGeneration,stopToken:record.stopToken});
      if(!appClosed&&reply?.id===id)applySession(reply);
    }catch(error){if(!appClosed)toast(error.message||"중지 결과를 확인하지 못했어요.");}
    finally{stopping.delete(key);if(!appClosed)refreshOverview();}
  }
  function overviewRow(id,key){
    const card=el("article"),name=el("strong"),title=el("span",null,"bg-owner"),state=el("span",null,"bg-state");
    const copy=el("div",null,"bg-identity"),meta=el("div",null,"bg-meta"),actions=el("div",null,"bg-actions");
    const jump=el("button","요청 보기","bg-jump"),stop=el("button","중지","bg-stop");
    jump.type=stop.type="button";jump.append(materialIcon("arrow"));actions.append(jump,stop);
    meta.append(title,state);copy.append(name,meta);card.append(copy,actions);overview.list.append(card);
    const view={id,key,card,name,title,state,jump,stop};
    jump.onclick=()=>showRequest(view);stop.onclick=()=>stopOne(view);overviewRows.set(key,view);
    return view;
  }
  function refreshOverview(){
    const open=overview?.dialog.open;
    let amount=0,unknown=0;
    const seen=open?new Set():null;
    if(!appClosed&&currentMode==="work")for(const item of sessions){
      if(sessionKind(item)!=="work"||item.backgroundTasksMetadataOnly||!item.backgroundTasks?.length||hiddenSessionIds.has(item.id))continue;
      if(!open){amount+=count(item);continue;}
      for(const record of records(item)){
        const key=overviewKey(item.id,record),running=record.state==="running";
        if(running)amount++;
        else if(record.state==="unknown")unknown++;
        else if(!overviewRows.has(key))continue;
        seen.add(key);
        const view=overviewRows.get(key)||overviewRow(item.id,key);
        view.record=record;view.card.dataset.state=record.state;
        setText(view.name,record.description);setText(view.title,item.title||"업무");
        const pending=running&&(record.stopStatus==="pending"||stopping.has(key));
        view.label=record.state==="unknown"?"상태 확인 필요":record.stopStatus==="unconfirmed"?"중지 결과 확인 필요":pending?"중지 요청 중":labels[record.state].replace("백그라운드 ","");
        updateRowTime(view);
        view.jump.disabled=!record.runId;view.jump.title=record.runId?"원래 요청으로 이동":"원래 요청을 확인할 수 없어요.";
        view.stop.hidden=!running||!record.stopToken||pending;
        view.card.dataset.pending=String(!!pending);
      }
    }
    if(!launcher&&amount){
      const add=$("task-group-create");
      if(add?.parentElement){
        launcher=el("button",null,"background-overview-open");launcher.type="button";
        launcherCount=el("span");
        launcher.append(materialIcon("layers"),launcherCount);
        launcher.title="백그라운드 작업\n실행 중인 작업을 모아 보고 원래 요청으로 이동합니다.";
        launcher.setAttribute("aria-haspopup","dialog");launcher.onclick=openOverview;
        add.parentElement.insertBefore(launcher,add);
      }
    }
    if(launcher){
      launcher.hidden=!amount;setText(launcherCount,String(amount));
      launcher.setAttribute("aria-label","백그라운드 작업 "+amount+"개 실행 중");
    }
    if(!open)return;
    for(const [key,view]of overviewRows)if(!seen.has(key)){view.card.remove();overviewRows.delete(key);}
    syncClock();
    setText(overview.status,!overviewRows.size?"실행 중인 백그라운드 작업이 없어요.":
      "실행 중 "+amount+"개"+(unknown?"  /  상태 확인 필요 "+unknown+"개":""));
  }
  document.addEventListener("visibilitychange",()=>{updateClock();syncClock();});
  globalThis.addEventListener("pagehide",()=>reset());
  return {records,running,count,unread,badge,status,summary,details,reconcile,reset,restore,sync,applySession,acknowledge,openOverview,refreshOverview};
})();
