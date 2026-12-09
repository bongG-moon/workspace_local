/* Shipped frontend in Edge with isolated HTTP fixtures.
 * No Claude, native input, installed app or personal state is used.
 * node scripts/test-lab/verify-workspace-background-receipts.cjs --output <directory>
 */
'use strict';
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),crypto=require('node:crypto');
const assert=require('node:assert/strict'),Module=require('node:module');
const modules=path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules');
if(fs.existsSync(modules)){process.env.NODE_PATH=[process.env.NODE_PATH,modules].filter(Boolean).join(path.delimiter);Module._initPaths();}
const {chromium}=require(process.env.WORKSPACE_PLAYWRIGHT_PATH||'playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const root=path.resolve(__dirname,'../..');
const output=path.resolve(process.argv.includes('--output')?process.argv[process.argv.indexOf('--output')+1]:path.join(root,'outputs/background-receipts-20261209/ui-dots'));
fs.mkdirSync(output,{recursive:true});
const clone=value=>JSON.parse(JSON.stringify(value)),pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const checks=[],reads=[],screenshots=[],geometry=[];
const receipt={completed:'a'.repeat(64),error:'b'.repeat(64),cancelled:'c'.repeat(64),arrival:'d'.repeat(64)};
const longTitle='분기별 제조 운영 자료와 품질 개선 검토 결과를 함께 정리하는 아주 긴 업무 제목 전체 확인';
const now=Math.floor(Date.now()/1000)-300;
const task=(id,state,runId,key,offset)=>({id,taskId:id,runId,connectionGeneration:'native-connection-one',nativeRunId:'native-'+id,
 type:'local_bash',description:({completed:'이전 문서 파싱',error:'자료 검증',cancelled:'중단한 자료 집계',running:'계속 진행하는 후속 분석'})[state],
 state,startedAt:now+offset,updatedAt:now+offset+15,...(state==='running'?{}:{finishedAt:now+offset+15,completionReceipt:{id:key,seen:false}})});
const message=(runId,text,role='assistant')=>({role,runId,text,createdAt:now+2});
const longBody=label=>Array.from({length:75},(_,i)=>`${label} 내용 ${i+1}: 이전 작업과 새 작업의 읽음 상태를 구분하는 검증 문장입니다.`).join('\n\n');
function sources(){return Object.fromEntries(['app.js','background-tasks.js','background-tasks.css','background-receipts.js','session-tooltip.js','index.html']
 .map(name=>[name,crypto.createHash('sha256').update(fs.readFileSync(path.join(root,'local_app/web',name))).digest('hex')]));}

async function run(){
 const browser=await chromium.launch({headless:true,...(process.env.WORKSPACE_BROWSER?{executablePath:process.env.WORKSPACE_BROWSER}:{channel:'msedge'})});
 let f;
 try{
  f=await fixture(browser);const {page,rows}=f,[first,second]=rows;
  let revision=1,heldRead=null,holdRead=null,heldSelection=null,holdSelection=false,metadataOnly=true;
  Object.assign(first,{title:longTitle,state:'done',lastRunId:'current-run',connection:{connected:true,sessionId:'native-session',model:'fixture'},
   resultReceipt:{revision:7,seenRevision:7,runId:'prior-foreground'},
   messages:[message('old-run','문서 파싱을 시작했습니다.','user'),message('old-run','오래된 요청의 답변입니다.'),
    message('error-run','자료 검증을 요청합니다.','user'),message('error-run',longBody('자료 검증')),
    message('cancel-run','자료 집계를 요청합니다.','user'),message('cancel-run',longBody('자료 집계')),
    message('current-run','후속 분석을 진행해 주세요.','user'),message('current-run','답변은 마쳤으며 후속 분석은 백그라운드에서 진행 중입니다.')],
   backgroundTasks:[task('old-completed','completed','old-run',receipt.completed,1),task('old-error','error','error-run',receipt.error,30),
    task('old-cancelled','cancelled','cancel-run',receipt.cancelled,60),task('still-running','running','current-run',null,90)],
   backgroundTasksRevision:revision,backgroundTasksGeneration:'native-connection-one',backgroundTasksMetadataOnly:false});
  Object.assign(second,{state:'done',messages:[message('other-run','다른 업무를 확인하고 있습니다.')],backgroundTasks:[],backgroundTasksRevision:0});
  for(const [index,state,label]of [[2,'completed','완료'],[3,'error','실패'],[4,'cancelled','중단']])Object.assign(rows[index],{
   title:`백그라운드 ${label} 표시 확인`,state:'done',backgroundTasks:[task('example-'+state,state,'example-run-'+state,String(index).repeat(64),index)],
   backgroundTasksRevision:1,backgroundTasksMetadataOnly:false,resultReceipt:null});
  const unreadCounts=()=>Object.fromEntries(['completed','error','cancelled'].map(state=>[state,first.backgroundTasks.filter(row=>row.state===state&&row.completionReceipt?.seen===false).length]));
  const snapshot=()=>({id:first.id,backgroundTasks:clone(first.backgroundTasks),backgroundTasksRevision:revision,backgroundTasksGeneration:first.backgroundTasksGeneration,backgroundTasksMetadataOnly:false,backgroundUnread:unreadCounts()});
  const listRow=row=>metadataOnly&&row===first?{...row,messages:[],backgroundTasks:[],backgroundTasksMetadataOnly:true,backgroundUnread:unreadCounts()}:row;
  const apply=async()=>page.evaluate(data=>WorkspaceBackgroundTasks.applySession(data),snapshot());
  const card=id=>page.locator(`.background-task-card[data-background-task-id="${id}"]`);
  const badge=kind=>page.locator(`#sessions [data-session-id="${first.id}"] .session-background-badge[data-background-badge="${kind}"]`);
  const dot=(id=first.id)=>page.locator(`#sessions [data-session-id="${id}"] .session-state-dot`);
  const terminalBadges=()=>page.locator('#sessions .session-background-badge:not([data-background-badge="running"])');
  const selected=async id=>{await page.evaluate(id=>selectSession(id),id);await page.waitForFunction(id=>active?.id===id&&!pendingSelection,id);};
  const screenshot=async name=>{await page.screenshot({path:path.join(output,name+'.png'),animations:'disabled'});screenshots.push(name+'.png');};
  await page.route('**/api/bootstrap',route=>route.fulfill({json:clone({sessions:rows.map(listRow),demo:false,appearance:{theme:'light'},executionMode:'normal',
   chatAttachmentPolicy:{extensions:['.txt']},sessionGroups:f.getGroups(),appUpdate:{autoCheck:false},runtime:{entry:'fixture'},extensions:[]})}));
  await page.route('**/api/attention',route=>route.fulfill({json:clone({items:[],total:0,native:{},desktop:{preferences:{enabled:false},inbox:[],unreadCount:0},sessions:rows.map(listRow)})}));
  await page.route('**/api/session?**',async route=>{
   const id=new URL(route.request().url()).searchParams.get('id');
   if(holdSelection&&id===second.id){heldSelection=route;return;}
   await route.fulfill({json:clone(rows.find(row=>row.id===id))});
  });
  await page.route('**/api/session/background-read',async route=>{
   const body=route.request().postDataJSON();assert.equal(body.id,first.id);assert.ok(Array.isArray(body.receiptIds)&&body.receiptIds.length);
   assert.equal(new Set(body.receiptIds).size,body.receiptIds.length);
   for(const id of body.receiptIds){const value=first.backgroundTasks.find(task=>task.completionReceipt?.id===id);assert.ok(value);value.completionReceipt.seen=true;}
   reads.push(clone(body));revision++;first.backgroundTasksRevision=revision;
   const reply=snapshot();
   if(body.receiptIds.includes(holdRead)){heldRead={route,reply};return;}
   await route.fulfill({json:reply});
  });
  await page.reload();await page.waitForFunction(()=>globalThis.WorkspaceStartupHealth?.snapshot().missing.length===0);
  await selected(second.id);await page.evaluate(()=>WorkspaceLayout.closeInspector());
  await pause(450);assert.equal(reads.length,0);
  assert.equal(await badge('running').count(),0);
  assert.equal(await dot().getAttribute('data-state'),'error');assert.equal(await dot().count(),1);
  assert.equal(await terminalBadges().count(),0);
  assert.equal(await page.evaluate(id=>sessions.find(row=>row.id===id).backgroundTasksMetadataOnly,first.id),true);
  checks.push('Startup metadata alone retains one existing failure dot without loading the transcript, inventing running tasks, adding terminal badges or acknowledging receipts.');
  metadataOnly=false;await apply();
  assert.equal(await badge('running').locator('.session-background-count').innerText(),'1');
  assert.equal(await dot().getAttribute('data-state'),'error');assert.equal(await dot().count(),1);
  assert.equal(await terminalBadges().count(),0);
  checks.push('The existing running outlined badge coexists with one round failure dot; completion/failure/cancelled endings add no extra badges or second line.');
  for(const theme of ['light','dark']){
   if(await page.evaluate(()=>document.documentElement.dataset.theme)!==theme){await page.locator('#appearance-toggle').click();await page.waitForFunction(theme=>document.documentElement.dataset.theme===theme,theme);}
   const title=page.locator(`#sessions [data-session-id="${first.id}"] .session-title-button .session-title`);
   const measure=async stage=>{
    const measured=await title.evaluate(node=>{
     const row=node.closest('.session-row'),badges=[...row.querySelectorAll('.session-background-badge')],actions=[...row.querySelectorAll(':scope > .session-rename,:scope > .session-pin,:scope > .session-remove')]
      .filter(action=>Number(getComputedStyle(action).opacity)>0&&getComputedStyle(action).pointerEvents!=='none');
     const overlap=(a,b)=>{a=a.getBoundingClientRect();b=b.getBoundingClientRect();return Math.min(a.right,b.right)-Math.max(a.left,b.left)>.5&&Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>.5;};
     return {text:node.textContent,clientWidth:node.clientWidth,scrollWidth:node.scrollWidth,ellipsis:getComputedStyle(node).textOverflow,overflow:document.documentElement.scrollWidth>innerWidth,
      rowHeight:row.getBoundingClientRect().height,titleHeight:node.getBoundingClientRect().height,
      badgeCenterDelta:badges.length?Math.abs((node.getBoundingClientRect().top+node.getBoundingClientRect().bottom)/2-(badges[0].getBoundingClientRect().top+badges[0].getBoundingClientRect().bottom)/2):0,
      visibleActions:actions.length,badgeActionOverlaps:badges.reduce((sum,badge)=>sum+actions.filter(action=>overlap(badge,action)).length,0)};
    });
    assert.equal(measured.overflow,false);assert.ok(measured.scrollWidth>measured.clientWidth);assert.equal(measured.ellipsis,'ellipsis');
    assert.ok(measured.clientWidth>0,`The title must retain ellipsis space (${stage}: ${measured.clientWidth}px)`);
    assert.ok(measured.rowHeight<=40&&measured.titleHeight<=24&&measured.badgeCenterDelta<=2,'The task row must remain one line');
    assert.equal(measured.badgeActionOverlaps,0,'Background badges must not overlap row actions');geometry.push({theme,stage,...measured});
   };
   await page.mouse.move(1200,100);await measure('rest');
   const colors=[];
   for(const [index,state]of [[2,'unread'],[3,'error'],[4,'error']]){
    assert.equal(await dot(rows[index].id).count(),1);assert.equal(await dot(rows[index].id).getAttribute('data-state'),state);
    colors.push(await dot(rows[index].id).evaluate(node=>({state:node.dataset.state,color:getComputedStyle(node).backgroundColor,width:node.getBoundingClientRect().width,radius:getComputedStyle(node).borderRadius})));
   }
   assert.notEqual(colors[0].color,colors[1].color);assert.equal(colors[1].color,colors[2].color);assert.ok(colors.every(value=>value.width===7&&value.radius==='50%'));
   geometry.push({theme,stage:'round-colors',colors});await screenshot(`background-unread-${theme}-rest`);
   const sidebarImage=`background-dots-sidebar-${theme}.png`;
   await page.locator('#sidebar-panel').screenshot({path:path.join(output,sidebarImage),animations:'disabled'});screenshots.push(sidebarImage);
   await badge('running').hover();await page.locator('#session-tooltip').waitFor({state:'visible'});
   await measure('hover');
   assert.match(await page.locator('#session-tooltip').innerText(),/백그라운드 완료 1개 미확인/);
   await screenshot(`background-unread-${theme}`);
   await page.waitForFunction(()=>document.querySelector('#session-tooltip')?.textContent.includes('실패/중단 2개 미확인'));
   assert.match(await page.locator('#session-tooltip').innerText(),/자료 검증|자료 집계/);
   await page.mouse.move(1200,100);
  }
  checks.push('Light/dark completed dots are purple and failed/cancelled dots share the existing red; 7px round marks, one-line rows, title ellipsis and no running-badge/action overlap are preserved.');

  await page.evaluate(()=>showDialog('help-dialog'));
  await selected(first.id);await card('old-cancelled').waitFor({state:'attached'});
  await card('old-cancelled').evaluate(node=>node.scrollIntoView({block:'center'}));
  await pause(550);assert.equal(reads.length,0);
  assert.equal(await card('old-cancelled').getAttribute('data-background-receipt-id'),receipt.cancelled);
  checks.push('A modal prevents acknowledging even the rendered visible background completion card.');
  // Headless Edge can report multiple pages focused. Override only the browser
  // focus signal to exercise the production gate; this is not a native blur test.
  await page.evaluate(()=>{Object.defineProperty(document,'hasFocus',{configurable:true,value:()=>false});window.dispatchEvent(new Event('blur'));document.getElementById('help-dialog').close();});
  assert.equal(await page.evaluate(()=>document.hasFocus()),false);await pause(550);assert.equal(reads.length,0);
  checks.push('The production focus gate does not acknowledge a completion card when the fixture reports document blur (simulated browser signal).');
  holdSelection=true;await page.evaluate(id=>{void selectSession(id);},second.id);
  await page.waitForFunction(()=>!!pendingSelection);await page.evaluate(()=>{delete document.hasFocus;window.dispatchEvent(new Event('focus'));});await pause(550);assert.equal(reads.length,0);
  assert.ok(heldSelection);holdSelection=false;await heldSelection.fulfill({json:clone(second)});heldSelection=null;
  await page.waitForFunction(id=>active?.id===id&&!pendingSelection,second.id);
  checks.push('A pending navigation cannot mark the prior chat card read; switching to the other chat keeps all receipts unread.');

  await selected(first.id);await card('old-cancelled').evaluate(node=>node.scrollIntoView({block:'center'}));
  await page.waitForFunction(id=>active?.backgroundTasks?.find(row=>row.completionReceipt?.id===id)?.completionReceipt.seen===true,receipt.cancelled);
  assert.deepEqual(reads.flatMap(row=>row.receiptIds),[receipt.cancelled]);
  assert.equal(first.backgroundTasks.find(row=>row.taskId==='old-completed').completionReceipt.seen,false);
  assert.equal(first.backgroundTasks.find(row=>row.taskId==='old-error').completionReceipt.seen,false);
  assert.equal(await dot().getAttribute('data-state'),'error');assert.equal(await dot().count(),1);
  assert.equal(await page.evaluate(()=>active.state),'done');
  checks.push('Only the actually visible cancelled card is acknowledged after dwell; the remaining offscreen failed card keeps the red dot and background work continues independently.');
  await screenshot('visible-background-read-older-unread');

  holdRead=receipt.error;await card('old-error').evaluate(node=>node.scrollIntoView({block:'center'}));
  for(let i=0;i<30&&!heldRead;i++)await pause(50);assert.ok(heldRead,'Visible error should produce a read request');
  const stale=clone(heldRead.reply);
  first.backgroundTasks.push({...task('new-arrival','completed','old-run',receipt.arrival,120),description:'새로 도착한 문서 처리 결과'});
  revision++;first.backgroundTasksRevision=revision;await apply();
  holdRead=null;await heldRead.route.fulfill({json:heldRead.reply});heldRead=null;
  await page.waitForFunction(id=>active?.backgroundTasks?.find(row=>row.completionReceipt?.id===id)?.completionReceipt.seen===true,receipt.error);
  assert.equal(await page.evaluate(id=>active.backgroundTasks.find(row=>row.completionReceipt?.id===id)?.completionReceipt.seen,receipt.arrival),false);
  assert.equal(await dot().getAttribute('data-state'),'unread');assert.equal(await dot().count(),1);
  assert.equal(await terminalBadges().count(),0);
  checks.push('An older in-flight read response acknowledges its exact receipt without removing or reading a new offscreen completion.');

  for(const row of stale.backgroundTasks)if(row.completionReceipt)row.completionReceipt.seen=false;
  await page.evaluate(data=>{WorkspaceBackgroundTasks.applySession(data);WorkspaceBackgroundTasks.applySession(data);},stale);
  await pause(450);
  assert.equal(await dot().getAttribute('data-state'),'unread');assert.equal(await dot().count(),1);
  assert.equal(reads.flatMap(row=>row.receiptIds).filter(id=>id===receipt.error).length,1);
  checks.push('Duplicate stale snapshots do not resurrect an already-read marker or erase the newer completion.');
  await card('old-completed').evaluate(node=>node.scrollIntoView({block:'center'}));
  await page.waitForFunction(()=>active.backgroundTasks.filter(row=>row.completionReceipt).every(row=>row.completionReceipt.seen));
  assert.equal(await dot().count(),0);assert.equal(await terminalBadges().count(),0);
  assert.equal(await badge('running').locator('.session-background-count').innerText(),'1');
  assert.deepEqual(await page.evaluate(()=>active.resultReceipt),{revision:7,seenRevision:7,runId:'prior-foreground'});
  assert.equal(f.calls.filter(call=>call.path==='/api/session/result-read').length,0);
  assert.equal(new Set(reads.flatMap(row=>row.receiptIds)).size,4);
  assert.equal(reads.flatMap(row=>row.receiptIds).length,4);
  checks.push('Reading all exact background cards removes the shared terminal dot; the original running badge and ordinary foreground result receipt remain unchanged.');
  const ordinary={revision:8,seenRevision:7,runId:'clipped-prior-foreground'};first.resultReceipt=ordinary;
  await page.evaluate(({id,receipt})=>WorkspaceResultReceipts.apply(id,receipt),{id:first.id,receipt:ordinary});
  await apply();await pause(450);
  assert.equal(await dot().getAttribute('data-state'),'unread');assert.equal(await dot().count(),1);
  assert.deepEqual(await page.evaluate(()=>active.resultReceipt),ordinary);
  assert.equal(f.calls.filter(call=>call.path==='/api/session/result-read').length,0);
  checks.push('An ordinary unread answer keeps its original purple dot even after all background cards have been read.');
  await screenshot('all-background-results-read-running-preserved');
  assert.deepEqual(f.errors,[]);
  fs.writeFileSync(path.join(output,'results.json'),JSON.stringify({passed:true,scope:'Production frontend with isolated HTTP fixture, no native OS input or Claude',checks,reads,screenshots,geometry,sources:sources(),errors:f.errors},null,2));
 }catch(error){
  if(f)try{await f.page.screenshot({path:path.join(output,'failure.png')});}catch(_){}
  fs.writeFileSync(path.join(output,'failure.json'),JSON.stringify({error:String(error),stack:error.stack,checks,reads,screenshots,geometry,errors:f?.errors||[]},null,2));
  throw error;
 }finally{await browser.close();}
}
run().then(()=>console.log(JSON.stringify({passed:true,checks:checks.length,readReceipts:reads.flatMap(row=>row.receiptIds).length,output}))).catch(error=>{console.error(error);process.exitCode=1;});
