"use strict";

// One debounced writer, no interval or worker. Only changed task rows cross HTTP.
globalThis.WorkspaceDraftPersistence=(()=>{
  const dirty=new Set(),touched=new Set(),revisions=new Map(),saved=new Map(),forgotten=new Set(),archived=new Set(),epochs=new Map();
  let loading=null,retryTimer=null,readFailures=0,navigated=false;
  let map,hooks,ready=false,restoring=false,timer=null,deadline=null,flight=null,lastError="",errorOwner=null,savedSelected="home";
  const clone=value=>value?{text:value.text||"",attachments:[...(value.attachments||[])]}:null;
  function message(value,owner=null){
    const node=document.getElementById("draft-save-status");
    if(node){node.textContent=value;node.hidden=!value;}
    if(value&&value!==lastError)hooks?.notify?.(value);
    lastError=value;errorOwner=value?owner:null;
  }
  function retryRead(){
    if(ready||loading||retryTimer||!readFailures)return;
    // Back off during outages. Once idle, resume on focus, reconnection or an edit.
    const delay=[1200,3000,10000][readFailures-1]??(dirty.size?30000:0);
    if(delay)retryTimer=setTimeout(()=>void load(),delay);
  }
  function resumeRead(){
    if(!ready&&readFailures&&!retryTimer&&!loading)void load();
  }
  function schedule(){
    if(!ready||!dirty.size)return;
    clearTimeout(timer);timer=setTimeout(()=>{void flush(false).catch(()=>{});},800);
    if(!deadline)deadline=setTimeout(()=>{void flush(false).catch(()=>{});},5000);
  }
  function changed(id){
    if(restoring||forgotten.has(id)||archived.has(id))return;
    touched.add(id);dirty.add(id);
    if(ready)schedule();else resumeRead();
  }
  function viewed(id){
    // Navigation may update the selected ID, but is never evidence of an edit.
    navigated=true;
    if(!ready){resumeRead();return;}
    if(!forgotten.has(id)&&!archived.has(id)){dirty.add(id);schedule();}
  }
  class DraftMap extends Map{
    set(id,value){if(forgotten.has(id)||archived.has(id)&&!restoring)return this;super.set(id,clone(value));changed(id);return this;}
    delete(id){const existed=super.delete(id);changed(id);return existed;}
    clear(){for(const id of this.keys())this.delete(id);}
  }
  function body(id){
    // Selecting a row can update the last-viewed ID without converting its
    // empty tombstone to a newly edited blank string.
    if(!touched.has(id)&&saved.has(id))return JSON.parse(saved.get(id));
    const stash=hooks.stashes().find(row=>row.id===id);
    return {draft:clone(map.get(id)),stash:stash?{text:stash.text,attachments:[...stash.attachments],selectionStart:stash.selectionStart,selectionEnd:stash.selectionEnd}:null};
  }
  async function drain(){
    for(const id of [...dirty]){
      if(forgotten.has(id)||archived.has(id))continue;
      const value=body(id),signature=JSON.stringify(value);
      dirty.delete(id);
      if(saved.get(id)===signature&&savedSelected===(hooks.selected()||"home"))continue;
      const epoch=epochs.get(id)||0;
      try{
        const selected=hooks.selected()||"home";
        const result=await hooks.api("/api/drafts",{id,revision:revisions.get(id)||0,...value,selectedId:selected});
        if(forgotten.has(id))continue;
        if(result.skipped===true&&result.reason==="archived_work"){
          if(!archived.has(id)&&epoch===(epochs.get(id)||0))archive(id);
          continue;
        }
        if(!Number.isInteger(result.revision))throw Error("초안 저장을 확인하지 못했어요. 입력은 화면에 유지됩니다.");
        // A write may commit immediately before archive. Keep its confirmed
        // revision so a later restore can save again, without reviving its map.
        if(result.revision>=(revisions.get(id)||0)){
          revisions.set(id,result.revision);saved.set(id,signature);savedSelected=selected;
        }
        if(archived.has(id)||epoch!==(epochs.get(id)||0))continue;
        message("");
      }catch(error){if(forgotten.has(id)||archived.has(id)||epoch!==(epochs.get(id)||0))continue;dirty.add(id);message(error.message||"초안을 저장하지 못했어요. 입력은 화면에 유지됩니다.",id);throw error;}
    }
  }
  async function flush(settle=true){
    if(!ready&&settle&&touched.size)await load();
    clearTimeout(timer);clearTimeout(deadline);timer=deadline=null;
    if(!ready){if(touched.size)throw Error("아직 초안을 저장하지 못했어요. 잠시 후 자동으로 다시 시도합니다.");return true;}
    if(flight){await flight;if(dirty.size&&settle)return flush();return true;}
    flight=drain();try{await flight;}finally{flight=null;}
    if(dirty.size){if(settle)return flush();schedule();}
    return true;
  }
  async function read(){
    try{
      const timeout=globalThis.AbortSignal?.timeout?.(5000);
      const result=await hooks.api("/api/drafts",undefined,timeout);
      if(!Array.isArray(result.entries))throw Error("저장된 초안을 확인하지 못했어요.");
      restoring=true;savedSelected=result.selectedId||"home";
      for(const id of Array.isArray(result.archivedIds)?result.archivedIds:[])if(!touched.has(id))archive(id);
      const stashes=[];
      const liveStashes=new Set(hooks.stashes().map(row=>row.id));
      for(const row of result.entries){
        if(forgotten.has(row.id))continue;
        revisions.set(row.id,row.revision);saved.set(row.id,JSON.stringify({draft:row.draft,stash:row.stash}));
        if(archived.has(row.id))continue;
        if(row.stash&&!liveStashes.has(row.id))stashes.push({id:row.id,...row.stash});
        // Read the stored revision, but never replace an edit made while waiting.
        if(touched.has(row.id))continue;
        // Keep empty entries: they cancel stale recovery snapshots.
        map.set(row.id,row.draft||{text:"",attachments:[]});
      }
      hooks.restoreStashes(stashes);
      if(!map.has("home")&&!touched.has("home")&&map.has("home:work"))map.set("home",map.get("home:work"));
      if(navigated)dirty.add(hooks.selected());
      const selected=hooks.selected();
      if(map.has(selected)&&!touched.has(selected))hooks.restoreCurrent?.(selected);
      ready=true;readFailures=0;message("");
      return {selectedId:result.selectedId,untouched:!touched.size&&!navigated};
    }catch{
      readFailures++;
      if(readFailures>=3&&dirty.size)message("초안 저장이 지연되고 있어요. 자동으로 다시 시도합니다.");
      return null;
    }
    finally{restoring=false;schedule();}
  }
  function load(){
    if(loading)return loading;
    if(ready&&(touched.size||dirty.size||flight))return Promise.resolve({selectedId:savedSelected,untouched:false});
    clearTimeout(retryTimer);retryTimer=null;
    loading=read().finally(()=>{loading=null;retryRead();});
    return loading;
  }
  function attach(value){
    hooks=value;
    globalThis.addEventListener?.("online",resumeRead);
    globalThis.addEventListener?.("focus",resumeRead);
    document.addEventListener("visibilitychange",()=>{if(document.visibilityState==="hidden")void flush().catch(()=>{});});
    globalThis.addEventListener?.("pagehide",()=>{void flush().catch(()=>{});});
  }
  function allowStashRestore(id){
    if(archived.has(id))return false;
    if(restoring||!ready||!saved.has(id))return true;
    if(!JSON.parse(saved.get(id)).stash)return false;
    // A locally cleared stash wins even before its debounced write completes.
    return !touched.has(id)||hooks.stashes().some(row=>row.id===id);
  }
  const keepForRecovery=(id,draft)=>!archived.has(id)&&!forgotten.has(id)&&(!!draft?.text||!!draft?.attachments?.length||dirty.has(id)||!ready);
  function archive(id){
    if(forgotten.has(id))return;
    archived.add(id);epochs.set(id,(epochs.get(id)||0)+1);dirty.delete(id);touched.delete(id);
    if(map)Map.prototype.delete.call(map,id);
    if(errorOwner===id)message("");
    if(!dirty.size){clearTimeout(timer);clearTimeout(deadline);timer=deadline=null;}
  }
  function resume(id){if(archived.delete(id)){
    epochs.set(id,(epochs.get(id)||0)+1);
    const previous=saved.has(id)?JSON.parse(saved.get(id)):null;
    if(previous?.draft)Map.prototype.set.call(map,id,clone(previous.draft));
    if(previous?.stash)hooks.restoreStashes([{id,...previous.stash}]);
    changed(id);
  }}
  function forget(id){
    forgotten.add(id);archived.delete(id);epochs.delete(id);
    dirty.delete(id);touched.delete(id);revisions.delete(id);saved.delete(id);map.delete(id);
    if(errorOwner===id)message("");
  }
  return {createMap:()=>map=new DraftMap(),attach,load,flush,changed,viewed,forget,archive,resume,
    isArchived:id=>archived.has(id),allowStashRestore,keepForRecovery,
    hasPending:()=>dirty.size>0||!!flight,isReady:()=>ready};
})();
