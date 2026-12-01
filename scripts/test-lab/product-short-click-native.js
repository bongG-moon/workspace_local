// Test observer installed only in the isolated actual product page.
// Setup calls are explicitly excluded from measured native input results.
(() => {
  const kinds=['pointerdown','mousedown','pointerup','mouseup','click'];
  let trial=null, regression=null, setupError=null, setupDone=false;
  const key=node=>{const e=node?.closest?.('#prompt,#new-chat,#settings-open,#settings-close,#folder-dialog button[value="cancel"],#sessions .session-title-button,#sessions .session-drag');return e?.classList.contains('session-drag')?'drag:'+e.closest('[data-session-id]')?.dataset.sessionId:e?.classList.contains('session-title-button')?e.closest('[data-session-id]')?.dataset.sessionId:e?.matches('#folder-dialog button[value="cancel"]')?'folder-cancel':e?.id||null;};
  const state=()=>({active:active?.id||null,pending:!!pendingSelection,folder:document.getElementById('folder-dialog').open,settings:document.getElementById('settings-dialog').open,drag:!!sessionPointerDrag,dragId:sessionDragId,listHeld:!!pressedListButton?.list,streamNodes:document.querySelectorAll('#conversation [data-stream-key]').length,conversationElements:document.querySelectorAll('#conversation *').length});
  const mutation=()=>{
    if(!trial)return;
    for(const [name,id] of [['folder','folder-dialog'],['settings','settings-dialog']]){
      const open=document.getElementById(id).open;
      if(open!==trial.last[name]){trial.transitions.push({name,open,at:performance.now()});trial.last[name]=open;}
    }
    trial.mutations++;if(trial.mutationTimes.length<256)trial.mutationTimes.push(performance.now());else trial.mutationTimesOmitted++;
  };
  const observer=new MutationObserver(mutation);
  for(const id of ['folder-dialog','settings-dialog'])observer.observe(document.getElementById(id),{attributes:true,attributeFilter:['open']});
  const conversationObserver=new MutationObserver(()=>{if(!trial)return;trial.conversationMutations++;if(trial.conversationMutationTimes.length<256)trial.conversationMutationTimes.push(performance.now());else trial.conversationMutationTimesOmitted++;});
  conversationObserver.observe(document.getElementById('conversation'),{subtree:true,childList:true,characterData:true});
  for(const kind of kinds)window.addEventListener(kind,e=>{
    if(!trial||e.button!==0)return;
    if(trial.events.length>=32){trial.dropped++;return;}
    trial.events.push({kind,eventTime:e.timeStamp,observedMs:performance.now(),trusted:e.isTrusted,target:key(e.target),button:e.button,buttons:e.buttons,x:e.clientX,y:e.clientY});
  },{capture:true,passive:true});
  // Observe real session GETs without replacing fetch or the product API.
  const resources=new PerformanceObserver(list=>{
    if(!trial)return;
    for(const row of list.getEntries()){
      const url=new URL(row.name,location.href);
      if(url.origin===location.origin&&url.pathname==='/api/session'&&row.startTime>=trial.at)trial.sessionReads.push({id:url.searchParams.get('id'),startTime:row.startTime,duration:row.duration});
    }
  });resources.observe({type:'resource',buffered:false});
  const regressionState=()=>({...state(),documentFocused:document.hasFocus(),focusedId:document.activeElement?.id||null,promptExpected:document.getElementById('prompt').value==='ax0',promptLength:document.getElementById('prompt').value.length,
    order:[...document.querySelectorAll('#sessions [data-session-id]')].map(e=>e.dataset.sessionId),dragActive:!!sessionPointerDrag?.active,
    pointerCaptured:[...document.querySelectorAll('#sessions .session-drag,#sessions .session-title-button')].some(e=>e.hasPointerCapture?.(regression?.pointerId??1))});
  for(const kind of ['keydown','keyup','input','cancel','pointerdown','pointerup','pointermove','pointercancel','gotpointercapture','lostpointercapture','click'])window.addEventListener(kind,e=>{
    if(!regression)return;
    if(regression.events.length>=256){regression.dropped++;return;}
    if(kind==='pointerdown')regression.pointerId=e.pointerId;
    const allowedKeys=['Tab','Shift','Escape','ArrowLeft','Backspace','Enter'];
    regression.events.push({kind,observedMs:performance.now(),eventTime:e.timeStamp,trusted:e.isTrusted,target:key(e.target),key:typeof e.key==='string'?(allowedKeys.includes(e.key)?e.key:'character'):null,buttons:e.buttons??null,pointerId:e.pointerId??null});
  },{capture:true,passive:true});
  window.productClickAudit={
    setup(id){setupError=null;setupDone=false;Promise.resolve(selectSession(id)).then(()=>{setupDone=true;},e=>{setupError=String(e);});return true;},
    setupState(){return {done:setupDone,error:setupError,state:state()};},
    cancelSetup(){document.getElementById('folder-dialog').close('cancel');return true;},
    prepare(selector){const e=document.querySelector(selector);if(!e||e.disabled)throw Error('Missing or disabled preparation target');e.scrollIntoView({block:'nearest',inline:'nearest',behavior:'instant'});return true;},
    point(selector){const e=document.querySelector(selector);if(!e||e.disabled)throw Error('Missing or disabled target');const r=e.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;if(!e.contains(document.elementFromPoint(x,y)))throw Error('Covered target');return {x,y,width:innerWidth,height:innerHeight,dpr:devicePixelRatio,target:key(e)};},
    arm(meta){if(trial)throw Error('Previous trial not taken');performance.clearResourceTimings();const s=state();trial={...meta,events:[],dropped:0,transitions:[],sessionReads:[],mutations:0,mutationTimes:[],mutationTimesOmitted:0,conversationMutations:0,conversationMutationTimes:[],conversationMutationTimesOmitted:0,at:performance.now(),before:s,last:{folder:s.folder,settings:s.settings}};return s;},
    peek(){return {now:performance.now(),state:state()};},
    take(){mutation();const value={now:performance.now(),state:state(),audit:trial};trial=null;return value;},
    prepareTyping(){const e=document.getElementById('prompt');if(e.disabled||e.readOnly||e.value)throw Error('Typing fixture must be empty and editable');e.focus({preventScroll:true});e.setSelectionRange(0,0);return document.hasFocus()&&document.activeElement===e;},
    cleanupTyping(){const e=document.getElementById('prompt');e.value='';e.dispatchEvent(new Event('input',{bubbles:true}));return true;},
    prepareSettings(){openSettings();document.getElementById('settings-close').focus({preventScroll:true});return true;},
    regressionStart(kind){if(trial||regression)throw Error('Previous test not drained');regression={kind,events:[],dropped:0,pointerId:null,before:regressionState(),at:performance.now()};return regression.before;},
    regressionPeek(){return regressionState();},
    regressionTake(){const value={now:performance.now(),state:regressionState(),audit:regression};regression=null;return value;},
    stop(){observer.disconnect();conversationObserver.disconnect();resources.disconnect();trial=null;}
  };
})()
