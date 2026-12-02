"use strict";

// Independent lazy readers for recorded reports. No reader executes commands or
// treats output as HTML; collapsed readers never request history.
globalThis.WorkspaceProgressView = (() => {
  let metadataSequence=0;
  function createReader(initialHost,requestRun,openReader){
  const PAGE=50,MAX_ROWS=250,MAX_TEXT=65536;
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
  function disclosureIcon(){
    const svg=document.createElementNS("http://www.w3.org/2000/svg","svg"),path=document.createElementNS("http://www.w3.org/2000/svg","path");
    svg.classList.add("progress-disclosure-icon");svg.setAttribute("viewBox","0 0 16 16");svg.setAttribute("aria-hidden","true");svg.setAttribute("focusable","false");
    path.setAttribute("d","M5.5 3.5 10 8 5.5 12.5");path.setAttribute("fill","none");path.setAttribute("stroke","currentColor");path.setAttribute("stroke-width","2");path.setAttribute("stroke-linecap","round");path.setAttribute("stroke-linejoin","round");svg.append(path);return svg;
  }
  let hooks=null,host=initialHost,detail=null,summary=null,count=null,disclosure=null,body=null,view=null;
  let sessionId=null,currentRun=null,filter=requestRun,metadata={count:0,lastSeq:0,revision:0,truncated:false,available:false};
  let expanded=false,generation=0,controller=null,pending=null,timer=null,dirty=false,rows=[],companions=[],cards=new Map(),timelineCache=null;
  let nextBefore=null,hasMore=false,pageTruncated=false,olderWindow=false,newPending=false,failure="",pageNotice="",loaded=false;
  let rawMode=false,rawTimelineCache=null,alternateCards=new Map(),modeScroll={readable:null,raw:null},preservedScrollTop=null;

  function normalizeMetadata(value){return {count:Number.isSafeInteger(value?.count)&&value.count>=0?value.count:0,
    lastSeq:Number.isSafeInteger(value?.lastSeq)&&value.lastSeq>=0?value.lastSeq:0,
    revision:Number.isSafeInteger(value?.revision)&&value.revision>=0?value.revision:0,
    truncated:value?.truncated===true,available:value?.available===true};}
  function updateSummary(){
    if(!host)return;host.hidden=!sessionId;
    updateDisclosure();
    count.textContent=filter?"":metadata.count?`${metadata.count}개 기록`:"";count.hidden=!!filter;
    if(!filter){const opener=document.getElementById("progress-open");if(opener)opener.disabled=!sessionId;}
  }
  function updateDisclosure(){
    const action=detail?.open?"접기":"펼치기";
    const title=summary?.querySelector(".progress-title"),label=filter?"이번 요청 기록":"전체 기록";
    if(title&&title.textContent!==label)title.textContent=label;
    if(disclosure&&!filter)disclosure.textContent=action;
    summary?.setAttribute("aria-label",`${filter?"이번 요청 기록":"업무 전체 기록"} ${action}`);
  }
  function cancel(){generation++;controller?.abort();controller=null;pending=null;clearTimeout(timer);timer=null;dirty=false;}
  function release(){rows=[];companions=[];cards.clear();alternateCards.clear();timelineCache=null;rawTimelineCache=null;modeScroll={readable:null,raw:null};nextBefore=null;hasMore=false;pageTruncated=false;olderWindow=false;newPending=false;failure="";pageNotice="";loaded=false;view=null;preservedScrollTop=null;body?.replaceChildren();}
  function close(){cancel();expanded=false;if(detail)detail.open=false;updateDisclosure();release();updateSummary();}
  function reset(id=null,value=null,runId=null){
    const next=clean(id,160)||null;
    if(next!==sessionId){close();sessionId=next;metadata=normalizeMetadata(value);rawMode=false;}
    currentRun=clean(runId,160)||null;changed(value);updateSummary();
  }
  function preserveReadingPosition(){
    // A detached scroll container may already report zero. Capture while the
    // old transcript is connected, before its parent replaces the children.
    if(expanded&&view&&host?.isConnected)preservedScrollTop=view.scroller.scrollTop;
  }
  function relocate(nextHost){
    if(!nextHost||nextHost===host)return;
    const top=preservedScrollTop??view?.scroller.scrollTop;host=nextHost;host.replaceChildren(detail);
    updateSummary();if(view&&Number.isFinite(top))view.scroller.scrollTop=top;preservedScrollTop=null;
  }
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
  function displayRecordedDuration(row){
    // Older app versions appended this summary to CLI result/error records.
    // Adapt only that generated trailing line; never rewrite tool payloads.
    if(!((row.kind==="result"&&row.title==="CLI 결과")||(row.kind==="error"&&row.title==="CLI 오류")))return row.text;
    return row.text.replace(/(^|\n)CLI 보고 소요 시간: (\d+(?:\.\d+)?(?:e[+-]?\d+)?)ms$/i,(line,prefix,value)=>{
      const milliseconds=Number(value);
      return Number.isFinite(milliseconds)&&milliseconds>=0&&milliseconds<1e12?`${prefix}CLI 보고 소요 시간: ${milliseconds/1000}초`:line;
    });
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
  function objectText(text){try{const value=JSON.parse(text);return value&&typeof value==="object"&&!Array.isArray(value)?value:null;}catch(_){return null;}}
  function codeLine(text){
    return /[{}]|```|~~~|<\/?[a-z][^>]*>|=>|==|:=|\$\(|&&|\|\||^[\[\]$]|\b[A-Za-z_$][\w.$]*\s*\([^)]*\)|(?:^|\s)--?[A-Za-z]|(?:[A-Za-z]:|\.{1,2})[\\/]|(?:^|\s)\/[\w.-]+\//i.test(text)||
      /^(?:[\w.-]+\s*=|["'][\w.-]+["']\s*:|(?:task_id|tool_use_id|output_file|file_path|exit_code|duration_ms)\s*:)/i.test(text)||
      /^(?:[>$#]\s*)?(?:(?:python(?:3|\.exe)?|py|node|npm|npx|pnpm|yarn|uv|pip|pip3|pytest|pwsh|powershell|cmd|bash|sh|git|rg|grep|find|curl|wget|echo|printf|cat|ls|dir|cd|rm|cp|mv|mkdir|docker|dotnet|java|javac|go|cargo|make|cmake|sudo|where|which|Get-[\w-]+|Set-[\w-]+|Invoke-[\w-]+|Start-[\w-]+|Remove-[\w-]+|Copy-[\w-]+|Move-[\w-]+|New-[\w-]+|Select-[\w-]+|Write-[\w-]+)\b|(?:import|from|const|let|var|function|class|def|return|print|assert|SELECT|INSERT|UPDATE|DELETE)\s)/i.test(text);
  }
  function prose(value,limit=180,metadata=false){
    if(typeof value!=="string")return "";
    let fenced=false;const lines=[];
    for(const raw of value.split(/\r?\n/)){
      const trimmed=raw.trim();if(/^(```|~~~)/.test(trimmed)){fenced=!fenced;continue;}
      if(fenced||/^(?: {4}|\t)/.test(raw)||!trimmed)continue;
      const line=trimmed.replace(/`[^`]*`/g,"").replace(/\[([^\]]+)\]\([^)]*\)/g,"$1").replace(/^#{1,6}\s+|^[-*+]\s+|^\d+[.)]\s+/g,"").replace(/\*\*|__/g,"").replace(/\s+/g," ").trim();
      // Prefer omission to displaying a code/log fragment as a human summary.
      if(!line||codeLine(line)||!(/[가-힣]/.test(line)||/\b[A-Za-z]{2,}\s+[A-Za-z]{2,}.*[.!?]$/.test(line)||metadata&&/^[A-Za-z][A-Za-z ,.:!?-]*\s+[A-Za-z][A-Za-z ,.:!?-]*$/.test(line)))continue;
      lines.push(line);if(lines.length===2)break;
    }
    const text=lines.join(" "),brief=text.split(/(?<=[.!?。])\s+/).slice(0,2).join(" ").trim();if(brief.length<=limit)return brief;
    const cut=brief.slice(0,limit-1),space=cut.lastIndexOf(" ");return cut.slice(0,space>limit/2?space:cut.length).trimEnd()+"…";
  }
  function filename(value){
    if(typeof value!=="string")return "";const name=value.replace(/\\/g,"/").split("/").at(-1)?.trim();
    return name&&name.length<=100&&/^[\p{L}\p{N}_. ()-]+$/u.test(name)?name:"";
  }
  function skillName(value){return typeof value==="string"&&value.length<=100&&/^[\p{L}\p{N}_.:/-]+$/u.test(value)?value:"";}
  function reportedState(value){return ({completed:"completed",complete:"completed",done:"completed",success:"completed",succeeded:"completed",failed:"error",failure:"error",error:"error",running:"running",in_progress:"running",started:"running",pending:"pending",queued:"pending",requested:"pending",cancelled:"interrupted",canceled:"interrupted",interrupted:"interrupted",stopped:"interrupted"})[typeof value==="string"?value.toLowerCase():""]||"";}
  function metadataProse(value){return prose(value?.summary,180,true)||prose(value?.message,180,true)||prose(value?.description,180,true);}
  function cliDuration(row){
    if(!((row.kind==="result"&&row.title==="CLI 결과")||(row.kind==="error"&&row.title==="CLI 오류")))return "";
    return displayRecordedDuration(row).match(/(?:^|\n)CLI 보고 소요 시간: (\d+(?:\.\d+)?(?:e[+-]?\d+)?)초$/i)?.[1]||"";
  }
  function summarize(row){
    const parsed=objectText(row.text),data=parsed?.patch&&typeof parsed.patch==="object"?{...parsed,...parsed.patch}:parsed;
    const state=reportedState(data?.status||data?.outcome),description=metadataProse(data);
    if(row.kind==="tool_input"){
      const file=filename(data?.file_path||data?.filePath||data?.path||data?.filename),skill=skillName(data?.skill||data?.skill_name||data?.name);
      if(row.tool==="Read")return {title:"파일 읽기 요청",text:file?`${file} 파일을 읽도록 요청했어요.`:"파일 읽기를 요청했어요."};
      if(row.tool==="Write"||row.tool==="Edit"||row.tool==="MultiEdit")return {title:"파일 변경 요청",text:file?`${file} 파일 변경을 요청했어요.`:"파일 변경을 요청했어요."};
      if(row.tool==="Skill")return {title:"Skill 사용 요청",text:skill?`${skill} Skill 사용을 요청했어요.`:"Skill 사용을 요청했어요."};
      return {title:"도구 사용 요청",text:description||"도구에 작업을 요청했어요."};
    }
    if(row.kind==="task"||row.kind==="hook"){
      const task=row.kind==="task",noun=task?"추가 작업":"자동 처리",who=task?"추가 작업자":"자동 처리";
      const suffix={completed:"완료",error:"오류",running:"진행 중",pending:"대기",interrupted:"중단"}[state]||"보고";
      const base={completed:`${who}의 완료 보고를 받았어요.`,error:`${who}의 오류가 보고됐어요.`,running:`${who}가 진행 중이라고 보고됐어요.`,pending:`${who}가 대기 중이라고 보고됐어요.`,interrupted:`${who}가 중단됐다고 보고됐어요.`}[state]||`${who}의 진행 보고를 받았어요.`;
      return {title:`${noun} ${suffix}`,text:description?`${base} ${description}`:base};
    }
    if(row.kind==="tool_result"||row.kind==="tool_progress"){
      const failed=row.isError===true||state==="error",title=failed?"도구 오류 보고":row.kind==="tool_progress"?"도구 진행 보고":"도구 응답 수신";
      return {title,text:description||(failed?"도구에서 오류가 보고됐어요.":row.kind==="tool_progress"?"도구의 진행 상태가 보고됐어요.":"도구 응답을 받았어요.")};
    }
    const title={assistant:"AI 설명",status:"작업 상태",result:"처리 결과",error:"오류 보고",report:"진행 보고",notice:"안내"}[row.kind]||"작업 기록";
    const duration=cliDuration(row),source=displayRecordedDuration(row).replace(/(?:^|\n)CLI 보고 소요 시간: [^\n]+$/,""),excerpt=description||prose(source,duration?125:180);
    const fallback=row.kind==="error"?"오류가 보고됐어요.":row.kind==="result"?"처리 결과가 보고됐어요.":row.kind==="status"?({completed:"완료 상태가 보고됐어요.",error:"오류 상태가 보고됐어요.",running:"작업이 진행 중이에요.",pending:"작업이 대기 중이에요.",interrupted:"중단 상태가 보고됐어요."}[state||reportedState(row.text)]||"작업 상태가 기록됐어요."):"기록의 상세 내용은 원문 출력에서 확인할 수 있어요.";
    return {title,text:[excerpt||fallback,duration?`보고된 소요 시간은 ${duration}초예요.`:""].filter(Boolean).join(" ")};
  }
  function appendSummary(item,text){
    const brief=text.split(/(?<=[.!?。])\s+/).slice(0,2).join(" ");
    item.append(node("p",brief.length>220?brief.slice(0,219).trimEnd()+"…":brief,"progress-record-summary"));
  }
  function makeRow(row,raw=false){
    const readable=raw?null:summarize(row),item=node("li",undefined,"progress-record"),heading=node("div",undefined,"progress-record-heading");item.dataset.seq=String(row.seq);item.dataset.kind=row.kind;
    heading.append(node("span",labels[row.kind]||"진행 보고","progress-kind"),node("strong",raw?row.title||row.tool||"작업 기록":readable.title),node("time",timeText(row.time)));
    if(raw)item.classList.add("progress-raw-record");item.append(heading);
    if(row.tool)item.append(toolLabel(row.tool));
    if(row.parentToolUseId)item.append(node("small","추가 작업자의 보고","progress-child"));
    if(raw)appendRawText(item,row.text);
    else appendSummary(item,readable.text);
    if(row.truncated)item.append(node("small","긴 내용은 저장된 범위까지만 표시합니다.","progress-truncated"));
    return item;
  }
  function appendRawText(item,text){
    const content=node("pre",text,"progress-record-text progress-raw-text");content.tabIndex=0;item.append(content);return content;
  }
  function rawTimeline(entries){
    if(rawTimelineCache?.source===entries)return rawTimelineCache.entries;
    const sequenced=new Map(),fallback=[];
    const add=row=>{if(row&&!sequenced.has(row.seq))sequenced.set(row.seq,{key:"raw:"+row.seq,type:"raw",row,seq:row.seq,time:row.time,position:row.seq});};
    for(const row of [...rows,...companions])add(row);
    for(const entry of entries){
      if(entry.type==="command"){
        if(entry.saved&&(!entry.input||!entry.result))fallback.push({...entry,key:"raw-saved:"+entry.identity,type:"raw_saved",seq:null,time:entry.saved.startedAt});
      }else if(entry.type==="legacy")fallback.push({...entry,key:"raw:"+entry.key,type:"raw_legacy"});
    }
    const records=[...sequenced.values()].sort((a,b)=>a.seq-b.seq),end=(records.at(-1)?.seq||0)+1;
    // Saved summaries do not have event sequence numbers. Keep their source
    // explicit and use only their recorded start time to place the summary.
    for(const entry of fallback){const time=stamp(entry.time),next=time===null?null:records.find(row=>stamp(row.time)!==null&&stamp(row.time)>time);entry.position=next?next.seq-.5:end;}
    const result=[...records,...fallback].sort((a,b)=>a.position-b.position||(stamp(a.time)||0)-(stamp(b.time)||0)||a.key.localeCompare(b.key));
    rawTimelineCache={source:entries,entries:result};return result;
  }
  function makeRawSaved(entry){
    const {saved}=entry,item=node("li",undefined,"progress-record progress-raw-record progress-saved-record"),heading=node("div",undefined,"progress-record-heading");
    item.dataset.kind="saved";item.dataset.source="saved_execution";
    heading.append(node("span","저장 명령","progress-kind"),node("strong",saved.description||entry.tool+" 명령"),node("time",timeText(saved.startedAt)));item.append(heading,toolLabel(entry.tool));
    if(!entry.input){item.append(node("span","저장된 명령","progress-section-label"));appendRawText(item,saved.command);}
    if(!entry.result){item.append(node("span","저장된 출력","progress-section-label"));appendRawText(item,saved.output);}
    item.append(node("small","상세 이벤트가 없는 부분의 저장된 명령 기록입니다. 입력과 결과의 개별 시점은 확인할 수 없습니다.","progress-source-note"));
    if(saved.truncated)item.append(node("small","긴 명령과 결과는 저장된 범위까지만 표시해요.","progress-truncated"));return item;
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
  function makeCommand(entry){
    const {input,result,saved}=entry,item=node("li",undefined,"progress-record progress-command-record"),heading=node("div",undefined,"progress-record-heading");
    const parsed=input?objectText(input.text):null;
    const outcome=result?(result.isError===true?"error":result.isError===false?"completed":["completed","error"].includes(saved?.state)?saved.state:"received"):
      saved&&["requested","completed","error","interrupted"].includes(saved.state)?saved.state:entry.running?"requested":"interrupted";
    const labels={requested:"호출 중",completed:"결과 수신",error:"실행 오류",interrupted:"결과 미확인",received:"결과 수신"};
    item.dataset.commandKey=entry.identity;item.dataset.executionState=outcome;item.dataset.kind="command";if(entry.seq!==null)item.dataset.seq=String(entry.seq);
    const description=prose(input?parsed?.description:saved?.description,110,true);
    heading.append(node("span","명령","progress-kind"),node("strong",description||"명령 실행"),node("span",labels[outcome],"progress-state-label"),node("time",timeText(entry.time)));item.append(heading,toolLabel(entry.tool));
    if(entry.parent)item.append(node("small","추가 작업자의 보고","progress-child"));
    const output=result?result.text:saved?.output||"",keyResult=metadataProse(objectText(output));
    const text=outcome==="requested"?"명령 실행을 요청했고 결과를 기다리고 있어요.":outcome==="error"?"명령 실행 중 오류가 보고됐어요.":outcome==="interrupted"?"명령 실행을 요청했지만 완료 결과는 확인하지 못했어요.":output?"명령 실행 응답을 받았어요.":"출력 내용이 없는 응답을 받았어요.";
    appendSummary(item,keyResult?`${text} ${keyResult}`:text);
    if(saved&&(!input||!result))item.append(node("small",!input&&!result?"저장된 명령 기록입니다.":"일부 내용은 저장된 명령 기록으로 보완했어요.","progress-source-note"));
    if(input?.truncated||result?.truncated||(!input||!result)&&saved?.truncated)item.append(node("small","긴 명령과 결과는 저장된 범위까지만 표시해요.","progress-truncated"));return item;
  }
  function makeLegacy(entry,raw=false){
    const row=entry.row,item=node("li",undefined,"progress-record progress-legacy-record"),heading=node("div",undefined,"progress-record-heading"),states={requested:"요청됨",running:"실행 중",completed:"결과 수신",error:"오류",interrupted:"결과 미확인"};
    heading.append(node("span","도구 요약","progress-kind"),node("strong",raw?row.action||row.tool||"도구 사용":"이전 도구 활동"),node("span",states[row.state]||"기록됨","progress-state-label"));item.append(heading);
    if(raw)item.classList.add("progress-raw-record");if(row.tool)item.append(toolLabel(row.tool));
    if(raw&&row.target){const target=appendRawText(item,row.target);if(row.tool==="Skill")target.dataset.toolKind="skill";}
    else if(!raw){
      const file=row.tool==="Read"?filename(row.target):"",skill=row.tool==="Skill"?skillName(row.target):"";
      const target=file?`${file} 파일에 관한 활동 기록이에요.`:skill?`${skill} Skill 활동 기록이에요.`:"이전에 저장된 도구 활동 요약이에요.";
      appendSummary(item,target);
    }
    item.append(node("small","이전 버전의 요약으로, 입력과 결과 원문은 포함되지 않습니다.","progress-source-note"));
    if(row.parentToolUseId)item.append(node("small","추가 작업자의 활동","progress-child"));return item;
  }
  function renderRows(mode,update=true){
    if(!view)return;const scroller=view.scroller;
    const allEntries=timeline();
    const entries=rawMode?rawTimeline(allEntries):allEntries;if(entries===view.timeline){if(mode==="latest")scroller.scrollTop=scroller.scrollHeight;if(update)renderState(false);return;}view.timeline=entries;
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
        (!["row","raw"].includes(entry.type)||before.row===entry.row)){previous.entry=entry;return previous.element;}
      const signature=JSON.stringify([entry.type,entry.seq,entry.time,entry.running,entry.row,entry.input,entry.result,entry.saved,entry.tool,entry.parent]);
      if(!previous||previous.signature!==signature){const element=entry.type==="row"?makeRow(entry.row):entry.type==="raw"?makeRow(entry.row,true):entry.type==="command"?makeCommand(entry):entry.type==="raw_saved"?makeRawSaved(entry):makeLegacy(entry,entry.type==="raw_legacy");cards.set(entry.key,{key:entry.key,signature,element,entry});}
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
    view.recordsFilter.setAttribute("aria-pressed",String(!rawMode));view.rawFilter.setAttribute("aria-pressed",String(rawMode));
    view.description.textContent=rawMode?"설명과 모든 도구의 입력과 결과를 저장된 원문으로 보여줘요.":"작업 내용과 핵심 결과를 간략하게 보여줘요.";
    view.note.hidden=!(rawMode||metadata.truncated||pageTruncated||olderWindow||pageNotice);
    view.note.textContent=[rawMode?"원문은 저장된 범위까지만 표시합니다.":"",pageNotice,olderWindow?"이전 기록을 보고 있어요. 최신 내용은 위 버튼에서 확인할 수 있습니다.":"",metadata.truncated||pageTruncated?"저장 한도를 넘은 이전 기록 또는 긴 내용의 일부가 생략되어 있습니다.":""].filter(Boolean).join(" ");
    const hasTimeline=!!view.timeline?.length;
    view.state.textContent=failure||(!rows.length?(pending?"진행 내용을 불러오고 있어요.":hasTimeline||pageNotice?"":filter?"이 요청에 저장된 상세 진행 기록이 아직 없습니다.":"저장된 상세 진행 기록이 아직 없습니다. 이전 버전에서 수행한 내용은 복원되지 않습니다."):pending?"진행 내용을 확인하고 있어요.":"");
    view.retry.hidden=!failure;view.retry.disabled=!!pending;
  }
  function setDisplayMode(raw){
    if(!view||rawMode===raw)return;
    const scroller=view.scroller,rect=scroller.getBoundingClientRect();
    const anchor=[...view.list.children].find(element=>element.getBoundingClientRect().bottom>rect.top);
    const key=anchor?[...cards.values()].find(card=>card.element===anchor)?.key:null;
    modeScroll[rawMode?"raw":"readable"]={top:scroller.scrollTop,key,offset:anchor?anchor.getBoundingClientRect().top-rect.top:0};
    [cards,alternateCards]=[alternateCards,cards];rawMode=raw;renderRows("preserve");
    const saved=modeScroll[rawMode?"raw":"readable"],target=saved?.key?cards.get(saved.key)?.element:null;
    if(saved)scroller.scrollTop=target?.isConnected?Math.max(0,scroller.scrollTop+target.getBoundingClientRect().top-scroller.getBoundingClientRect().top-saved.offset):saved.top;
  }
  function mount(){
    if(view)return;
    const toolbar=node("div",undefined,"progress-toolbar"),scope=node("span",undefined,"progress-scope");
    const button=text=>{const result=node("button",text,"text-button");result.type="button";return result;};
    const all=button("전체 기록"),current=button("이번 요청"),latest=button("최신 내용 보기"),older=button("이전 기록 50개 보기"),retry=button("다시 확인");
    const recordsFilter=button("전체 내역"),rawFilter=button("원문 출력"),filters=node("div",undefined,"progress-filters");
    filters.setAttribute("role","group");filters.setAttribute("aria-label","기록 표시 방식");filters.append(recordsFilter,rawFilter);
    toolbar.append(scope,all,current,latest);const note=node("p",undefined,"progress-note"),state=node("p",undefined,"progress-state");state.setAttribute("role","status");
    const scroller=node("div",undefined,"progress-scroll"),list=node("ol",undefined,"progress-records");scroller.tabIndex=0;scroller.setAttribute("aria-label","시간순 작업 상세 기록");scroller.append(list);
    const description=node("p","작업 내용과 핵심 결과를 간략하게 보여줘요.","progress-description");
    view={toolbar,scope,all,current,latest,older,retry,note,state,scroller,list,description,recordsFilter,rawFilter};body.append(description,toolbar,filters,note,state,retry,older,scroller);
    recordsFilter.onclick=()=>setDisplayMode(false);rawFilter.onclick=()=>setDisplayMode(true);
    all.onclick=()=>openReader();current.onclick=()=>openReader(currentRun);latest.onclick=()=>{olderWindow=false;newPending=false;void load("latest",true);};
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
  function open(){
    if(!sessionId||!detail||(globalThis.WorkspaceCapabilities?.isOpen()||globalThis.WorkspaceExtensions?.isOpen?.()))return false;
    detail.open=true;updateSummary();activate();summary.focus({preventScroll:true});revealWithinWorkArea();return true;
  }
  function attach(value){
    hooks=value;if(!host)return;
    detail=node("details",undefined,"progress-detail");summary=node("summary",undefined,"progress-summary");count=node("span",undefined,"progress-count");body=node("div",undefined,"progress-body");
    disclosure=node("span",filter?undefined:"펼치기","disclosure-action");
    if(filter){
      const metadataSlot=node("span",undefined,"request-metadata"),toggle=node("span",undefined,"progress-request-toggle");metadataSlot.id=`request-metadata-${++metadataSequence}`;metadataSlot.hidden=true;summary.setAttribute("aria-describedby",metadataSlot.id);
      disclosure.setAttribute("aria-hidden","true");disclosure.append(disclosureIcon());toggle.append(disclosure,node("span","이번 요청 기록","progress-title"));summary.append(metadataSlot,toggle,count);
    }else{
      const symbol=node("span",undefined,"progress-symbol");symbol.setAttribute("aria-hidden","true");symbol.append(activityIcon());summary.append(symbol,node("span","전체 기록","progress-title"),count,disclosure);
    }
    detail.append(summary,body);host.replaceChildren(detail);
    detail.ontoggle=()=>{updateDisclosure();if(detail.open)activate();else if(expanded)close();};
    updateSummary();
  }
  return {attach,reset,open,close,relocate,preserveReadingPosition,metadata:changed,
    activityChanged:()=>{updateSummary();if(expanded)renderState();},
    currentRun:value=>{currentRun=clean(value,160)||null;updateSummary();renderState();}};
  }
  let hooks=null,sessionId=null,currentRun=null,metadata=null,all=null;
  const requests=new Map(),cleanId=value=>typeof value==="string"?value.replace(/[\u0000-\u001f\u007f]/g,"").slice(0,160):"";
  function attach(value){
    hooks=value;const host=document.getElementById("progress-view");if(!host)return;
    all?.close();all=createReader(host,null,open);all.attach(hooks);all.reset(sessionId,metadata,currentRun);
    const opener=document.getElementById("progress-open");if(opener)opener.onclick=()=>open();
  }
  function mountRequest(runId,host){
    const run=cleanId(runId);if(!sessionId||!hooks||!run||!host)return false;
    let entry=requests.get(run);
    if(!entry){const reader=createReader(host,run,open);reader.attach(hooks);reader.reset(sessionId,metadata,currentRun);entry={reader,host};requests.set(run,entry);}
    else{entry.reader.relocate(host);entry.host=host;}
    host.classList.add("progress-view","progress-request-view");host.dataset.progressRunId=run;return true;
  }
  function syncRequests(values=[]){
    const kept=new Set();
    for(const value of values){const run=cleanId(value?.runId);if(mountRequest(run,value?.host))kept.add(run);}
    for(const [run,entry]of requests)if(!kept.has(run)){entry.reader.reset();entry.host.replaceChildren();requests.delete(run);}
  }
  function open(runId=null){
    const run=cleanId(runId);return run?requests.get(run)?.reader.open()||false:all?.open()||false;
  }
  function reset(id=null,value=null,runId=null){
    const next=cleanId(id)||null;
    if(next!==sessionId){for(const entry of requests.values()){entry.reader.reset();entry.host.replaceChildren();}requests.clear();}
    sessionId=next;metadata=value;currentRun=cleanId(runId)||null;all?.reset(sessionId,value,currentRun);
    for(const entry of requests.values())entry.reader.reset(sessionId,value,currentRun);
  }
  function each(callback){if(all)callback(all);for(const entry of requests.values())callback(entry.reader);}
  return {attach,reset,open,mountRequest,syncRequests,supportsExecutionDetails:true,
    close:()=>each(reader=>reader.close()),
    preserveReadingPositions:()=>each(reader=>reader.preserveReadingPosition()),
    metadata:value=>{metadata=value;each(reader=>reader.metadata(value));},
    activityChanged:()=>each(reader=>reader.activityChanged()),
    currentRun:value=>{currentRun=cleanId(value)||null;each(reader=>reader.currentRun(currentRun));}};
})();
