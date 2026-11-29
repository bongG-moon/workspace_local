"use strict";

// One lazy reader for reports actually recorded by the CLI. It never runs tools
// or treats output as HTML, and it does not request history while collapsed.
globalThis.WorkspaceProgressView = (() => {
  const PAGE=50,MAX_ROWS=250,MAX_TEXT=65536,PREVIEW=1400;
  const labels={assistant:"설명",tool_input:"도구 입력",tool_result:"도구 결과",tool_progress:"도구 진행",task:"추가 작업",hook:"자동 처리",status:"상태",result:"결과",error:"오류",report:"보고",notice:"안내"};
  const clean=(value,limit)=>typeof value==="string"?value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g,"").slice(0,limit):"";
  const node=(tag,text,className)=>{const value=document.createElement(tag);if(text!==undefined)value.textContent=text;if(className)value.className=className;return value;};
  function toolLabel(name){
    const label=node("span",clean(name,160),"progress-tool");
    globalThis.WorkspaceToolActivity?.setToolLabel?.(label,name);return label;
  }
  function activityIcon(){
    const svg=document.createElementNS?.("http://www.w3.org/2000/svg","svg")||node("svg"),use=document.createElementNS?.("http://www.w3.org/2000/svg","use")||node("use");
    svg.classList.add("icon");svg.setAttribute("viewBox","0 0 24 24");svg.setAttribute("aria-hidden","true");svg.setAttribute("focusable","false");use.setAttribute("href","#i-activity");svg.append(use);return svg;
  }
  let hooks=null,host=null,detail=null,summary=null,count=null,disclosure=null,body=null,view=null;
  let sessionId=null,currentRun=null,filter=null,metadata={count:0,lastSeq:0,revision:0,truncated:false,available:false};
  let expanded=false,generation=0,controller=null,pending=null,timer=null,dirty=false,rows=[],companions=[],cards=new Map(),timelineCache=null;
  let nextBefore=null,hasMore=false,pageTruncated=false,olderWindow=false,newPending=false,failure="",pageNotice="",loaded=false;

  function normalizeMetadata(value){return {count:Number.isSafeInteger(value?.count)&&value.count>=0?value.count:0,
    lastSeq:Number.isSafeInteger(value?.lastSeq)&&value.lastSeq>=0?value.lastSeq:0,
    revision:Number.isSafeInteger(value?.revision)&&value.revision>=0?value.revision:0,
    truncated:value?.truncated===true,available:value?.available===true};}
  function updateSummary(){
    if(!host)return;host.hidden=!sessionId||(!detail?.open&&!!globalThis.WorkspaceToolActivity?.hasCompactRun?.(currentRun));
    updateDisclosure();
    count.textContent=filter?"선택한 요청":metadata.count?`${metadata.count}개 기록`:"";
    const opener=document.getElementById("progress-open");if(opener)opener.disabled=!sessionId;
  }
  function updateDisclosure(){
    const action=detail?.open?"접기":"펼치기";
    const title=summary?.querySelector(".progress-title"),label=filter?"요청 기록":"전체 기록";
    if(title&&title.textContent!==label)title.textContent=label;
    if(disclosure)disclosure.textContent=action;
    summary?.setAttribute("aria-label",`${filter?"선택한 요청 기록":"업무 전체 기록"} ${action}`);
  }
  function cancel(){generation++;controller?.abort();controller=null;pending=null;clearTimeout(timer);timer=null;dirty=false;}
  function release(){rows=[];companions=[];cards.clear();timelineCache=null;nextBefore=null;hasMore=false;pageTruncated=false;olderWindow=false;newPending=false;failure="";pageNotice="";loaded=false;view=null;body?.replaceChildren();}
  function close(){cancel();expanded=false;if(detail)detail.open=false;updateDisclosure();release();updateSummary();}
  function reset(id=null,value=null,runId=null){close();sessionId=clean(id,160)||null;currentRun=clean(runId,160)||null;filter=null;metadata=normalizeMetadata(value);updateSummary();}
  function isBottom(){return !view||view.scroller.scrollHeight-view.scroller.scrollTop-view.scroller.clientHeight<72;}
  function revealWithinWorkArea(){
    if((globalThis.WorkspaceCapabilities?.isOpen()||globalThis.WorkspaceExtensions?.isOpen?.()))return;
    const area=document.getElementById("work-area");if(!area||!host)return;
    const frame=area.getBoundingClientRect(),panel=host.getBoundingClientRect();
    const top=frame.top+(area.clientTop||0),height=area.clientHeight,bottom=top+height;
    let delta=0;
    if(panel.bottom-panel.top>height||panel.top<top)delta=panel.top-top;
    else if(panel.bottom>bottom)delta=panel.bottom-bottom;
    if(delta)area.scrollTop=Math.max(0,area.scrollTop+delta);
  }
  function timeText(value){
    const date=new Date(typeof value==="number"?value*1000:value);
    return Number.isFinite(date.getTime())?date.toLocaleTimeString("ko-KR",{hour:"2-digit",minute:"2-digit",second:"2-digit"}):"";
  }
  function record(value){
    if(!value||!Number.isSafeInteger(value.seq)||value.seq<1)return null;
    const raw=typeof value.text==="string"?value.text:"";
    return {seq:value.seq,runId:clean(value.runId,160),time:value.time,kind:clean(value.kind,60),
      title:clean(value.title,300),text:clean(raw,MAX_TEXT),tool:clean(value.tool,160),
      parentToolUseId:clean(value.parentToolUseId,160),toolUseId:clean(value.toolUseId,160),
      isError:typeof value.isError==="boolean"?value.isError:undefined,truncated:value.truncated===true||raw.length>MAX_TEXT};
  }
  const isShell=row=>row&&(row.tool==="Bash"||row.tool==="PowerShell");
  const identity=row=>row?.runId&&row.toolUseId&&row.tool?JSON.stringify([row.runId,row.parentToolUseId||"",row.toolUseId,row.tool]):null;
  const shellKey=row=>isShell(row)&&["tool_input","tool_result"].includes(row.kind)?identity(row):null;
  function page(value){
    if(!value||!Array.isArray(value.records)||value.records.length>PAGE||typeof value.hasMore!=="boolean")throw Error("진행 기록의 응답을 확인하지 못했어요.");
    const result=[],seen=new Set();
    for(const item of value.records){const row=record(item);if(!row||seen.has(row.seq)||filter&&row.runId!==filter)throw Error("진행 기록의 응답을 확인하지 못했어요.");seen.add(row.seq);result.push(row);}
    result.sort((left,right)=>left.seq-right.seq);
    const before=value.nextBefore;
    if(value.hasMore&&(!result.length||!Number.isSafeInteger(before)||before<1||before!==result[0].seq))throw Error("이전 진행 기록의 위치를 확인하지 못했어요.");
    const mates=[];
    if(value.companions!==undefined){
      if(!Array.isArray(value.companions)||value.companions.length>PAGE)throw Error("명령 기록의 응답을 확인하지 못했어요.");
      for(const raw of value.companions){
        const mate=record(raw),key=shellKey(mate);
        if(!mate||!key||seen.has(mate.seq)||filter&&mate.runId!==filter||
          !result.some(row=>shellKey(row)===key&&row.kind!==mate.kind))throw Error("명령 기록의 응답을 확인하지 못했어요.");
        seen.add(mate.seq);mates.push(mate);
      }
    }
    return {records:result,companions:mates,hasMore:value.hasMore,nextBefore:value.hasMore?before:null,truncated:value.truncated===true};
  }
  function walk(root,match){for(const child of root?.children||[]){if(match(child))return child;const nested=walk(child,match);if(nested)return nested;}return null;}
  function cardState(element){
    const state={expanded:new Set(),callOpen:false};
    const collect=node=>{for(const child of node?.children||[]){if(child.dataset?.textRole&&child.getAttribute?.("aria-expanded")==="true")state.expanded.add(child.dataset.textRole);if(child.classList?.contains("progress-call-details")){state.callOpen=child.open===true;if(child.progressInputExpanded===true&&!child.querySelector(".progress-record-text"))state.expanded.add("input");}collect(child);}};
    collect(element);return state;
  }
  function appendText(item,text,role,state,className=""){
    const showAll=state?.expanded?.has(role),content=node("pre",showAll?text:text.slice(0,PREVIEW),"progress-record-text"+(className?" "+className:""));
    content.tabIndex=0;content.dataset.focusKey=role+"-text";item.append(content);
    if(text.length>PREVIEW){
      const toggle=node("button",showAll?"내용 접기":"내용 더 보기","text-button progress-text-toggle");toggle.type="button";toggle.dataset.textRole=role;toggle.dataset.focusKey=role+"-toggle";toggle.setAttribute("aria-expanded",String(!!showAll));
      toggle.onclick=()=>{const open=toggle.getAttribute("aria-expanded")==="true";content.textContent=open?text.slice(0,PREVIEW):text;toggle.textContent=open?"내용 더 보기":"내용 접기";toggle.setAttribute("aria-expanded",String(!open));};item.append(toggle);
    }
    return content;
  }
  function makeRow(row,state){
    const item=node("li",undefined,"progress-record"),heading=node("div",undefined,"progress-record-heading");item.dataset.seq=String(row.seq);item.dataset.kind=row.kind;
    heading.append(node("span",labels[row.kind]||"진행 보고","progress-kind"),node("strong",row.title||row.tool||"작업 기록"),node("time",timeText(row.time)));
    item.append(heading);
    if(row.tool)item.append(toolLabel(row.tool));
    if(row.parentToolUseId)item.append(node("small","추가 작업자의 보고","progress-child"));
    if(row.text)appendText(item,row.text,"body",state);
    if(row.truncated)item.append(node("small","긴 내용은 저장된 범위까지만 표시합니다.","progress-truncated"));
    return item;
  }
  function savedKey(row){return isShell(row)&&row.id&&!row.parentToolUseId?JSON.stringify([row.runId||"","",row.id,row.tool]):null;}
  function normalizeSaved(row){return {id:clean(row.id,160),runId:clean(row.runId,160),parentToolUseId:clean(row.parentToolUseId,160),tool:clean(row.tool,160),
    description:clean(row.description,300),command:clean(row.command,MAX_TEXT),output:clean(row.output,MAX_TEXT),state:row.state,startedAt:row.startedAt,
    truncated:row.truncated===true||row.command?.length>MAX_TEXT||row.output?.length>MAX_TEXT};}
  function stamp(value){const number=typeof value==="number"?value:Date.parse(value)/1000;return Number.isFinite(number)?number:null;}
  function timeline(){
    // When a detailed log exists, let its sanitized text arrive before showing
    // older saved command fields. Missing logs and explicit read failures keep
    // their fallback records accessible.
    const allowFallback=!metadata.available||loaded||!!failure;
    const saved=allowFallback?(hooks.executions?.(sessionId,filter)||[]).slice(-40):[],legacy=allowFallback?(hooks.legacy?.(sessionId,filter)||[]).slice(-80):[],running=hooks.isRunning?.(sessionId,currentRun)===true;
    const same=(left,right)=>left?.length===right.length&&right.every((row,index)=>left[index]===row);
    if(timelineCache&&timelineCache.rows===rows&&timelineCache.companions===companions&&same(timelineCache.saved,saved)&&same(timelineCache.legacy,legacy)&&timelineCache.running===running&&timelineCache.run===currentRun)return timelineCache.entries;
    const groups=new Map(),entries=[],known=new Set();
    for(const row of rows){
      const key=shellKey(row),id=identity(row);if(id)known.add(id);
      if(!key){entries.push({key:"row:"+row.seq,type:"row",row,seq:row.seq,time:row.time});continue;}
      if(!groups.has(key))groups.set(key,{key:"command:"+key,type:"command",identity:key,tool:row.tool,runId:row.runId,parent:row.parentToolUseId,seq:row.seq,time:row.time});
      const group=groups.get(key);group[row.kind==="tool_input"?"input":"result"]=row;if(row.seq<group.seq){group.seq=row.seq;group.time=row.time;}
    }
    for(const mate of companions){const group=groups.get(shellKey(mate));if(!group)continue;const part=mate.kind==="tool_input"?"input":"result";if(!group[part])group[part]=mate;if(mate.seq<group.seq){group.seq=mate.seq;group.time=mate.time;}}
    for(const original of saved){
      const row=normalizeSaved(original),id=savedKey(row);if(!id||filter&&row.runId!==filter)continue;
      known.add(id);let group=groups.get(id);
      if(!group){group={key:"command:"+id,type:"command",identity:id,tool:row.tool,runId:row.runId,parent:"",seq:null,time:row.startedAt};groups.set(id,group);}
      group.saved=row;group.savedSource=original;
    }
    for(const group of groups.values()){group.running=group.runId===currentRun&&running;entries.push(group);}
    for(const row of legacy){
      if(filter&&row.runId!==filter)continue;
      const id=row.id&&row.tool?JSON.stringify([clean(row.runId,160),clean(row.parentToolUseId,160),clean(row.id,160),clean(row.tool,160)]):null;
      if(id&&known.has(id))continue;if(id)known.add(id);
      entries.push({key:"legacy:"+(id||JSON.stringify([row.runId,row.id,row.tool])),type:"legacy",seq:null,time:row.startedAt||row.time,legacySource:row,row:{tool:clean(row.tool,160),action:clean(row.action,100),target:clean(row.target,240),state:row.state,parentToolUseId:clean(row.parentToolUseId,160)}});
    }
    const sequenced=entries.filter(entry=>entry.seq!==null).sort((a,b)=>a.seq-b.seq);
    const end=(sequenced.at(-1)?.seq||0)+1;
    for(const entry of entries){
      if(entry.seq!==null){entry.position=entry.seq;continue;}
      const time=stamp(entry.time),next=time===null?null:sequenced.find(row=>stamp(row.time)!==null&&stamp(row.time)>time);
      entry.position=next?next.seq-.5:end;
    }
    entries.sort((a,b)=>a.position-b.position||(stamp(a.time)||0)-(stamp(b.time)||0)||a.key.localeCompare(b.key));
    timelineCache={rows,companions,saved,legacy,running,run:currentRun,entries};return entries;
  }
  function makeCommand(entry,state){
    const {input,result,saved}=entry,item=node("li",undefined,"progress-record progress-command-record"),heading=node("div",undefined,"progress-record-heading");
    let parsed=null;if(input){try{const value=JSON.parse(input.text);if(value&&typeof value==="object"&&!Array.isArray(value))parsed=value;}catch(_){}}
    const command=input?(typeof parsed?.command==="string"?clean(parsed.command,MAX_TEXT):null):saved?.command||null;
    const outcome=result?(result.isError===true?"error":result.isError===false?"completed":["completed","error"].includes(saved?.state)?saved.state:"received"):
      saved&&["requested","completed","error","interrupted"].includes(saved.state)?saved.state:entry.running?"requested":"interrupted";
    const labels={requested:"실행 중",completed:"실행 완료",error:"실행 오류",interrupted:"결과 미확인",received:"결과 수신"};
    item.dataset.commandKey=entry.identity;item.dataset.executionState=outcome;item.dataset.kind="command";if(entry.seq!==null)item.dataset.seq=String(entry.seq);
    heading.append(node("span","명령","progress-kind"),node("strong",(input?clean(parsed?.description,300):saved?.description)||entry.tool+" 명령"),node("span",labels[outcome],"progress-state-label"),node("time",timeText(entry.time)));item.append(heading,toolLabel(entry.tool));
    if(entry.parent)item.append(node("small","추가 작업자의 보고","progress-child"));
    if(command!==null){item.append(node("span","실행 명령","progress-section-label"));appendText(item,command,"command",state,"progress-execution-command");}
    else if(!input)item.append(node("p","저장된 호출 정보를 확인하지 못했어요.","progress-note"));
    if(input){
      if(command===null){item.append(node("span","호출 정보","progress-section-label"));appendText(item,input.text,"input",state);}
      else{
        const details=node("details",undefined,"progress-call-details"),summary=node("summary","호출 정보");summary.dataset.focusKey="call-summary";details.append(summary);details.open=state?.callOpen===true;
        details.progressInputExpanded=state?.expanded?.has("input")===true;
        // Keep the full sanitized input, but build its hidden text only on demand.
        let populated=false;const populate=()=>{if(populated||!details.open)return;populated=true;appendText(details,input.text,"input",state);};
        details.ontoggle=populate;populate();item.append(details);
      }
    }
    const output=result?result.text:saved?.output||"",hasResult=!!result||["completed","error"].includes(saved?.state);
    item.append(node("span","실행 결과","progress-section-label"));
    if(output)appendText(item,output,"output",state,"progress-execution-output");
    else item.append(node("p",outcome==="completed"?"출력 없이 완료됐어요.":outcome==="error"?"실행 오류가 보고됐지만 오류 내용은 저장되지 않았어요.":outcome==="requested"?"실행 결과를 기다리고 있어요.":hasResult?"출력이 없는 결과를 받았어요.":"완료 결과를 확인하지 못했어요.","progress-note"));
    if(saved&&(!input||!result))item.append(node("small",!input&&!result?"저장된 명령 기록입니다.":"일부 내용은 저장된 명령 기록으로 보완했어요.","progress-source-note"));
    if(input?.truncated||result?.truncated||(!input||!result)&&saved?.truncated)item.append(node("small","긴 명령과 결과는 저장된 범위까지만 표시해요.","progress-truncated"));
    return item;
  }
  function makeLegacy(entry){
    const row=entry.row,item=node("li",undefined,"progress-record progress-legacy-record"),heading=node("div",undefined,"progress-record-heading"),states={requested:"요청됨",running:"실행 중",completed:"결과 수신",error:"오류",interrupted:"결과 미확인"};
    heading.append(node("span","도구 요약","progress-kind"),node("strong",row.action||row.tool||"도구 사용"),node("span",states[row.state]||"기록됨","progress-state-label"));item.append(heading);
    if(row.tool)item.append(toolLabel(row.tool));if(row.target){const target=node("pre",row.target,"progress-record-text");if(row.tool==="Skill")target.dataset.toolKind="skill";item.append(target);}
    item.append(node("small","이전 버전의 요약으로, 입력과 결과 원문은 포함되지 않습니다.","progress-source-note"));
    if(row.parentToolUseId)item.append(node("small","추가 작업자의 활동","progress-child"));return item;
  }
  function renderRows(mode,update=true){
    if(!view)return;const scroller=view.scroller;
    const entries=timeline();if(entries===view.timeline){if(mode==="latest")scroller.scrollTop=scroller.scrollHeight;if(update)renderState(false);return;}view.timeline=entries;
    const top=scroller.scrollTop,height=scroller.scrollHeight;
    const activeElement=document.activeElement,activeCard=[...cards.values()].find(card=>card.element.contains?.(activeElement));
    const focusKey=activeElement?.dataset?.focusKey;
    const rect=scroller.getBoundingClientRect?.(),anchor=rect?[...view.list.children].find(element=>element.getBoundingClientRect().bottom>rect.top):null;
    const anchorTop=anchor?.getBoundingClientRect().top;
    const alive=new Set(entries.map(entry=>entry.key));for(const key of cards.keys())if(!alive.has(key))cards.delete(key);
    const elements=entries.map(entry=>{
      const previous=cards.get(entry.key),before=previous?.entry;
      // Loading an older page keeps the existing record objects. Avoid copying
      // large input/output strings into signatures again for unchanged cards.
      if(before&&before.type===entry.type&&before.seq===entry.seq&&before.time===entry.time&&before.position===entry.position&&before.running===entry.running&&
        before.input===entry.input&&before.result===entry.result&&before.savedSource===entry.savedSource&&before.legacySource===entry.legacySource&&
        (entry.type!=="row"||before.row===entry.row)){previous.entry=entry;return previous.element;}
      const signature=JSON.stringify([entry.type,entry.seq,entry.time,entry.running,entry.row,entry.input,entry.result,entry.saved,entry.tool,entry.parent]);
      if(!previous||previous.signature!==signature){const state=cardState(previous?.element),element=entry.type==="row"?makeRow(entry.row,state):entry.type==="command"?makeCommand(entry,state):makeLegacy(entry);cards.set(entry.key,{key:entry.key,signature,element,entry});}
      else previous.entry=entry;
      return cards.get(entry.key).element;
    });
    for(const child of [...view.list.children])if(!elements.includes(child))child.remove();
    elements.forEach((element,index)=>{if(view.list.children[index]!==element)view.list.insertBefore(element,view.list.children[index]||null);});
    if(mode==="older")scroller.scrollTop=anchor?.isConnected?top+anchor.getBoundingClientRect().top-anchorTop:top+scroller.scrollHeight-height;
    else if(mode==="latest")scroller.scrollTop=scroller.scrollHeight;
    else scroller.scrollTop=top;
    if(activeCard&&focusKey){const replacement=cards.get(activeCard.key)?.element;if(replacement&&replacement!==activeCard.element)walk(replacement,node=>node.dataset?.focusKey===focusKey)?.focus({preventScroll:true});}
    if(update)renderState(false);
  }
  function renderState(rebuild=true){
    if(!view)return;if(rebuild)renderRows("preserve",false);
    view.older.hidden=!hasMore;view.older.disabled=!!pending;view.latest.disabled=!!pending;
    view.latest.textContent=newPending?"새 기록 보기":"최신 내용 보기";
    view.latest.hidden=!rows.length&&!newPending;
    view.all.hidden=!filter;view.current.hidden=!currentRun||filter===currentRun;
    view.scope.textContent=filter?"선택한 요청의 기록":"이 업무의 전체 기록";
    view.note.hidden=!(metadata.truncated||pageTruncated||olderWindow||pageNotice);
    view.note.textContent=[pageNotice,olderWindow?"이전 기록을 보고 있어요. 최신 내용은 위 버튼에서 확인할 수 있습니다.":"",metadata.truncated||pageTruncated?"저장 한도를 넘은 이전 기록 또는 긴 내용의 일부가 생략되어 있습니다.":""].filter(Boolean).join(" ");
    const hasTimeline=!!view.timeline?.length;
    view.state.textContent=failure||(!rows.length?(pending?"진행 내용을 불러오고 있어요.":hasTimeline||pageNotice?"":filter?"이 요청에 저장된 상세 진행 기록이 아직 없습니다.":"저장된 상세 진행 기록이 아직 없습니다. 이전 버전에서 수행한 내용은 복원되지 않습니다."):pending?"진행 내용을 확인하고 있어요.":"");
    view.retry.hidden=!failure;view.retry.disabled=!!pending;
  }
  function mount(){
    if(view)return;
    const toolbar=node("div",undefined,"progress-toolbar"),scope=node("span",undefined,"progress-scope");
    const button=text=>{const result=node("button",text,"text-button");result.type="button";return result;};
    const all=button("전체 기록"),current=button("이번 요청"),latest=button("최신 내용 보기"),older=button("이전 기록 50개 보기"),retry=button("다시 확인");
    toolbar.append(scope,all,current,latest);const note=node("p",undefined,"progress-note"),state=node("p",undefined,"progress-state");state.setAttribute("role","status");
    const scroller=node("div",undefined,"progress-scroll"),list=node("ol",undefined,"progress-records");scroller.tabIndex=0;scroller.setAttribute("aria-label","시간순 작업 상세 기록");scroller.append(list);
    const description=node("p","AI 설명과 도구 사용 내역을 시간순으로 보여줘요.","progress-description");
    view={toolbar,scope,all,current,latest,older,retry,note,state,scroller,list};body.append(description,toolbar,note,state,retry,older,scroller);
    all.onclick=()=>open();current.onclick=()=>open(currentRun);latest.onclick=()=>{olderWindow=false;newPending=false;void load("latest",true);};
    older.onclick=()=>void load("older");retry.onclick=()=>void load("latest",true);renderState();
  }
  function retainCompanions(received,extend,previousRows){
    const groups=new Map();
    for(const row of rows){const key=shellKey(row);if(!key)continue;if(!groups.has(key))groups.set(key,new Set());groups.get(key).add(row.kind);}
    const candidates=new Map((extend?[...companions,...previousRows,...received]:received).map(row=>[row.seq,row])),kept=new Map();
    for(const mate of candidates.values()){
      const key=shellKey(mate),kinds=groups.get(key);if(!kinds||kinds.has(mate.kind))continue;
      // At most one missing counterpart per retained primary identity.
      kept.set(key,mate);
    }
    companions=[...kept.values()].slice(-MAX_ROWS);
  }
  async function load(mode="refresh",reveal=false){
    if(!expanded||!sessionId||!hooks||pending)return;
    if(mode==="older"&&(!hasMore||!nextBefore))return;
    // Reading older output never jumps to the tail when a new event arrives.
    if(mode==="refresh"&&(olderWindow||!isBottom())){newPending=true;renderState();return;}
    const id=sessionId,ticket=generation,run=filter,before=mode==="older"?nextBefore:null;
    const request=new AbortController();controller=request;pending=request;dirty=false;failure="";renderState();
    let query=`/api/progress?id=${encodeURIComponent(id)}&limit=${PAGE}`;if(run)query+=`&runId=${encodeURIComponent(run)}`;if(before!==null)query+=`&before=${before}`;
    try{
      const value=await hooks.api(query,request.signal);
      if(ticket!==generation||sessionId!==id||filter!==run||!expanded||request.signal.aborted)return;
      const result=page(value);
      loaded=true;
      if(before!==null&&result.records.some(row=>row.seq>=before))throw Error("이전 진행 기록의 위치를 확인하지 못했어요.");
      if(value.progress){acceptMetadata(value.progress);updateSummary();}
      pageNotice=clean(value.notice,1000);
      // The user may start reading while the asynchronous request is in flight.
      if(mode==="refresh"&&!isBottom()){newPending=true;renderState();return;}
      const previousRows=rows;
      if(mode==="older"){
        const merged=new Map([...result.records,...rows].map(row=>[row.seq,row]));rows=[...merged.values()].sort((a,b)=>a.seq-b.seq);
        olderWindow=true;if(rows.length>MAX_ROWS)rows=rows.slice(0,MAX_ROWS);
      }else{rows=result.records;olderWindow=false;newPending=false;}
      retainCompanions(result.companions,mode==="older",previousRows);
      nextBefore=result.nextBefore;hasMore=result.hasMore;pageTruncated=result.truncated;renderRows(mode==="older"?"older":"latest");
      if(reveal)requestAnimationFrame(()=>{if(ticket===generation&&expanded&&sessionId===id&&filter===run)revealWithinWorkArea();});
    }catch(error){if(ticket===generation&&expanded&&!request.signal.aborted){failure=clean(error.message,500)||"진행 내용을 불러오지 못했어요.";renderState();}}
    finally{if(pending===request){pending=null;controller=null;renderState();if(dirty)schedule();}}
  }
  function schedule(){if(!expanded||timer!==null)return;if(pending){dirty=true;return;}timer=setTimeout(()=>{timer=null;void load();},200);}
  function acceptMetadata(value){
    if(!value||typeof value!=="object")return false;const next=normalizeMetadata(value);
    if(next.revision<metadata.revision||next.revision===metadata.revision&&next.lastSeq<metadata.lastSeq)return false;
    const advanced=next.lastSeq>metadata.lastSeq||next.revision>metadata.revision;metadata=next;return advanced;
  }
  function changed(value){const advanced=acceptMetadata(value);updateSummary();renderState();if(advanced&&expanded)schedule();}
  function activate(){if((globalThis.WorkspaceCapabilities?.isOpen()||globalThis.WorkspaceExtensions?.isOpen?.())){close();return;}if(expanded||!sessionId)return;globalThis.WorkspaceStream?.pause();expanded=true;mount();void load("latest",true);}
  function open(runId=null){
    if(!sessionId||!detail||(globalThis.WorkspaceCapabilities?.isOpen()||globalThis.WorkspaceExtensions?.isOpen?.()))return false;const next=clean(runId,160)||null;
    if(filter!==next){close();filter=next;}detail.open=true;updateSummary();activate();summary.focus({preventScroll:true});revealWithinWorkArea();return true;
  }
  function attach(value){
    hooks=value;host=document.getElementById("progress-view");if(!host)return;
    detail=node("details",undefined,"progress-detail");summary=node("summary",undefined,"progress-summary");count=node("span",undefined,"progress-count");body=node("div",undefined,"progress-body");
    disclosure=node("span","펼치기","disclosure-action");
    const symbol=node("span",undefined,"progress-symbol");symbol.setAttribute("aria-hidden","true");symbol.append(activityIcon());summary.append(symbol,node("span","전체 기록","progress-title"),count,disclosure);detail.append(summary,body);host.replaceChildren(detail);
    detail.ontoggle=()=>{updateDisclosure();if(detail.open)activate();else if(expanded)close();};
    const opener=document.getElementById("progress-open");if(opener)opener.onclick=()=>open();updateSummary();
  }
  return {attach,reset,open,close,metadata:changed,supportsExecutionDetails:true,
    activityChanged:()=>{updateSummary();if(expanded)renderState();},
    currentRun:value=>{currentRun=clean(value,160)||null;updateSummary();renderState();}};
})();
