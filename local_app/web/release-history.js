"use strict";

// Release history is read-only and independent from update/install state.
// Opening this dialog is the only automatic trigger for a remote history check.
globalThis.WorkspaceReleaseHistory = (() => {
  const $=id=>document.getElementById(id),endpoint="/api/app-update-history";
  const stable=value=>typeof value==="string"&&/^(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})$/.test(value);
  const plain=(value,limit)=>typeof value==="string"?value.replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g,"").slice(0,limit):"";
  let hooks=null,bound=false,stopped=false,generation=0,pending=false,timer=null,controller=null,returnFocus=null,polls=0;
  let selectedVersion="",optionKey="",localError="",notesVersion=null,notesSource=null;
  let snapshot={status:"idle",currentVersion:"",source:{provider:"",label:"배포 서버"},entries:[],checkedAt:null,error:null};

  function normalize(value){
    if(!value||!["idle","loading","ready","error"].includes(value.status)||!Array.isArray(value.entries))return null;
    const provider=value.source?.provider,byVersion=new Map();
    for(const row of value.entries.slice(0,30)){
      // Only actual deployment records are shown. Bundled descriptions must
      // never substitute for missing or unavailable deployment notes.
      if(!row||!stable(row.version)||row.origin!=="published")continue;
      const noteSource=row.noteSource===undefined?"deployment":row.noteSource;
      if(!["deployment","gitlab-release","package"].includes(noteSource))continue;
      if(provider==="github"&&noteSource!=="deployment")continue;
      if(byVersion.has(row.version))continue;
      const internal=provider==="gitlab";
      const notes=internal&&noteSource==="package"?"":plain(row.notes,32768);
      // A package record cannot borrow notes from the app bundle.
      byVersion.set(row.version,{version:row.version,title:plain(row.title,300)||`AX Workspace ${row.version}`,
        notes:notes.trim()?notes:internal?(noteSource==="gitlab-release"?"당시 릴리스 설명을 확인할 수 없습니다.":"당시 배포 설명을 확인할 수 없습니다."):"이 버전의 변경 내용이 아직 제공되지 않았어요.",
        emptyNotes:!notes.trim(),origin:row.origin,noteSource,
        publishedAt:typeof row.publishedAt==="string"&&Number.isFinite(Date.parse(row.publishedAt))?row.publishedAt:null});
    }
    return {status:value.status,currentVersion:stable(value.currentVersion)?value.currentVersion:"",
      source:{provider,label:plain(value.source?.label,120)||"배포 서버"},entries:[...byVersion.values()],
      checkedAt:typeof value.checkedAt==="number"&&Number.isFinite(value.checkedAt)?value.checkedAt:null,
      error:plain(value.error,1000)||null};
  }
  function dateText(value){return new Date(value).toLocaleDateString("ko-KR",{year:"numeric",month:"long",day:"numeric"});}
  function sourceLabel(row){
    if(snapshot.source.provider!=="gitlab")return "배포 이력";
    return {deployment:"사내 배포 설명","gitlab-release":"GitLab 릴리스 설명",package:"배포 파일 기록"}[row.noteSource];
  }
  function entryDate(row){
    if(snapshot.source.provider!=="gitlab")return row.publishedAt?dateText(row.publishedAt):"게시일 확인 필요";
    const label={deployment:"배포 기록일","gitlab-release":"릴리스 등록일",package:"패키지 등록일"}[row.noteSource];
    return `${label} ${row.publishedAt?dateText(row.publishedAt):"확인 필요"}`;
  }
  function text(id,value){const node=$(id);if(node.textContent!==value)node.textContent=value;}
  // Release notes have no task/file context. Build only text and formatting
  // nodes: no raw HTML, media, local previews or renderer-owned observers.
  const make=(tag,value)=>{const node=document.createElement(tag);if(value!==undefined)node.textContent=value;return node;};
  function visibleNotes(source){
    const lines=source.replace(/\r\n?/g,"\n").split("\n"),out=[];let fence=null,comment=false;
    for(const line of lines){
      if(fence){out.push(line);if(new RegExp("^ {0,3}"+fence[0]+"{"+fence.length+",}\\s*$").test(line))fence=null;continue;}
      const start=!comment&&/^ {0,3}(`{3,}|~{3,})/.exec(line);
      if(start){fence=start[1];out.push(line);continue;}
      if(!comment&&/^(?: {4}|\t)/.test(line)){out.push(line);continue;}
      let at=0,shown="";
      while(at<line.length){
        if(comment){const end=line.indexOf("-->",at);if(end<0){at=line.length;break;}comment=false;at=end+3;continue;}
        if(line.startsWith("<!--",at)){comment=true;at+=4;continue;}
        if(line[at]==="`"){
          let end=at+1;while(line[end]==="`")end++;
          const delimiter=line.slice(at,end),close=line.indexOf(delimiter,end);
          if(close>=0){shown+=line.slice(at,close+delimiter.length);at=close+delimiter.length;continue;}
          shown+=delimiter;at=end;continue;
        }
        shown+=line[at++];
      }
      out.push(shown);
    }
    return out.join("\n");
  }
  function noteUrl(raw){
    if(/[\x00-\x20\x7f\\]/.test(raw))return null;
    try{const url=new URL(raw);return ["http:","https:"].includes(url.protocol)&&!url.username&&!url.password?url.href:null;}catch(_){return null;}
  }
  function noteInline(parent,source,budget){
    // Fixed-size code delimiters avoid quadratic matching on long backtick runs.
    const tokens=/(`{1,2})([^`\n]+)\1|\*\*([^*\n]+)\*\*|\*([^*\n]+)\*|(!?)\[([^\[\]\n]{0,1000})\]\(([^)\n]{1,4096})\)/g;
    let at=0;
    for(const match of source.matchAll(tokens)){
      if(budget.inline--<=0)break;
      parent.append(document.createTextNode(source.slice(at,match.index)));at=match.index+match[0].length;
      if(match[1])parent.append(make("code",match[2]));
      else if(match[3])parent.append(make("strong",match[3]));
      else if(match[4])parent.append(make("em",match[4]));
      else if(match[5])parent.append(document.createTextNode(match[6]||"이미지"));
      else {
        const href=noteUrl(match[7]);
        if(href){const link=make("a",match[6]||href);link.href=href;link.target="_blank";link.rel="noopener noreferrer";parent.append(link);}
        else parent.append(document.createTextNode(match[0]));
      }
    }
    parent.append(document.createTextNode(source.slice(at)));
  }
  function renderNotes(row){
    const source=row?.notes||"",version=row?.version||"";
    if(source===notesSource&&version===notesVersion)return;
    notesSource=source;notesVersion=version;
    const parent=$("release-history-notes");parent.replaceChildren();
    const lines=visibleNotes(source).split("\n"),budget={inline:1024};let list=null,blocks=0;
    for(let i=0;i<lines.length;i++){
      const line=lines[i];if(!line.trim()){list=null;continue;}
      // Keep every remaining character visible without creating unbounded DOM.
      if(blocks++>=256){parent.append(make("pre",lines.slice(i).join("\n")));break;}
      const fence=/^ {0,3}(`{3,}|~{3,})[^\n]*$/.exec(line);
      if(fence){
        const close=new RegExp("^ {0,3}"+fence[1][0]+"{"+fence[1].length+",}\\s*$"),code=[];
        while(i+1<lines.length){i++;if(close.test(lines[i]))break;code.push(lines[i]);}
        const pre=make("pre");pre.append(make("code",code.join("\n")));parent.append(pre);list=null;continue;
      }
      if(/^(?: {4}|\t)/.test(line)){
        const code=[line.replace(/^(?: {4}|\t)/,"")];
        while(i+1<lines.length&&/^(?: {4}|\t)/.test(lines[i+1]))code.push(lines[++i].replace(/^(?: {4}|\t)/,""));
        const pre=make("pre");pre.append(make("code",code.join("\n")));parent.append(pre);list=null;continue;
      }
      const heading=/^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$/.exec(line),item=/^ {0,3}(?:([-+*])|(\d{1,9})[.)])\s+(.+)$/.exec(line),quote=/^ {0,3}>\s?(.*)$/.exec(line);
      if(item){const type=item[2]?"ol":"ul";if(!list||list.tagName.toLowerCase()!==type){list=make(type);if(item[2])list.setAttribute("start",item[2]);parent.append(list);}const entry=make("li");noteInline(entry,item[3],budget);list.append(entry);continue;}
      list=null;
      if(/^ {0,3}(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)){parent.append(make("hr"));continue;}
      const block=make(heading?"h"+Math.min(6,heading[1].length+2):quote?"blockquote":"p");
      noteInline(block,heading?heading[2]:quote?quote[1]:line,budget);parent.append(block);
    }
  }
  function render(){
    const rows=snapshot.entries,loading=pending||snapshot.status==="loading",failure=localError||(snapshot.status==="error"?snapshot.error||"배포 이력을 확인하지 못했어요.":"");
    text("release-history-empty","아직 확인된 배포 내역이 없어요. 배포 후 다시 확인해 주세요.");
    if(!rows.some(row=>row.version===selectedVersion))selectedVersion=rows.find(row=>row.version===snapshot.currentVersion)?.version||rows[0]?.version||"";
    const row=rows.find(item=>item.version===selectedVersion),select=$("release-history-version");
    const key=JSON.stringify([snapshot.currentVersion,snapshot.source.provider,rows.map(item=>[item.version,item.origin,item.noteSource])]);
    if(key!==optionKey){
      optionKey=key;
      const options=rows.map(item=>{const node=document.createElement("option");node.value=item.version;
        node.textContent=`${item.version}${item.version===snapshot.currentVersion?" · 현재 버전":""} · ${sourceLabel(item)}`;return node;});
      select.replaceChildren(...options);
    }
    select.value=selectedVersion;select.disabled=!rows.length;
    globalThis.WorkspaceAppearance?.enhanceSelect?.(select);
    $("release-history-content").hidden=!row;
    $("release-history-empty").hidden=!!row||loading||!!failure||snapshot.status!=="ready";
    document.querySelector(".release-history-picker").hidden=!rows.length;
    text("release-history-source",snapshot.source.label);
    text("release-history-help",row?.noteSource==="package"
      ?"배포 파일은 확인됐지만, 당시 작성한 변경 설명은 남아 있지 않아요."
      :"배포할 때 작성한 변경 내용을 보여드려요. 버전을 선택해 이전 내용도 확인할 수 있어요.");
    text("release-history-count",`${rows.length}개 버전`);
    text("release-history-detail-title",row?.title||"");
    text("release-history-meta",row?`${sourceLabel(row)} · ${entryDate(row)}`:"");
    $("release-history-current").hidden=!row||row.version!==snapshot.currentVersion;
    renderNotes(row);
    $("release-history-notes").dataset.empty=String(row?.emptyNotes===true);
    text("release-history-status",failure?(rows.length?`${failure} 저장된 변경 내역은 계속 볼 수 있어요.`:failure):loading||snapshot.status==="idle"?"배포 이력을 확인하고 있어요.":snapshot.checkedAt?`마지막 확인 · ${dateText(snapshot.checkedAt*1000)}`:rows.length?"저장된 배포 기록을 볼 수 있어요.":"표시할 변경 내역이 아직 없어요.");
    $("release-history-dialog").dataset.state=failure?"error":loading?"loading":snapshot.status;
    $("release-history-refresh").disabled=loading;
    $("release-history-refresh").setAttribute("aria-busy",String(loading));
    $("release-history-open").setAttribute("aria-expanded",String($("release-history-dialog").open===true));
  }
  function clearPoll(){clearTimeout(timer);timer=null;}
  function schedule(){
    clearPoll();
    if(stopped||!$("release-history-dialog").open||pending||snapshot.status!=="loading"||document.hidden===true)return;
    if(polls>=30){localError="확인이 오래 걸리고 있어요. 잠시 후 다시 확인해 주세요.";snapshot={...snapshot,status:"error"};render();return;}
    timer=setTimeout(()=>{timer=null;polls++;void request();},2000);
  }
  async function request(data,epoch=generation){
    if(stopped||epoch!==generation||pending||!hooks||!$("release-history-dialog").open)return false;
    pending=true;localError="";clearPoll();controller=new AbortController();render();
    try{
      const value=await hooks.api(endpoint,data,controller.signal);
      if(epoch!==generation||!$("release-history-dialog").open)return false;
      const next=normalize(value);if(!next)throw new Error("변경 내역을 확인하지 못했어요.");
      // A transitional empty reply is not an authoritative empty history.
      // Keep the last verified notes until a ready reply replaces them.
      snapshot=["loading","error"].includes(next.status)&&!next.entries.length&&snapshot.entries.length
        ?{...next,entries:snapshot.entries,currentVersion:snapshot.currentVersion,source:snapshot.source,checkedAt:snapshot.checkedAt}:next;
      return true;
    }catch(error){
      if(epoch===generation&&$("release-history-dialog").open){localError=plain(error?.message,1000)||"배포 서버에 연결하지 못했어요.";snapshot={...snapshot,status:"error"};}
      return false;
    }finally{if(epoch===generation){pending=false;controller=null;render();schedule();}}
  }
  async function open(){
    if(stopped||!hooks||$("release-history-dialog").open)return;
    const epoch=++generation;pending=false;polls=0;localError="";
    returnFocus=document.activeElement;hooks.openDialog("release-history-dialog");render();$("release-history-close").focus();
    await request(undefined,epoch);
    // A close/reopen cannot let the earlier request start another check.
    if(epoch===generation&&$("release-history-dialog").open)await request({action:"check",force:false},epoch);
  }
  function closed(){
    generation++;clearPoll();controller?.abort();controller=null;pending=false;
    const owner=returnFocus?.closest?.("dialog");
    const target=returnFocus?.isConnected&&!returnFocus.hidden&&!returnFocus.disabled&&(!owner||owner.open)?returnFocus:$("settings-open");
    returnFocus=null;render();target?.focus();
  }
  function bind(){
    $("release-history-open").onclick=open;
    $("release-history-close").onclick=$("release-history-dismiss").onclick=()=>$("release-history-dialog").close();
    $("release-history-dialog").oncancel=event=>{event.preventDefault();$("release-history-dialog").close();};
    $("release-history-dialog").onclose=closed;
    $("release-history-dialog").onkeydown=event=>{
      if(event.key!=="Tab"||event.ctrlKey||event.altKey||event.metaKey)return;
      const controls=[...$("release-history-dialog").querySelectorAll('button:not(:disabled),select:not(:disabled),a[href],[tabindex="0"]')]
        .filter(node=>node.getClientRects().length&&!node.hidden);
      const first=controls[0],last=controls.at(-1);
      if(event.shiftKey&&document.activeElement===first){event.preventDefault();last?.focus();}
      else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first?.focus();}
    };
    $("release-history-version").onchange=()=>{selectedVersion=$("release-history-version").value;render();$("release-history-notes").scrollTop=0;};
    $("release-history-refresh").onclick=()=>{if(pending||snapshot.status==="loading")return;polls=0;return request({action:"check",force:true});};
    document.addEventListener("visibilitychange",()=>{if(document.hidden)clearPoll();else schedule();});
    globalThis.addEventListener?.("pagehide",stop);
    render();
  }
  function stop(){stopped=true;generation++;clearPoll();controller?.abort();controller=null;pending=false;}
  return {attach:value=>{hooks=value;if(!bound){bound=true;bind();}},stop};
})();
