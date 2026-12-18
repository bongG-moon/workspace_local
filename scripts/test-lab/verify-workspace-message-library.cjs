/* Exercise the production loopback server and AX frontend with synthetic history.
 * node scripts/test-lab/verify-workspace-message-library.cjs [--memory [--source <baseline>]] [--output <dir>]
 * Uses an isolated profile and the app's built-in demonstration driver.
 */
'use strict';
const fs=require('node:fs'), path=require('node:path'), os=require('node:os'), assert=require('node:assert/strict');
const {spawn}=require('node:child_process'), {once}=require('node:events'), readline=require('node:readline');
const modules=path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules');
if(fs.existsSync(modules)){process.env.NODE_PATH=[process.env.NODE_PATH,modules].filter(Boolean).join(path.delimiter);require('node:module').Module._initPaths();}
const {chromium}=require(process.env.WORKSPACE_PLAYWRIGHT_PATH||'playwright');
const repo=path.resolve(__dirname,'../..'), args=process.argv.slice(2);
const option=(name,fallback)=>args.includes(name)?args[args.indexOf(name)+1]:fallback;
const output=path.resolve(option('--output',path.join(repo,'build/validation/conversation-053/ui')));
const memory=args.includes('--memory'), source=path.resolve(option('--source',repo)), baseline=source!==repo;
fs.mkdirSync(output,{recursive:true});
const checks=[],errors=[],counts={},samples=[];
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function run(){
 const child=spawn(process.env.PYTHON||'python',['-X','utf8','-B',path.join(__dirname,'serve-message-library-fixture.py'),'--source',source],
  {cwd:repo,windowsHide:true,stdio:['pipe','pipe','inherit']});
 const lines=readline.createInterface({input:child.stdout})[Symbol.asyncIterator]();
 const read=async()=>{const line=await lines.next();if(line.done)throw Error('fixture did not start');return JSON.parse(line.value)};
 let browser,context,page,ids,cdp;
 const save=(name,data)=>fs.writeFileSync(path.join(output,name+'.json'),JSON.stringify(data,null,2));
 const shot=async(name,selector=null)=>{await delay(120);await (typeof selector==="string"?page.locator(selector):selector||page).screenshot({path:path.join(output,name+'.png'),animations:'disabled'})};
 const start=async()=>{
  const runtime=await read();ids=runtime.ids;
  context=await browser.newContext({viewport:{width:1440,height:906},deviceScaleFactor:1});
  page=await context.newPage();page.setDefaultTimeout(6500);
  page.on('pageerror',e=>errors.push(e.message));
  page.on('response',r=>{if(r.status()>=400)errors.push(new URL(r.url()).pathname+' '+r.status())});
  page.on('request',r=>{const p=new URL(r.url()).pathname;counts[p]=(counts[p]||0)+1});
  await page.goto(runtime.url);
  await page.waitForFunction(()=>globalThis.WorkspaceStartupHealth?.snapshot().missing.length===0 && sessions.length===5);
  await page.evaluate(()=>document.fonts.ready);
  cdp=await context.newCDPSession(page);
 };
 const ready=async key=>page.waitForFunction(id=>active?.id===id&&!pendingSelection,ids[key]);
 const choose=async key=>{await page.locator('#sessions [data-session-id="'+ids[key]+'"] .session-title-button').click();await ready(key)};
 const measure=async name=>{
  await delay(330);await cdp.send('HeapProfiler.collectGarbage');
  const {usedSize}=await cdp.send('Runtime.getHeapUsage'), dom=await cdp.send('Memory.getDOMCounters');
  child.stdin.write('memory\n');const data={name,heapBytes:usedSize,...dom,connected:await page.evaluate(()=>document.getElementsByTagName('*').length),...await read()};samples.push(data);console.log(JSON.stringify(data));
 };
 const sidebar='#session-search',hit='.message-search-hit',mark='.answer-bookmark',dialog='#tasks-dialog';
 const results=async()=>page.waitForFunction(()=>document.querySelector('#tasks-dialog').open &&
    document.querySelector('#message-search-list').getAttribute('aria-busy')==='false' && !!document.querySelector('.message-search-hit'));
 const close=async()=>{await page.click('#tasks-close');await page.waitForFunction(()=>!document.querySelector('#tasks-dialog').open);await delay(30)};
 const search=async q=>{await page.fill(sidebar,q);await page.press(sidebar,'Enter');await results()};
 const toggle=async (button,value)=>{await button.locator('xpath=../..').hover();const [response]=await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname==='/api/bookmark'),button.click()]);
  assert.equal((await (await response).json()).bookmarked,value);assert.equal(await button.getAttribute('aria-pressed'),String(value))};
 try {
  browser=await chromium.launch({headless:true,...(process.env.WORKSPACE_BROWSER?{executablePath:process.env.WORKSPACE_BROWSER}:{channel:'msedge'})});
  await start();
  if(memory){
    // Same navigation, mount and close workload on the pre-change and current builds.
    const repeat=async n=>{for(let i=0;i<n;i++){await page.evaluate(async ([first,second])=>{
       if(!await selectSession(first)||!await selectSession(second))throw Error('navigation interrupted');
    },[ids.tasks,ids.large]);}};
    await repeat(3);await measure('warm');
    for(let i=1;i<=3;i++){await repeat(5);await measure('switch'+(i*10));}
    assert.equal(counts['/api/message-search']||0,0);assert.equal(counts['/api/bookmarks']||0,0);
    if(!baseline){
      const button=page.locator(mark).last();
      for(let i=1;i<=30;i++){
        await search('검사 수치');assert.equal(await page.locator(hit).count(),20);
        await close();await page.fill(sidebar,'');
        await toggle(button,true);await toggle(button,false);
        if(!(i%10))await measure('interact'+i);
      }
      assert.equal(counts['/api/message-search'],30);assert.equal(counts['/api/bookmark'],60);
      assert.equal(await page.locator(hit).count(),0);
      await page.evaluate(()=>{const input=document.getElementById('session-search');input.value='검사 수치';input.dispatchEvent(new Event('input'));});
      for(let block=1;block<=3;block++){
        await page.evaluate(async()=>{
          const waitFor=async predicate=>{const until=performance.now()+5000;while(!predicate()){
            if(performance.now()>=until)throw Error('UI did not settle');
            await new Promise(resolve=>setTimeout(resolve,12));
          }};
          const button=document.querySelector('#conversation .answer-bookmark');
          for(let i=0;i<50;i++){
            document.getElementById('message-search-open').click();
            await waitFor(()=>document.querySelectorAll('.message-search-hit').length===20);
            document.getElementById('tasks-close').click();
            await waitFor(()=>document.querySelectorAll('.message-search-hit').length===0);
            button.click();
            await waitFor(()=>button.getAttribute('aria-pressed')==='true');
            button.click();
            await waitFor(()=>button.getAttribute('aria-pressed')==='false');
          }
        });
        await measure('fixed-query'+(block*50));
      }
      assert.equal(counts['/api/message-search'],180);assert.equal(counts['/api/bookmark'],360);

    }
    assert.deepEqual(errors,[]);save(baseline?'memory-before':'memory-after',{samples,errors,counts});return;
  }
  await choose('notes');
  await page.fill('#prompt','수요일에 원본 자료 확인하기');
  await page.fill(sidebar,'설비');
  await page.screenshot({path:path.join(output,'01-typing.png'),clip:{x:0,y:0,width:264,height:370},animations:'disabled'});
  await page.fill(sidebar,'설비 점검');
  await page.locator('#message-search-open').waitFor();
  await page.dispatchEvent(sidebar,'compositionstart');
  await page.press(sidebar,'Enter');
  await page.dispatchEvent(sidebar,'compositionend');
  await delay(230);
  assert.equal(await page.locator(dialog).isVisible(),false);
  assert.equal(counts['/api/message-search']||0,0);
  checks.push('Typing and Enter during IME composition only filter the sidebar');
  await shot('01-filter','#sidebar-panel');
  await page.press(sidebar,'Enter');await results();
  assert.equal(await page.locator(hit).count(),3);
  assert.equal(counts['/api/message-search'],1);
  assert.equal(await page.locator(hit).filter({hasText:'일반 대화용'}).count(),0);
  checks.push('Explicit content search finds only stored work questions and answers');
  await shot('02-search',dialog);
  const answer=page.locator(hit).filter({hasText:'2라인은 수요일'});
  await answer.click();await ready('tasks');
  const selected=page.locator('.message-search-target');
  await selected.waitFor();
  assert.match(await selected.innerText(),/2라인은 수요일/);
  const first=page.locator('#conversation .assistant').first(), button=first.locator(mark);
  await shot('03-answer');
  await page.fill(sidebar,'');
  await first.hover();await toggle(button,true);
  await page.mouse.move(10,10);await delay(1500);
  await shot('04-saved',first);
  checks.push('A different task opens at the exact answer and only that answer is bookmarked');
  await choose('notes');
  assert.equal(await page.inputValue('#prompt'),'수요일에 원본 자료 확인하기');
  checks.push('Original draft survives jumping to a result in another task');
  await page.click(sidebar);await page.click('#message-search-all');
  const taskList=page.locator('#all-sessions');
  await taskList.locator('.all-session[aria-current="page"]').waitFor();
  await shot('05-tasks',dialog);
  // The shared tooltip temporarily clears a hovered row's native title.
  // Keep the pointer off the list while checking the full path in each title.
  await page.mouse.move(0,0);
  for(const viewport of [{width:390,height:410},{width:1440,height:906}]){
    await page.setViewportSize(viewport);
    const layout=await taskList.evaluate(list=>{
      const rows=[...list.querySelectorAll('.all-session')];
      const top=()=>document.getElementById('task-search').getBoundingClientRect().top;
      const start=top();list.scrollTop=list.scrollHeight;
      return {count:rows.length,compact:rows.every(row=>row.offsetHeight<=66 &&
        row.scrollWidth<=row.clientWidth && row.title.includes(row.querySelector('.all-session-path').textContent)),
        scrolled:list.scrollTop>0,fixed:top()===start,overflow:list.scrollWidth>list.clientWidth};
    });
    assert.deepEqual(layout,{count:4,compact:true,scrolled:viewport.width===390,fixed:true,overflow:false});
  }
  checks.push('Task rows stay compact and search stays visible while the list scrolls');
  await page.click('#message-scope-bookmarks');await results();
  assert.equal(await page.locator(hit).count(),1);
  await shot('05-bookmarks',dialog);
  await page.locator(hit).first().click();await ready('tasks');
  await selected.waitFor();assert.equal(await button.getAttribute('aria-pressed'),'true');
  await page.fill('#prompt','이전 답변 관련 메모');
  await search('표로 정리');
  await page.locator(hit).first().click();
  await page.locator('.user.message-search-target').waitFor();
  assert.equal(await page.inputValue('#prompt'),'이전 답변 관련 메모');
  checks.push('Bookmark list and same-task question jump retain the current edit');
  await page.fill(sidebar,'');
  for(const marked of [false,true]){
    let release;
    const gate=new Promise(resolve=>{release=resolve});
    const saving=page.waitForRequest(request=>request.url().endsWith('/api/bookmark'));
    await page.route('**/api/bookmark',async route=>{await gate;await route.continue()},{times:1});
    try{
      await first.hover();await button.click();await saving;
      await page.click(sidebar);await page.click('#message-search-all');await page.click('#message-scope-bookmarks');
      await page.waitForFunction(()=>document.querySelector('#message-search-list').getAttribute('aria-busy')==='false');
      assert.equal(await page.locator(hit).count(),marked?0:1);
    }finally{release()}
    await page.waitForFunction(marked=>document.querySelector('#message-search-list').getAttribute('aria-busy')==='false' &&
      document.querySelectorAll('.message-search-hit').length===(marked?1:0),marked);
    assert.equal(await button.getAttribute('aria-pressed'),String(marked));
    await close();
  }
  checks.push('Opening bookmarks during a slow transcript save reflects both removal and addition without reopening');
  await choose('report');
  await page.locator('#background-jump').waitFor();
  await page.fill('#prompt','발표 자료 초안도 정리해 줘.');
  await shot('06-background');
  const b=await page.locator('#background-jump').boundingBox();
  await page.screenshot({path:path.join(output,'06-button.png'),clip:{x:Math.round(b.x+b.width/2-390),y:Math.round(b.y-36),width:780,height:197},animations:'disabled'});
  assert.match(await page.textContent('#background-jump'),/보고서 분석 완료/);
  assert.equal(counts['/api/session/background-read']||0,0);
  const receipt=page.waitForResponse(r=>r.url().endsWith('/api/session/background-read'));
  await page.click('#background-jump');
  assert.equal((await receipt).status(),200);
  await page.locator('#background-jump').waitFor({state:'hidden'});
  assert.equal(await page.inputValue('#prompt'),'발표 자료 초안도 정리해 줘.');
  await shot('07-arrived');
  assert.equal(counts['/api/session/background-read'],1);
  checks.push('Off-screen receipt scrolls to its original card and marks it read only once when visible');
  await page.click('#latest-response');
  await context.close();child.stdin.write('restart\n');
  await start();
  await page.click(sidebar);await page.click('#message-search-all');
  await page.click('#message-scope-bookmarks');await results();
  assert.equal(await page.locator(hit).count(),1);
  await page.locator(hit).click();await ready('tasks');await page.locator('.assistant.message-search-target').waitFor();
  const saved=page.locator('.answer-bookmark[aria-pressed="true"]');
  assert.equal(await saved.count(),1);
  await page.click('#appearance-toggle');
  await page.waitForFunction(()=>document.documentElement.dataset.theme==='dark');
  await search('설비 점검');
  await shot('08-search-dark',dialog);
  await page.click('#message-scope-bookmarks');await results();await shot('09-bookmarks-dark',dialog);
  await page.click('.remove-message-bookmark');await page.locator(hit).waitFor({state:'detached'});
  assert.equal(await saved.count(),0);await close();
  checks.push('Fresh server and browser restore the mark. Removing it in dark mode updates the answer');
  await search('검사 수치');
  assert.equal(await page.locator(hit).count(),20);
  const last=await page.locator(hit).first().textContent();
  for(const i of [53,33]){await page.click('#message-search-next');await page.locator(hit).first().filter({hasText:'검사 수치 확인 '+i+' /'}).waitFor()}
  await page.click('#message-search-prev');await page.locator(hit).first().filter({hasText:'검사 수치 확인 53 /'}).waitFor();
  await page.click('#message-search-prev');await page.locator(hit).first().filter({hasText:'검사 수치 확인 73 /'}).waitFor();
  assert.equal(await page.locator(hit).first().textContent(),last);
  await close();
  checks.push('20 results per page, forward and backward navigation over three pages');
  await page.fill(sidebar,'');await page.click('#mode-chat');
  await page.fill(sidebar,'설비 점검');await page.click('#message-search-open');await results();
  assert.equal(await page.locator(hit).count(),1);
  await page.locator(hit).first().click();await ready('chat');
  await page.locator('.user.message-search-target').waitFor();
  await page.fill(sidebar,'');await page.fill('#prompt','요약 자료 요청');
  await page.click('#send');
  const live=page.locator('#conversation .message.assistant').filter({hasText:'일반 대화 화면 체험입니다'}).locator(mark);
  await live.waitFor();await toggle(live,true);
  assert.equal(await page.locator('#conversation .message.user[data-entry-id]').count(),2);
  await page.click(sidebar);await page.click('#message-search-all');
  await page.locator('#all-sessions .all-session').first().waitFor();
  assert.equal(await page.locator('#all-sessions .all-session-path').count(),0);
  await page.click('#message-scope-bookmarks');
  await results();assert.equal(await page.locator(hit).count(),1);
  await page.locator(hit).first().click();await page.locator('.assistant.message-search-target').waitFor();
  await toggle(live,false);
  checks.push('Chat is isolated. Newly submitted question and live reply have stable IDs');
  assert.deepEqual(errors,[]);save('verification',{checks,errors,counts});console.log(checks);
 } catch(e){
   console.error('Errors',errors,await page?.evaluate(()=>({status:document.querySelector('#message-search-status')?.textContent,
    toast:document.querySelector('#toast')?.textContent,health:globalThis.WorkspaceStartupHealth?.snapshot().missing})).catch(()=>null));
   if(page&&!page.isClosed())await shot('last-error').catch(()=>{});throw e;
 } finally {
   await browser?.close();child.stdin.end('stop\n');if(child.exitCode===null)await once(child,'exit');
 }
}
run().catch(e=>{console.error(e);process.exitCode=1});
