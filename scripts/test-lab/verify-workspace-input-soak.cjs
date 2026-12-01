/* Actual shipped frontend in Chromium, isolated synthetic API only.
 * Browser-protocol mouse input is NOT a Windows/WebView input delivery test.
 * No Claude, personal state, real file changes, or application installation.
 * NODE_PATH=<playwright modules> node this-file --output <json> --cycles 100
 * --sidebar-ref <git SHA> uses the same fixture against an immutable baseline.
 */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
const {performance}=require('node:perf_hooks');
const {chromium}=require('playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const arg=name=>process.argv.includes(name)?process.argv[process.argv.indexOf(name)+1]:null;
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));

async function main(){
  const cycles=Number(arg('--cycles')||100),spacing=Number(arg('--spacing-ms')||1000),historyRepeat=Number(arg('--history-repeat')||20);
  const fixedHold=arg('--hold-ms')===null?null:Number(arg('--hold-ms'));
  assert.ok(Number.isSafeInteger(cycles)&&cycles>=10&&cycles<=1000);
  assert.ok(Number.isFinite(spacing)&&spacing>=0&&spacing<=5000);
  assert.ok(Number.isSafeInteger(historyRepeat)&&historyRepeat>=1&&historyRepeat<=100);
  assert.ok(fixedHold===null||(Number.isFinite(fixedHold)&&fixedHold>=30&&fixedHold<=500));
  const output=path.resolve(arg('--output')||'outputs/input-soak.json');
  fs.mkdirSync(path.dirname(output),{recursive:true});
  const report={format:1,passed:false,sourceRef:arg('--sidebar-ref')||'working-tree',cycles,spacingMs:spacing,
    scope:'Chromium browser-protocol input with actual frontend and synthetic API; not OS/WebView delivery or live Claude streaming.',
    memoryScope:'Renderer JavaScript heap after explicit GC, DOM counters, renderer task duration. Not total native/WebView process memory.',
    trials:[],memory:[],pageErrors:[]};
  const save=()=>fs.writeFileSync(output,JSON.stringify(report,null,2));
  const browser=await chromium.launch({headless:true,executablePath:process.env.WORKSPACE_BROWSER||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
  let f;
  try{
    report.browser=browser.version();f=await fixture(browser);
    const {page,rows,calls}=f,cdp=await page.context().newCDPSession(page);
    await cdp.send('Performance.enable');
    const messages=Array.from({length:140},(_,i)=>i%2
      ?{role:'assistant',text:'| 항목 | 값 |\n|---|---|\n'+Array.from({length:20},(_,n)=>'| '+n+' | '+('반복 점검 내용 '.repeat(historyRepeat))+' |').join('\n')+'\n\n```powershell\nWrite-Output "fixture only"\n```'}
      :{role:'user',text:'독립 메모리 검증 요청 '+i});
    report.history={messages:messages.length,textCharacters:messages.reduce((n,m)=>n+m.text.length,0),tables:70,codeBlocks:70};
    await page.route('**/api/session?*',route=>{
      const id=new URL(route.request().url()).searchParams.get('id'),row=rows.find(r=>r.id===id);
      return route.fulfill({json:{...row,messages,requests:[],toolActivity:[],executions:[]}});
    });
    await page.evaluate(()=>{
      globalThis.inputSoakCounters={pointerdown:0,pointerup:0,click:0};
      for(const type of Object.keys(inputSoakCounters))window.addEventListener(type,e=>{
        if(e.button===0&&e.target.closest?.('#new-chat,#sessions .session-title-button'))inputSoakCounters[type]++;
      },{capture:true,passive:true});
    });
    const selectors=[0,1].map(i=>'#sessions [data-session-id="'+rows[i].id+'"] .session-title-button');
    const center=async selector=>page.locator(selector).evaluate(node=>{
      const r=node.getBoundingClientRect(),p={x:r.x+r.width/2,y:r.y+r.height/2};
      if(!node.contains(document.elementFromPoint(p.x,p.y)))throw Error('Test target is covered');
      return p;
    });
    const positions=await Promise.all([...selectors,'#new-chat'].map(center));
    let nextStart=performance.now();
    const click=async(point,hold)=>{
      await delay(Math.max(0,nextStart-performance.now()));
      await page.mouse.move(point.x,point.y);
      const begin=performance.now();await page.mouse.down();
      try{await delay(hold);}finally{await page.mouse.up();}
      nextStart=begin+spacing;
      return performance.now()-begin;
    };
    const snapshot=async(label,iteration)=>{
      const pre=await cdp.send('Runtime.getHeapUsage');
      await cdp.send('HeapProfiler.collectGarbage');
      const [heap,dom,metrics,state]=await Promise.all([
        cdp.send('Runtime.getHeapUsage'),cdp.send('Memory.getDOMCounters'),cdp.send('Performance.getMetrics'),
        page.evaluate(()=>({activeId:active?.id,drag:!!sessionPointerDrag,dragId:sessionDragId,
          listHeld:!!pressedListButton?.list,folderOpen:document.getElementById('folder-dialog').open,
          pendingSelection:!!pendingSelection,conversationElements:document.getElementById('conversation').querySelectorAll('*').length,
          displayedTables:document.getElementById('conversation').querySelectorAll('table').length,counters:{...inputSoakCounters}}))]);
      const m=Object.fromEntries(metrics.metrics.map(item=>[item.name,item.value]));
      const row={label,iteration,wallSeconds:performance.now()/1000,heapBeforeGc:pre.usedSize,heapAfterGc:heap.usedSize,
        heapCapacity:heap.totalSize,documents:dom.documents,nodes:dom.nodes,listeners:dom.jsEventListeners,
        taskDurationSeconds:m.TaskDuration,...state};
      assert.equal(state.drag,false);assert.equal(state.dragId,null);assert.equal(state.listHeld,false);
      assert.equal(state.folderOpen,false);assert.equal(state.pendingSelection,false);
      report.memory.push(row);calls.length=0;save();
    };
    const trial=async(i,record)=>{
      const which=i%2,id=rows[which].id,hold=fixedHold??[60,300,150,60,150,300][i%6];
      rows[2].state=i%2?'running':'done';
      // Synthetic background refresh overlaps held input. No synchronous JS
      // query is inserted between mouse down/up. This is not a Claude run.
      await page.evaluate(()=>{setTimeout(()=>{void WorkspaceAttention.refresh();},20);});
      const selectionHold=await click(positions[which],hold);
      await page.waitForFunction(id=>active?.id===id&&!pendingSelection,id);
      const newTaskHold=await click(positions[2],hold);
      await page.locator('#folder-dialog[open]').waitFor();
      await page.keyboard.press('Escape');
      await page.waitForFunction(id=>active?.id===id&&!document.getElementById('folder-dialog').open,id);
      if(record)report.trials.push({index:i,holdRequestedMs:hold,selectionCallMs:selectionHold,newTaskCallMs:newTaskHold,id,state:rows[2].state,selection:true,newTask:true,cancelPreservedTask:true});
    };
    for(let i=0;i<10;i++)await trial(i,false);
    await snapshot('warm',0);
    const startCounters=report.memory[0].counters;
    for(let i=0;i<cycles;i++){
      await trial(i,true);
      if((i+1)%10===0||i+1===cycles){await snapshot('batch',i+1);console.log(JSON.stringify({progress:i+1,cycles,heapMiB:report.memory.at(-1).heapAfterGc/1048576}));}
    }
    await delay(1200);await snapshot('settled',cycles);
    const warm=report.memory[0],last=report.memory.at(-1),tail=report.memory.slice(-Math.min(5,report.memory.length-1));
    const heapGrowth=last.heapAfterGc-warm.heapAfterGc,listenerGrowth=last.listeners-warm.listeners;
    const allowedGrowth=Math.max(8*1048576,warm.heapAfterGc*.2);
    report.summary={successfulSelections:cycles,successfulNewTaskOpens:cycles,totalValidatedClicks:cycles*2,
      heapGrowthBytes:heapGrowth,allowedHeapGrowthBytes:allowedGrowth,listenerGrowth,
      nodeGrowth:last.nodes-warm.nodes,documentGrowth:last.documents-warm.documents,
      tailHeapRangeBytes:Math.max(...tail.map(r=>r.heapAfterGc))-Math.min(...tail.map(r=>r.heapAfterGc)),
      rendererTaskFraction:(last.taskDurationSeconds-warm.taskDurationSeconds)/(last.wallSeconds-warm.wallSeconds),
      counterDelta:Object.fromEntries(Object.keys(startCounters).map(k=>[k,last.counters[k]-startCounters[k]])),
      acceptance:'Fixed repeated workload after warmup; post-GC retained growth <= max(8 MiB,20%), listener growth <=4, document growth <=1; not a proof of unlimited-session absence of leaks.'};
    report.pageErrors=[...f.errors];
    assert.deepEqual(f.errors,[]);assert.ok(heapGrowth<=allowedGrowth,JSON.stringify(report.summary));
    assert.ok(listenerGrowth<=4,JSON.stringify(report.summary));assert.ok(last.documents-warm.documents<=1);
    assert.deepEqual(report.summary.counterDelta,{pointerdown:cycles*2,pointerup:cycles*2,click:cycles*2});
    report.passed=true;save();console.log(JSON.stringify(report.summary));
  }catch(error){report.error=error.stack||String(error);save();throw error;}
  finally{try{if(f)await f.finish();}finally{await browser.close();save();}}
}
main().catch(error=>{console.error(error);process.exitCode=1;});
