// Test observer installed only in the isolated actual product page.
// Setup calls are explicitly excluded from measured native input results.
(() => {
  const kinds=['pointerdown','mousedown','pointerup','mouseup','click'];
  let trial=null, regression=null, setupError=null, setupDone=false;
  let armedTarget=null,keyboardTransition=null;
  let customDropCount=0,customDropMatches=false;
  let acceptInternalNoopDrop=false,noopDropCount=0,noopDropTrusted=false;
  const key=node=>{const element=node?.nodeType===3?node.parentElement:node;const e=element?.closest?.('#native-drag-custom,#native-drag-text,#native-drag-link,#native-drag-target,#prompt,#new-chat,#settings-open,#settings-close,#folder-dialog button[value="cancel"],#sessions .session-title-button,#sessions .session-drag');return e?.classList.contains('session-drag')?'drag:'+e.closest('[data-session-id]')?.dataset.sessionId:e?.classList.contains('session-title-button')?e.closest('[data-session-id]')?.dataset.sessionId:e?.matches('#folder-dialog button[value="cancel"]')?'folder-cancel':e?.id||null;};
  const state=()=>({active:active?.id||null,pending:!!pendingSelection,folder:document.getElementById('folder-dialog').open,settings:document.getElementById('settings-dialog').open,drag:!!sessionPointerDrag,dragId:sessionDragId,listHeld:!!pressedListButton?.list,streamNodes:document.querySelectorAll('#conversation [data-stream-key]').length,conversationElements:document.querySelectorAll('#conversation *').length});
  const targetSnapshot=()=>{if(!armedTarget)return null;const r=armedTarget.getBoundingClientRect();return {connected:armedTarget.isConnected,target:key(armedTarget),rect:{x:r.x,y:r.y,width:r.width,height:r.height}};};
  const trackTarget=()=>{if(!trial||trial.events.some(e=>e.kind==='click'))return;const now=targetSnapshot(),before=trial.targetAtArm;if(before&&now&&(!now.connected||now.target!==before.target||['x','y','width','height'].some(k=>Math.abs(now.rect[k]-before.rect[k])>.5)))trial.targetMoved=true;};
  const transitionSnapshot=()=>({key:keyboardTransition?.key||null,down:keyboardTransition?.down||0,up:keyboardTransition?.up||0,unexpected:keyboardTransition?.unexpected||0,
    focusedTarget:key(document.activeElement),neutralFocus:document.activeElement===document.body,documentFocused:document.hasFocus(),
    activeId:active?.id||null,messageCount:Array.isArray(active?.messages)?active.messages.length:null,lastRunIdPresent:!!active?.lastRunId,taskState:active?.state||null,
    events:keyboardTransition?.events||[],coverage:'DOM key counts since observer setup before ARM; not a global OS keyboard history.'});
  for(const kind of ['keydown','keyup'])window.addEventListener(kind,e=>{
    if(!keyboardTransition)return;
    const expected=e.key===keyboardTransition.key;
    if(!expected||!e.isTrusted)keyboardTransition.unexpected++;
    keyboardTransition[kind==='keydown'?'down':'up']++;
    if(keyboardTransition.events.length<16)keyboardTransition.events.push({kind,expected,trusted:e.isTrusted,observedMs:performance.now(),focusedTarget:key(document.activeElement),neutralFocus:document.activeElement===document.body});
  },{capture:true,passive:true});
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
    trackTarget();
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
  const regressionState=()=>({...state(),documentFocused:document.hasFocus(),focusedId:document.activeElement?.id||null,focusedTarget:key(document.activeElement),promptExpected:document.getElementById('prompt').value==='ax0',promptLength:document.getElementById('prompt').value.length,
    order:[...document.querySelectorAll('#sessions [data-session-id]')].map(e=>e.dataset.sessionId),dragActive:!!sessionPointerDrag?.active,
    selectedFixtureText:!!document.getElementById('native-drag-text')&&getSelection()?.toString()==='NATIVE DRAG TEXT',
    customDropCount,customDropMatches,
    noopDropCount,noopDropTrusted,
    selectionLength:getSelection()?.toString().length||0,
    pointerCaptured:[...document.querySelectorAll('#sessions .session-drag,#sessions .session-title-button')].some(e=>e.hasPointerCapture?.(regression?.pointerId??1))});
  for(const kind of ['keydown','keyup','input','cancel','pointerdown','pointerup','pointermove','pointercancel','gotpointercapture','lostpointercapture','mousedown','mouseup','click','dragstart','dragenter','dragover','drop','dragend','contextmenu','focus','blur'])window.addEventListener(kind,e=>{
    if(!regression)return;
    if(regression.events.length>=256){regression.dropped++;return;}
    if(kind==='pointerdown')regression.pointerId=e.pointerId;
    const allowedKeys=['Tab','Shift','Escape','ArrowLeft','Backspace','Enter'];
    const row={kind,observedMs:performance.now(),eventTime:e.timeStamp,trusted:e.isTrusted,target:key(e.target),key:typeof e.key==='string'?(allowedKeys.includes(e.key)?e.key:'character'):null,buttons:e.buttons??null,pointerId:e.pointerId??null,x:e.clientX??null,y:e.clientY??null,documentFocused:document.hasFocus(),defaultPrevented:e.defaultPrevented};
    regression.events.push(row);
    if(kind==='dragstart')setTimeout(()=>{row.defaultPreventedAfterDispatch=e.defaultPrevented;},0);
  },{capture:true,passive:true});
  window.productClickAudit={
    setup(id){setupError=null;setupDone=false;Promise.resolve(selectSession(id)).then(()=>{setupDone=true;},e=>{setupError=String(e);});return true;},
    setupState(){return {done:setupDone,error:setupError,state:state()};},
    cancelSetup(){document.getElementById('folder-dialog').close('cancel');return true;},
    prepare(selector){const e=document.querySelector(selector);if(!e||e.disabled)throw Error('Missing or disabled preparation target');e.scrollIntoView({block:'nearest',inline:'nearest',behavior:'instant'});return true;},
    point(selector){const e=document.querySelector(selector);if(!e||e.disabled)throw Error('Missing or disabled target');const r=e.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;if(!e.contains(document.elementFromPoint(x,y)))throw Error('Covered target');return {x,y,width:innerWidth,height:innerHeight,dpr:devicePixelRatio,target:key(e)};},
    arm(meta){if(trial)throw Error('Previous trial not taken');performance.clearResourceTimings();armedTarget=meta.selector?document.querySelector(meta.selector):null;const s=state();trial={...meta,targetAtArm:targetSnapshot(),targetMoved:false,events:[],dropped:0,transitions:[],sessionReads:[],mutations:0,mutationTimes:[],mutationTimesOmitted:0,conversationMutations:0,conversationMutationTimes:[],conversationMutationTimesOmitted:0,at:performance.now(),before:s,last:{folder:s.folder,settings:s.settings}};return s;},
    peek(){return {now:performance.now(),state:state()};},
    take(){mutation();trackTarget();if(trial)trial.targetAfter=targetSnapshot();const value={now:performance.now(),state:state(),audit:trial};trial=null;armedTarget=null;return value;},
    configureKeyboardTransition(keyName){if(keyboardTransition||!['Escape','Shift','Enter'].includes(keyName))throw Error('One allowed transition per fresh page');keyboardTransition={key:keyName,down:0,up:0,unexpected:0,events:[]};return transitionSnapshot();},
    transitionSnapshot,
    transitionNeutralFocus(){if(keyboardTransition?.key!=='Enter')throw Error('Neutral focus is only for explicit Enter transition');document.body.tabIndex=-1;document.body.focus({preventScroll:true});return transitionSnapshot();},
    prepareTyping(){const e=document.getElementById('prompt');if(e.disabled||e.readOnly||e.value)throw Error('Typing fixture must be empty and editable');e.focus({preventScroll:true});e.setSelectionRange(0,0);return document.hasFocus()&&document.activeElement===e;},
    cleanupTyping(){const e=document.getElementById('prompt');e.value='';e.dispatchEvent(new Event('input',{bubbles:true}));return true;},
    prepareSettings(){openSettings();document.getElementById('settings-close').focus({preventScroll:true});return true;},
    configureNoopDropProbe(enabled){acceptInternalNoopDrop=enabled===true;return acceptInternalNoopDrop;},
    prepareDragFixture(custom=false){
      if(document.getElementById('native-drag-fixture'))throw Error('Previous fixture still present');
      const pane=document.createElement('section');pane.id='native-drag-fixture';
      pane.style.cssText='position:fixed;right:16px;top:80px;z-index:2147483000;width:300px;padding:12px;background:#fff;color:#111;border:2px solid #444;font:18px monospace;user-select:text;';
      const text=document.createElement('span');text.id='native-drag-text';text.textContent='NATIVE DRAG TEXT';text.style.cssText='display:inline-block;white-space:pre;user-select:text;';
      const link=document.createElement('a');link.id='native-drag-link';link.href='#native-drag-target';link.textContent='Owned page anchor';link.style.cssText='display:block;margin:18px 0;color:#246;';
      const target=document.createElement('div');target.id='native-drag-target';target.textContent='Owned noneditable drop area';target.style.cssText='height:56px;border:1px solid #444;user-select:none;font-size:14px;';
      pane.append(text,link);
      customDropCount=0;customDropMatches=false;noopDropCount=0;noopDropTrusted=false;
      if(custom){
        const source=document.createElement('div');source.id='native-drag-custom';source.draggable=true;source.textContent='Owned custom MIME item';source.style.cssText='padding:6px;margin:8px 0;background:#ddd;user-select:none;font-size:14px;';
        const mime='application/x-ax-native-input-probe';
        source.addEventListener('dragstart',e=>{e.dataTransfer.setData(mime,'owned-fixture');e.dataTransfer.effectAllowed='copy';});
        target.addEventListener('dragover',e=>{if([...e.dataTransfer.types].includes(mime)){e.preventDefault();e.dataTransfer.dropEffect='copy';}});
        target.addEventListener('drop',e=>{if([...e.dataTransfer.types].includes(mime)){e.preventDefault();customDropCount++;customDropMatches=e.isTrusted&&e.dataTransfer.getData(mime)==='owned-fixture';}});
        pane.append(source);
      }
      if(acceptInternalNoopDrop&&!custom){
        let internalSource=null;
        const eligible=e=>internalSource&&e.dataTransfer&&![...e.dataTransfer.types].some(t=>t==='Files'||t==='application/x-ax-native-input-probe')&&[...e.dataTransfer.types].some(t=>t==='text/plain'||t==='text/uri-list');
        pane.addEventListener('dragstart',e=>{const source=key(e.target);internalSource=source==='native-drag-text'||source==='native-drag-link'?source:null;});
        pane.addEventListener('dragend',()=>{internalSource=null;});
        target.addEventListener('dragover',e=>{if(eligible(e)){e.preventDefault();e.dataTransfer.dropEffect='copy';}});
        target.addEventListener('drop',e=>{if(eligible(e)){e.preventDefault();noopDropCount++;noopDropTrusted=e.isTrusted;}});
      }
      pane.append(target);document.body.append(pane);getSelection()?.removeAllRanges();return true;
    },
    prepareConversationDragFixture(){
      this.prepareDragFixture();
      const pane=document.getElementById('native-drag-fixture');pane.classList.add('message-body');
      pane.style.userSelect='text';document.getElementById('conversation').append(pane);
      const image=document.createElement('img');image.id='native-drag-image';image.alt='Isolated drag fixture';image.width=70;image.height=40;
      image.src='data:image/svg+xml,'+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="70" height="40"><rect width="70" height="40" fill="gray"/></svg>');
      document.getElementById('native-drag-target').before(image);return true;
    },
    prepareConversationCustomFixture(){
      this.prepareDragFixture(true);
      const pane=document.getElementById('native-drag-fixture');pane.classList.add('message-body');document.getElementById('conversation').append(pane);
      WorkspaceAttachments.makeDraggable(document.getElementById('native-drag-custom'),active.workspace+'/native-fixture.txt',active.id);
      return true;
    },
    fixturePoint(which){
      const text=document.getElementById('native-drag-text');if(!text)throw Error('No drag fixture');
      const r=text.getBoundingClientRect();let x,y,node=text;
      if(which==='selectionStart'){x=r.left+1;y=r.top+r.height/2;}
      else if(which==='selectionEnd'){x=r.right-1;y=r.top+r.height/2;}
      else {node=document.getElementById(which==='custom'?'native-drag-custom':which==='link'?'native-drag-link':which==='image'?'native-drag-image':which==='drop'?'native-drag-target':'native-drag-text');const a=node.getBoundingClientRect();x=a.left+a.width/2;y=a.top+a.height/2;}
      if(!node.contains(document.elementFromPoint(x,y)))throw Error('Covered fixture point');
      return {x,y,width:innerWidth,height:innerHeight,dpr:devicePixelRatio,target:key(node)};
    },
    cleanupDragFixture(){getSelection()?.removeAllRanges();document.getElementById('native-drag-fixture')?.remove();return true;},
    regressionStart(kind){if(trial||regression)throw Error('Previous test not drained');regression={kind,events:[],dropped:0,pointerId:null,before:regressionState(),at:performance.now()};return regression.before;},
    regressionPeek(){return regressionState();},
    regressionSnapshot(){return {now:performance.now(),viewport:{width:innerWidth,height:innerHeight},state:regressionState(),audit:regression};},
    regressionTake(){const value={now:performance.now(),state:regressionState(),audit:regression};regression=null;return value;},
    stop(){observer.disconnect();conversationObserver.disconnect();resources.disconnect();trial=null;}
  };
})()
