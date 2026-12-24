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
async function checkBranchMemory(page){
  const cdp=await page.context().newCDPSession(page),samples=[];
  try{
    for(const count of [20,100,100]){
      await page.evaluate(async n=>{
        const button=document.querySelector('.answer-branch-action');
        const observer=new MutationObserver(()=>{
          const dialog=document.querySelector('#answer-branch-dialog[open]');
          if(dialog)dialog.querySelector('.quiet-button').click();
        });
        observer.observe(document.body,{childList:true});
        try{for(let i=0;i<n;i++)await button.onclick();}finally{observer.disconnect();}
        if(document.querySelector('#answer-branch-dialog')||modalStack.some(d=>d.id==='answer-branch-dialog'))
          throw Error('Retained closed branch dialog');
      },count);
      await cdp.send('HeapProfiler.collectGarbage');
      const {usedSize}=await cdp.send('Runtime.getHeapUsage');
      samples.push({cycles:count,heapBytes:usedSize,...await cdp.send('Memory.getDOMCounters')});
    }
    console.log(JSON.stringify({branchPreviewAfterGC:samples,deltaBytes:samples.at(-1).heapBytes-samples[0].heapBytes}));
  }finally{await cdp.detach();}
}
// Type every name shown in the left-hand reference. No system CLI or user
// session is touched. Outgoing commands stop at the mocked HTTP boundary.
async function checkCommandReference(browser){
  const f=await fixture(browser),{page,rows,calls}=f,[a]=rows,runId='1'.repeat(32);
  const native=['context','usage','clear','recap','goal','loop','verify','autocompact','compact'];
  const terminal=['status'];
  const help=['ultracode','add-dir','rewind','mcp-skills','earlier-results'];
  const local=['btw','tasks','branch','skills','plugin','mcp','model','effort','permissions',
    'ax-help','export','memory','diff','invisible'];
  const sent=[];
  try{
    page.setDefaultTimeout(4000);
    Object.assign(a,{sessionId:'12345678-1234-1234-1234-123456789123',state:'done',lastRunId:runId,
      connection:{connected:true,reported:{commands:true},slashCommands:[...native,'fast'],capabilities:{setEffort:true}},
      messages:[{role:'user',runId,text:'질문'},{role:'assistant',runId,text:'테스트 답변'}]});
    await page.route('**/api/session/workspace-status?*',r=>r.fulfill({json:{workspace:a.workspace,status:'available'}}));
    await page.route('**/api/session/side-question',r=>r.fulfill({json:{id:a.id,sources:[]}}));
    await page.route('**/api/customizations?*',r=>r.fulfill({json:{scope:'local',revision:'fixture',skills:[],plugins:[]}}));
    await page.route('**/api/capabilities?*',r=>r.fulfill({json:{runtime:{state:'live',groups:{
      mcp:{reported:true,items:[{name:'fixture-mcp',status:'connected'}]},tools:{reported:true,items:[]}}},
      installed:{state:'discovered',skills:[]},warnings:[]}}));
    await page.route('**/api/completions',r=>{
      const {query}=r.request().postDataJSON();
      const items=query==='mcp'?[]:[{id:query,label:'/'+query,invocation:'/'+query,supported:true,source:'runtime'}];
      return r.fulfill({json:{items}});
    });
    await page.route('**/api/send',r=>{
      sent.push(r.request().postDataJSON().text);
      return r.fulfill({json:{ok:true}});
    });
    await page.reload();
    await page.evaluate(id=>selectSession(id),a.id);
    const p=page.locator('#prompt'),list=page.locator('#commands-list details');
    await page.locator('#shortcuts-open').click();
    const entries=await list.evaluateAll(nodes=>nodes.map(n=>[n.dataset.command,n.dataset.type]));
    assert.deepEqual(entries.sort(),[...local.map(n=>[n,'앱']),...help.map(n=>[n,'안내']),
      ...terminal.map(n=>[n,'터미널']),...native.map(n=>[n,'Claude'])].sort());
    for(const [name,note] of [['autocompact',/사용자 설정/],['goal',/8,000자/],['status',/터미널/]]){
      const detail=page.locator('#commands-list [data-command="'+name+'"]');
      await detail.locator('summary').click();
      assert.match(await detail.innerText(),note);
    }
    await page.locator('#shortcuts-close').click();
    const aside=page.locator('#ax-chat-tools');
    const checkText=async name=>{
      const text=aside.locator('.ax-aside-text');
      await text.waitFor();
      assert.ok((await text.innerText()).trim(),name);
      assert.ok((await aside.locator('h3').innerText()).startsWith('/'+name+' '),name);
      await page.keyboard.press('Escape');
      await aside.waitFor({state:'hidden'});
    };
    // Help-only requests must not change runtime settings or reset a session.
    // Use the same submit path even when a connection supports these commands.
    const referenceNames=entries.map(([name])=>name).filter(name=>name!=='ax-help');
    for(const name of [...referenceNames,'skill']){
      await p.fill('/'+name+' --help');
      await p.press('Enter');
      await checkText(name);
    }
    assert.deepEqual(sent,[]);
    const restrictions=await page.evaluate(()=>{
      const connection=active.connection,previous=connection.slashCommands;
      const row={name:'goal',invocation:'/goal',supported:false,reason:'제한됨'};
      connection.slashCommands=[row,'goal'];
      const blocked=WorkspaceChatTools.blockedCommand('/goal');
      const first=WorkspaceChatTools.suggest('goal',[row])[0];
      connection.slashCommands=previous;
      return [!!blocked,first.supported,first.reason];
    });
    assert.deepEqual(restrictions,[true,false,'제한됨']);
    await page.evaluate(()=>{
      active.connection.commandAliases={cost:'usage',stats:'usage',new:'clear',reset:'clear',proactive:'loop'};
    });
    await page.locator('#shortcuts-open').click();
    const fast=page.locator('#commands-list [data-command="fast"]');
    assert.equal(await fast.count(),0);
    await page.locator('#shortcuts-close').click();
    await p.fill('/fast');
    await page.evaluate(()=>WorkspaceComposer.refresh());
    assert.equal(await page.locator('#composer-suggestions .composer-suggestion').count(),0);
    for(const text of ['/fast','/fast on','/FAST OFF','/fast --help']){
      await p.fill(text);
      await p.press('Enter');
      assert.equal(await p.inputValue(),text);
      assert.equal(await aside.isVisible(),false);
      assert.deepEqual(sent,[]);
    }
    for(const name of ['new','reset','cost','stats','allowed-tools']){
      await p.fill('/'+name+' --help');
      await p.press('Enter');
      await checkText(name);
    }
    await p.fill('/allowed-tools');
    await p.press('Enter');
    await page.locator('#composer-controls-panel #runtime-panel-title').waitFor();
    await page.locator('#runtime-panel-close').click();
    await p.fill('/absent-command');
    await page.locator('#send').click();
    assert.equal(await p.inputValue(),'/absent-command');
    assert.deepEqual(sent,[]);
    for(const text of ['/cost','/stats']){
      await p.fill(text);
      await p.press('Enter');
      await page.waitForFunction(()=>!sending&&!document.getElementById('prompt').value);
      assert.deepEqual(sent,[text]);
      sent.pop();
    }
    for(const name of [...local,'skill',...help,...terminal,...native]){
      try{
        await p.fill('/'+name);
        await page.locator('#composer-suggestions .composer-suggestion').first().waitFor();
        await p.press('Enter');
        const dialog={branch:'branch-dialog',tasks:'background-overview','ax-help':'shortcuts-dialog'}[name];
        const tab={mcp:'mcp',skill:'skills',skills:'skills',plugin:'plugins'}[name];
        if(dialog){
          await page.locator('#'+dialog+'[open]').waitFor();
          await page.keyboard.press('Escape');
          await page.locator('#'+dialog).waitFor({state:'hidden'});
        }else if(tab){
          await page.locator('#customizations-dialog[open] #customizations-'+tab+'[aria-pressed=true]').waitFor();
          if(name==='mcp')await page.getByText('fixture-mcp',{exact:true}).first().waitFor();
          await page.locator('#customizations-close').click();
        }else if(['model','effort','permissions'].includes(name)){
          await page.locator('#composer-controls-panel #runtime-panel-title').waitFor();
          await page.locator('#runtime-panel-close').click();
        }else if(name==='btw'){
          await aside.locator('#ax-aside-source').waitFor();
          await page.keyboard.press('Escape');
          await aside.waitFor({state:'hidden'});
        }else if(native.includes(name)){
          await page.waitForFunction(()=>!sending&&!document.getElementById('prompt').value);
          assert.deepEqual(sent,native.slice(0,native.indexOf(name)+1).map(n=>'/'+n));
        }else await checkText(name);
      }catch(e){throw Error('Failed /'+name+' '+e.message);}
    }
    // There is no CLI in this fixture to finish /compact. Exercise the
    // unreported/empty state on an independent, untouched task.
    await page.evaluate(id=>selectSession(id),rows[1].id);
    for(const name of ['goal','loop','verify','recap','autocompact']){
      await p.fill('/'+name);
      await p.press('Enter');
      if(name==='recap')assert.match(await aside.innerText(),/최근 답변 발췌|아직 발췌할/);
      await checkText(name);
    }
    for(const name of ['branch','clear']){
      await p.fill('/'+name);
      await p.press('Enter');
      await checkText(name);
    }
    assert.deepEqual(sent,native.map(n=>'/'+n));
    assert.equal(calls.filter(c=>['/api/session/branch','/api/session/continue','/api/stop'].includes(c.path)).length,0);
    console.log(JSON.stringify({commandReference:{app:local.length,help:help.length,terminal,claude:sent,alias:'/skill'}}));
  }finally{await f.finish();}
}
async function run(browser){
  const f=await fixture(browser),{page,rows,calls}=f,[a,b]=rows;
  const shot=async name=>{if(out){fs.mkdirSync(out,{recursive:true});await page.screenshot({path:path.join(out,name+'.png'),animations:'disabled'});}};
  const side=[],branches=[];
  const q='출고 정산 기준을 다시 확인해 줘.',answer='차이가 5,000원 이상이면 정정 대상입니다. 500원 이상이면서 기준 금액의 1% 이상인 경우도 포함합니다.';
  const runId='1'.repeat(32),entryId='a'.repeat(32);
  const delayed='10만 원 중 1,200원이면 정정 대상이야?';
  let release;
  try{
    page.setDefaultTimeout(6500);
    Object.assign(a,{title:'출고 정산 차이 검증',workspace:'C:/Work/출고 정산',sessionId:'12345678-1234-1234-1234-123456789123',lastRunId:runId,state:'done',
      connection:{connected:true,reported:{commands:true},slashCommands:['recap',{name:'goal'},'loop','verify']},
      messages:[{role:'user',runId,entryId:'b'.repeat(32),text:q,runTiming:{status:'done',runId,startedAt:1400000000,finishedAt:1400000003,durationMs:3000}},
        {role:'assistant',entryId,runId,text:answer}],
      contextUsage:{usedTokens:86000,windowTokens:220000,modelWindowTokens:1000000,breakdown:{
        groups:{messages:62000,system:4000,tools:16000,skills:3000,memory:1000},
        files:[{scope:'project',name:'CLAUDE.md',tokens:720},{scope:'user',name:'CLAUDE.md',tokens:280}]}}});
    await page.route('**/api/session/answer-branch-preview',async route=>{
      const d=route.request().postDataJSON();branches.push(d);
      const preview=branches.length%2
        ? {summaryMethod:'native-branch',question:q,answer,messageCount:a.messages.length}
        : {summaryMethod:'answer-excerpt',fallbackReason:'Claude 기록에서 분기 위치를 확인할 수 없어요.',summary:q+'\n\n'+answer};
      await route.fulfill({json:{...d,sourceTitle:a.title,workspace:a.workspace,confirmationToken:'test',...preview}});
    });
    await page.route('**/api/session/side-question',async route=>{
      const d=route.request().postDataJSON();side.push(d);
      if(d.action==='ask'&&[delayed,'중지 확인','보관 전'].includes(d.question))await new Promise(done=>release=done);
      if(d.action==='ask'&&d.question==='중지 확인')
        return route.fulfill({status:400,json:{error:'빠른 질문을 취소했습니다.'}});
      await route.fulfill({json:{...d,sources:[{label:answer,key:'f'.repeat(64)}],
        answer:'네. 10만 원의 1,200원은 1.2%로, 두 조건을 모두 만족합니다.'}});
    });
    await page.route('**/api/session/workspace-status?*',route=>{
      const id=new URL(route.request().url()).searchParams.get('id');
      return route.fulfill({json:{workspace:rows.find(r=>r.id===id).workspace,status:'available',canRecover:false,canRecreate:false}});
    });
    await page.reload();
    const select=id=>page.evaluate(id=>selectSession(id),id);
    await page.evaluate(()=>{showHome();document.getElementById('prompt').value='/ax-help';});
    assert.equal(await page.evaluate(()=>WorkspaceChatTools.handle('/ax-help')),true);
    await page.locator('#shortcuts-close').click();
    assert.equal(await page.locator('#prompt').inputValue(),'');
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
    const reference=page.locator('#shortcuts-dialog'),search=reference.locator('#shortcuts-search');
    assert.equal(await reference.isVisible(),true);
    assert.equal(await reference.locator('#commands-tab').getAttribute('aria-selected'),'true');
    await reference.locator('details[data-command="btw"] summary').click();
    assert.match(await reference.innerText(),/글로만/);
    await shot('commands');await crop(reference,'commands-panel');
    await search.fill('/autocompact');
    const auto=reference.locator('details[data-command="autocompact"]');
    await auto.locator('summary').click();
    assert.equal(await auto.getAttribute('data-type'),'안내');
    assert.match(await auto.innerText(),/사용자 설정/);
    await crop(reference,'autocompact-help');
    await search.fill('/branch');
    await reference.locator('details[data-command="branch"] summary').click();
    assert.match(await reference.innerText(),/업무 분기/);
    assert.match(await reference.innerText(),/여기서 분기/);
    assert.equal(await reference.locator('details[data-command="branch"]').getAttribute('data-type'),'앱');
    assert.equal(await page.locator('#branch-dialog').isVisible(),false);
    await search.fill('/loop');
    await reference.locator('details[data-command="loop"] summary').click();
    assert.match(await reference.innerText(),/10m/);
    assert.equal(side.length,0);
    await reference.locator('#keys-tab').click();
    assert.equal(await search.inputValue(),'');
    await crop(reference,'shortcuts-panel');
    await reference.locator('#commands-tab').click();
    assert.equal(await search.inputValue(),'/loop');
    await reference.locator('#shortcuts-close').click();
    assert.equal(await p.inputValue(),'기존 초안');
    await page.locator('#shortcuts-open').click();
    assert.equal(await search.inputValue(),'');
    assert.equal(await reference.locator('#commands-tab').getAttribute('aria-selected'),'true');
    await page.keyboard.press('Escape');
    await reference.waitFor({state:'hidden'});
    const branch=page.locator('.answer-branch-action');
    const label=branch.locator('..'),bookmark=label.locator('.answer-bookmark');
    assert.equal(await branch.textContent(),'');
    assert.equal(await branch.getAttribute('aria-label'),'여기서 분기');
    assert.equal(await branch.locator('svg use').getAttribute('href'),'#i-branch');
    const checkAnswerIcons=async visible=>{
      for(const icon of [bookmark,branch]){
        const style=await icon.evaluate(el=>{
          const {opacity,pointerEvents}=getComputedStyle(el);
          return [opacity,pointerEvents];
        });
        assert.deepEqual(style,visible?['1','auto']:['0','none']);
      }
    };
    const top=page.locator('#branch-open'),menu=page.locator('#branch-dialog');
    assert.equal((await top.innerText()).trim(),'업무 분기');
    await page.mouse.move(5,5);
    await checkAnswerIcons(false);
    await shot('branch-controls');
    await label.hover();
    await checkAnswerIcons(true);
    if(out){
      const frame=await page.locator('.topbar').boundingBox(),last=await branch.boundingBox();
      await page.screenshot({path:path.join(out,'branch-locations.png'),animations:'disabled',clip:{
        x:frame.x,y:frame.y,width:frame.width,height:last.y+last.height-frame.y+84}});
    }
    await top.hover();
    await page.locator('#session-tooltip:visible').waitFor();
    assert.equal(await page.locator('#session-tooltip .session-tooltip-heading').innerText(),'업무 분기');
    await top.click();
    await menu.waitFor();
    assert.equal(await page.locator('#branch-title').textContent(),'업무 분기');
    assert.equal(await page.locator('#handoff-choice-title').textContent(),'요약으로 분기 (Handoff)');
    assert.equal(await page.locator('#fork-choice-title').textContent(),'대화 그대로 분기 (Branch)');
    for(const label of ['요약으로 시작','대화 그대로 시작']){
      assert.equal(await menu.getByRole('button',{name:label,exact:true}).isEnabled(),true);
    }
    await crop(menu,'top-branch-panel');
    await shot('top-branch');
    await page.locator('#branch-close').click();
    await menu.waitFor({state:'hidden'});
    assert.equal(branches.length,0);
    assert.equal(calls.filter(c=>['/api/session/branch','/api/session/continue'].includes(c.path)).length,0);
    assert.equal(await p.inputValue(),'기존 초안');
    await label.hover();
    await crop(label,'branch-label');
    const tooltip=page.locator('#session-tooltip');
    const hoverHint=async (control,kind,name)=>{
      await control.hover();
      await page.locator('#session-tooltip[data-kind="'+kind+'"]:visible').waitFor();
      assert.equal(await control.getAttribute('title'),null);
      assert.equal(await control.getAttribute('aria-describedby'),'session-tooltip');
      assert.equal(await tooltip.locator('.session-tooltip-heading .icon').count(),1);
      if(out){
        const bar=await branch.locator('..').boundingBox(),hint=await tooltip.boundingBox();
        const left=Math.min(bar.x,hint.x)-20,top=Math.min(bar.y,hint.y)-18;
        await page.screenshot({path:path.join(out,name+'.png'),animations:'disabled',clip:{
          x:left,y:top,width:Math.max(hint.x+hint.width,bar.x+260)-left+24,
          height:Math.max(bar.y+bar.height,hint.y+hint.height)-top+13}});
      }
    };
    await branch.hover();
    await hoverHint(bookmark,'bookmark','bookmark-tooltip');
    await hoverHint(branch,'branch','branch-tooltip');
    assert.match(await tooltip.innerText(),/같은 폴더/);
    assert.equal(await tooltip.locator('.session-tooltip-heading').innerText(),'여기서 분기 (/branch)');
    await page.keyboard.press('Escape');
    await tooltip.waitFor({state:'hidden'});
    await page.mouse.move(5,5);
    await checkAnswerIcons(false);
    await bookmark.focus();
    await page.keyboard.press('Tab');
    await page.locator('#session-tooltip[data-kind="branch"]:visible').waitFor();
    await checkAnswerIcons(true);
    assert.equal(await branch.evaluate(n=>document.activeElement===n),true);
    assert.equal(branches.length,0);
    await branch.click();
    assert.equal(await tooltip.isVisible(),false);
    await page.locator('#answer-branch-dialog').waitFor();
    assert.equal(await page.locator('#answer-branch-title').textContent(),'여기서 분기 (/branch)');
    const review=page.locator('#answer-branch-dialog');
    assert.match(await review.innerText(),/분기 지점 미리보기/);
    assert.doesNotMatch(await review.innerText(),/발췌/);
    assert.equal(await review.locator('.send-button').innerText(),'이 답변에서 분기');
    await crop(page.locator('#answer-branch-dialog'),'branch-panel');
    await shot('branch');
    await review.getByText('취소',{exact:true}).click();
    await review.waitFor({state:'detached'});
    await label.hover();
    await branch.click();
    await review.waitFor();
    assert.match(await review.innerText(),/최대 5,000자/);
    assert.equal(await review.locator('.send-button').innerText(),'발췌문으로 시작');
    await crop(review,'branch-excerpt');
    await page.keyboard.press('Escape');
    await review.waitFor({state:'detached'});
    assert.deepEqual(branches,[{id:a.id,entryId},{id:a.id,entryId}]);
    if(process.argv.includes('--branch-memory')){
      await checkBranchMemory(page);
      assert.equal(branches.length,222);
      assert.equal(await p.inputValue(),'기존 초안');
    }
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
    assert.match(await pane.innerText(),/파일 조회, 생성, 수정은 지원하지 않아요/);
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
    await p.fill('/btw '+delayed);
    await page.locator('#send').click();
    assert.equal(await pane.locator('textarea').inputValue(),delayed);
    assert.equal(await heading.textContent(),'빠른 질문 (/btw)');
    await pane.getByText('질문하기',{exact:true}).click();
    await page.waitForFunction(()=>document.getElementById('ax-chat-tools').innerText.includes('답변 작성 중'));
    assert.ok(await pane.evaluate(n=>n.getBoundingClientRect().top>=0 && n.scrollWidth<=n.clientWidth+1));
    await crop(pane,'quick-waiting');
    await pane.locator('.ax-aside-head button').click();
    assert.match(await open.innerText(),/답변 중/);
    await crop(open,'quick-pending');
    await p.fill('원래 업무도 진행 중');
    await open.click();
    assert.match(await pane.innerText(),/답변 작성 중/);
    await page.keyboard.press('Escape');
    assert.equal(await pane.isVisible(),false);
    await select(b.id);await p.fill('다른 업무');
    assert.doesNotMatch(await open.innerText(),/답변 중|답변 완료/);
    assert.deepEqual(side.map(d=>d.action),['sources','ask','sources','ask']);
    release();release=null;
    await select(a.id);
    await open.getByText('답변 완료').waitFor();
    await crop(open,'quick-done');
    assert.equal(await pane.isVisible(),false);
    assert.equal(await p.inputValue(),'원래 업무도 진행 중');
    await open.click();
    assert.match(await pane.innerText(),/1,200원/);
    assert.doesNotMatch(await pane.innerText(),/기존 초안/);
    assert.equal(side.length,4);
    await pane.getByText('새 질문',{exact:true}).click();
    await pane.locator('textarea').fill('중지 확인');
    await pane.getByText('질문하기',{exact:true}).click();
    const cancellation=page.waitForRequest(r=>r.url().includes('/api/session/side-question')&&r.postDataJSON().action==='cancel');
    await pane.getByText('질문 중지',{exact:true}).click();
    await cancellation;
    await open.getByText('중지 중').waitFor();
    assert.equal(side.at(-1).action,'cancel');
    assert.equal(side.at(-1).requestId,side.at(-2).requestId);
    release();release=null;
    await pane.getByText('빠른 질문을 취소했습니다.').waitFor();
    await pane.getByText('질문 수정',{exact:true}).click();
    assert.equal(await pane.locator('textarea').inputValue(),'중지 확인');
    const forgotten=page.waitForResponse(r=>r.url().includes('/api/session/side-question')&&r.request().postDataJSON().question==='보관 전');
    await pane.locator('textarea').fill('보관 전');
    await pane.getByText('질문하기',{exact:true}).click();
    await pane.getByText('질문 중지',{exact:true}).waitFor();
    await page.evaluate(()=>WorkspaceChatTools.forget(active.id));
    assert.ok(release);
    release();release=null;
    await (await forgotten).finished();
    await page.evaluate(()=>new Promise(requestAnimationFrame));
    assert.equal(await pane.isVisible(),false);
    assert.doesNotMatch(await open.innerText(),/답변 중|답변 완료/);
    await select(b.id);
    assert.equal(await p.inputValue(),'다른 업무');
    // Only synthetic AX data. Confirm on a small viewport and follow the origin link back.
    const child={...a,id:'branch-of-a',title:'정산 기준 검토',sessionId:null,lastRunId:null,connection:null,
      messages:a.messages.map(({role,text})=>({role,text})),state:'idle',
      branch:{scope:'answer',sourceTaskId:a.id,sourceEntryId:entryId,status:'pending'}};
    const accepted=[];
    await page.route('**/api/session/answer-branch',route=>{
      accepted.push(route.request().postDataJSON());rows.push(child);
      return route.fulfill({json:{ok:true,session:child}});
    });
    await select(a.id);
    await label.hover();
    await branch.click();
    await review.waitFor();
    assert.ok(await review.evaluate(n=>n.getBoundingClientRect().top>=0&&n.scrollWidth<=n.clientWidth+1));
    await review.getByText('이 답변에서 분기',{exact:true}).click();
    await page.waitForFunction(id=>active.id===id,child.id);
    assert.deepEqual(accepted,[{id:a.id,entryId,confirmationToken:'test'}]);
    assert.match(await page.locator('#branch-origin-status').innerText(),/첫 요청.*선택한 답변/);
    assert.equal(await p.inputValue(),'');
    await page.locator('#branch-source-open').click();
    await page.waitForFunction(id=>active.id===id,a.id);
    assert.equal(await p.inputValue(),'원래 업무도 진행 중');
    await page.evaluate(()=>document.documentElement.dataset.theme='light');
    await top.click();
    await menu.waitFor();
    assert.ok(await menu.evaluate(n=>n.getBoundingClientRect().top>=0&&n.scrollWidth<=n.clientWidth+1));
    await crop(menu,'top-branch-light');
    await page.keyboard.press('Escape');
    await menu.waitFor({state:'hidden'});
    assert.equal(await p.inputValue(),'원래 업무도 진행 중');
    // The two current-position actions must use distinct endpoints. Switching
    // to either child and back must not move the source's draft.
    const starts=[];
    for(const [label,endpoint] of [['요약으로 시작','continue'],['대화 그대로 시작','branch']]){
      const summary=endpoint==='continue';
      const next={...a,id:'top-'+endpoint,title:label,state:'idle',sessionId:null,lastRunId:null,connection:null,
        messages:summary?[]:child.messages,...(summary
          ? {handoff:{sourceTaskId:a.id,sourceTitle:a.title,summary:'정산 기준 요약'}}
          : {branch:{scope:'latest',sourceTaskId:a.id,status:'pending'}})};
      await page.route('**/api/session/'+endpoint,route=>{
        starts.push([endpoint,route.request().postDataJSON()]);
        rows.push(next);
        return route.fulfill({json:{session:next,ok:true}});
      });
      await top.click();
      await menu.getByRole('button',{name:label,exact:true}).click();
      await page.waitForFunction(id=>active.id===id,next.id);
      await menu.waitFor({state:'hidden'});
      if(summary)assert.match(await page.locator('#handoff-summary').innerText(),/정산 기준 요약/);
      else assert.match(await page.locator('#branch-origin-status').innerText(),/마지막 답변/);
      assert.equal(await p.inputValue(),'');
      await select(a.id);
      assert.equal(await p.inputValue(),'원래 업무도 진행 중');
    }
    assert.deepEqual(starts,[['continue',{id:a.id}],['branch',{id:a.id}]]);
    assert.equal(calls.filter(c=>['/api/session/answer-branch','/api/send','/api/stop'].includes(c.path)).length,0);
    console.log(JSON.stringify({ok:true,context:true,branchPreview:true,branchNavigation:true,topHandoff:true,topBranch:true,side:side.map(d=>d.action),draftSafe:true,nativePassThrough:true}));
  }catch(e){await shot('error');console.error(f.errors);throw e;}
  finally{release?.();await f.finish();}
}
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.WORKSPACE_BROWSER||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
  try{await checkCommandReference(browser);await run(browser);}finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
