"use strict";

// One delegated tooltip and weak row metadata: rebuilding a session list does
// not accumulate listeners, timers, or detached buttons.
globalThis.WorkspaceSessionTooltip = (() => {
  const metadata=new WeakMap(),tip=el("div",null,"workspace-session-tooltip");
  tip.id="session-tooltip";tip.setAttribute("role","tooltip");tip.hidden=true;document.body.append(tip);
  let owner=null,kind=null,timer=null,dismissed=null;
  const field=(value,limit)=>typeof value==="string"?value.slice(0,limit):"";
  function described(button,enabled){
    if(!button)return;const ids=new Set((button.getAttribute("aria-describedby")||"").split(/\s+/).filter(Boolean));
    enabled?ids.add(tip.id):ids.delete(tip.id);if(ids.size)button.setAttribute("aria-describedby",[...ids].join(" "));else button.removeAttribute("aria-describedby");
  }
  function hide(){if(timer!==null)clearTimeout(timer);timer=null;described(owner,false);tip.hidden=true;tip.replaceChildren();owner=null;kind=null;}
  function decorate(button,item,{status="",dateLabel=""}={}){
    const running=globalThis.WorkspaceBackgroundTasks?.running(item)||[];
    metadata.set(button,{title:field(item.title,2000),workspace:item.kind==="chat"?"":field(item.workspace,4000),status:field(status,300),dateLabel:field(dateLabel,100),background:running.length,description:running.slice(0,3).map(record=>record.description).join("\n")});
    button.dataset.sessionTooltip="true";button.removeAttribute("title");
    if(owner===button&&!tip.hidden)show(button,kind);
  }
  function show(button,nextKind){
    const data=metadata.get(button);
    if(!data||!button.isConnected||button===dismissed||document.hidden||appClosed||document.querySelector("dialog[open]"))return hide();
    if(nextKind==="background"&&!data.background)return hide();
    owner=button;kind=nextKind;tip.dataset.kind=kind;tip.replaceChildren();
    tip.append(el("div",kind==="background"?`백그라운드 작업 ${data.background}개 실행 중`:data.title,"session-tooltip-heading"));
    const sub=kind==="background"?data.description:data.workspace;
    if(sub)tip.append(el("div",sub,"session-tooltip-sub"));
    if(kind==="title"){
      const state=[data.status,data.dateLabel].filter(Boolean).join(" · ");if(state)tip.append(el("div",state,"session-tooltip-sub"));
      if(data.background)tip.append(el("div",`백그라운드 작업 ${data.background}개 실행 중`,"session-tooltip-status"));
    }
    described(button,true);tip.hidden=false;
    const rect=(button.closest(".session-row")||button).getBoundingClientRect(),bounds=tip.getBoundingClientRect(),margin=12;
    let x=rect.right+10;if(x+bounds.width>innerWidth-margin)x=rect.left-bounds.width-10;
    x=Math.max(margin,Math.min(x,innerWidth-bounds.width-margin));
    const y=Math.max(margin,Math.min(rect.top,innerHeight-bounds.height-margin));
    tip.style.left=x+"px";tip.style.top=y+"px";
  }
  function request(button,nextKind,delay=350){
    if(button===dismissed||owner===button&&kind===nextKind)return;
    hide();owner=button;kind=nextKind;timer=setTimeout(()=>{timer=null;show(button,nextKind);},delay);
  }
  const target=event=>event.target?.closest?.('#sessions .session-title-button[data-session-tooltip]');
  document.addEventListener("pointerover",event=>{
    const button=target(event);if(!button)return;
    if(event.pointerType==="touch"||event.buttons){hide();return;}
    request(button,event.target.closest(".session-background-badge")?"background":"title");
  },{passive:true});
  document.addEventListener("pointerout",event=>{
    const button=target(event);if(!button)return;
    if(!button.contains(event.relatedTarget)){if(dismissed===button)dismissed=null;if(owner===button)hide();}
  },{passive:true});
  document.addEventListener("pointermove",event=>{
    if(event.pointerType==="touch"||event.buttons){if(owner)hide();return;}
    // A scroll/resize can hide the hint while the pointer remains inside the
    // same button. Resume on its next free move without restarting a pending
    // timer or undoing an explicit Escape/click dismissal.
    const button=target(event);
    if(button&&tip.hidden&&button!==dismissed)
      request(button,event.target.closest(".session-background-badge")?"background":"title");
  },{passive:true});
  document.addEventListener("pointerdown",()=>{dismissed=owner;hide();},{capture:true,passive:true});
  document.addEventListener("focusin",event=>{const button=target(event);if(button)request(button,"title",0);});
  document.addEventListener("focusout",event=>{const button=target(event);if(button){if(dismissed===button)dismissed=null;if(owner===button)hide();}});
  document.addEventListener("keydown",event=>{if(event.key==="Escape"&&owner){dismissed=owner;hide();}},true);
  document.addEventListener("scroll",hide,{capture:true,passive:true});
  document.addEventListener("visibilitychange",hide);
  globalThis.addEventListener("blur",()=>{dismissed=null;hide();});
  globalThis.addEventListener("resize",hide,{passive:true});
  globalThis.addEventListener("pagehide",()=>{dismissed=null;hide();});
  return {decorate,hide};
})();
