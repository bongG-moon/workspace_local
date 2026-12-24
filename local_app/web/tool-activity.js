"use strict";

// A bounded view of CLI evidence, never an inferred plan or a tool runner.
globalThis.WorkspaceToolActivity = (() => {
  const LIMIT=80, records=new Map(), groups=new Map(), assignments=new Map(), placements=new Map();
  let generation=0, clockTimer=null, progressRevision=null;
  const clippedRuns=new Set();
  const groupedAgents=new Map();
  let messageInfo=new WeakMap(), messageSequence=0;
  const states={requested:"호출 중",running:"실행 중",completed:"완료",error:"실행 실패",interrupted:"응답 미확인"};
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
  const key=record=>JSON.stringify([record.runId||"",record.parentToolUseId||"",record.id,record.tool]);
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
    generation++;if(clockTimer!==null&&typeof clearInterval==="function")clearInterval(clockTimer);clockTimer=null;progressRevision=null;
    for(const group of groups.values())for(const view of group.views.values())disposeView(view);
    sessionId=id;liveRun=null;previousState="idle";baseLabel="";reportedLabel="";actualActivity=null;ignoredRuns=new Set();
    for(const group of groups.values())group.card.remove();
    records.clear();groups.clear();assignments.clear();placements.clear();clippedRuns.clear();groupedAgents.clear();messageInfo=new WeakMap();messageSequence=0;
    syncAgentProgress();
    for(const id of ["tool-activity-badge","tool-activity-open"]){const node=$(id);if(node){node.hidden=true;node.textContent="";}}
    if($("status-text"))$("status-text").title="";
  }
  function placementFor(record,restoring){
    const children=[...$("conversation").children],run=runKey(record),messages=children.filter(node=>
      (node.classList.contains("user")||node.classList.contains("assistant"))&&(run==="legacy"?!node.dataset.runId:node.dataset.runId===run));
    if(!messages.length&&!canPlaceRequestEvidence(record.runId,restoring,children))return null;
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
  function disposeView(view){view.controller?.abort();if(view.timer)clearTimeout(view.timer);view.requestGeneration++;}
  function findView(id){return groups.get(assignments.get(id))?.views.get(id);}
  function description(record){return record.execution?.description||(record.tool==="Skill"?record.action:record.target)||record.action||`${record.tool} 호출`;}
  function elapsed(record){
    const start=stamp(record.startedAt);if(!start)return "";
    const end=pending(record)?Date.now()/1000:stamp(record.finishedAt)||record.observedFinishedAt;
    if(!end||end<start)return "";
    return `${(Math.max(0,end-start)).toLocaleString("ko-KR",{minimumFractionDigits:1,maximumFractionDigits:1})}초${pending(record)?" 경과":""}`;
  }
  function updateClock(){
    if(!current())return;
    for(const group of groups.values())for(const view of group.views.values()){
      setText(view.time,elapsed(view.record));view.time.hidden=!view.time.textContent;
      if(view.detail.open)setText(view.meta,`${view.record.tool} / ${states[view.record.state]}${view.time.textContent?` / ${view.time.textContent}`:""}${view.record.parentToolUseId?" / 추가 작업자의 호출":""}`);
    }
  }
  function syncClock(){
    const needed=current()&&[...records.values()].some(pending);
    if(needed&&clockTimer===null)clockTimer=setInterval(updateClock,1000);
    else if(!needed&&clockTimer!==null){if(typeof clearInterval==="function")clearInterval(clockTimer);clockTimer=null;}
  }
  function detailStamp(record){return JSON.stringify([record.state,record.finishedAt||null,progressRevision]);}
  function matchingDetail(row,record){return row&&row.runId===record.runId&&row.toolUseId===record.id&&row.tool===record.tool&&(row.parentToolUseId||"")===(record.parentToolUseId||"")&&["tool_input","tool_result"].includes(row.kind);}
  function shellInput(record,row){
    if(!row||!["Bash","PowerShell"].includes(record.tool))return null;
    try{const input=JSON.parse(row.text);return typeof input.command==="string"?input.command:null;}catch{return null;}
  }
  function updateContent(view){
    if(!view.detail.open)return;
    const record=view.record,execution=record.execution,input=view.rawRows.find(row=>row.kind==="tool_input"),result=view.rawRows.find(row=>row.kind==="tool_result");
    setText(view.description,description(record));
    setText(view.meta,`${record.tool} / ${states[record.state]}${elapsed(record)?` / ${elapsed(record)}`:""}${record.parentToolUseId?" / 추가 작업자의 호출":""}`);
    const command=shellInput(record,input)??(execution?execution.command:null),inputText=command??input?.text??null;
    view.inputSection.hidden=inputText===null;
    setText(view.inputLabel,command!==null?"실행 명령":"도구 입력");
    view.inputLabel.hidden=command!==null&&!!globalThis.WorkspaceRichContent?.code;
    if(inputText!==null&&view.inputSignature!==inputText){
      view.inputSignature=inputText;
      // Rebuild only changed input content. The disclosure and output scroll
      // element stay intact while the request receives new progress/results.
      if(command!==null&&globalThis.WorkspaceRichContent?.code){view.input.replaceChildren();WorkspaceRichContent.code(view.input,inputText,record.tool==="PowerShell"?"powershell":"bash",{label:"실행 명령"});}
      else{if(!view.inputText){view.inputText=el("pre",null,"tool-call-input-text");view.inputText.tabIndex=0;view.input.append(view.inputText);}setText(view.inputText,String(inputText));}
    }
    const output=result?String(result.text||""):execution&&typeof execution.output==="string"&&execution.output?execution.output:null;
    view.outputSection.hidden=output===null;setText(view.outputLabel,record.state==="error"?"오류 응답":"도구 결과");
    if(output!==null){const top=view.output.scrollTop;setText(view.output,output||"출력 내용이 없는 응답을 받았어요.");view.output.scrollTop=top;}
    let note=view.failure||"";
    if(!note&&view.loading)note="원문을 불러오고 있어요.";
    if(!note&&output===null)note=pending(record)?"도구의 결과를 기다리고 있어요.":record.state==="interrupted"?"최종 결과를 확인하지 못했어요. 실행 실패를 의미하지는 않습니다.":execution?.state==="completed"?"출력 없이 완료됐어요.":"이 호출의 결과 원문이 저장되어 있지 않아요.";
    if(!note&&inputText===null)note="이 호출의 입력 원문이 저장되어 있지 않아요.";
    if(view.notice)note=[note,view.notice].filter(Boolean).join(" ");
    if(record.execution?.truncated||view.truncated||input?.truncated||result?.truncated)note=[note,"긴 입력과 결과는 저장된 범위까지만 표시해요."].filter(Boolean).join(" ");
    setText(view.note,note);view.note.hidden=!note;view.retry.hidden=!view.failure;view.retry.disabled=view.loading;
  }
  async function loadDetails(view,force=false){
    if(!current()||!view.detail.open||!view.item.isConnected||!view.record.runId||typeof api!=="function")return;
    const revision=detailStamp(view.record);
    if(view.loading||(!force&&view.loadedRevision===revision))return;
    const owner=sessionId,epoch=generation,request=++view.requestGeneration,record=view.record,identity=key(record);
    view.controller?.abort();const controller=new AbortController();view.controller=controller;view.loading=true;view.failure="";updateContent(view);
    const valid=()=>current()&&sessionId===owner&&generation===epoch&&request===view.requestGeneration&&key(view.record)===identity&&view.item.isConnected;
    let query=`/api/progress/tool?id=${encodeURIComponent(owner)}&runId=${encodeURIComponent(record.runId)}&toolUseId=${encodeURIComponent(record.id)}&tool=${encodeURIComponent(record.tool)}&parentToolUseId=${encodeURIComponent(record.parentToolUseId||"")}`;
    try{
      const response=await api(query,undefined,controller.signal);if(!valid())return;
      if(response?.readFailed!==true){
        const received=(Array.isArray(response?.records)?response.records:[]).filter(row=>matchingDetail(row,record)).map(row=>({...row,text:text(row.text,65536)}));
        const retained=new Map(view.rawRows.map(row=>[row.kind,row]));for(const row of received)retained.set(row.kind,row);view.rawRows=[...retained.values()];
      }
      view.truncated=response?.truncated===true;view.notice=text(response?.notice,500);
      if(response?.readFailed===true){view.failure="원문을 불러오지 못했어요. 도구 실행 상태는 바뀌지 않았습니다.";view.loadedRevision=null;}
      else view.loadedRevision=revision;
    }catch(error){if(!valid()||error.name==="AbortError")return;view.failure="원문을 불러오지 못했어요. 도구 실행 상태는 바뀌지 않았습니다.";}
    finally{if(valid()){view.loading=false;view.controller=null;updateContent(view);if(view.loadedRevision===revision&&detailStamp(view.record)!==revision)scheduleDetails(view);}}
  }
  function scheduleDetails(view){
    if(view.timer||!view.detail.open)return;
    view.timer=setTimeout(()=>{view.timer=null;loadDetails(view);},180);
  }
  function detailsChanged(metadata){
    if(!current()||!Number.isSafeInteger(metadata?.revision)||metadata.revision===progressRevision)return;
    progressRevision=metadata.revision;
    for(const group of groups.values())for(const view of group.views.values())if(view.detail.open&&!view.rawRows.some(row=>row.kind==="tool_result"))scheduleDetails(view);
  }
  function row(record,view){
    if(!view){
      const item=el("li",null,"tool-call-card"),detail=el("details",null,"tool-call-detail"),summary=el("summary",null,"tool-call-summary"),marker=el("span",null,"tool-call-marker");marker.append(icon(stateIcons[record.state]));
      marker.setAttribute("role","img");
      const tool=el("span",null,"tool-call-tool"),title=el("span",null,"tool-call-title"),time=el("span",null,"tool-call-time"),disclosure=el("span","펼치기","disclosure-action");
      summary.append(marker,tool,title,time,disclosure);const content=el("div",null,"tool-call-content"),fullDescription=el("div",null,"tool-call-description"),meta=el("div",null,"tool-call-meta");
      const inputSection=el("section",null,"tool-call-input-section"),inputLabel=el("div",null,"tool-call-section-label"),input=el("div",null,"tool-call-input");inputSection.append(inputLabel,input);
      const outputSection=el("section",null,"tool-call-output-section"),outputLabel=el("div",null,"tool-call-section-label"),output=el("pre",null,"tool-call-output");output.tabIndex=0;outputSection.append(outputLabel,output);
      const note=el("p",null,"tool-call-note"),actions=el("div",null,"tool-call-actions"),retry=el("button","원문 다시 불러오기","text-button tool-call-retry"),history=el("button","이번 요청 기록","text-button tool-call-history");retry.type=history.type="button";retry.hidden=true;
      actions.append(retry,history);content.append(fullDescription,meta,inputSection,outputSection,note,actions);detail.append(summary,content);item.append(detail);
      view={item,detail,summary,marker,markerUse:marker.querySelector("use"),tool,title,time,disclosure,content,description:fullDescription,meta,inputSection,inputLabel,input,outputSection,outputLabel,output,note,retry,history,rawRows:[],loading:false,failure:"",notice:"",truncated:false,requestGeneration:0,timer:null,controller:null,record};
      detail.ontoggle=()=>{
        if(!detail.open&&groupedAgents.size)foldAgentCalls(groups.get(assignments.get(key(view.record))));
        setText(disclosure,detail.open?"접기":view.record.state==="error"?"오류 보기":"펼치기");
        if(detail.open){updateContent(view);loadDetails(view);}else if(view.timer){clearTimeout(view.timer);view.timer=null;}
      };
      retry.onclick=()=>loadDetails(view,true);history.onclick=()=>{if(current()&&view.record.runId)globalThis.WorkspaceProgressView?.open(view.record.runId);};
    }
    const before=view.record;view.record=record;view.item.dataset.activityId=record.id;view.item.dataset.runId=record.runId||"";view.item.dataset.state=record.state;view.item.dataset.parentToolUseId=record.parentToolUseId||"";
    const symbol="#i-"+stateIcons[record.state];if(view.markerUse.getAttribute("href")!==symbol)view.markerUse.setAttribute("href",symbol);
    view.marker.title=states[record.state];view.marker.setAttribute("aria-label",states[record.state]);
    setToolLabel(view.tool,record.tool);if(record.tool==="Skill"&&record.target){setText(view.tool.querySelector(".tool-name"),record.target);view.tool.title=`스킬: ${record.target} (Skill)`;}
    setText(view.title,description(record));view.title.title=description(record);view.summary.title=`${states[record.state]}: ${description(record)}`;view.summary.setAttribute("aria-label",`${states[record.state]}: ${record.tool}, ${description(record)}${record.parentToolUseId?", 추가 작업자":""}`);
    setText(view.time,elapsed(record));view.time.hidden=!view.time.textContent;view.time.title="도구 호출 시각부터의 경과 시간";
    setText(view.disclosure,view.detail.open?"접기":record.state==="error"?"오류 보기":"펼치기");view.history.hidden=!record.runId;
    if(view.detail.open){updateContent(view);if(before.state!==record.state||before.finishedAt!==record.finishedAt)loadDetails(view);}
    return view;
  }
  function openDetails(group){
    if(!current())return;
    if(group.run!=="legacy"&&globalThis.WorkspaceProgressView?.open(group.run))return;
    group.note.hidden=false;group.footer.hidden=false;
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
  // Only fold chat cards that have a visible counterpart in this request.
  // Keep source records for the request reader, errors and open inspectors.
  function foldAgentCalls(group){
    if(!group)return;
    const tools=groupedAgents.get(group.run)?.tools;
    let shown=false;
    for(const view of group.views.values()){
      const r=view.record;
      const covered=!!tools&&!view.detail.open&&r.state!=="error"&&(
        (["Agent","Task"].includes(r.tool)&&tools.has(r.id))||tools.has(r.parentToolUseId));
      view.item.classList.toggle("agent-call-folded",covered);
      if(!covered)shown=true;
    }
    group.card.classList.toggle("agent-call-folded",!shown&&group.footer.hidden);
  }
  const progress=document.getElementById("agent-progress");
  if(progress)progress.onclick=()=>globalThis.WorkspaceBackgroundTasks?.openOverview();
  function setHidden(node,hidden){if(node.hidden!==hidden)node.hidden=hidden;}
  function syncAgentProgress(){
    if(!progress)return;
    const group=current()&&groupedAgents.get(active.lastRunId);
    const show=!!(group?.running&&!appClosed&&!isGeneralChat()&&!active.backgroundTasksMetadataOnly&&
      (active.state==="running"||(["idle","done"].includes(active.state)&&!active.pendingRunId))&&
      !active.choice&&!$("requests").children.length&&!contextCompacting()&&actualActivity?.phase!=="compacting");
    setHidden(progress,!show);
    if(!show)return;
    const done=$("agent-progress-done");
    setText($("agent-progress-running"),group.running+"개 실행 중");
    setHidden(done,!group.completed);
    if(group.completed)setText(done,group.completed+"개 완료");
    const label="서브에이전트 "+group.running+"개 실행 중"+(group.completed?", "+group.completed+"개 완료":"")+", 백그라운드 작업 보기";
    if(progress.getAttribute("aria-label")!==label)progress.setAttribute("aria-label",label);
  }
  function syncAgentGroups(projected){
    if(!current()||(!projected.size&&!groupedAgents.size))return;
    groupedAgents.clear();
    for(const {runId,rows} of projected.values()){
      // Count the same reconciled rows as the transcript, including promoted
      // agents exactly once. Keep no copy of task descriptions or activity.
      const group=groupedAgents.get(runId)||{tools:new Set(),running:0,completed:0};
      for(const row of rows){
        if(row.toolUseId)group.tools.add(row.toolUseId);
        if(row.state==="running")group.running++;
        if(row.state==="completed")group.completed++;
      }
      groupedAgents.set(runId,group);
    }
    for(const group of groups.values())foldAgentCalls(group);
    if(actualActivity?.delegation)sync();else syncAgentProgress();
  }
  function refreshGroup(id,rows){
    let group=groups.get(id);
    if(!rows.length){if(group)for(const view of group.views.values())disposeView(view);group?.card.remove();groups.delete(id);placements.delete(id);return;}
    if(!group){
      const location=placements.get(id),card=el("article",null,"message tool-activity-card tool-call-segment"),list=el("ol",null,"tool-call-list");
      const footer=el("div",null,"tool-call-overflow"),note=el("span",null,"tool-call-overflow-note"),button=el("button","이번 요청 기록","text-button tool-call-records-open");
      button.type="button";button.setAttribute("aria-label","이 요청의 도구와 스킬 기록 보기");
      card.dataset.runId=location.run==="legacy"?"":location.run;card.dataset.activityGroup=id;
      footer.append(note,button);card.append(list,footer);
      group={...location,card,list,note,button,footer,views:new Map()};
      groups.set(id,group);button.onclick=()=>openDetails(group);place(group);
    }
    const selected=new Set(rows.map(key)),elements=[];
    for(const [recordId,view]of group.views)if(!selected.has(recordId)){disposeView(view);view.item.remove();group.views.delete(recordId);}
    for(const record of rows){const id=key(record),view=row(record,group.views.get(id));group.views.set(id,view);elements.push(view.item);}
    elements.forEach((item,index)=>{if(group.list.children[index]!==item)group.list.insertBefore(item,group.list.children[index]||null);});
    group.card.dataset.messageSize=String(rows.reduce((sum,record)=>sum+record.tool.length+record.action.length+record.target.length+(record.execution?.command?.length||0)+(record.execution?.output?.length||0),0));
    group.footer.hidden=!clippedRuns.has(group.run)&&!group.uncertain;
    setText(group.note,clippedRuns.has(group.run)?"이전 도구는 이번 요청 기록에서 확인할 수 있어요.":"이전 기록에는 메시지 시각이 없어 요청 안의 정확한 순서를 확인할 수 없어요.");
    group.button.hidden=group.run==="legacy";
    if(groupedAgents.size)foldAgentCalls(group);
    if(typeof boundConversation==="function")boundConversation(group.card);
  }
  function refreshRun(run){
    const selected=new Map();
    for(const record of forRun(run)){const id=assignments.get(key(record));if(id){if(!selected.has(id))selected.set(id,[]);selected.get(id).push(record);}}
    for(const [id,group]of groups)if(group.run===run&&!selected.has(id))refreshGroup(id,[]);
    for(const [id,rows]of selected)refreshGroup(id,rows);
    for(const [id,location]of placements)if(location.run===run&&!selected.has(id)&&!groups.has(id))placements.delete(id);
    globalThis.WorkspaceProgressView?.activityChanged?.();
    globalThis.WorkspaceRequestTiming?.sync?.(run==="legacy"?undefined:run);
    syncClock();
  }
  function sync(){
    syncAgentProgress();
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
      // A background launch also sends a tool_result. It is not the outcome.
      if(actualActivity.delegation){
        const agents=(active.agentTasks||[]).filter(row=>row.runId===liveRun&&row.state==="running");
        const waiting=agents.filter(row=>row.mode==="foreground").length;
        if(waiting||agents.length){
          setText(status,waiting?"서브에이전트 "+waiting+"개의 결과를 기다리고 있어요":"서브에이전트가 백그라운드에서 작업 중이에요");
          return;
        }
      }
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
  function statusChanged(state,label,runId,restoring=false){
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
      const changed=new Set();for(const [id,record]of records)if(pending(record)){records.set(id,{...record,state:"interrupted",observedFinishedAt:record.observedFinishedAt||(restoring?null:Date.now()/1000)});changed.add(runKey(record));}
      for(const run of changed)refreshRun(run);
      publishRecords();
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
    if(!value.failed&&["Agent","Task"].includes(next.tool)&&next.phase==="tool_result")next.delegation=true;
    const changed=!actualActivity||actualActivity.runId!==runId||actualActivity.label!==label||actualActivity.tool!==next.tool||actualActivity.phase!==next.phase;
    actualActivity=next;active.runActivity={...actualActivity};liveRun=runId;reportedLabel="";if(changed)sync();return true;
  }
  function mergedState(before,next){
    if(before==="completed"||before==="error")return before;
    if(before==="interrupted"&&pending({state:next}))return before;
    if(before==="running"&&next==="requested")return before;
    return next;
  }
  function publishRecords(){
    if(!current())return;
    active.toolActivity=[...records.values()].filter(record=>record.activityObserved).map(record=>({id:record.id,tool:record.tool,state:record.state,action:record.action,target:record.target,runId:record.runId,parentToolUseId:record.parentToolUseId,startedAt:record.startedAt,finishedAt:record.finishedAt}));
  }
  function protectedView(id){
    const view=findView(id);if(!view)return false;if(view.detail.open)return true;
    for(let node=document.activeElement;node;node=node.parentElement||node.parent)if(node===view.item)return true;
    return false;
  }
  function upsert(record,restoring){
    const id=key(record),old=records.get(id);
    if(old&&mergedState(old.state,record.state)!==record.state)record={...record,action:old.action,target:old.target,finishedAt:old.finishedAt};
    record={...old,...record,state:mergedState(old?.state,record.state),startedAt:stamp(old?.startedAt)||stamp(record.startedAt),finishedAt:stamp(record.finishedAt)||stamp(old?.finishedAt)};
    // Loading an old terminal call is not an observation of when it ended.
    // Only a live terminal transition can supply a local fallback end time.
    if(!pending(record)&&!restoring&&(!old||pending(old)||old.state!==record.state))record.observedFinishedAt=old?.observedFinishedAt||Date.now()/1000;
    records.set(id,record);
    // Unplaced history remains available to the all-records reader. A later
    // event can retry placement if its real message has since arrived.
    if(!assignments.get(id))assignments.set(id,placementFor(record,restoring));
    if(!restoring&&assignments.get(id)&&active.state==="running"&&!ignoredRuns.has(runKey(record))&&(!liveRun||liveRun===runKey(record)))liveRun=runKey(record);
    if(!restoring&&liveRun===runKey(record))reportedLabel="";
    const changed=new Set([runKey(record)]);
    while(records.size>LIMIT){
      const identifiers=[...records.keys()];
      const oldest=identifiers.find(id=>!pending(records.get(id))&&!protectedView(id))||identifiers.find(id=>!protectedView(id))||id;
      const run=runKey(records.get(oldest));changed.add(run);clippedRuns.add(run);records.delete(oldest);assignments.delete(oldest);
    }
    for(const run of changed)refreshRun(run);
    // Shell restoration runs before activity restoration. Publish only after
    // the full activity snapshot has been consumed, so shell enrichment cannot
    // erase the still-unread generic calls from active.toolActivity.
    if(!restoring)publishRecords();sync();
  }
  function render(value,restoring=false){
    if(!current()||!value||!states[value.state]||typeof value.id!=="string"||!value.id||typeof value.tool!=="string"||!value.tool)return;
    const record={id:text(value.id,160),tool:text(value.tool,160),state:value.state,action:text(value.action,100),target:text(value.target,240),runId:text(value.runId,64),parentToolUseId:text(value.parentToolUseId,160),startedAt:value.startedAt,finishedAt:value.finishedAt,activityObserved:true};
    const old=records.get(key(record));if(old){record.action=record.action||old.action;record.target=record.target||old.target;}
    upsert(record,restoring);
  }
  function renderExecution(value,restoring=false){
    if(!current()||!value||!states[value.state]||typeof value.id!=="string"||!value.id||!["Bash","PowerShell"].includes(value.tool)||value.parentToolUseId)return false;
    const record={id:text(value.id,160),tool:value.tool,state:value.state,action:"명령 실행",target:text(value.description,240),runId:text(value.runId,64),parentToolUseId:"",startedAt:value.startedAt,finishedAt:value.finishedAt};
    const old=records.get(key(record));
    record.execution={...value,id:record.id,tool:record.tool,runId:record.runId,command:text(value.command,8000),output:text(value.output,12000),description:text(value.description,1000),state:mergedState(old?.execution?.state,value.state)};
    if(old?.execution&&record.execution.state!==value.state)record.execution={...record.execution,...old.execution};
    else if(old?.execution&&record.execution.state===old.execution.state)record.execution={...record.execution,command:record.execution.command||old.execution.command,description:record.execution.description||old.execution.description,output:record.execution.output||old.execution.output};
    if(old?.activityObserved){record.action=old.action;record.target=old.target;}
    upsert(record,restoring);return true;
  }
  function restore(values,activity=null){
    previousState=active?.state||"idle";liveRun=active?.lastRunId||null;
    const saved=(Array.isArray(values)?values:[]).slice(-LIMIT);
    // Stable sort only when both stamps exist; unknown legacy positions retain input order.
    if(saved.every(record=>stamp(record.startedAt)))saved.sort((a,b)=>a.startedAt-b.startedAt);
    for(const record of saved)render(record,true);
    publishRecords();
    if(!["starting","running","approval","question"].includes(previousState))statusChanged(previousState,null,null,true);
    else if(activity)runActivity(activity);
  }
  return {reset,render,renderExecution,restore,statusChanged,sync,runActivity,hasCompactRun,toolKind,setToolLabel,messageRendered,detailsChanged,syncAgentGroups};
})();
