"use strict";

// A bounded view of CLI evidence, never an inferred plan or a tool runner.
globalThis.WorkspaceToolActivity = (() => {
  const LIMIT=80, PREVIEW=6, records=new Map(), groups=new Map(), assignments=new Map(), placements=new Map();
  let messageInfo=new WeakMap(), messageSequence=0;
  const states={requested:"요청됨",running:"실행 중",completed:"결과 수신",error:"오류",interrupted:"결과 미확인"};
  const pending=record=>record.state==="requested"||record.state==="running";
  const text=(value,limit)=>typeof value==="string"?value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g,"").slice(0,limit):"";
  const phases=new Set(["receiving","tool_preparing","tool_requested","tool_running","tool_result","answering","delegated","compacting"]);
  const setText=(node,value)=>{if(node.textContent!==value)node.textContent=value;};
  // Use recorded identifiers only; names and descriptions are not evidence of a type.
  function toolKind(name){
    return name==="Skill"?"skill":/^mcp__[A-Za-z0-9_.:-]+__[A-Za-z0-9_.:-]+$/.test(name)?"mcp":"tool";
  }
  function setToolLabel(element,value){
    const name=text(value,160);element.hidden=!name;
    if(element.dataset.toolName===name&&element.querySelector(".tool-name"))return;
    const kind=toolKind(name),label={skill:"스킬",mcp:"MCP",tool:"도구"}[kind];
    element.dataset.toolName=name;element.dataset.toolKind=kind;element.classList.add("tool-identity");
    element.title=name?`${label}: ${name}`:"";
    element.replaceChildren(el("span",label,"tool-category-label"),el("span",name,"tool-name"));
  }
  const stateIcons={requested:"clock",running:"activity-running",completed:"check",error:"activity-error",interrupted:"activity-interrupted"};
  function icon(name){
    const svg=document.createElementNS?.("http://www.w3.org/2000/svg","svg")||el("svg"),use=document.createElementNS?.("http://www.w3.org/2000/svg","use")||el("use");
    svg.classList.add("icon");svg.setAttribute("viewBox","0 0 24 24");svg.setAttribute("aria-hidden","true");svg.setAttribute("focusable","false");use.setAttribute("href","#i-"+name);svg.append(use);return svg;
  }
  let sessionId=null,liveRun=null,previousState="idle",baseLabel="",reportedLabel="",actualActivity=null,ignoredRuns=new Set();
  const current=()=>sessionId&&sessionId===active?.id;
  const runKey=record=>record.runId||"legacy";
  const key=record=>`${runKey(record)}:${record.id}`;
  const forRun=run=>[...records.values()].filter(record=>runKey(record)===run);
  const busyRun=run=>["starting","running","stopping","approval","question"].includes(active?.state)&&
    (run==="legacy"||run===active?.lastRunId||run===liveRun);
  // Kept for execution-view compatibility: completion never hides evidence.
  const hasCompactRun=()=>false;
  const stamp=value=>typeof value==="number"&&Number.isFinite(value)&&value>0&&value<1e12?value:null;
  function messageRendered(article,message){
    if(!current()||!article||!["user","assistant"].includes(message?.role))return;
    const previous=messageInfo.get(article)||{id:++messageSequence};
    const createdAt=stamp(message.createdAt);
    messageInfo.set(article,{...previous,createdAt:createdAt??previous.createdAt??null});
  }
  function reset(id=null){
    sessionId=id;liveRun=null;previousState="idle";baseLabel="";reportedLabel="";actualActivity=null;ignoredRuns=new Set();
    for(const group of groups.values())group.card.remove();
    records.clear();groups.clear();assignments.clear();placements.clear();messageInfo=new WeakMap();messageSequence=0;
    for(const id of ["tool-activity-badge","tool-activity-open"]){const node=$(id);if(node){node.hidden=true;node.textContent="";}}
    if($("status-text"))$("status-text").title="";
  }
  function placementFor(record,restoring){
    const run=runKey(record),messages=[...$("conversation").children].filter(node=>
      (node.classList.contains("user")||node.classList.contains("assistant"))&&(run==="legacy"?!node.dataset.runId:node.dataset.runId===run));
    const replies=messages.filter(node=>node.classList.contains("assistant")),time=stamp(record.startedAt);
    let anchor=null,before=null,uncertain=false;
    if(restoring&&(!time||replies.some(node=>!stamp(messageInfo.get(node)?.createdAt)))){
      // Old transcripts have no message timestamps. Keep their recorded tool
      // order beside the request, without pretending to know the interleave.
      before=replies[0]||null;anchor=messages.find(node=>node.classList.contains("user"))||null;uncertain=true;
    }else{
      const eligible=messages.filter(node=>node.classList.contains("user")||!time||!stamp(messageInfo.get(node)?.createdAt)||messageInfo.get(node).createdAt<=time);
      anchor=eligible[eligible.length-1]||null;before=anchor?null:messages[0]||null;
    }
    if(anchor&&!messageInfo.has(anchor))messageInfo.set(anchor,{id:++messageSequence,createdAt:null});
    const id=run+":"+(anchor?messageInfo.get(anchor).id:"before");
    if(!placements.has(id))placements.set(id,{id,run,anchor,before,uncertain,restoring});
    return id;
  }
  function row(record,view){
    if(!view){
      const item=el("li",null,"tool-activity-row"),marker=el("span",null,"tool-activity-marker"),copy=el("div",null,"tool-activity-copy"),heading=el("div",null,"tool-activity-action");
      const action=el("strong"),tool=el("span",null,"tool-activity-tool"),target=el("span",null,"tool-activity-target"),child=el("small","추가 작업자","tool-activity-child"),state=el("span",null,"tool-activity-state");
      marker.setAttribute("aria-hidden","true");marker.append(icon(stateIcons[record.state]));heading.append(action,tool,child);copy.append(heading,target);item.append(marker,copy,state);item.dataset.activityId=record.id;
      view={item,marker,markerUse:marker.querySelector("use"),action,tool,target,child,state};
    }
    view.item.dataset.state=record.state;
    const symbol="#i-"+stateIcons[record.state];if(view.markerUse.getAttribute("href")!==symbol)view.markerUse.setAttribute("href",symbol);
    setText(view.action,record.action||"도구 사용");setToolLabel(view.tool,record.tool);setText(view.target,record.target);view.target.hidden=!record.target;view.target.title=record.target;
    view.target.dataset.toolKind=record.tool==="Skill"?"skill":"";
    view.child.hidden=!record.parentToolUseId;setText(view.state,states[record.state]);return view;
  }
  function preview(group,rows){
    // Retain pending work even when newer, completed calls fill the preview.
    const chosen=new Set(rows.filter(pending).slice(-PREVIEW).map(key));
    for(const record of [...rows].reverse()){if(chosen.size>=PREVIEW)break;chosen.add(key(record));}
    const shown=rows.filter(record=>chosen.has(key(record))),elements=[];
    for(const id of group.views.keys())if(!chosen.has(id)){group.views.get(id).item.remove();group.views.delete(id);}
    for(const record of shown){const id=key(record),view=row(record,group.views.get(id));group.views.set(id,view);elements.push(view.item);}
    elements.forEach((item,index)=>{if(group.list.children[index]!==item)group.list.insertBefore(item,group.list.children[index]||null);});
    const waiting=rows.filter(pending).length;
    group.note.hidden=rows.length<=PREVIEW&&!group.clipped;
    setText(group.note,waiting>PREVIEW?`진행·대기 ${waiting}개 중 ${PREVIEW}개 표시 · 나머지는 자세히 보기`:"최근 활동과 진행 중인 도구를 표시합니다. 이전 활동은 자세히 보기에서 확인하세요.");
  }
  function openDetails(group){
    if(!current())return;
    if(group.run!=="legacy"&&globalThis.WorkspaceProgressView?.open(group.run))return;
    group.collapsed=false;setCollapsed(group);group.note.hidden=false;
    setText(group.note,"이 요청의 상세 기록을 찾지 못했어요. 남아 있는 도구 활동을 아래에서 확인해 주세요.");
  }
  function place(group){
    const conversation=$("conversation"),children=[...conversation.children];let position=children.indexOf(group.anchor);
    if(position>=0){
      // The independent request reader stays directly with its user message.
      if(group.anchor.classList.contains("user")&&children[position+1]?.classList.contains("request-record-slot")&&children[position+1].dataset.runId===group.card.dataset.runId)position++;
      if(children[position+1]!==group.card)conversation.insertBefore(group.card,children[position+1]||null);
    }
    else if(group.before&&children.includes(group.before)){if(children[children.indexOf(group.before)-1]!==group.card)conversation.insertBefore(group.card,group.before);}
    else if(!children.includes(group.card))conversation.append(group.card);
  }
  function summaryTools(group,rows){
    const unique=new Map();
    for(const record of rows){const id=record.tool+"\u001f"+(record.tool==="Skill"?record.target:"");if(!unique.has(id))unique.set(id,record);}
    const values=[...unique.values()],signature=JSON.stringify(values.slice(0,3).map(record=>[record.tool,record.target]))+values.length;
    if(group.tools.dataset.signature===signature)return;
    group.tools.dataset.signature=signature;group.tools.replaceChildren();
    for(const record of values.slice(0,3)){
      const label=el("span",null,"tool-activity-summary-tool");setToolLabel(label,record.tool);
      if(record.tool==="Skill"&&record.target){label.append(el("span",record.target,"tool-activity-summary-skill"));label.title=`Skill: ${record.target}`;}
      group.tools.append(label);
    }
    if(values.length>3)group.tools.append(el("span",`+${values.length-3}`,"tool-activity-summary-more"));
  }
  function refreshGroup(id,rows){
    let group=groups.get(id);
    if(!rows.length){group?.card.remove();groups.delete(id);placements.delete(id);return;}
    if(!group){
      const location=placements.get(id),card=el("article",null,"message tool-activity-card"),panel=el("section",null,"tool-activity-detail"),heading=el("div",null,"tool-activity-summary");
      const toggle=el("button",null,"tool-activity-toggle"),symbol=el("span",null,"tool-activity-symbol"),title=el("span","도구/스킬 활동","tool-activity-title"),count=el("span",null,"tool-activity-count"),status=el("span",null,"tool-activity-group-state"),list=el("ol",null,"tool-activity-list");symbol.append(icon("activity"));
      const footer=el("div",null,"tool-activity-footer"),note=el("span",null,"tool-activity-note"),button=el("button","상세 기록","text-button tool-activity-details-open tool-activity-records-open"),tools=el("div",null,"tool-activity-summary-tools");
      toggle.type=button.type="button";button.setAttribute("aria-label","이 요청의 도구와 스킬 상세 기록 보기");symbol.setAttribute("aria-hidden","true");
      card.dataset.runId=location.run==="legacy"?"":location.run;card.dataset.activityGroup=id;
      toggle.append(symbol,title,document.createTextNode(" · "),count,document.createTextNode(" · "),status);heading.append(toggle,button,tools);footer.append(note);panel.append(heading,list,footer);card.append(panel);
      group={...location,card,title,count,status,list,note,button,footer,toggle,tools,views:new Map(),clipped:false,collapsed:location.restoring&&!busyRun(location.run)};
      groups.set(id,group);button.onclick=()=>openDetails(group);toggle.onclick=()=>{group.collapsed=!group.collapsed;setCollapsed(group);};place(group);
    }
    setText(group.count,`${rows.length}건${group.clipped?" 이상":""}`);
    const open=rows.filter(pending),errors=rows.filter(record=>record.state==="error"),unknown=rows.filter(record=>record.state==="interrupted");
    setText(group.status,open.length?`${open.some(record=>record.state==="running")?"진행·대기":"요청"} ${open.length}건`:errors.length?`오류 ${errors.length}건`:unknown.length?"일부 결과 미확인":"결과 수신");
    group.card.dataset.activityState=open.length?"pending":errors.length?"error":unknown.length?"interrupted":"completed";
    group.card.dataset.messageSize=String(rows.reduce((sum,record)=>sum+record.tool.length+record.action.length+record.target.length,0));
    summaryTools(group,rows);preview(group,rows);
    if(group.uncertain){group.note.hidden=false;setText(group.note,"이전 기록에는 메시지 시각이 없어 요청 안의 정확한 순서를 확인할 수 없어요.");}
    setCollapsed(group);
    if(typeof boundConversation==="function")boundConversation(group.card);
  }
  function setCollapsed(group){
    group.card.classList.toggle("is-collapsed",group.collapsed);group.toggle.setAttribute("aria-expanded",String(!group.collapsed));
    group.list.hidden=group.footer.hidden=group.collapsed;
  }
  function refreshRun(run){
    const selected=new Map();
    for(const record of forRun(run)){const id=assignments.get(key(record));if(id){if(!selected.has(id))selected.set(id,[]);selected.get(id).push(record);}}
    for(const [id,group]of groups)if(group.run===run&&!selected.has(id))refreshGroup(id,[]);
    for(const [id,rows]of selected)refreshGroup(id,rows);
    globalThis.WorkspaceExecutionView?.syncActivityVisibility?.();
    globalThis.WorkspaceProgressView?.activityChanged?.();
    globalThis.WorkspaceRequestTiming?.sync?.(run==="legacy"?undefined:run);
  }
  function sync(){
    const badge=$("tool-activity-badge"),button=$("tool-activity-open"),status=$("status-text");
    if(!badge||!button||!status)return;
    badge.hidden=true;button.hidden=true;status.title="";
    if(!current())return;
    const run=liveRun||(!["starting","running","approval","question"].includes(active.state)?active.lastRunId:null),rows=run?forRun(run):[];
    if(rows.length&&!hasCompactRun(run)){button.hidden=false;button.textContent=globalThis.WorkspaceProgressView?"이번 요청 기록":`활동 ${rows.length}`;button.setAttribute("aria-label","이번 요청 기록 보기");button.onclick=()=>{
      if(!current())return;const group=[...groups.values()].find(group=>group.run===run);if(!group)return;
      openDetails(group);
    };}
    // Waiting for a person, a terminal state, and setting changes always win.
    if(active.choice){status.textContent="다음 단계 선택을 기다려요";return;}
    if(active.state!=="running"||!liveRun||$("requests").children.length){if(baseLabel)status.textContent=baseLabel;return;}
    if(actualActivity?.runId===liveRun){
      setText(status,actualActivity.label);status.title=actualActivity.tool?`${actualActivity.tool} · ${actualActivity.label}`:"";
      if(actualActivity.tool){setText(badge,actualActivity.tool);badge.title=actualActivity.tool;badge.hidden=false;}return;
    }
    if(reportedLabel){status.textContent=reportedLabel;return;}
    const live=forRun(liveRun),waiting=live.filter(pending),record=waiting.filter(item=>item.state==="running").pop()||waiting[waiting.length-1]||live[live.length-1];
    if(!record){if(baseLabel)status.textContent=baseLabel;return;}
    const phase=record.state==="requested"?"요청":record.state==="running"?"실행 중":record.state==="completed"?"최근 응답":record.state==="error"?"오류 확인":"결과 미확인";
    const action=record.action||"도구 사용",target=record.target?` · ${record.target}`:"",more=waiting.length>1?` · 다른 도구 ${waiting.length-1}개`:"";
    const ongoing=record.state==="running"?`${action} 중`:action.endsWith("요청")?action:`${action} 요청`;
    status.textContent=pending(record)?`${ongoing}${target}${more}`:`${phase}: ${action}${target}`;
    status.title=`${record.tool} · ${status.textContent}`;badge.textContent=record.tool;badge.title=record.tool;badge.hidden=false;
  }
  function statusChanged(state,label,runId){
    if(!current())return;
    const stateChanged=previousState!==state;
    if(label)baseLabel=label;
    if((state==="starting"||state==="running")&&!["starting","running","approval","question"].includes(previousState)){
      ignoredRuns=new Set([...records.values()].map(runKey));if(liveRun)ignoredRuns.add(liveRun);
      liveRun=null;reportedLabel="";actualActivity=null;
    }
    if(runId&&!ignoredRuns.has(runId)){if(liveRun!==runId)actualActivity=null;liveRun=runId;}
    if(state!=="running")reportedLabel="";
    if(state==="running"&&label&&![statusLabels.running,"요청을 처리하고 있어요"].includes(label)){reportedLabel=label;actualActivity=null;}
    previousState=state;
    if(["done","stopped","error","idle"].includes(state)){
      reportedLabel="";actualActivity=null;if(active)active.runActivity=null;
      const changed=new Set();for(const [id,record]of records)if(pending(record)){records.set(id,{...record,state:"interrupted"});changed.add(runKey(record));}
      for(const run of changed)refreshRun(run);
      if(active)active.toolActivity=[...records.values()];
    }
    // Status changes keep every segment and the user-selected disclosure state.
    if(stateChanged)for(const run of new Set([...records.values()].map(runKey)))refreshRun(run);
    sync();
  }
  function runActivity(value){
    if(!current()||!["starting","running","approval","question"].includes(active.state)||!value||!phases.has(value.phase))return false;
    const runId=text(value.runId,64),label=text(value.label,300);
    if(!runId||!label||ignoredRuns.has(runId)||runId!==active.lastRunId||typeof value.updatedAt!=="number"||!Number.isFinite(value.updatedAt)||value.updatedAt<0)return false;
    if(actualActivity?.runId===runId&&value.updatedAt<actualActivity.updatedAt)return false;
    const next={runId,label,phase:value.phase,updatedAt:value.updatedAt,tool:text(value.tool,160)};
    const changed=!actualActivity||actualActivity.runId!==runId||actualActivity.label!==label||actualActivity.tool!==next.tool||actualActivity.phase!==next.phase;
    actualActivity=next;active.runActivity={...actualActivity};liveRun=runId;reportedLabel="";if(changed)sync();return true;
  }
  function render(value,restoring=false){
    if(!current()||!value||!states[value.state]||typeof value.id!=="string"||!value.id||typeof value.tool!=="string"||!value.tool)return;
    const record={id:text(value.id,160),tool:text(value.tool,160),state:value.state,action:text(value.action,100),target:text(value.target,240),runId:text(value.runId,64),parentToolUseId:text(value.parentToolUseId,160),startedAt:value.startedAt,finishedAt:value.finishedAt};
    const id=key(record),old=records.get(id);if(old&&!pending(old))return;
    if(old?.state==="running"&&record.state==="requested")return;
    records.set(id,record);
    if(!assignments.has(id))assignments.set(id,placementFor(record,restoring));
    if(!restoring&&active.state==="running"&&!ignoredRuns.has(runKey(record))&&(!liveRun||liveRun===runKey(record)))liveRun=runKey(record);
    if(!restoring&&liveRun===runKey(record))reportedLabel="";
    const changed=new Set([runKey(record)]);
    while(records.size>LIMIT){
      const oldest=[...records.keys()].find(id=>!pending(records.get(id)))||records.keys().next().value;
      const run=runKey(records.get(oldest)),group=groups.get(assignments.get(oldest));changed.add(run);if(group)group.clipped=true;records.delete(oldest);assignments.delete(oldest);
    }
    for(const run of changed)refreshRun(run);
    active.toolActivity=[...records.values()];sync();
  }
  function restore(values,activity=null){
    previousState=active?.state||"idle";liveRun=active?.lastRunId||null;
    const saved=(Array.isArray(values)?values:[]).slice(-LIMIT);
    // Stable sort only when both stamps exist; unknown legacy positions retain input order.
    if(saved.every(record=>stamp(record.startedAt)))saved.sort((a,b)=>a.startedAt-b.startedAt);
    for(const record of saved)render(record,true);
    if(!["starting","running","approval","question"].includes(previousState))statusChanged(previousState);
    else if(activity)runActivity(activity);
  }
  return {reset,render,restore,statusChanged,sync,runActivity,hasCompactRun,toolKind,setToolLabel,messageRendered};
})();
