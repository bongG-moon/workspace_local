"use strict";

// CLI task receipts are the only source of background state. A reply promising
// later work, a long tool call, or a foreground result never creates a task.
globalThis.WorkspaceBackgroundTasks = (() => {
  const LIMIT=256, views=new Map(),agentViews=new Map(),overviewAgents=new Map();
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
      record.type=text(value.type,60);
      record.nativeRunId=text(value.nativeRunId,200);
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
  // Foreground work contributes to the visible count, never to the
  // background inbox, stop actions or connection lifecycle.
  const waiting=item=>(item?.agentTasks||[]).filter(row=>row.mode==="foreground"&&row.state==="running"&&row.runId);
  const count=item=>running(item).length+waiting(item).length;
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
  const summary=item=>{
    const n=waiting(item).length;
    return [n?`Claude가 서브에이전트 ${n}개의 결과를 기다리고 있어요`:"",...groups(item).map(group=>group.heading(group.amount))].filter(Boolean).join(" / ");
  };
  // Share the existing task status dot; only running work keeps its own badge.
  function status(item){
    const current=groups(item);
    return current.some(group=>group.state==="error")?"error":current.some(group=>group.state==="completed")?"unread":null;
  }
  function details(item){
    if(item?.backgroundTasksMetadataOnly===true)return groups(item).length?"업무를 열면 백그라운드 작업의 완료 기록을 확인할 수 있어요.":"";
    const currentGroups=groups(item),selected=[...currentGroups.map(group=>group.records[0]),...currentGroups.flatMap(group=>group.records.slice(1))].slice(0,3);
    return [...waiting(item),...selected].slice(0,3).map(record=>`${record.mode==="foreground"?"서브에이전트":labels[record.state]}: ${record.description.length>160?record.description.slice(0,159)+"…":record.description}`).join("\n");
  }
  function reconcile(item){
    if(!item?.id)return item;
    const candidates=[sessions.find(row=>row.id===item.id),active?.id===item.id?active:null].filter(Boolean);
    const seen=seenIds([item,...candidates]);
    for(const known of candidates)if(Number.isSafeInteger(known.backgroundTasksRevision)&&
      (!Number.isSafeInteger(item.backgroundTasksRevision)||known.backgroundTasksRevision>item.backgroundTasksRevision||
        known.backgroundTasksRevision===item.backgroundTasksRevision&&item.backgroundTasksMetadataOnly===true&&known.backgroundTasksMetadataOnly!==true)){
      item.backgroundTasks=records(known);item.backgroundTasksRevision=known.backgroundTasksRevision;
      item.agentTasks=known.agentTasks||[];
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
  // Match only records from the same request and connection. Task receipts
  // remain authoritative for promoted agents and own their read/unread state.
  function projectAgents(item,tasks,anchors=null){
    const groups=new Map(),matched=new Set(),byTask=new Map(),byTool=new Map();
    const key=(row,id)=>JSON.stringify([row.connectionGeneration,row.runId,id]);
    for(const task of tasks)if(task.type==="local_agent"){
      byTask.set(key(task,task.id),task);
      if(task.toolUseId)byTool.set(key(task,task.toolUseId),task);
    }
    function include(row){
      if(!row.runId||anchors&&!anchors.has(row.runId))return false;
      const k=JSON.stringify([item.id,row.connectionGeneration,row.runId]);
      if(!groups.has(k))groups.set(k,{runId:row.runId,rows:[]});
      groups.get(k).rows.push(row);return true;
    }
    for(const agent of item.agentTasks||[]){
      if(!agent.runId||!agent.id)continue;
      const task=agent.taskId?byTask.get(key(agent,agent.taskId)):byTool.get(key(agent,agent.toolUseId));
      if(task&&agent.nativeRunId&&task.nativeRunId&&task.nativeRunId!==agent.nativeRunId)continue;
      const row=task?{...agent,...task,id:agent.id,mode:"background",startedAt:agent.startedAt||task.startedAt,
        description:agent.description||task.description}:agent;
      if(include(row)&&task)matched.add(task);
    }
    const plain=tasks.filter(task=>!matched.has(task)&&!(task.type==="local_agent"&&include({...task,mode:"background"})));
    return {plain,groups};
  }
  const agentStates={running:"실행 중",completed:"완료",error:"실패",cancelled:"취소",unknown:"상태 미확인"};
  function agentIcon(chevron=false){
    const svg=icon(chevron);
    svg.classList.add(chevron?"agent-arrow":"agent-tree");
    if(!chevron)svg.firstChild.setAttribute("d","M8 2h4v4H8zM2 14h5v4H2zM13 14h5v4h-5zM10 6v4M4.5 14v-4h11v4");
    return svg;
  }
  function createAgentGroup(inOverview,recent=false){
    const card=el("section",null,"agent-group"),detail=el("details"),head=el("summary");
    const number=el("span",null,"agent-number"),counts=el("span",null,"agent-counts");
    const label=el("span",recent?"최근 완료한 작업 보기":"서브에이전트","agent-heading");
    label.append(number);head.append(agentIcon(),label,counts,agentIcon(true));
    detail.append(head);card.append(detail);
    const view={card,detail,number,counts,rows:new Map(),inOverview,recent};
    if(inOverview){
      const owner=el("div",null,"agent-owner"),actions=el("div",null,"bg-actions");
      view.title=el("strong");
      const jump=el("button","요청 보기","bg-jump");jump.type="button";jump.append(materialIcon("arrow"));
      jump.title="원래 요청으로 이동";jump.onclick=()=>showRequest(view);
      actions.append(jump);owner.append(view.title,actions);card.prepend(owner);
      if(recent)card.classList.add("agent-recent");
      else detail.open=true;
    }
    detail.addEventListener("toggle",()=>{
      if(recent){
        label.replaceChildren(detail.open?"최근 완료한 작업 접기":"최근 완료한 작업 보기",number);
        if(detail.open)paintAgents(view,view.record);
        return;
      }
      updateAgentTimes(view);syncClock();globalThis.WorkspaceBackgroundReceipts?.changed();
    });
    return view;
  }
  function createAgentRow(){
    const node=el("details",null,"agent-row"),summary=el("summary");
    const name=el("span",null,"agent-name"),latest=el("span",null,"agent-latest");
    const copy=el("span",null,"agent-copy"),meta=el("span",null,"agent-meta");
    const state=el("span",null,"agent-state"),elapsed=el("span",null,"agent-time");
    const marker=el("span",null,"agent-marker");marker.setAttribute("aria-hidden","true");
    copy.append(name,latest);meta.append(state,elapsed);summary.append(marker,copy,meta,agentIcon(true));
    const body=el("div",null,"agent-activity"),mode=el("span"),kind=el("span"),heading=el("div"),list=el("ol");
    heading.append(mode,kind);body.append(heading,list);node.append(summary,body);
    const row={node,name,latest,state,elapsed,mode,kind,list};
    node.addEventListener("toggle",()=>{if(node.open)paintActivity(row);});
    return row;
  }
  function paintActivity(row){
    const r=row.record,background=r.mode==="background",live=r.state==="running";
    setText(row.mode,background?"백그라운드 작업":live?"Claude가 결과를 기다리고 있어요":"답변 전 실행한 작업");
    setText(row.kind,r.agentType==="general-purpose"?"일반 에이전트":text(r.agentType,64));
    const events=[{at:r.startedAt,label:"작업 시작"},...(r.activities||[])];
    if(!live)events.push({at:r.finishedAt||r.updatedAt,label:agentStates[r.state]});
    const fingerprint=JSON.stringify(events);if(row.fingerprint===fingerprint)return;
    row.fingerprint=fingerprint;
    row.list.replaceChildren(...events.map(({at,label})=>{
      const li=el("li"),time=stamp(at)?new Date(at*1000).toTimeString().slice(0,8):"";
      li.append(el("time",time),el("span",text(label,240)));return li;
    }));
  }
  function updateAgentTimes(view){
    if(!view.detail.open)return;
    for(const row of view.rows.values())setText(row.elapsed,timing(row.record).replace(/ 경과$/,""));
  }
  function paintAgents(view,group){
    const {rows}=group,counts=new Map(),keep=new Set();
    view.card.dataset.runId=group.runId;
    view.card.classList.toggle("agent-compact",rows.length>4);
    if(!view.recent)setText(view.number,rows.length+"개");
    const summaryOnly=view.recent&&!view.detail.open&&!view.rows.size;
    for(const record of rows){
      const state=record.state;
      counts.set(state,(counts.get(state)||0)+1);
      if(summaryOnly)continue;
      const key=record.id;keep.add(key);
      let row=view.rows.get(key);
      if(!row){
        row=createAgentRow();view.rows.set(key,row);view.detail.append(row.node);
      }
      row.record=record;
      const node=row.node;
      node.dataset.state=state;node.dataset.mode=record.mode;
      const receipt=record.completionReceipt;
      if(receipt&&!view.inOverview){
        node.dataset.backgroundReceiptId=receipt.id;node.dataset.backgroundReceiptSeen=String(receipt.seen);
      }else{delete node.dataset.backgroundReceiptId;delete node.dataset.backgroundReceiptSeen;}
      const name=text(record.description,1000)||text(record.agentType,64)||"서브에이전트";
      setText(row.name,name);
      const latest=record.activities?.at(-1)?.label;
      const mode=record.mode==="background"?"백그라운드":state==="running"?"Claude가 결과를 기다려요":"답변 전 실행";
      setText(row.latest,latest?mode+"　"+text(latest,240):mode);
      setText(row.state,agentStates[state]);
      if(node.open)paintActivity(row);
    }
    for(const [key,row] of view.rows)if(!keep.has(key)){row.node.remove();view.rows.delete(key);}
    view.running=counts.has("running");
    const key=Object.keys(agentStates).map(state=>counts.get(state)||0).join("/");
    if(view.summaryKey!==key){
      view.counts.replaceChildren(...Object.keys(agentStates).filter(state=>counts.has(state)).map(state=>{
        const span=el("span",counts.get(state)+"개 "+agentStates[state]);span.dataset.state=state;return span;
      }));
      view.summaryKey=key;
    }
    updateAgentTimes(view);
  }
  function updateRowTime(view){
    setText(view.state,[view.label,timing(view.record)].filter(Boolean).join("  "));
  }
  function updateClock(){
    if(overview?.dialog.open)for(const view of overviewAgents.values())updateAgentTimes(view);
    if(current())for(const view of agentViews.values())updateAgentTimes(view);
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
    const activeGroup=view=>view.detail.open&&view.running;
    const needed=!document.hidden&&((current()&&([...views.values()].some(running)||[...agentViews.values()].some(activeGroup)))||
      (overview?.dialog.open&&([...overviewRows.values()].some(running)||[...overviewAgents.values()].some(activeGroup))));
    if(needed&&clock===null)clock=setInterval(updateClock,1000);
    else if(!needed&&clock!==null){clearInterval(clock);clock=null;}
  }
  function reset(id=null){
    globalThis.WorkspaceBackgroundReceipts?.reset();
    if(frame!==null){cancelAnimationFrame(frame);frame=null;}
    if(clock!==null){clearInterval(clock);clock=null;}
    for(const view of views.values())view.card.remove();views.clear();sessionId=id;
    for(const view of agentViews.values())view.card.remove();agentViews.clear();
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
    const projection=projectAgents(active,eligible,anchors);
    for(const record of projection.plain){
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
    for(const [key,group] of projection.groups){
      const view=agentViews.get(key)||createAgentGroup(false);
      agentViews.set(key,view);paintAgents(view,group);
      const anchor=anchors.get(group.runId);
      let after=anchor;
      while(after.nextSibling?.dataset?.runId===group.runId&&after.nextSibling.classList.contains("background-task-card"))after=after.nextSibling;
      if(after.nextSibling!==view.card)conversation.insertBefore(view.card,after.nextSibling);
    }
    for(const [key,view] of agentViews)if(!projection.groups.has(key)){view.card.remove();agentViews.delete(key);}
    globalThis.WorkspaceToolActivity?.syncAgentGroups?.(projection.groups);
    if(earlier&&earlier.children.length===1){earlier.remove();earlier=null;}
    if(views.size||agentViews.size)conversation.querySelector(".conversation-empty")?.remove();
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
      if(Array.isArray(value.agentTasks)&&JSON.stringify(target.agentTasks||[])!==JSON.stringify(value.agentTasks)){
        target.agentTasks=value.agentTasks;changed=true;
      }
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
      overviewRows.clear();overviewAgents.clear();overview.recent=null;list.replaceChildren();syncClock();
      globalThis.WorkspaceBackgroundReceipts?.changed();
    };
    return {dialog,status,list};
  }
  function openOverview(){
    if(appClosed||currentMode!=="work")return false;
    overview ||= makeOverview();
    if(!overview.dialog.open){
      overviewRows.clear();overviewAgents.clear();overview.recent=null;overview.list.replaceChildren();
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
  // A history preview is separate from live views. It cannot keep a finished
  // group alive, affect the launcher or acknowledge a completion receipt.
  function showRecentAgents(groups){
    let latest=null;
    if(groups)for(const [key,group] of groups){
      for(const row of group.rows){
        if(row.state!=="completed")continue;
        const at=stamp(row.finishedAt)||stamp(row.updatedAt);
        if(at&&(!latest||at>latest.at))latest={key,group,at};
      }
    }
    if(overview.recent&&overview.recent.recentKey!==latest?.key){
      overview.recent.card.remove();overview.recent=null;
    }
    if(!latest)return;
    if(!overview.recent){
      const view=createAgentGroup(true,true);
      view.recentKey=latest.key;view.id=active.id;
      overview.recent=view;overview.list.append(view.card);
    }
    const view=overview.recent;
    if(view.at!==latest.at){
      view.at=latest.at;
      setText(view.number,new Date(latest.at*1000).toLocaleString("ko-KR",{month:"short",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false}));
    }
    setText(view.title,active.title||"업무");
    view.record=latest.group;
    paintAgents(view,latest.group);
  }
  function refreshOverview(){
    const open=overview?.dialog.open;
    let amount=0,unknown=0,foreground=0,currentGroups=null;
    const seen=open?new Set():null;
    if(!appClosed&&currentMode==="work")for(const item of sessions){
      if(sessionKind(item)!=="work"||item.backgroundTasksMetadataOnly||(!item.backgroundTasks?.length&&!item.agentTasks?.length)||hiddenSessionIds.has(item.id))continue;
      amount+=count(item);foreground+=waiting(item).length;
      if(!open)continue;
      const projection=projectAgents(item,records(item));
      if(item.id===active?.id&&!pendingSelection)currentGroups=projection.groups;
      for(const [key,group] of projection.groups){
        if(!group.rows.some(row=>row.state==="running"||row.state==="unknown")&&!overviewAgents.has(key))continue;
        seen.add(key);
        unknown+=group.rows.filter(row=>row.state==="unknown").length;
        const view=overviewAgents.get(key)||createAgentGroup(true);
        if(!overviewAgents.has(key)){overviewAgents.set(key,view);overview.list.append(view.card);}
        setText(view.title,item.title||"업무");
        view.id=item.id;view.record=group;
        paintAgents(view,group);
      }
      for(const record of projection.plain){
        const key=overviewKey(item.id,record),running=record.state==="running";
        if(record.state==="unknown")unknown++;
        else if(!running&&!overviewRows.has(key))continue;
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
        launcher.title="백그라운드 작업\nClaude가 기다리는 서브에이전트도 함께 확인합니다.";
        launcher.setAttribute("aria-haspopup","dialog");launcher.onclick=openOverview;
        add.parentElement.insertBefore(launcher,add);
      }
    }
    if(launcher){
      launcher.hidden=!amount;setText(launcherCount,String(amount));
      launcher.setAttribute("aria-label",(foreground?"서브에이전트와 백그라운드 작업 ":"백그라운드 작업 ")+amount+"개 실행 중");
    }
    if(!open)return;
    for(const [key,view]of overviewRows)if(!seen.has(key)){view.card.remove();overviewRows.delete(key);}
    for(const [key,view]of overviewAgents)if(!seen.has(key)){view.card.remove();overviewAgents.delete(key);}
    showRecentAgents(!seen.size&&!amount?currentGroups:null);
    syncClock();
    setText(overview.status,overview.recent?"실행 중인 작업이 없어요. 현재 업무의 서브에이전트 기록입니다.":!overviewRows.size&&!overviewAgents.size?"실행 중인 백그라운드 작업이 없어요.":
      "실행 중 "+amount+"개"+(foreground?"  /  Claude가 "+foreground+"개 작업의 결과를 기다려요":"")+(unknown?"  /  상태 확인 필요 "+unknown+"개":""));
  }
  document.addEventListener("visibilitychange",()=>{updateClock();syncClock();});
  globalThis.addEventListener("pagehide",()=>reset());
  return {records,running,count,unread,badge,status,summary,details,reconcile,reset,restore,sync,applySession,acknowledge,openOverview,refreshOverview};
})();
