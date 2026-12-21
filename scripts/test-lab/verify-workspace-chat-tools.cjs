/* Production frontend in Edge with synthetic HTTP responses and disposable business data. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const modules=path.join(require('node:os').homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules');
if(fs.existsSync(modules)){
  process.env.NODE_PATH=[process.env.NODE_PATH,modules].filter(Boolean).join(path.delimiter);
  require('node:module')._initPaths();
}
const {chromium}=require('playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const out=process.argv.includes('--output')?path.resolve(process.argv[process.argv.indexOf('--output')+1]):null;
async function run(browser){
  const f=await fixture(browser),{page,rows,calls}=f,[a,b]=rows;
  const shot=async name=>{if(out){fs.mkdirSync(out,{recursive:true});await page.screenshot({path:path.join(out,name+'.png'),animations:'disabled'});}};
  const side=[],branches=[];
  const q='출고 정산 기준을 다시 확인해 줘.',answer='차이가 5,000원 이상이면 정정 대상입니다. 500원 이상이면서 기준 금액의 1% 이상인 경우도 포함합니다.';
  const runId='1'.repeat(32),entryId='a'.repeat(32);
  let release;
  try{
    page.setDefaultTimeout(6500);
    Object.assign(a,{title:'출고 정산 차이 검증',sessionId:'12345678-1234-1234-1234-123456789123',lastRunId:runId,state:'done',
      connection:{connected:true,reported:{commands:true},slashCommands:['recap',{name:'goal'},'loop','verify']},
      messages:[{role:'user',runId,entryId:'b'.repeat(32),text:q,runTiming:{status:'done',runId,startedAt:1400000000,finishedAt:1400000003,durationMs:3000}},
        {role:'assistant',entryId,runId,text:answer}],
      contextUsage:{usedTokens:86000,windowTokens:220000,modelWindowTokens:1000000,breakdown:{
        groups:{messages:62000,system:4000,tools:16000,skills:3000,memory:1000},
        files:[{scope:'project',name:'CLAUDE.md',tokens:720},{scope:'user',name:'CLAUDE.md',tokens:280}]}}});
    await page.route('**/api/session/answer-branch-preview',async route=>{
      const d=route.request().postDataJSON();branches.push(d);
      await route.fulfill({json:{...d,sourceTitle:a.title,workspace:a.workspace,summaryMethod:'answer-excerpt',
        confirmationToken:'test',summary:q+'\n\n'+answer}});
    });
    await page.route('**/api/session/side-question',async route=>{
      const d=route.request().postDataJSON();side.push(d);
      if(d.action==='ask'&&d.question==='지연')await new Promise(done=>release=done);
      await route.fulfill({json:{...d,sources:[{label:answer,key:'f'.repeat(64)}],
        answer:'네. 10만 원의 1,200원은 1.2%로, 두 조건을 모두 만족합니다.'}});
    });
    await page.route('**/api/session/workspace-status?*',route=>{
      const id=new URL(route.request().url()).searchParams.get('id');
      return route.fulfill({json:{workspace:rows.find(r=>r.id===id).workspace,status:'available',canRecover:false,canRecreate:false}});
    });
    await page.reload();
    const select=id=>page.evaluate(id=>selectSession(id),id);
    await select(a.id);
    await page.evaluate(()=>document.documentElement.dataset.theme='dark');
    const p=page.locator('#prompt'),pane=page.locator('#ax-chat-tools');
    const open=page.locator('.ax-aside-launch');
    await p.fill('기존 초안');
    await page.locator('#context-meter').click();
    const usage=page.locator('#context-usage-items'),rules=page.locator('#context-instructions');
    await usage.waitFor();
    assert.equal(await usage.evaluate(n=>n.open),false);
    assert.equal(await rules.evaluate(n=>n.open),false);
    const crop=async (node,name)=>{if(out){fs.mkdirSync(out,{recursive:true});await node.screenshot({path:path.join(out,name+'.png'),animations:'disabled'});}};
    await crop(page.locator('#context-panel'),'context-closed');
    await usage.locator('summary').click();
    await shot('context');
    await usage.locator('summary').click();
    await rules.locator('summary').click();
    await crop(page.locator('#context-panel'),'context-open');
    assert.match(await rules.locator('.context-detail-body').innerText(),/CLAUDE.md/);
    await shot('instructions');
    await page.keyboard.press('Escape');
    const suggestions=page.locator('#composer-suggestions'),choices=suggestions.locator('.composer-suggestion');
    await page.route('**/api/completions',route=>{
      const {query}=route.request().postDataJSON();
      const names=['compact','context','btw','mcp','goal','console',...Array.from({length:34},(_,i)=>'skill-'+i)];
      const items=names.filter(name=>name.startsWith(query)).map(name=>({
        id:'cli-'+name,label:'/'+name,invocation:'/'+name,source:name==='mcp'?'workspace':'runtime',
        supported:!['btw','console'].includes(name),description:({compact:'현재 대화 압축',context:'컨텍스트 사용량 확인',mcp:'연결한 MCP 서버 관리'})[name]||''
      }));
      return route.fulfill({json:{items,limited:items.length>=40}});
    });
    await p.fill('/');
    await choices.filter({hasText:'/ax-help'}).waitFor();
    assert.equal(await choices.count(),40);
    assert.equal(await choices.first().locator('strong').textContent(),'/compact');
    const labelFor=async name=>choices.filter({has:page.locator('strong').filter({hasText:new RegExp('^/'+name+'$')})}).locator('.completion-kind').innerText({timeout:3000});
    assert.equal(await labelFor('btw'),'앱');
    assert.equal(await labelFor('console'),'터미널');
    assert.equal(await labelFor('goal'),'Claude');
    await crop(suggestions,'slash');
    await p.fill('/mcp');
    await choices.filter({hasText:'/mcp-skills'}).waitFor();
    assert.equal(await choices.first().locator('strong').textContent(),'/mcp');
    assert.equal(await labelFor('mcp-skills'),'안내');
    await p.fill('/btw');
    await choices.filter({hasText:'/btw'}).waitFor();
    await p.press('Tab');
    assert.equal(await p.inputValue(),'/btw ');
    assert.equal(side.length,0);
    await p.fill('기존 초안');
    // Simulate a sanitized failure reaching the UI with a less specific launch diagnosis.
    await page.evaluate(()=>error('현재 API 키나 계정에 이 모델의 사용 권한이 없어요. ‘모델 선택’에서 허용된 모델을 골라 다시 보내 주세요.',
      'request','model_permission',{category:'cli_initialize',stage:'initialize'}));
    const model=page.locator('#recovery-model');
    assert.equal(await model.isVisible(),true);
    if(out){
      const banner=await page.locator('#error-banner').boundingBox(),actions=await page.locator('#recovery-actions').boundingBox();
      const x=Math.min(banner.x,actions.x),y=Math.min(banner.y,actions.y);
      await page.screenshot({path:path.join(out,'model-access.png'),clip:{x:x-4,y:y-4,
        width:Math.max(banner.x+banner.width,actions.x+actions.width)-x+8,
        height:Math.max(banner.y+banner.height,actions.y+actions.height)-y+8},animations:'disabled'});
    }
    await page.locator('#error-help-open').click();
    assert.match(await page.locator('#error-help-title').textContent(),/모델 사용 권한/);
    await page.locator('#error-help-close').click();
    await page.evaluate(()=>error('거절 사유를 확인하지 못했습니다.','request','cli_authentication',{authAmbiguous:true}));
    assert.equal(await model.isVisible(),true);
    await page.locator('#error-help-open').click();
    assert.match(await page.locator('#error-help-title').textContent(),/모델 권한과 인증/);
    await page.locator('#error-help-close').click();
    await page.evaluate(()=>error(''));
    assert.equal(await p.inputValue(),'기존 초안');
    await page.evaluate(()=>WorkspaceChatTools.handle('/memory'));
    assert.match(await pane.innerText(),/업무 폴더\s+CLAUDE\.md/);
    await page.evaluate(()=>{
      active.artifacts=[{runId:active.lastRunId,name:'검토표.xlsx',change:'created'},{runId:'stale',name:'이전.xlsx'}];
      WorkspaceChatTools.handle('/diff');
    });
    assert.match(await pane.innerText(),/검토표.xlsx/);
    assert.doesNotMatch(await pane.innerText(),/이전.xlsx/);
    await page.evaluate(()=>WorkspaceChatTools.handle('/recap --help'));
    assert.match(await pane.innerText(),/한 줄 요약/);
    await page.evaluate(()=>WorkspaceChatTools.handle('/ax-help'));
    const heading=pane.locator('#ax-chat-tools-title');
    assert.equal(await heading.textContent(),'업무 채팅 명령');
    await shot('commands');await crop(pane,'commands-panel');
    await pane.locator('.ax-command').filter({hasText:'/loop'}).click();
    assert.match(await pane.innerText(),/10m/);
    await pane.getByText('명령 목록',{exact:true}).click();
    await pane.locator('.ax-command').filter({hasText:'/btw'}).click();
    assert.equal(side.length,0);
    await page.keyboard.press('Escape');
    await page.locator('.answer-branch-action').click();
    await page.locator('#answer-branch-dialog').waitFor();
    await shot('branch');
    await page.locator('#answer-branch-dialog').getByText('취소',{exact:true}).click();
    assert.deepEqual(branches,[{id:a.id,entryId}]);
    const dispatched=[];
    await page.route('**/api/dispatch**',route=>{
      if(route.request().method()==='POST')dispatched.push(route.request().postDataJSON());
      return route.fulfill({json:{revision:1,queue:[],schedules:[],steer:{supported:true}}});
    });
    await page.evaluate(async()=>{active.state='running';setStatus('running');await WorkspaceWorkflow.refresh();});
    const localText='/invisible 가\u200b나';
    await p.fill(localText);
    await page.locator('#followup-now').click();
    await pane.getByText(/U\+200B/).waitFor();
    assert.equal(await p.inputValue(),localText);
    assert.deepEqual(dispatched,[]);
    assert.equal(await page.evaluate(()=>active.state),'running');
    await page.keyboard.press('Escape');
    await p.fill('기존 초안');
    await open.click();
    await pane.locator('textarea').fill('기준 금액 10만 원에 차이가 1,200원이면 정정 대상이야?');
    await pane.locator('.ax-aside-actions .primary-button:enabled').waitFor();
    assert.ok(await pane.locator('select').evaluate(n=>!CSS.supports('appearance','base-select')||
      (n.querySelector('selectedcontent')?.textContent===n.selectedOptions[0]?.textContent&&n.scrollWidth<=n.clientWidth+1)));
    assert.equal(await heading.textContent(),'빠른 질문 (/btw)');
    await crop(pane,'quick-form');
    await pane.getByText('질문하기',{exact:true}).click();
    await pane.getByText('입력창에 넣기',{exact:true}).waitFor();
    assert.equal(await heading.textContent(),'빠른 질문 (/btw)');
    await shot('side');await crop(pane,'quick-result');
    assert.equal(await p.inputValue(),'기존 초안');
    await pane.getByText('입력창에 넣기',{exact:true}).click();
    assert.match(await p.inputValue(),/^기존 초안\n\n네\./);
    assert.deepEqual(side.map(d=>d.action),['sources','ask']);
    assert.equal(side[1].source,'f'.repeat(64));
    assert.ok(!JSON.stringify(side).includes('기존 초안'));
    await page.evaluate(()=>{active.state='done';setStatus('done');});
    assert.deepEqual(await page.evaluate(()=>['recap','goal','loop','verify','compact','skills'].map(n=>WorkspaceChatTools.handle('/'+n))),Array(6).fill(false));
    await page.setViewportSize({width:860,height:600});
    await p.fill('/btw 지연');
    await page.locator('#send').click();
    assert.equal(await pane.locator('textarea').inputValue(),'지연');
    assert.equal(await heading.textContent(),'빠른 질문 (/btw)');
    await pane.getByText('질문하기',{exact:true}).click();
    await page.waitForFunction(()=>document.getElementById('ax-chat-tools').innerText.includes('답변 작성 중'));
    assert.ok(await pane.evaluate(n=>n.getBoundingClientRect().top>=0 && n.scrollWidth<=n.clientWidth+1));
    await select(b.id);await p.fill('다른 업무');
    await page.waitForTimeout(150);
    assert.equal(side.at(-1).action,'cancel');
    assert.equal(side.at(-1).requestId,side.at(-2).requestId);
    release();release=null;
    await page.waitForTimeout(200);
    assert.equal(await p.inputValue(),'다른 업무');assert.equal(await pane.isVisible(),false);
    assert.equal(calls.filter(c=>['/api/session/answer-branch','/api/send','/api/stop'].includes(c.path)).length,0);
    console.log(JSON.stringify({ok:true,context:true,branchPreview:true,side:side.map(d=>d.action),draftSafe:true,nativePassThrough:true}));
  }catch(e){await shot('error');console.error(f.errors);throw e;}
  finally{release?.();await f.finish();}
}
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.WORKSPACE_BROWSER||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
  try{await run(browser);}finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
