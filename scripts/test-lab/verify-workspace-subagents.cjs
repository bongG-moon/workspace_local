/* Production UI in headless Edge, synthetic session snapshots only.
 * NODE_PATH=<playwright node_modules> node scripts/test-lab/verify-workspace-subagents.cjs
 */
'use strict';
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');

// Measure retained UI state separately from Claude or model memory.
async function sampleMemory(page){
  const cdp=await page.context().newCDPSession(page),samples=[];
  let rounds=0;
  for(const n of [10,50,50]){
    await page.evaluate(async count=>{
      const frame=()=>new Promise(requestAnimationFrame);
      for(let i=0;i<count;i++){
        WorkspaceBackgroundTasks.openOverview();
        const dialog=document.getElementById('background-overview');
        dialog.querySelector('.agent-row').open=true;
        for(let j=0;j<10;j++){
          const at=Date.now()/1000;
          const agentTasks=active.agentTasks.map(row=>({...row,updatedAt:at,
            activities:[...row.activities,{at,label:'자료 읽기 '+i+'-'+j}].slice(-3)}));
          WorkspaceBackgroundTasks.applySession({id:active.id,agentTasks,backgroundTasks:active.backgroundTasks,
            backgroundTasksRevision:active.backgroundTasksRevision+1});
        }
        await frame();dialog.close();await frame();
      }
    },n);
    rounds+=n;
    await page.waitForTimeout(350);
    await cdp.send('HeapProfiler.collectGarbage');
    const {usedSize}=await cdp.send('Runtime.getHeapUsage');
    const {nodes,jsEventListeners}=await cdp.send('Memory.getDOMCounters');
    const rows=await page.locator('.agent-row').count();
    assert.equal(rows,3);
    samples.push({rounds,updates:rounds*10,usedSize,nodes,jsEventListeners,rows});
  }
  await cdp.detach();
  console.log(JSON.stringify({samples}));
}

async function checkRecent(browser){
  const f=await fixture(browser),{page,rows,calls}=f,[work,other,empty]=rows;
  const now=Math.floor(Date.now()/1000),generation='same-connection',runId='december';
  const completed=(run,id,description,age,mode='foreground')=>({
    id,toolUseId:id,taskId:'task-'+id,type:'local_agent',agentType:'Explore',runId:run,mode,
    connectionGeneration:generation,description,state:'completed',startedAt:now-age-35,
    updatedAt:now-age,finishedAt:now-age,activities:[{at:now-age-5,label:'자료 읽기'}]
  });
  const request=(runId,text,age)=>({role:'user',text,runId,createdAt:now-age});
  const bg=completed(runId,'three','정산 누락 확인',20,'background');
  // The latest completion is neither the first nor last array item, and the
  // most recent user question has no delegations. The background row also
  // arrives via the ordinary receipt channel and must appear only once.
  Object.assign(work,{title:'12월 출하 실적 검토',state:'done',lastRunId:'followup',
    messages:[request('october','10월 자료를 확인해 주세요.',540),request('november','11월 자료를 확인해 주세요.',360),
      request(runId,'12월 출하 실적을 검토해 주세요.',120),request('followup','고맙습니다.',10)],
    agentTasks:[completed('november','old','11월 출하 내역',200),bg,
      completed(runId,'two','납기 지연 분석',32),completed(runId,'one','출하 수량 대조',30),
      completed('october','older','10월 출하 내역',440)],
    backgroundTasks:[{...bg,id:bg.taskId}],backgroundTasksRevision:1,backgroundTasksGeneration:generation});
  Object.assign(other,{state:'done',lastRunId:runId,backgroundTasks:[],backgroundTasksRevision:1,
    messages:[request(runId,'다른 업무입니다.',80)],
    agentTasks:[completed(runId,'three','다른 업무의 기록',1)]});
  Object.assign(empty,{state:'done',messages:[request('empty','일반 업무 요청',60)],lastRunId:'empty'});
  const dialog=page.locator('#background-overview'),recent=dialog.locator('.agent-group.agent-recent');
  const detail=recent.locator(':scope > details'),head=detail.locator(':scope > summary'),prompt=page.locator('#prompt');
  const select=id=>page.evaluate(id=>selectSession(id),id);
  const tasks=async()=>{
    await prompt.fill('/tasks');await page.locator('#send').click();
    await dialog.waitFor({state:'visible'});
  };
  const close=async()=>{
    await dialog.getByRole('button',{name:'닫기'}).click();await dialog.waitFor({state:'hidden'});
  };
  const screenshot=async expanded=>{
    const filename=process.env.AX_AGENTS_RECENT_IMAGE;
    if(!filename)return;
    await page.mouse.move(2,2);
    await dialog.screenshot({path:expanded?filename.replace(/\.png$/i,'-expanded.png'):filename,animations:'disabled'});
  };
  try{
    await page.reload();
    await page.waitForFunction(()=>globalThis.WorkspaceStartupHealth?.snapshot().missing.length===0);
    await select(work.id);
    const before=calls.length;
    await tasks();
    await recent.waitFor({state:'visible'});
    assert.match(await dialog.innerText(),/최근 완료/);
    assert.equal(await dialog.locator('.agent-group').count(),1);
    assert.equal(await dialog.locator('article').count(),0);
    assert.equal(await dialog.locator('.agent-row').count(),0,'create history rows only after expanding');
    assert.equal(await page.locator('.background-overview-open:visible').count(),0,'no running count for finished work');
    await screenshot(false);
    await head.click();
    await recent.locator('.agent-time').first().waitFor({state:'visible'});
    assert.deepEqual(await recent.locator('.agent-time').allTextContents(),['35초','35초','35초']);
    assert.deepEqual((await recent.locator('.agent-name:visible').allTextContents()).sort(),
      ['정산 누락 확인','납기 지연 분석','출하 수량 대조'].sort());
    assert.equal(await dialog.getByRole('button',{name:'중지'}).count(),0);
    await screenshot(true);
    await recent.locator('.agent-row>summary').first().click();
    await page.evaluate(()=>WorkspaceBackgroundTasks.refreshOverview());
    assert.equal(await recent.locator('.agent-row[open] .agent-activity:visible').count(),1,'refresh preserves expansion');
    assert.equal(await dialog.locator('.agent-group').count(),1);
    await close();
    const draft='출하 내역을 검토한 후 보낼 초안';
    await prompt.fill(draft);
    await page.evaluate(()=>WorkspaceBackgroundTasks.openOverview());
    assert.equal(await detail.evaluate(node=>node.open),false,'reopening starts collapsed');
    work.backgroundTasks[0].completionReceipt={id:'b'.repeat(64),seen:false};
    work.backgroundTasksRevision++;
    await page.evaluate(row=>WorkspaceBackgroundTasks.applySession(row),work);
    await head.click();
    await page.waitForTimeout(390); // An open overview must not acknowledge a chat receipt.
    assert.equal(await prompt.inputValue(),draft);
    assert.equal(calls.slice(before).some(call=>['/api/session','/api/send','/api/connect','/api/stop',
      '/api/session/background-read','/api/session/background-stop'].includes(call.path)),false);
    await recent.getByRole('button',{name:'요청 보기'}).click();
    await page.waitForFunction(run=>document.activeElement?.dataset.runId===run&&document.activeElement.classList.contains('user'),runId);
    assert.equal(await prompt.inputValue(),draft);
    await select(empty.id);await tasks();
    assert.equal(await dialog.locator('.agent-group').count(),0,'no history from a different work session');
    empty.agentTasks=[{...completed('empty','failed','검토 실패',10),state:'error'}];
    empty.backgroundTasksRevision=(empty.backgroundTasksRevision||0)+1;
    await page.evaluate(value=>WorkspaceBackgroundTasks.applySession(value),empty);
    assert.equal(await recent.count(),0,'a failed task alone is not a completed group');
    await close();
    await select(other.id);await tasks();await head.click();
    await recent.locator('.agent-name').first().waitFor({state:'visible'});
    assert.deepEqual(await recent.locator('.agent-name:visible').allTextContents(),['다른 업무의 기록']);
    for(const state of ['running','unknown']){
      empty.backgroundTasksRevision=(empty.backgroundTasksRevision||0)+1;
      empty.backgroundTasks=[{id:'report',runId:'empty',type:'local_bash',state,description:'보고서 생성',
        connectionGeneration:'shell',startedAt:now-30,updatedAt:now}];
      await page.evaluate(value=>WorkspaceBackgroundTasks.applySession(value),empty);
      await dialog.locator('article').filter({hasText:'보고서 생성'}).waitFor({state:'visible'});
      assert.equal(await recent.count(),0,'live or unknown work takes precedence over history');
    }
    console.log(JSON.stringify({recent:true,latestGroup:true,reopen:true,readOnly:true,draft:true,empty:true,livePriority:true}));
  }finally{await f.finish();}
}

async function run(browser){
  const f=await fixture(browser),{page,rows,calls}=f,[work,other]=rows;
  const now=Math.floor(Date.now()/1000),runId='agent-run',generation='connection-a';
  const agent=(id,description,mode)=>({
    id,toolUseId:id,taskId:'task-'+id,runId,connectionGeneration:generation,type:'local_agent',mode,
    agentType:'Explore',description,state:'running',startedAt:now-50,updatedAt:now-32,
    activities:[{at:now-32,label:'파일 목록 확인'}]
  });
  const agents=[agent('one','출하 수량 대조','foreground'),agent('two','납기 지연 분석','foreground'),
    agent('three','정산 누락 확인','background')];
  const receiptTask=row=>({
    id:row.taskId,taskId:row.taskId,toolUseId:row.toolUseId,type:'local_agent',
    connectionGeneration:generation,runId,description:row.description,state:row.state,
    startedAt:row.startedAt,updatedAt:row.updatedAt,finishedAt:row.finishedAt
  });
  const request={role:'user',text:'12월 출하 실적을 검토해 주세요.',runId,createdAt:now-60};
  Object.assign(work,{title:'12월 출하 실적 검토',messages:[request],state:'running',lastRunId:runId,
    agentTasks:agents,backgroundTasks:[receiptTask(agents[2])],backgroundTasksRevision:1,
    backgroundTasksGeneration:generation,backgroundTasksMetadataOnly:false});
  Object.assign(other,{state:'done',lastRunId:'report',backgroundTasksRevision:1,
    messages:[{role:'user',text:'보고서를 PDF로 변환해 주세요.',runId:'report'}],
    backgroundTasks:[{id:'task-three',taskId:'task-three',runId:'report',type:'local_bash',description:'보고서 PDF 변환',
      connectionGeneration:'connection-b',startedAt:now-80,updatedAt:now-60,state:'running',stopToken:'b'.repeat(64)}]});
  const launcher=page.locator('.background-overview-open'),overview=page.locator('#background-overview');
  const progress=page.locator('.composer-heading button#agent-progress'),status=page.locator('#status-text');
  const checkProgress=async(running,completed=0)=>{
    await progress.waitFor({state:running?'visible':'hidden'});
    assert.equal(await status.isVisible(),!running,'keep just one status in the composer');
    if(!running)return;
    const text=await progress.innerText();
    assert.match(text,new RegExp(running+'개 실행 중'));
    if(completed)assert.match(text,new RegExp(completed+'개 완료'));
    else assert.doesNotMatch(text,/\d+개 완료/);
  };
  const group=page.locator('#conversation .agent-group'),head=group.locator(':scope > details > summary');
  const row=name=>group.locator('details.agent-row').filter({hasText:name});
  const select=id=>page.evaluate(id=>selectSession(id),id);
  const update=async value=>{
    await page.evaluate(next=>WorkspaceBackgroundTasks.applySession(next),value);
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  };
  const publish=async()=>{
    work.backgroundTasksRevision++;
    work.backgroundTasks=agents.filter(a=>a.mode==='background').map(receiptTask);
    await update(work);
  };
  const open=locator=>locator.evaluate(node=>node.open);
  try{
    await page.reload();
    await page.waitForFunction(()=>globalThis.WorkspaceStartupHealth?.snapshot().missing.length===0);
    await select(work.id);
    await head.waitFor({state:'visible'});
    assert.equal(await launcher.innerText(),'4','two foreground agents, one background agent and one shell task');
    assert.equal(await group.count(),1);
    assert.equal(await open(group.locator(':scope > details')),false);
    if(process.argv.includes('--memory'))return await sampleMemory(page);
    await checkProgress(3);
    await progress.click();
    await overview.waitFor({state:'visible'});
    assert.equal(await overview.locator('.agent-row').count(),3);
    await page.keyboard.press('Escape');
    await overview.waitFor({state:'hidden'});
    await checkProgress(3);
    await page.evaluate(runId=>handleEvent({type:'status',data:{runId,state:'approval'}}),runId);
    await checkProgress(0);
    await page.evaluate(runId=>handleEvent({type:'status',data:{runId,state:'running'}}),runId);
    await progress.waitFor({state:'visible'});
    await page.evaluate(runId=>{
      for(const [tool,id,parentToolUseId] of [['Agent','one'],['Read','child','one'],['Read','unrelated']]){
        WorkspaceToolActivity.render({id,tool,parentToolUseId,runId,state:'running',startedAt:Date.now()/1000});
      }
    },runId);
    const callsInChat=page.locator('#conversation .tool-call-card');
    assert.equal(await callsInChat.count(),3,'original activity records remain');
    assert.deepEqual(await callsInChat.evaluateAll(nodes=>nodes.filter(x=>x.offsetHeight).map(x=>x.dataset.activityId)),['unrelated'],
      'only matching agent calls and child tools are folded');
    await page.evaluate(runId=>WorkspaceToolActivity.runActivity({runId,phase:'tool_result',tool:'Agent',
      label:'작업 위임 결과를 받았어요',updatedAt:Date.now()/1000}),runId);
    assert.match(await status.textContent(),/2개의 결과를 기다리고/);
    await checkProgress(3);
    await head.click();
    assert.equal(await group.locator('details.agent-row').count(),3);
    assert.equal(await page.locator('#conversation > .background-task-card:not(.agent-group)').filter({hasText:'정산 누락 확인'}).count(),0,
      'a correlated background agent must not generate a second standalone card');
    const delayed=row('납기 지연 분석');
    await delayed.locator('summary').first().click();
    await delayed.locator('.agent-activity').first().waitFor({state:'visible'});
    const stale=structuredClone(work);
    agents[1].activities.push({at:now-4,label:'납기표 검색'});
    agents[1].updatedAt=now-4;
    await publish();
    assert.equal(await open(delayed),true,'incoming activity must preserve expansion');
    assert.match(await delayed.innerText(),/납기표 검색/);
    await head.click();
    Object.assign(agents[0],{state:'completed',updatedAt:now-2,finishedAt:now-2});
    await publish();
    await update(stale);
    await update({id:work.id,backgroundTasksRevision:work.backgroundTasksRevision,backgroundTasksMetadataOnly:true,
      backgroundTasks:[],agentTasks:[]});
    assert.equal(await open(group.locator(':scope > details')),false,'a closed group must stay closed');
    assert.equal(await launcher.innerText(),'3','stale or metadata-only snapshots must not resurrect a completed agent');
    await checkProgress(2,1);
    await head.click();
    assert.match(await row('출하 수량 대조').innerText(),/완료/);
    assert.match(await delayed.innerText(),/납기표 검색/);
    agents[1].mode='background';
    await publish();
    assert.equal(await launcher.innerText(),'3','foreground-to-background promotion must count once');
    await checkProgress(2,1);
    assert.equal(await group.locator('details.agent-row').count(),3);
    assert.equal(await delayed.count(),1);
    await select(other.id);
    await page.locator('#prompt').fill('다른 업무에 작성 중인 초안');
    await checkProgress(0);
    assert.equal(await group.count(),0,'the transcript must not inherit another session’s agents');
    await launcher.click();
    const popupGroup=overview.locator('.agent-group');
    await popupGroup.waitFor({state:'visible'});
    assert.equal(await open(popupGroup.locator(':scope > details')),true);
    assert.equal(await popupGroup.locator('details.agent-row').count(),3,'retain completed siblings while others run');
    assert.equal(await popupGroup.getByRole('button',{name:'중지'}).count(),0);
    const shell=overview.locator('article').filter({hasText:'보고서 PDF 변환'});
    assert.equal(await shell.getByRole('button',{name:'중지',exact:true}).count(),1);
    assert.equal(await page.locator('#prompt').inputValue(),'다른 업무에 작성 중인 초안');
    const jumps=overview.getByRole('button',{name:'요청 보기'});
    const index=await jumps.evaluateAll(buttons=>buttons.findIndex(button=>
      !button.closest('article')?.textContent.includes('보고서 PDF 변환')));
    assert.notEqual(index,-1,'jump to the agent request');
    await jumps.nth(index).click();
    await page.waitForFunction(run=>document.activeElement?.dataset.runId===run&&document.activeElement.classList.contains('user'),runId);
    assert.equal(await page.evaluate(()=>active.id),work.id);
    await head.waitFor({state:'visible'});
    if(!await open(group.locator(':scope > details')))await head.click();
    Object.assign(agents[1],{state:'unknown',updatedAt:now});
    await publish();
    assert.match(await delayed.innerText(),/미확인|확인 필요|확인할 수 없/);
    assert.equal(await launcher.innerText(),'2','unknown is neither running nor a successful completion');
    await checkProgress(1,1);
    Object.assign(agents[2],{state:'completed',updatedAt:now,finishedAt:now});
    await publish();
    await checkProgress(0);
    await page.waitForTimeout(360); // Include the normal background receipt visibility dwell.
    assert.equal(calls.some(call=>['/api/send','/api/stop','/api/connect','/api/session/background-read',
      '/api/session/background-stop'].includes(call.path)),false,'foreground completions and navigation must stay read-only');
    // A long list should not make the chat grow until it is opened.
    await head.click();
    const actions=['출하 수량 대조','납기 지연 분석','정산 누락 확인','불량률 비교','재고 부족 확인','미출하 주문 확인','검토 결과 정리','지역별 추이 분석'];
    agents.splice(0,agents.length,...actions.map((title,i)=>({...agent('many-'+i,title,'foreground'),
      state:['running','completed','error','unknown','cancelled','running','running','completed'][i]})));
    await publish();
    assert.equal(await open(group.locator(':scope > details')),false);
    assert.equal(await group.locator('.agent-row:visible').count(),0);
    assert.equal(await group.locator('.agent-counts span').count(),5);
    await checkProgress(3,2);
    await head.click();
    assert.equal(await group.locator('.agent-row:visible').count(),8);
    assert.equal(await group.locator('.agent-latest:visible').count(),0);
    await launcher.click();
    await overview.locator('.agent-compact').waitFor({state:'visible'});
    if(process.env.AX_AGENTS_DENSITY_IMAGE)await overview.screenshot({path:process.env.AX_AGENTS_DENSITY_IMAGE,animations:'disabled'});
    await overview.evaluate(dialog=>dialog.close());
    agents[0].description='별도 분석 자료의 값 대조와 원본 출처 확인 '.repeat(20);
    await publish();
    for(const width of [980,1280,1920]){
      await page.setViewportSize({width,height:810});
      await group.locator('.agent-row>summary').first().click();
      assert.equal(await group.evaluate(element=>element.scrollWidth<=element.clientWidth+1),true,'overflow at '+width);
      assert.equal(await progress.evaluate(button=>button.scrollWidth<=button.clientWidth+1),true,'progress overflow at '+width);
    }
    for(const item of agents)if(item.state==='running')Object.assign(item,{state:'error',updatedAt:now,finishedAt:now});
    await publish();
    await checkProgress(0);
    // A background agent may outlive its parent turn. Its ongoing updates
    // belong to that turn, even after a new question in the same workspace.
    agents.push(agent('late','늦게 시작한 자료 검토','background'));
    await publish();
    await progress.waitFor({state:'visible'});
    await page.evaluate(()=>handleEvent({type:'status',data:{runId:'followup',state:'running'}}));
    agents.at(-1).updatedAt=now;
    await publish();
    await checkProgress(0);
    assert.equal(await launcher.innerText(),'2','earlier agent and other shell remain accessible in the overview');
    console.log(JSON.stringify({ok:true,agents:3,compactRows:8,modePromotion:true,staleRevision:true,requestJump:true,composerProgress:true,
      expansionPreserved:true,ordinaryShell:true,unknown:true,errors:f.errors}));
  }finally{await f.finish();}
}
(async()=>{
  const browser=await chromium.launch({headless:true,...(process.env.WORKSPACE_BROWSER?
    {executablePath:process.env.WORKSPACE_BROWSER}:{channel:'msedge'})});
  try{await run(browser);if(!process.argv.includes('--memory'))await checkRecent(browser);}finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
