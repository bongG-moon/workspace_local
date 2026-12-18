/* Shipped frontend in Edge with isolated HTTP fixtures.
 * No Claude, native input, installed app or personal state is used.
 * node scripts/test-lab/verify-workspace-background-receipts.cjs --output <directory> [--memory [--diagnose]]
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
const checks=[],reads=[],screenshots=[],geometry=[],memory=[];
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
  const jump=page.locator('#background-jump'),latest=page.locator('#latest-response');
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
  await page.route('**/api/session/workspace-status?**',route=>{
   const id=new URL(route.request().url()).searchParams.get('id');
   return route.fulfill({json:{workspace:rows.find(value=>value.id===id).workspace,status:'available',canRecover:false,canRecreate:false}});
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
  assert.ok(await jump.isHidden());
  assert.equal(await card('old-cancelled').getAttribute('data-background-receipt-id'),receipt.cancelled);
  checks.push('A modal prevents acknowledging even the rendered visible background completion card.');
  // Headless Edge can report multiple pages focused. Override only the browser
  // focus signal to exercise the production gate; this is not a native blur test.
  await page.evaluate(()=>{Object.defineProperty(document,'hasFocus',{configurable:true,value:()=>false});window.dispatchEvent(new Event('blur'));document.getElementById('help-dialog').close();});
  assert.equal(await page.evaluate(()=>document.hasFocus()),false);await pause(550);assert.equal(reads.length,0);
  checks.push('The production focus gate does not acknowledge a completion card when the fixture reports document blur (simulated browser signal).');
  holdSelection=true;await page.evaluate(id=>{void selectSession(id);},second.id);
  await page.waitForFunction(()=>!!pendingSelection);await page.evaluate(()=>{delete document.hasFocus;window.dispatchEvent(new Event('focus'));});await pause(550);assert.equal(reads.length,0);
  assert.ok(await jump.isHidden());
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

  await jump.waitFor({state:'visible'});assert.equal(await jump.textContent(),'↑ 백그라운드 결과 2건');
  holdRead=receipt.error;await jump.click();
  assert.equal(await page.evaluate(()=>WorkspaceStream.isFollowing()),false);
  await latest.waitFor({state:'visible'});
  checks.push('Jumping to the nearest offscreen card pauses following, keeps the return button, and obeys modal and navigation guards.');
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

  const clippedId='e'.repeat(64);
  const earlier=page.locator('#conversation > .background-earlier-results');
  await page.evaluate(()=>WorkspaceStream.pause());
  await card('old-completed').evaluate(node=>node.scrollIntoView({block:'center'}));
  first.backgroundTasks.push(task('clipped-job','completed','no-longer-in-history',clippedId,140));
  revision++;first.backgroundTasksRevision=revision;await apply();
  await earlier.waitFor({state:'attached'});
  assert.equal(await earlier.locator('h3').innerText(),'이전 요청의 백그라운드 결과');
  assert.equal(await earlier.locator('.background-task-card').count(),1);
  assert.equal(await card('clipped-job').getAttribute('data-run-id'),'no-longer-in-history');
  await pause(450);assert.equal(reads.flatMap(row=>row.receiptIds).includes(clippedId),false);
  holdRead=clippedId;
  assert.equal(await jump.textContent(),'↓ 이전 문서 파싱 완료');
  await jump.click();
  await jump.waitFor({state:'hidden'});
  await card('clipped-job').locator('summary').click();
  for(let i=0;i<30&&!heldRead;i++)await pause(50);
  assert.ok(heldRead,'The visible earlier summary should be acknowledged');
  const beforeRead=await earlier.boundingBox();
  holdRead=null;await heldRead.route.fulfill({json:heldRead.reply});heldRead=null;
  await page.waitForFunction(()=>document.querySelector('.background-earlier-results .background-task-card')?.dataset.backgroundReceiptSeen==='true');
  assert.deepEqual(await earlier.boundingBox(),beforeRead);
  assert.equal(await earlier.locator('details[open]').count(),1);
  assert.equal(reads.flatMap(row=>row.receiptIds).filter(id=>id===clippedId).length,1);
  assert.deepEqual(await page.evaluate(()=>active.resultReceipt),ordinary);
  for(const theme of ['dark','light']){
   if(await page.evaluate(()=>document.documentElement.dataset.theme)!==theme){
    await page.locator('#appearance-toggle').click();
    await page.waitForFunction(theme=>document.documentElement.dataset.theme===theme,theme);
   }
   await earlier.evaluate(node=>node.scrollIntoView({block:'center'}));
   await screenshot('earlier-background-result-'+theme);
  }
  await selected(second.id);await selected(first.id);await card('still-running').waitFor({state:'attached'});
  assert.equal(await earlier.count(),0);assert.equal(await card('clipped-job').count(),0);
  checks.push('An older completion without its original message stays separate, acknowledges once when seen, retains position and expansion, and leaves the next restored view.');
  const looseId='7'.repeat(64),looseCard=card('unassigned-error');
  first.backgroundTasks.push(task('unassigned-error','error',null,looseId,160));
  first.backgroundTasksRevision=++revision;await apply();
  await looseCard.evaluate(node=>node.scrollIntoView({block:'center'}));
  await page.waitForFunction(()=>document.querySelector('[data-background-task-id="unassigned-error"]')?.dataset.backgroundReceiptSeen==='true');
  await page.evaluate(next=>{
   active.lastRunId=next.runId;
   renderMessage(next);
   setStatus('running',null,next.runId);
   return new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve())));
  },message('next-request','다음 요청입니다.','user'));
  assert.equal(await looseCard.count(),0,'A seen failure followed another request');
  assert.equal(await card('old-error').count(),1);
  await selected(second.id);await selected(first.id);await card('still-running').waitFor({state:'attached'});
  assert.equal(await looseCard.count(),0);
  assert.equal(reads.flatMap(row=>row.receiptIds).filter(id=>id===looseId).length,1);
  checks.push('An unassigned failure reads once and clears on the next request without returning on reopen or losing an anchored failure.');
  await selected(second.id);
  await page.setViewportSize({width:1240,height:740});
  const parsedId='f'.repeat(64),parseTask={...task('parse','running','parse-run',null,200),description:'70쪽 보고서 분석'};
  Object.assign(first,{title:'월간 운영 보고서 검토',lastRunId:'agenda',backgroundTasks:[parseTask],backgroundTasksRevision:++revision,
   messages:[
    message('parse-run','월간 운영 보고서에서 점검이 필요한 부분을 찾아 줘.','user'),
    message('parse-run','70쪽 보고서를 분석하고 있어요. 먼저 정리해 둔 메모에서 **확인이 필요한 항목은 3건**입니다.\n\n1. 점검표에서 빠진 설비 2대를 추가해 주세요.\n2. 지난달 수치와 비교할 수 있도록 집계 기준을 통일해 주세요.\n3. 조치 기한이 없는 항목은 담당자에게 확인해 주세요.'),
    message('notes','그동안 회의 준비 자료를 정리해 줘.','user'),
    message('notes','이번 회의에서는 생산량 변화와 장비 점검 일정을 함께 검토합니다.\n\n**참석자별 준비 자료**\n\n- 생산팀에서 이번 달 생산 목표와 실적을 준비합니다.\n- 설비팀에서 정기 점검 일정과 소요 시간을 공유합니다.\n- 품질팀에서 현장 개선 과제별 진행 상황을 확인합니다.'),
    message('agenda','다음 주 운영 회의 안건도 정리해 줘.','user'),
    message('agenda','**다음 주 운영 회의 안건**\n\n30분 안에 세 가지 안건을 모두 다룰 수 있도록 시간을 나눴어요.\n\n1. **월간 실적 검토 (10분)** 생산팀이 목표와 실제 실적의 차이를 설명합니다.\n2. **설비 점검 일정 조율 (15분)** 설비팀과 생산팀이 점검 날짜를 확정합니다.\n3. **후속 업무 정리 (5분)** 각 안건의 담당자와 마감일을 확인합니다.\n\n각 팀에서 자료를 미리 공유하면 회의 중에 결정이 필요한 항목에 집중할 수 있어요.')
   ]});
  await selected(first.id);await card('parse').waitFor();await pause(450);
  const prompt=page.locator('#prompt'),draft='다음 주 참석자에게 보낼 공지도 써 줘.';
  await prompt.fill(draft);await pause(300);
  assert.ok(await jump.isHidden());
  const view=()=>page.evaluate(()=>({height:$('work-area').clientHeight,composer:$('composer').getBoundingClientRect().top,focus:document.activeElement.id}));
  const before=await view();
  first.backgroundTasks=[{...parseTask,state:'completed',finishedAt:parseTask.startedAt+92,completionReceipt:{id:parsedId,seen:false}}];
  first.backgroundTasksRevision=++revision;await apply();await jump.waitFor({state:'visible'});await pause(460);
  assert.deepEqual(await view(),before);assert.equal(before.focus,'prompt');
  assert.equal(await jump.textContent(),'↑ 70쪽 보고서 분석 완료');
  assert.equal(await latest.isHidden(),true);assert.equal(reads.flatMap(row=>row.receiptIds).includes(parsedId),false);
  assert.ok(await jump.evaluate(node=>node.getBoundingClientRect().top>=$('progress-view').getBoundingClientRect().bottom));
  const capture=async name=>{
   await page.locator('main').screenshot({path:path.join(output,name+'.png'),animations:'disabled'});screenshots.push(name+'.png');
  };
  await capture('jump-before');
  await jump.click();await latest.waitFor({state:'visible'});
  await page.waitForFunction(id=>active.backgroundTasks.some(row=>row.completionReceipt?.id===id&&row.completionReceipt.seen),parsedId);
  assert.ok(await jump.isHidden());assert.equal(await prompt.inputValue(),draft);
  await capture('jump-after');
  await latest.click();await pause(350);
  assert.equal(await page.evaluate(()=>WorkspaceStream.isFollowing()),true);
  assert.equal(reads.flatMap(row=>row.receiptIds).filter(id=>id===parsedId).length,1);
  assert.equal(await prompt.inputValue(),draft);assert.ok(await jump.isHidden());
  checks.push('A new result leaves the input, focus, transcript height and record bar intact, jumps to the correct summary on request, reads once and allows returning to the latest answer.');
  await page.setViewportSize({width:390,height:760});
  await page.evaluate(()=>WorkspaceStream.pause());
  const narrow={...task('narrow','error','parse-run','1'.repeat(64),190),description:'운영 보고서 점검과 세부 수정이 필요한 자료를 모두 정리한 결과'};
  first.backgroundTasks=[narrow];first.backgroundTasksRevision=++revision;await apply();
  await jump.waitFor({state:'visible'});await latest.waitFor({state:'visible'});await pause(350);
  const layout=await jump.evaluate(node=>{
   const a=node.getBoundingClientRect(),b=$('latest-response').getBoundingClientRect(),name=node.querySelector('span');
   return {visible:a.x>=0&&a.right<=b.left&&b.right<=innerWidth,oneLine:Math.abs(a.top-b.top)<1,
     fits:node.scrollWidth<=node.clientWidth&&name.clientWidth>0&&name.scrollWidth>name.clientWidth};
  });
  assert.deepEqual(layout,{visible:true,oneLine:true,fits:true});assert.match(await jump.textContent(),/실패$/);
  await capture('jump-narrow');
  checks.push('A long failure label truncates on a 390px screen without overlapping the latest-response button.');
  if(process.argv.includes('--memory')){
   const cdp=await page.context().newCDPSession(page);
   const sample=async count=>{
    await cdp.send('HeapProfiler.collectGarbage');
    const [heap,dom]=await Promise.all([cdp.send('Runtime.getHeapUsage'),cdp.send('Memory.getDOMCounters')]);
    memory.push({count,heapBytesAfterGc:heap.usedSize,dom});
    if(process.argv.includes('--diagnose')){
     // Count surviving synthetic IDs and compiled code without writing heap
     // contents. Snapshot overhead is opt-in, separate from the usual run.
     const chunks=[],collect=({chunk})=>chunks.push(chunk);cdp.on('HeapProfiler.addHeapSnapshotChunk',collect);
     await cdp.send('HeapProfiler.takeHeapSnapshot',{reportProgress:false});
     cdp.off('HeapProfiler.addHeapSnapshotChunk',collect);
     const {nodes,snapshot,strings}=JSON.parse(chunks.join('')),fields=snapshot.meta.node_fields;
     const typeIndex=fields.indexOf('type'),nameIndex=fields.indexOf('name'),sizeIndex=fields.indexOf('self_size');
     const retained=new Set();let codeBytes=0;
     for(let i=0;i<nodes.length;i+=fields.length){
      const type=snapshot.meta.node_types[typeIndex][nodes[i+typeIndex]];
      if(type==='code')codeBytes+=nodes[i+sizeIndex];
      if(type==='string'&&/^replacement-\d+$/.test(strings[nodes[i+nameIndex]]))retained.add(strings[nodes[i+nameIndex]]);
     }
     Object.assign(memory.at(-1),{retainedSyntheticIds:retained.size,codeBytes});
    }
    assert.equal(await jump.count(),1);assert.ok(await jump.isVisible());
    assert.equal(await page.locator('.background-task-card').count(),1);
   };
   const initialReads=reads.length;
   for(const count of [25,125,225,325]){
    const start=memory.at(-1)?.count||0;
    revision=await page.evaluate(async({start,count,revision,record})=>{
     const frame=()=>new Promise(done=>requestAnimationFrame(done));
     for(let i=start;i<count;i++){
      // Alternate distinct synthetic completion records to force real DOM
      // removal, observer replacement and jump-label changes on every frame.
      const row={...record,id:'replacement-'+i,description:'분석 결과 '+i,
       completionReceipt:{id:i.toString(16).padStart(64,'0'),seen:false}};
      WorkspaceBackgroundTasks.applySession({id:active.id,backgroundTasks:[row],backgroundTasksRevision:++revision});
      await frame();
     }
     await frame();return revision;
    },{start,count,revision,record:narrow});
    await sample(count);
   }
   assert.equal(reads.length,initialReads);await cdp.detach();
   checks.push('300 offscreen receipt replacements after 25 warmups retain a single button and card, with no new read requests. Post-GC browser heap and DOM counters are sampled separately.');
  }
  assert.deepEqual(f.errors,[]);
  fs.writeFileSync(path.join(output,'results.json'),JSON.stringify({passed:true,scope:'Production frontend with isolated HTTP fixture, no native OS input or Claude',checks,reads,screenshots,geometry,memory,sources:sources(),errors:f.errors},null,2));
 }catch(error){
  if(f)try{await f.page.screenshot({path:path.join(output,'failure.png')});}catch(_){}
  fs.writeFileSync(path.join(output,'failure.json'),JSON.stringify({error:String(error),stack:error.stack,checks,reads,screenshots,geometry,errors:f?.errors||[]},null,2));
  throw error;
 }finally{await browser.close();}
}
run().then(()=>console.log(JSON.stringify({passed:true,checks:checks.length,readReceipts:reads.flatMap(row=>row.receiptIds).length,output}))).catch(error=>{console.error(error);process.exitCode=1;});
