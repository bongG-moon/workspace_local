/* Current product frontend, isolated synthetic API and browser-protocol input.
 * This does NOT test Windows input delivery or a live Claude request.
 * Every requested duration retains individual DOM event timestamps and result.
 */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const {performance}=require('node:perf_hooks');
const {chromium}=require('playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const arg=name=>process.argv.includes(name)?process.argv[process.argv.indexOf(name)+1]:null;
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const durations=[30,40,50,60,70,80];
function stats(values){
  if(!values.length)return null;
  const sorted=[...values].sort((a,b)=>a-b),q=p=>sorted[Math.min(sorted.length-1,Math.ceil(p*sorted.length)-1)];
  return {count:sorted.length,min:sorted[0],median:q(.5),p95:q(.95),max:sorted.at(-1)};
}
function shuffle(values,seed){
  let state=seed>>>0;
  for(let i=values.length-1;i>0;i--){state=(1664525*state+1013904223)>>>0;const j=state%(i+1);[values[i],values[j]]=[values[j],values[i]];}
  return values;
}
async function main(){
  const pairs=Number(arg('--pairs-per-interval')||50),spacing=Number(arg('--spacing-ms')||1000);
  assert.ok(Number.isSafeInteger(pairs)&&pairs>=1&&pairs<=200);
  assert.ok(Number.isFinite(spacing)&&spacing>=0&&spacing<=5000);
  const output=path.resolve(arg('--output')||'outputs/click-intervals-20261201/browser-matrix.json');
  fs.mkdirSync(path.dirname(output),{recursive:true});
  const report={format:1,passed:false,complete:false,startedUtc:new Date().toISOString(),
    scope:'Actual product frontend with synthetic API and Chromium browser-protocol mouse input; not Windows/WebView native delivery, physical input, or live Claude streaming.',
    timingScope:'Release deadline starts when the down command is sent. Up is sent when both the deadline and down acknowledgement have completed, preserving dispatch order; acknowledgement overruns are reported. Actual duration uses pointerup.timeStamp minus pointerdown.timeStamp in the page. Timestamps are not supplied by the driver. These are not hardware times.',
    durationToleranceMs:5,
    pairsPerInterval:pairs,requestedIntervalsMs:durations,spacingMs:spacing,
    sourceSha256:crypto.createHash('sha256').update(fs.readFileSync(path.join(__dirname,'../../local_app/web/app.js'))).digest('hex'),
    trials:[],warmup:[],memory:[],intervals:[],pageErrors:[]};
  const save=()=>fs.writeFileSync(output,JSON.stringify(report,null,2)+'\n');
  const browser=await chromium.launch({headless:true,executablePath:process.env.WORKSPACE_BROWSER||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
  let f;
  try{
    report.browser=browser.version();f=await fixture(browser);
    const {page,rows,calls}=f,cdp=await page.context().newCDPSession(page),sessionReads=[];
    await cdp.send('Performance.enable');
    const messages=Array.from({length:140},(_,i)=>i%2
      ?{role:'assistant',text:'| 항목 | 값 |\n|---|---|\n'+Array.from({length:20},(_,n)=>'| '+n+' | '+('반복 점검 내용 '.repeat(34))+' |').join('\n')+'\n\n```powershell\nWrite-Output "fixture only"\n```'}
      :{role:'user',text:'독립 메모리 검증 요청 '+i});
    report.history={messages:messages.length,textCharacters:messages.reduce((n,m)=>n+m.text.length,0),tables:70,codeBlocks:70};
    await page.route('**/api/session?*',route=>{
      const id=new URL(route.request().url()).searchParams.get('id'),row=rows.find(r=>r.id===id);
      sessionReads.push({id,at:performance.now()});
      return route.fulfill({json:{...row,messages,requests:[],toolActivity:[],executions:[]}});
    });
    await page.evaluate(()=>{
      const audit={armed:null,finished:null,listenerCount:5};
      const targetKey=node=>{
        const button=node?.closest?.('#new-chat,#sessions .session-title-button');
        return button?.id==='new-chat'?'new-chat':button?.closest('[data-session-id]')?.dataset.sessionId||null;
      };
      const markMutation=()=>{
        const a=audit.armed;if(!a)return;
        const dot=document.querySelector('#sessions [data-session-id="group-3"] .session-state-dot');
        const state=dot?.dataset.state||null;
        if(state!==a.backgroundRenderedState){a.backgroundRenderedState=state;a.backgroundMutations.push({at:performance.now(),state});}
        const open=document.getElementById('folder-dialog').open;
        if(open&&!a.lastFolderOpen){a.dialogOpenCount++;a.dialogOpens.push(performance.now());}
        a.lastFolderOpen=open;
      };
      const observer=new MutationObserver(markMutation);
      observer.observe(document.getElementById('sessions'),{subtree:true,childList:true,attributes:true});
      observer.observe(document.getElementById('folder-dialog'),{attributes:true,attributeFilter:['open']});
      for(const type of ['pointerdown','pointerup','mousedown','mouseup','click']){
        window.addEventListener(type,event=>{
          const a=audit.armed;if(!a||event.button!==0)return;
          const key=targetKey(event.target);
          a.events.push({kind:type,eventTime:event.timeStamp,observedMs:performance.now(),target:key,
            button:event.button,buttons:event.buttons,pointerId:event.pointerId??null,trusted:event.isTrusted,defaultPrevented:event.defaultPrevented});
          if(type==='pointerdown'&&key===a.target&&!a.refreshScheduled){
            a.refreshScheduled=true;
            // Start from the actual observed down. The timer cannot run during
            // the driver's one-second spacing before the input begins.
            setTimeout(()=>{
              a.refreshStart=performance.now();
              Promise.resolve(WorkspaceAttention.refresh()).then(()=>{a.refreshEnd=performance.now();markMutation();},error=>{a.refreshError=String(error);});
            },10);
          }
        },{capture:true,passive:true});
      }
      globalThis.intervalAudit={arm(meta){
        if(audit.armed)throw Error('Previous interval audit was not drained');
        const dot=document.querySelector('#sessions [data-session-id="group-3"] .session-state-dot');
        audit.armed={...meta,events:[],refreshScheduled:false,refreshStart:null,refreshEnd:null,refreshError:null,
          backgroundRenderedState:dot?.dataset.state||null,backgroundMutations:[],lastFolderOpen:document.getElementById('folder-dialog').open,
          dialogOpenCount:0,dialogOpens:[],preparedAt:performance.now(),activeBefore:active?.id||null};
        return {activeBefore:active?.id||null,folderOpen:document.getElementById('folder-dialog').open};
      },peek(){return audit.armed;},take(){const result=audit.armed;audit.armed=null;return result;},stop(){observer.disconnect();}};
    });
    const selectors=[0,1].map(i=>'#sessions [data-session-id="'+rows[i].id+'"] .session-title-button');
    const positions=await Promise.all([...selectors,'#new-chat'].map(selector=>page.locator(selector).evaluate(node=>{
      const r=node.getBoundingClientRect(),p={x:r.x+r.width/2,y:r.y+r.height/2};
      if(!node.contains(document.elementFromPoint(p.x,p.y)))throw Error('Initial target is covered');return p;
    })));
    let nextStart=performance.now(),lastDown=null,sequence=0,pairIndex=0;
    const press=async(point,hold,prepare)=>{
      await delay(Math.max(0,nextStart-performance.now()));
      await page.mouse.move(point.x,point.y);
      prepare();
      const downCall=performance.now(),previousStart=lastDown;lastDown=downCall;
      let downReturned=null,upReturned=null,downError=null,upCall;
      const downResponse=cdp.send('Input.dispatchMouseEvent',{type:'mousePressed',x:point.x,y:point.y,button:'left',buttons:1,clickCount:1,pointerType:'mouse'})
        .then(()=>{downReturned=performance.now();},error=>{downError=error;});
      // Start the timer immediately; wait for the down acknowledgement only
      // to preserve dispatch order. Any resulting overrun stays in evidence.
      await Promise.all([downResponse,delay(hold)]);upCall=performance.now();
      const upResponse=cdp.send('Input.dispatchMouseEvent',{type:'mouseReleased',x:point.x,y:point.y,button:'left',buttons:0,clickCount:1,pointerType:'mouse'})
        .then(()=>{upReturned=performance.now();});
      await Promise.all([downResponse,upResponse]);if(downError)throw downError;
      nextStart=downCall+spacing;
      return {downCallMs:downCall,downReturnedMs:downReturned,upCallMs:upCall,upReturnedMs:upReturned,
        callHoldMs:upCall-downCall,downAcknowledgementOverrunMs:Math.max(0,(downReturned??upCall)-(downCall+hold)),actualStartSpacingMs:previousStart===null?null:downCall-previousStart};
    };
    const snapshot=async(label)=>{
      await cdp.send('HeapProfiler.collectGarbage');
      const [heap,dom,state]=await Promise.all([cdp.send('Runtime.getHeapUsage'),cdp.send('Memory.getDOMCounters'),
        page.evaluate(()=>({activeId:active?.id||null,drag:!!sessionPointerDrag,dragId:sessionDragId,listHeld:!!pressedListButton?.list,
          folderOpen:document.getElementById('folder-dialog').open,pendingSelection:!!pendingSelection,
          displayedTables:document.querySelectorAll('#conversation table').length,conversationElements:document.querySelectorAll('#conversation *').length}))]);
      assert.equal(state.drag,false);assert.equal(state.dragId,null);assert.equal(state.listHeld,false);
      assert.equal(state.folderOpen,false);assert.equal(state.pendingSelection,false);assert.equal(state.displayedTables,70);
      report.memory.push({label,countedClicks:report.trials.length,heapAfterGc:heap.usedSize,documents:dom.documents,nodes:dom.nodes,listeners:dom.jsEventListeners,...state});
      calls.length=0;sessionReads.length=0;save();
    };
    const click=async(kind,hold,id,point,state,counted)=>{
      const number=++sequence,target=kind==='selection'?id:'new-chat';
      const ready=await page.evaluate(meta=>intervalAudit.arm(meta),{number,target,kind,holdRequestedMs:hold});
      assert.equal(ready.folderOpen,false);
      if(kind==='selection')assert.notEqual(ready.activeBefore,id,'Must perform a real selection transition');
      else assert.equal(ready.activeBefore,id,'New-task input must start on the same restored task');
      const readOffset=sessionReads.length,driver=await press(point,hold,()=>{rows[2].state=state;});
      let outcomeError=null,restored=false;
      try{
        if(kind==='selection')await page.waitForFunction(id=>active?.id===id&&!pendingSelection,id,{timeout:2500});
        else await page.locator('#folder-dialog[open]').waitFor({timeout:2500});
        await page.waitForFunction(()=>intervalAudit.peek()?.refreshEnd!==null||intervalAudit.peek()?.refreshError!==null,null,{timeout:2500});
      }catch(error){outcomeError=String(error);}
      const observed=await page.evaluate(()=>({audit:intervalAudit.take(),activeId:active?.id||null,
        folderOpen:document.getElementById('folder-dialog').open,pendingSelection:!!pendingSelection}));
      const events=observed.audit.events,counts=Object.fromEntries(['pointerdown','pointerup','mousedown','mouseup','click'].map(k=>[k,events.filter(e=>e.kind===k&&e.target===target).length]));
      const down=events.find(e=>e.kind==='pointerdown'&&e.target===target),up=events.find(e=>e.kind==='pointerup'&&e.target===target);
      const exactEvents=Object.values(counts).every(n=>n===1)&&events.length===5&&events.every(e=>e.trusted);
      const requestCount=sessionReads.slice(readOffset).filter(r=>r.id===id).length;
      const expectedOutcome=kind==='selection'?observed.activeId===id&&!observed.pendingSelection&&!observed.folderOpen&&requestCount===1
        :observed.folderOpen&&observed.audit.dialogOpenCount===1;
      const trial={number,kind,holdRequestedMs:hold,id,backgroundState:state,...driver,
        actualDomHoldMs:down&&up?up.eventTime-down.eventTime:null,
        withinRequestedBand:!!(down&&up&&Math.abs((up.eventTime-down.eventTime)-hold)<=report.durationToleranceMs),
        callbackSpanMs:down&&up?up.observedMs-down.observedMs:null,counts,sessionRequestCount:requestCount,
        refreshStartedDuringHold:!!(down&&up&&observed.audit.refreshStart>=down.observedMs&&observed.audit.refreshStart<=up.observedMs),
        refreshCompletedDuringHold:!!(down&&up&&observed.audit.refreshEnd>=down.observedMs&&observed.audit.refreshEnd<=up.observedMs),
        backgroundChangedDuringHold:!!(down&&up&&observed.audit.backgroundMutations.some(m=>m.at>=down.observedMs&&m.at<=up.observedMs)),
        observed,success:!outcomeError&&exactEvents&&expectedOutcome&&!observed.audit.refreshError,outcomeError};
      (counted?report.trials:report.warmup).push(trial);save();
      if(!trial.success)throw Error('Input trial failed; no recovery counted: '+JSON.stringify({number,kind,hold,counts,requestCount,outcomeError,observed}));
      if(kind==='new_task'){
        await page.keyboard.press('Escape');
        await page.waitForFunction(id=>active?.id===id&&!document.getElementById('folder-dialog').open&&!pendingSelection,id,{timeout:2500});
        restored=true;
      }
      trial.cancelPreservedTask=kind==='new_task'?restored:null;save();
    };
    const pair=async(hold,round,counted)=>{
      const which=pairIndex++%2,id=rows[which].id,state=round%2?'running':'done';
      await click('selection',hold,id,positions[which],state,counted);
      await click('new_task',hold,id,positions[2],state==='running'?'done':'running',counted);
    };
    for(let i=0;i<durations.length;i++)await pair(durations[i],i,false);
    await snapshot('warm');
    for(let round=0;round<pairs;round++){
      for(const hold of shuffle([...durations],301280+round))await pair(hold,round,true);
      if((round+1)%5===0||round+1===pairs){
        await snapshot('round_'+(round+1));
        console.log(JSON.stringify({progress:report.trials.length,total:pairs*durations.length*2,lastRequestedMs:report.trials.at(-1).holdRequestedMs}));
      }
    }
    await delay(1000);await snapshot('settled');
    report.intervals=durations.map(hold=>{
      const all=report.trials.filter(r=>r.holdRequestedMs===hold);
      return {requestedHoldMs:hold,attempts:all.length,passed:all.filter(r=>r.success).length,
        selections:all.filter(r=>r.kind==='selection'&&r.success).length,newTaskOpens:all.filter(r=>r.kind==='new_task'&&r.success).length,
        actualDomHoldMs:stats(all.map(r=>r.actualDomHoldMs)),driverCallHoldMs:stats(all.map(r=>r.callHoldMs)),
        passedWithinRequestedBand:all.filter(r=>r.success&&r.withinRequestedBand).length,
        outsideRequestedBand:all.filter(r=>!r.withinRequestedBand).length,
        downAcknowledgementOverruns:all.filter(r=>r.downAcknowledgementOverrunMs>0).length,
        startSpacingMs:stats(all.map(r=>r.actualStartSpacingMs).filter(n=>n!==null)),
        refreshStartedDuringHold:all.filter(r=>r.refreshStartedDuringHold).length,refreshCompletedDuringHold:all.filter(r=>r.refreshCompletedDuringHold).length,
        backgroundChangedDuringHold:all.filter(r=>r.backgroundChangedDuringHold).length,
        running:all.filter(r=>r.backgroundState==='running').length,done:all.filter(r=>r.backgroundState==='done').length};
    });
    report.actualDurationHistogram=[
      {label:'below_25ms',low:null,high:25},
      ...durations.map(n=>({label:String(n)+'ms_band',low:n-5,high:n+5})),
      {label:'85ms_and_above',low:85,high:null}
    ].map(bin=>({...bin,count:report.trials.filter(r=>(bin.low===null||r.actualDomHoldMs>=bin.low)&&(bin.high===null||r.actualDomHoldMs<bin.high)).length}));
    const warm=report.memory[0],last=report.memory.at(-1);
    report.memorySummary={heapGrowthBytes:last.heapAfterGc-warm.heapAfterGc,listenerGrowth:last.listeners-warm.listeners,nodeGrowth:last.nodes-warm.nodes,documentGrowth:last.documents-warm.documents};
    assert.equal(report.trials.length,pairs*12);assert.deepEqual(f.errors,[]);
    assert.ok(report.intervals.every(r=>r.passed===pairs*2&&r.selections===pairs&&r.newTaskOpens===pairs));
    assert.ok(report.memorySummary.listenerGrowth<=4);assert.ok(report.memorySummary.documentGrowth<=1);
    report.passed=true;report.complete=true;report.endedUtc=new Date().toISOString();save();
    console.log(JSON.stringify({intervals:report.intervals,memory:report.memorySummary}));
  }catch(error){report.error=error.stack||String(error);save();throw error;}
  finally{
    try{if(f){report.pageErrors=[...f.errors];await f.page.evaluate(()=>globalThis.intervalAudit?.stop());await f.finish();}}
    catch(error){report.passed=false;report.cleanupError=String(error);process.exitCode=1;}
    finally{try{await browser.close();}catch(error){report.passed=false;report.browserCleanupError=String(error);process.exitCode=1;}save();}
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
