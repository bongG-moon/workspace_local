/* Headless Edge + production frontend, with synthetic HTTP responses only. */
'use strict';
const assert=require('node:assert/strict'),path=require('node:path'),fs=require('node:fs');
const modules=path.join(require('node:os').homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules');
if(fs.existsSync(modules)){
  process.env.NODE_PATH=[process.env.NODE_PATH,modules].filter(Boolean).join(path.delimiter);
  require('node:module')._initPaths();
}
const {chromium}=require('playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const out=process.argv.includes('--output')?path.resolve(process.argv[process.argv.indexOf('--output')+1]):null;
async function run(browser){
  const f=await fixture(browser);
  const {page,rows,calls}=f,[a,b,c]=rows,stops=[];
  const now=Math.floor(Date.now()/1000);
  const task=(id,runId,description,token)=>({id,taskId:id,runId,description,startedAt:now-63,updatedAt:now-20,
    connectionGeneration:'gen-'+runId,state:'running',stopToken:token?.repeat(64)});
  try{
    Object.assign(a,{backgroundTasksRevision:1,backgroundTasks:[task('t1','first','출고 내역 대조','a'),task('t2','first','지난달 결과 확인','b')],
      messages:[{role:'user',runId:'first',text:'이번 달 출고 내역을 검토해 줘.'},{role:'user',runId:'later',text:'두 번째 요청'}],state:'done'});
    Object.assign(b,{backgroundTasksRevision:1,backgroundTasks:[task('t1','second','70페이지 회의록 분석','c')],
      messages:[{role:'user',runId:'second',text:'회의록을 분석해 줘.'}],state:'done'});
    Object.assign(c,{state:'done',messages:[
      {role:'user',runId:'third',text:'발표 자료를 요약해 줘.'},
      {role:'assistant',runId:'third',text:'원래 답변을 확인했습니다.'}
    ]});
    await page.route('**/api/session/background-stop',async route=>{
      const body=route.request().postDataJSON();stops.push(body);
      b.backgroundTasks[0].stopStatus='pending';delete b.backgroundTasks[0].stopToken;b.backgroundTasksRevision++;
      await route.fulfill({json:b});
    });
    await page.reload();
    const launcher=page.locator('.background-overview-open'),dialog=page.locator('#background-overview');
    await page.waitForFunction(()=>document.querySelector('.background-overview-open')?.textContent==='3');
    await page.evaluate(id=>selectSession(id),c.id);
    const localCommands=[
      ['/ax-help','/tasks'],['/tasks --help','요청 보기'],['/recap','원래 답변을 확인했습니다.'],
      ['/export','발표 자료를 요약해 줘.'],['/mcp-skills','MCP 서버'],['/invisible A\u200bB','확인할 문자 1개']
    ];
    const submit=async command=>{
      await page.locator('#prompt').fill(command);
      await page.locator('#send').click();
    };
    const conversationBefore=await page.evaluate(()=>JSON.stringify(active.messages));
    for(const [command,expected] of localCommands){
      await submit(command);
      const pane=page.locator(command==='/ax-help'?'#shortcuts-dialog':'#ax-chat-tools');
      await pane.waitFor({state:'visible'});
      assert.ok((await pane.innerText()).includes(expected),command);
      await page.keyboard.press('Escape');await pane.waitFor({state:'hidden'});
    }
    await submit('/tasks');
    await dialog.waitFor({state:'visible'});
    assert.equal(await dialog.locator('article').count(),3);
    assert.equal(await page.locator('#prompt').inputValue(),'');
    assert.equal(await page.evaluate(()=>JSON.stringify(active.messages)),conversationBefore);
    assert.equal(calls.some(call=>['/api/send','/api/connect','/api/session/side-question','/api/session/background-read'].includes(call.path)),false);
    await dialog.getByRole('button',{name:'닫기'}).click();
    await page.locator('#prompt').fill('다른 업무의 초안');
    const before=calls.filter(call=>call.path==='/api/session').length;
    await launcher.hover();
    await page.getByRole('tooltip').filter({hasText:'백그라운드 작업'}).waitFor();
    if(out){
      fs.mkdirSync(out,{recursive:true});
      await page.screenshot({path:path.join(out,'background-tip.png'),clip:{x:0,y:110,width:420,height:260},animations:'disabled'});
    }
    await launcher.click();
    assert.equal(await dialog.locator('article').count(),3);
    assert.equal(calls.filter(call=>call.path==='/api/session').length,before);
    const elapsed=await dialog.locator('.bg-state').first().textContent();
    await page.waitForFunction(old=>document.querySelector('#background-overview .bg-state')?.textContent!==old,elapsed,{timeout:3500});
    const stop=dialog.locator('article').filter({hasText:'70페이지'}).getByRole('button',{name:'중지',exact:true});
    if(out){
      fs.mkdirSync(out,{recursive:true});
      await dialog.screenshot({path:path.join(out,'tasks.png'),animations:'disabled'});
      await page.screenshot({path:path.join(out,'overview.png'),animations:'disabled'});
    }
    await stop.click();await page.locator('#action-cancel').click();assert.equal(stops.length,0);
    await stop.click();await page.locator('#action-confirm').click();
    await dialog.getByText(/중지 요청 중/).waitFor();
    await page.waitForFunction(()=>sessions.find(item=>item.id==='group-2')?.backgroundTasksRevision===2);
    assert.deepEqual(stops,[{id:b.id,taskId:'t1',connectionGeneration:'gen-second',stopToken:'c'.repeat(64)}]);
    assert.equal(await launcher.innerText(),'3');
    Object.assign(b.backgroundTasks[0],{state:'cancelled',finishedAt:now,completionReceipt:{id:'d'.repeat(64),seen:false}});
    b.backgroundTasksRevision++;
    await page.evaluate(value=>WorkspaceBackgroundTasks.applySession(value),b);
    await dialog.getByText(/취소/).waitFor();
    assert.equal(await launcher.innerText(),'2');
    assert.equal(await page.locator('#prompt').inputValue(),'다른 업무의 초안');
    assert.equal(await page.evaluate(()=>active.id),c.id);
    assert.equal(calls.some(call=>call.path==='/api/session/background-read'),false);
    await dialog.locator('article').filter({hasText:'출고 내역 대조'}).getByRole('button',{name:'요청 보기'}).click();
    await page.waitForFunction(()=>document.activeElement?.dataset.runId==='first'&&document.activeElement.classList.contains('user'));
    assert.equal(await page.evaluate(()=>active.id),a.id);
    assert.equal(calls.some(call=>['/api/send','/api/stop','/api/connect','/api/session/background-read'].includes(call.path)),false);
    await launcher.click();assert.equal(await dialog.locator('article').count(),2);
    await page.evaluate(()=>document.documentElement.dataset.theme='dark');
    await page.setViewportSize({width:780,height:550});
    assert.equal(await dialog.evaluate(node=>node.scrollWidth<=node.clientWidth+1),true);
    if(out)await page.screenshot({path:path.join(out,'overview-dark.png'),animations:'disabled'});
    console.log(JSON.stringify({ok:true,localCommands:localCommands.map(row=>row[0].split(' ')[0]),tasksDialog:true,
      stops:stops.length,running:2,originalRequest:true,draftPreserved:true,errors:f.errors}));
  }finally{await f.finish();}
}
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.WORKSPACE_BROWSER||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
  try{await run(browser);}finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
