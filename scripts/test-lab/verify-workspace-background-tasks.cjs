/* Current production frontend + isolated in-memory HTTP responses.
 * No native input, installed app, Claude process, user data or account is used.
 * node scripts/test-lab/verify-workspace-background-tasks.cjs --output <evidence-dir>
 */
'use strict';
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const assert=require('node:assert/strict'),crypto=require('node:crypto');
const Module=require('node:module');
const moduleRoot=path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules');
if(fs.existsSync(moduleRoot)){
 process.env.NODE_PATH=[process.env.NODE_PATH,moduleRoot].filter(Boolean).join(path.delimiter);
 Module._initPaths();
}
const {chromium}=require(process.env.WORKSPACE_PLAYWRIGHT_PATH||'playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const repo=path.resolve(__dirname,'../..');
const output=path.resolve(process.argv.includes('--output')?process.argv[process.argv.indexOf('--output')+1]:path.join(repo,'outputs/background-ui-20261208'));
fs.mkdirSync(output,{recursive:true});
const checks=[],screenshots=[],metrics=[],requests=[],errors=[];
const runOne='background-origin-one',runTwo='foreground-follow-up-two';
const longTitle='분기별 제조 운영 자료와 품질 개선 검토 결과를 함께 정리하는 아주 긴 업무 제목 끝까지 확인';
const now=Math.floor(Date.now()/1000)-40;
const clone=value=>JSON.parse(JSON.stringify(value));
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const hashes=()=>Object.fromEntries(['index.html','app.js','app.css','attention.js','background-tasks.js','background-tasks.css','session-tooltip.js','session-tooltip.css']
 .map(name=>path.join(repo,'local_app/web',name)).filter(filename=>fs.existsSync(filename))
 .map(filename=>[path.relative(repo,filename).split(path.sep).join('/'),crypto.createHash('sha256').update(fs.readFileSync(filename)).digest('hex')]));

async function run(){
 const servedSource=hashes();
 const browser=await chromium.launch({headless:true,...(process.env.WORKSPACE_BROWSER?{executablePath:process.env.WORKSPACE_BROWSER}:{channel:'msedge'})});
 let f;
 try{
  f=await fixture(browser);
  const {page,rows}=f;
  const first=rows[0],second=rows[1],events=new Map(),sent=[];
  let revision=1;
  const background={id:'background-job-one',taskId:'background-job-one',toolUseId:'background-tool-one',runId:runOne,
   description:'월별 생산 지표를 분석하고 검증 자료를 정리하는 배경 작업',state:'running',startedAt:now+2,updatedAt:now+3};
  Object.assign(first,{title:longTitle,state:'done',lastRunId:runOne,sessionId:'fixture-native-one',
   messages:[{role:'user',text:'자료 정리를 배경에서 진행하고 요약을 먼저 알려줘.',createdAt:now,runId:runOne},
    {role:'assistant',text:'요약 답변을 마쳤습니다. 자료 정리는 배경에서 계속 진행합니다.',createdAt:now+4,runId:runOne}],
   connection:{connected:true,sessionId:'fixture-native-one',model:'fixture',permissionMode:'default'},
   backgroundTasks:[clone(background)],backgroundTasksRevision:revision});
  Object.assign(second,{title:'다른 업무로 전환하는 검증',state:'done',messages:[{role:'assistant',text:'다른 업무의 기존 답변입니다.',createdAt:now}],
   backgroundTasks:[],backgroundTasksRevision:0});
  function enqueue(session,type,data){
   const event={seq:++session.seq,type,data:clone(data)};
   const history=events.get(session.id)||[];history.push(event);events.set(session.id,history);
   return event;
  }
  function updateBackground(tasks,{sameRevision=false}={}){
   if(!sameRevision)revision++;
   first.backgroundTasks=clone(tasks);first.backgroundTasksRevision=revision;
   return enqueue(first,'background_tasks',{id:first.id,backgroundTasks:tasks,backgroundTasksRevision:revision});
  }
  await page.route('**/api/events?**',async route=>{
   const url=new URL(route.request().url()),sid=url.searchParams.get('id'),after=Number(url.searchParams.get('after'))||0;
   requests.push({path:'/api/events',sid,after});await pause(120);
   try{await route.fulfill({json:{events:(events.get(sid)||[]).filter(event=>event.seq>after)}});}catch(error){
    if(!/closed|disposed|Target|Protocol|canceled/i.test(String(error)))throw error;
   }
  });
  await page.route('**/api/send',async route=>{
   const body=route.request().postDataJSON();sent.push(body);requests.push({path:'/api/send',sid:body.id});
   assert.equal(body.id,first.id);assert.equal(body.text,'같은 업무에서 다음 요청을 진행해줘.');
   first.lastRunId=runTwo;first.state='running';
   first.messages.push({role:'user',text:body.text,createdAt:now+10,runId:runTwo});
   enqueue(first,'status',{state:'running',runId:runTwo});
   await route.fulfill({json:{ok:true}});
  });
  // The reusable fixture booted before the scenario was configured. Reload so
  // both the sidebar metadata and selected-session body use the same snapshot.
  await page.reload();
  await page.waitForFunction(()=>globalThis.WorkspaceStartupHealth?.snapshot().missing.length===0);
  await page.evaluate(()=>document.fonts.ready);
  await page.evaluate(id=>selectSession(id),first.id);
  await page.waitForFunction(()=>active?.id==='group-1'&&typeof WorkspaceBackgroundTasks!=='undefined');
  await page.evaluate(()=>WorkspaceLayout.closeInspector());
  await page.evaluate(()=>{
   globalThis.fixturePointerEvents=[];
   for(const type of ['pointerover','pointerout','focusin'])document.addEventListener(type,event=>{
    fixturePointerEvents.push({type,target:event.target?.outerHTML?.slice(0,600),x:event.clientX,y:event.clientY});
    if(fixturePointerEvents.length>30)fixturePointerEvents.shift();
   },true);
  });
  const title=page.locator('#sessions [data-session-id="group-1"] .session-title-button');
  const badge=page.locator('#sessions [data-session-id="group-1"] .session-background-badge');
  const card=page.locator('.background-task-card[data-background-task-id="background-job-one"]');
  const tooltip=page.locator('#session-tooltip');
  const screenshot=async name=>{
   const filename=path.join(output,name+'.png');
   await page.screenshot({path:filename,animations:'disabled'});screenshots.push(path.basename(filename));
  };
  const waitCards=async count=>page.waitForFunction(n=>document.querySelectorAll('.background-task-card').length===n,count);
  await waitCards(1);
  assert.equal(await card.getAttribute('data-run-id'),runOne);
  assert.equal(await card.getAttribute('data-state'),'running');
  assert.equal(await badge.locator('.session-background-count').innerText(),'1');
  assert.equal(await page.evaluate(()=>active.state),'done');
  assert.equal(await page.locator('#send').isDisabled(),false);
  assert.match(await card.innerText(),/백그라운드|배경/);
  checks.push('Foreground done keeps a separate running background card and sidebar count, without blocking the composer.');

  for(const theme of ['light','dark']){
   if(await page.evaluate(()=>document.documentElement.dataset.theme)!==theme){
    await page.locator('#appearance-toggle').click();await page.waitForFunction(t=>document.documentElement.dataset.theme===t,theme);
   }
   await page.setViewportSize({width:1280,height:900});
   // Hover actions narrow the label. Its leading edge stays on the title while
   // the old center can legitimately move onto the neighboring badge.
   await title.locator('.session-title').hover({position:{x:10,y:10}});await tooltip.waitFor({state:'visible'});
   assert.equal(await tooltip.getAttribute('role'),'tooltip');
   assert.equal(await tooltip.getAttribute('data-kind'),'title');
   assert.ok((await tooltip.innerText()).includes(longTitle));
   const geometry=await title.evaluate(node=>{
    const label=node.querySelector('.session-title')||node,style=getComputedStyle(label),r=label.getBoundingClientRect();
    const tip=document.querySelector('#session-tooltip'),t=tip.getBoundingClientRect();
    return {theme:document.documentElement.dataset.theme,scrollWidth:label.scrollWidth,clientWidth:label.clientWidth,
     overflow:style.overflow,textOverflow:style.textOverflow,whiteSpace:style.whiteSpace,labelWidth:r.width,
     tooltipWidth:t.width,tooltipRight:t.right,viewport:innerWidth,pageOverflow:document.documentElement.scrollWidth>innerWidth};
   });
   assert.equal(geometry.pageOverflow,false);assert.ok(geometry.scrollWidth>geometry.clientWidth);
   assert.equal(geometry.textOverflow,'ellipsis');assert.ok(geometry.tooltipWidth<=360&&geometry.tooltipRight<=geometry.viewport);
   metrics.push(geometry);await screenshot('background-'+theme+'-full-title');
   await page.keyboard.press('Escape');await tooltip.waitFor({state:'hidden'});
   await pause(420);assert.equal(await tooltip.isVisible(),false);
   await page.mouse.move(1100,120);await title.focus();await tooltip.waitFor({state:'visible'});
   assert.equal(await tooltip.getAttribute('data-kind'),'title');
   assert.ok((await tooltip.innerText()).includes(longTitle));
   await page.keyboard.press('Escape');await tooltip.waitFor({state:'hidden'});
   await page.locator('#prompt').focus();
   await title.locator('.session-title').hover({position:{x:10,y:10}});
   await badge.hover();await tooltip.waitFor({state:'visible'});
   assert.equal(await tooltip.getAttribute('data-kind'),'background');
   assert.match(await tooltip.innerText(),/1/);await screenshot('background-'+theme+'-badge-tooltip');
   await page.mouse.move(1100,120);await tooltip.waitFor({state:'hidden'});
  }
  checks.push('Light and dark sidebar titles ellipsize; full title tooltip supports hover, keyboard focus, Escape and separate background-count content.');

  await page.locator('#prompt').fill('같은 업무에서 다음 요청을 진행해줘.');
  await page.locator('#send').click();
  await page.waitForFunction(run=>active?.state==='running'&&active.lastRunId===run,runTwo);
  assert.equal(sent.length,1);assert.equal(await card.getAttribute('data-run-id'),runOne);
  assert.equal(await badge.locator('.session-background-count').innerText(),'1');
  await page.locator('#sessions [data-session-id="group-2"] .session-title-button').click();
  await page.waitForFunction(()=>active?.id==='group-2');await waitCards(0);
  assert.equal(await page.locator('#sessions [data-session-id="group-1"] .session-background-count').innerText(),'1');
  await title.click();await page.waitForFunction(()=>active?.id==='group-1');await waitCards(1);
  checks.push('A new request can be sent in the same task exactly once; switching to another task hides the first task card and returning restores its original run binding.');

  enqueue(first,'assistant_delta',{messageId:'new-stream',index:0,runId:runTwo,text:'새 요청 답변의 앞부분',createdAt:now+11});
  await page.waitForFunction(run=>[...document.querySelectorAll('.message.streaming')].some(node=>node.dataset.runId===run&&node.textContent.includes('새 요청 답변의 앞부분')),runTwo);
  const liveStream=page.locator('.message.streaming[data-run-id="'+runTwo+'"]');
  await liveStream.evaluate(node=>node.dataset.fixtureStream='preserved');
  const lateReply={messageId:'old-background-answer',connectionGeneration:'fixture-connection',index:0,runId:runOne,
   text:'이전 배경 작업의 결과 자료 정리가 끝났습니다.',createdAt:now+15};
  enqueue(first,'background_assistant',lateReply);
  enqueue(first,'background_result',{runId:runOne});
  const completed={...background,state:'completed',finishedAt:now+15,updatedAt:now+15};
  updateBackground([completed]);
  await page.waitForFunction(()=>document.querySelector('.background-task-card')?.dataset.state==='completed');
  assert.equal(await page.evaluate(()=>active.state),'running');
  assert.equal(await page.evaluate(()=>active.lastRunId),runTwo);
  assert.equal(await card.getAttribute('data-run-id'),runOne);
  assert.equal(await badge.count(),0);
  assert.equal(await liveStream.getAttribute('data-fixture-stream'),'preserved');
  assert.match(await liveStream.innerText(),/새 요청 답변의 앞부분/);
  assert.equal(await page.locator('.message[data-run-id="'+runOne+'"]').filter({hasText:lateReply.text}).count(),1);
  await card.evaluate(node=>node.dataset.fixtureIdentity='original-card');
  const beforeDuplicate=await page.locator('#conversation *').count();
  enqueue(first,'background_assistant',lateReply);
  enqueue(first,'background_result',{runId:runOne});
  updateBackground([completed],{sameRevision:true});
  updateBackground([completed]);
  await page.waitForFunction(seq=>active.seq>=seq,first.seq);
  assert.equal(await card.count(),1);assert.equal(await card.getAttribute('data-fixture-identity'),'original-card');
  assert.equal(await page.locator('#conversation *').count(),beforeDuplicate);
  assert.equal(await liveStream.getAttribute('data-fixture-stream'),'preserved');
  checks.push('Old background reply/result/completion leave the newer foreground stream and run running; duplicate replies/completions retain one original card and create no duplicate DOM.');
  await screenshot('background-old-completed-new-request-running');

  const unknown={...background,state:'unknown',updatedAt:now+16};
  delete unknown.finishedAt;updateBackground([unknown]);
  first.connection={...first.connection,connected:false};
  enqueue(first,'connection_idle',{connection:first.connection});
  await page.waitForFunction(()=>document.querySelector('.background-task-card')?.dataset.state==='unknown'&&active?.connection?.connected===false);
  assert.equal(await badge.count(),0);assert.match(await card.innerText(),/확인|알 수|연결/);
  assert.equal(await page.evaluate(()=>active.lastRunId),runTwo);
  assert.equal(await page.evaluate(()=>active.state),'running');
  checks.push('Unknown background state and disconnected transport are not presented as a successful completion or a running sidebar count.');
  await screenshot('background-unknown-disconnected');

  const tasks=[unknown,{...background,id:'background-job-two',taskId:'background-job-two',runId:runTwo,state:'error',description:'오류가 발생한 별도 배경 작업',finishedAt:now+17},
   {...background,id:'background-job-three',taskId:'background-job-three',runId:runTwo,state:'cancelled',description:'취소한 별도 배경 작업',finishedAt:now+18}];
  updateBackground(tasks);await waitCards(3);
  assert.equal(await page.locator('.background-task-card[data-background-task-id="background-job-two"]').getAttribute('data-run-id'),runTwo);
  assert.equal(await page.locator('.background-task-card[data-background-task-id="background-job-three"]').getAttribute('data-state'),'cancelled');
  const before={nodes:await page.locator('#conversation *').count(),sessionReads:f.calls.filter(call=>call.path==='/api/session').length,
   resultReads:f.calls.filter(call=>call.path==='/api/results').length};
  for(let index=0;index<100;index++)updateBackground(tasks);
  await page.waitForFunction(seq=>active.seq>=seq,first.seq);
  await pause(350);
  const after={nodes:await page.locator('#conversation *').count(),sessionReads:f.calls.filter(call=>call.path==='/api/session').length,
   resultReads:f.calls.filter(call=>call.path==='/api/results').length};
  assert.equal(after.nodes,before.nodes);assert.equal(await page.locator('.background-task-card').count(),3);
  assert.equal(await page.locator('#session-tooltip').count(),1);
  assert.ok(after.sessionReads-before.sessionReads<=2);assert.ok(after.resultReads-before.resultReads<=2);
  assert.equal(sent.length,1);assert.deepEqual(f.errors,[]);metrics.push({repeatedSnapshots:100,before,after});
  checks.push('One hundred repeated background snapshots preserve bounded card/tooltip DOM and do not trigger session/result request storms or extra sends.');
  await screenshot('background-terminal-states');
  const orphan={...background,id:'unattributed-receipt',taskId:'unattributed-receipt',runId:null,state:'unknown',description:'원래 요청 연결 정보가 없는 실제 작업 기록'};
  const collision={...completed,id:'reused-task-id',taskId:'reused-task-id',connectionGeneration:'generation-one'};
  const collisionTwo={...collision,connectionGeneration:'generation-two',state:'error'};
  const clipped={...completed,id:'clipped-task',taskId:'clipped-task',runId:'earlier-not-loaded-run'};
  updateBackground([...tasks,orphan,collision,collisionTwo,clipped]);await waitCards(6);
  const orphanCard=page.locator('.background-task-card[data-background-task-id="unattributed-receipt"]');
  assert.equal(await orphanCard.getAttribute('data-run-id'),'');
  await orphanCard.locator('summary').click();
  assert.match(await orphanCard.innerText(),/원래 요청을 확인하지 못한/);
  assert.equal(await page.locator('.background-task-card[data-background-task-id="reused-task-id"]').count(),2);
  assert.equal(await page.locator('.background-task-card[data-background-task-id="reused-task-id"][data-connection-generation="generation-one"]').getAttribute('data-state'),'completed');
  assert.equal(await page.locator('.background-task-card[data-background-task-id="reused-task-id"][data-connection-generation="generation-two"]').getAttribute('data-state'),'error');
  assert.equal(await page.locator('.background-task-card[data-background-task-id="clipped-task"]').count(),0);
  enqueue(first,'background_tasks',{id:first.id,backgroundTasks:[background],backgroundTasksRevision:1});
  await page.waitForFunction(seq=>active.seq>=seq,first.seq);await pause(100);
  assert.equal(await page.locator('.background-task-card').count(),6);
  assert.equal(await badge.count(),0);
  checks.push('Unattributed receipts stay separate with no invented run; reused task IDs in different connections remain distinct, clipped runs stay clipped, and stale snapshots cannot resurrect running badges.');
  await screenshot('background-unattributed-receipt');
  assert.deepEqual(hashes(),servedSource,'Production assets changed while the browser test was running; rerun against one source snapshot.');
  const report={passed:true,scope:'Actual shipped frontend; mock API only. No native input, real Claude, persistent user profile, or live task execution.',
   checks,screenshots,metrics,sendCount:sent.length,sourceSha256:servedSource,pageErrors:f.errors,
   requestCounts:Object.fromEntries([...new Set([...f.calls,...requests].map(call=>call.path))].map(key=>[key,[...f.calls,...requests].filter(call=>call.path===key).length]))};
  fs.writeFileSync(path.join(output,'background-ui-checks.json'),JSON.stringify(report,null,2));
  console.log(JSON.stringify(report,null,2));
 }catch(error){
  errors.push(String(error.stack||error));
  if(f){try{
   await f.page.screenshot({path:path.join(output,'background-ui-failure.png'),animations:'disabled'});
   errors.push(JSON.stringify(await f.page.evaluate(()=>({events:globalThis.fixturePointerEvents,boxes:[...document.querySelectorAll('#sessions [data-session-id="group-1"] .session-title-button *')].map(node=>({tag:node.tagName,cls:node.className,rect:node.getBoundingClientRect().toJSON()}))})),null,2));
  }catch(_){} }
  fs.writeFileSync(path.join(output,'background-ui-failure.json'),JSON.stringify({passed:false,checks,screenshots,metrics,errors,sourceSha256:hashes()},null,2));
  throw error;
 }finally{
  if(f)await f.finish();
  await browser.close();
 }
}
run().catch(error=>{console.error(error);process.exitCode=1;});
