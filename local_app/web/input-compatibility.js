/* Default-on input routing; saving never restarts the app or replays input. */
globalThis.WorkspaceInputCompatibility=(()=>{
  const endpoint="/api/input-compatibility";
  let nodes=null,services=null,observer=null,snapshot=null,draft=false;
  let mounted=false,ready=false,loading=false,saving=false,generation=0,notice="",failed=false;
  const isClosed=()=>Boolean(services?.isClosed?.());
  const active=()=>mounted&&!isClosed()&&Boolean(nodes?.dialog.open);
  const busy=()=>loading||saving;
  function validate(value,requireChoice=false){
    if(!value||typeof value!=="object"||Array.isArray(value)||
      !["enabled","requested","restartRequired","available","canEnable"].every(key=>typeof value[key]==="boolean")||
      !(value.applied===null||typeof value.applied==="boolean")||
      !(value.override===null||typeof value.override==="boolean")||
      !(!requireChoice&&value.automatic===undefined||typeof value.automatic==="boolean")||
      !(!requireChoice&&value.requestedKnown===undefined||typeof value.requestedKnown==="boolean")||
      !(value.reason===null||typeof value.reason==="string")||
      !(value.warning===undefined||value.warning===null||typeof value.warning==="string"))throw new Error("설정 응답을 확인할 수 없어요.");
    return {enabled:value.enabled,requested:value.requested,applied:value.applied,
      restartRequired:value.restartRequired,available:value.available,canEnable:value.canEnable,
      automatic:value.automatic===true,requestedKnown:value.requestedKnown!==false,
      override:value.override,reason:value.reason,warning:value.warning||null};
  }
  function canChoose(value){
    if(!active()||!ready||!snapshot||busy())return false;
    return !value||snapshot.enabled||(snapshot.override===null&&snapshot.available&&snapshot.canEnable);
  }
  function canSave(value){return canChoose(value)&&(value!==snapshot.enabled||(!value&&snapshot.automatic));}
  // aria-disabled keeps focus on the same native button while a request is pending.
  // Every action checks the same policy; the attribute alone is not enforcement.
  const unavailable=(node,value)=>node.setAttribute("aria-disabled",String(Boolean(value)));
  const mode=value=>value===null?"확인하지 못함":value?"호환 방식":"기존 방식";
  function render(){
    if(!mounted)return;
    nodes.section.setAttribute("aria-busy",String(busy()));
    nodes.section.dataset.state=failed?"error":busy()?"busy":"ready";
    nodes.toggle.setAttribute("aria-checked",String(draft));
    nodes.toggle.textContent=draft?"사용":"사용 안 함";
    unavailable(nodes.toggle,!canChoose(!draft));
    unavailable(nodes.save,!canSave(draft));
    unavailable(nodes.restore,!canSave(false));
    unavailable(nodes.refresh,!active()||busy());
    nodes.save.textContent=saving?"저장 중…":"선택 저장";
    nodes.current.textContent=snapshot?mode(snapshot.applied):"확인하지 못함";
    nodes.saved.textContent=snapshot?(snapshot.automatic?"기본값(사용)":snapshot.enabled?"사용":"사용 안 함"):"확인하지 못함";
    nodes.next.textContent=snapshot?(snapshot.requestedKnown?mode(snapshot.requested):"확인하지 못함"):"확인하지 못함";
    let reason=snapshot?.reason||"";
    if(snapshot&&snapshot.override!==null){
      reason="시험용 실행 설정이 우선 적용 중이에요. 저장된 선택을 끌 수 있지만, 반영하려면 일반 앱으로 다시 실행해 주세요.";
    }else if(snapshot&&!snapshot.canEnable&&!reason){
      reason="앱의 현재 입력 상태를 확인하지 못해 다시 켤 수 없어요. 저장된 선택을 끄는 것은 가능해요.";
    }
    if(snapshot?.warning)reason=[reason,snapshot.warning].filter(Boolean).join(" ");
    nodes.reason.textContent=reason;nodes.reason.hidden=!reason;
    nodes.restart.hidden=!snapshot?.restartRequired;
    nodes.message.textContent=loading?"설정을 확인하고 있어요.":saving?"선택을 저장하고 있어요.":notice;
  }
  function toggle(){
    if(!canChoose(!draft))return;
    draft=!draft;failed=false;
    notice=draft===snapshot.enabled?"":"아직 저장하지 않은 선택이에요.";render();
  }
  async function refresh(){
    if(!active()||busy())return;
    const ticket=++generation;loading=true;ready=false;failed=false;notice="";
    snapshot=null;render();
    try{
      const value=validate(await services.api(endpoint));
      if(ticket!==generation||!active())return;
      snapshot=value;draft=value.enabled;ready=true;
    }catch(error){
      if(ticket!==generation||!active())return;
      failed=true;notice="설정을 확인하지 못했어요. 다시 확인해 주세요.";
    }finally{
      if(ticket===generation){loading=false;if(active())render();}
    }
  }
  async function save(value=draft){
    if(typeof value!=="boolean"||!canSave(value))return;
    const ticket=++generation;saving=true;failed=false;notice="";draft=value;render();
    try{
      const result=validate(await services.api(endpoint,{enabled:value}),true);
      if(result.enabled!==value||result.automatic||!result.requestedKnown)throw new Error("저장한 선택과 응답이 달라요.");
      if(ticket!==generation||!active())return;
      snapshot=result;draft=result.enabled;ready=true;
      notice=result.override!==null?"선택을 저장했어요. 시험용 실행 설정이 우선하므로 일반 앱으로 다시 실행해 주세요.":
        "선택을 저장했어요.";
    }catch(error){
      if(ticket!==generation||!active())return;
      // A failed response cannot tell us whether a write reached the server.
      ready=false;snapshot=null;failed=true;
      notice="저장을 확인하지 못했어요. 다시 확인한 뒤 선택해 주세요.";
    }finally{
      saving=false;
      if(active()){
        if(ticket===generation)render();else void refresh();
      }
    }
  }
  function closed(){++generation;ready=false;loading=false;notice="";}
  const onSave=()=>{void save();};
  const onRestore=()=>{void save(false);};
  const onRefresh=()=>{void refresh();};
  function dispose(){
    if(!mounted)return;
    closed();mounted=false;observer?.disconnect();observer=null;
    nodes.toggle.removeEventListener("click",toggle);
    nodes.save.removeEventListener("click",onSave);
    nodes.restore.removeEventListener("click",onRestore);
    nodes.refresh.removeEventListener("click",onRefresh);
    nodes.dialog.removeEventListener("close",closed);
    globalThis.removeEventListener?.("pagehide",dispose);
  }
  function mount(options){
    if(mounted||typeof options?.api!=="function")return false;
    const byId=id=>document.getElementById(id);
    nodes={dialog:byId("settings-dialog"),section:byId("input-compatibility-section"),
      toggle:byId("input-compatibility-toggle"),save:byId("input-compatibility-save"),
      restore:byId("input-compatibility-restore"),refresh:byId("input-compatibility-refresh"),
      current:byId("input-compatibility-current"),saved:byId("input-compatibility-saved"),
      next:byId("input-compatibility-next"),reason:byId("input-compatibility-reason"),
      restart:byId("input-compatibility-restart"),message:byId("input-compatibility-message")};
    if(Object.values(nodes).some(node=>!node))return false;
    services=options;mounted=true;ready=false;snapshot=null;draft=false;notice="";failed=false;
    nodes.toggle.addEventListener("click",toggle);
    nodes.save.addEventListener("click",onSave);
    nodes.restore.addEventListener("click",onRestore);
    nodes.refresh.addEventListener("click",onRefresh);
    nodes.dialog.addEventListener("close",closed);
    observer=new MutationObserver(()=>{if(nodes.dialog.open)void refresh();else closed();});
    observer.observe(nodes.dialog,{attributes:true,attributeFilter:["open"]});
    globalThis.addEventListener?.("pagehide",dispose);
    render();if(nodes.dialog.open)void refresh();return true;
  }
  return {mount,refresh,save,dispose};
})();
if(typeof api==="function")WorkspaceInputCompatibility.mount({api:(path,data)=>api(path,data),
  isClosed:()=>typeof appClosed!=="undefined"&&appClosed||typeof quitting!=="undefined"&&quitting});
