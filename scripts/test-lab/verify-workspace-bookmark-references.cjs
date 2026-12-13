/* Run from the repository root with node scripts/test-lab/verify-workspace-bookmark-references.cjs [output].
 * Production AX frontend, loopback API and history, synthetic workspaces only.
 * The demo driver never invokes a model. The recorded request is suitable for
 * a separate, explicit model test. No personal sessions or files are used.
 */
'use strict';
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const {spawn}=require('node:child_process'), readline=require('node:readline');
const modules=path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules');
const {chromium}=require(process.env.WORKSPACE_PLAYWRIGHT_PATH||(fs.existsSync(modules)?path.join(modules,'playwright'):'playwright'));
const output=path.resolve(process.argv[2]||'build/bookmark-reference-check');
fs.mkdirSync(output,{recursive:true});
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
(async()=>{
 const server=spawn(process.env.PYTHON||'python',['-X','utf8','-B','scripts/test-lab/serve-message-library-fixture.py','--references'],{cwd:process.cwd(),windowsHide:true,stdio:['pipe','pipe','inherit']});
 const lines=readline.createInterface({input:server.stdout})[Symbol.asyncIterator]();
 const read=async()=>{const line=await lines.next();if(line.done)throw Error('fixture exited');return JSON.parse(line.value)};
 let browser;
 try{
 const {url,ids}=await read(),errors=[];
 browser=await chromium.launch({headless:true,channel:'msedge'});
 const page=await browser.newPage({viewport:{width:1450,height:925},deviceScaleFactor:1.55});
 page.on('pageerror',e=>{errors.push(e.message);console.log(e.message)});page.setDefaultTimeout(10000);
 await page.goto(url);
 await page.waitForFunction(()=>globalThis.WorkspaceStartupHealth?.snapshot().missing.length===0 && sessions.length===5,null,{timeout:22000});
 await page.evaluate(()=>document.fonts.ready);
 await page.locator('#sessions [data-session-id="'+ids.report+'"] .session-title-button').click();
 await page.waitForFunction(id=>active?.id===id&&!pendingSelection,ids.report);
 const box=sel=>page.locator(sel).boundingBox();
 const shot=async (name,x,y,w,h,scale='device')=>{
   await delay(160);
   await page.screenshot({path:path.join(output,name+'.png'),clip:{x,y,width:w,height:h},scale,animations:'disabled'});
 };
 const composer=async (name,top=70)=>{let b=await box('#composer');await shot(name,b.x-19,b.y-top,b.width+38,b.height+top+12)};
 const picker=async (name)=>{await delay(365);let b=await box('#bk-picker');await shot(name,b.x-22,b.y-22,b.width+44,b.height+44)};
 await delay(450);
 if(await page.evaluate(()=>document.documentElement.dataset.theme)!=='dark')await page.click('#appearance-toggle');
 const bookmarkRequests=[], sends=[];
 page.on('request',r=>{
    const api=new URL(r.url()).pathname;
    if(api.startsWith('/api/bookmark'))bookmarkRequests.push(api);
    if(api==='/api/send')sends.push(r.postDataJSON());
 });
 const openPicker=async()=>{
   await page.click('#bk-open');await page.click('#bk-choose');
   await page.locator('#bk-picker .bk-row').first().waitFor();
 };
 const source=page.locator('#bk-picker .bk-row').filter({hasText:'예시 정산 차이 검증'});
 await page.click('#bk-open');await page.hover('#bk-choose');await composer('menu',52);
 await page.click('#bk-choose');await source.waitFor();
 assert.equal(await page.locator('#bk-picker .bk-row').count(),4);
 await page.fill('#bk-find input','정산 차이 검증');assert.equal(await page.locator('#bk-picker .bk-row:visible').count(),1);
 await page.fill('#bk-find input','');await source.click();
 await page.locator('.bk-details:visible summary').first().waitFor();await page.mouse.move(4,4);
 await picker('picker');
 await page.click('.bk-details:visible summary');
 await page.selectOption('select.bk-context:visible','previous');
 await page.locator('.bk-preview-text').filter({hasText:'KX-83'}).waitFor();
 const file=page.locator('label').filter({hasText:'마감 기준표.csv'}).locator('input.bk-file');
 await file.check();await page.locator('.bk-preview-text').filter({hasText:'VP-3928'}).waitFor();
 await page.mouse.move(4,4);await picker('options');
 await page.click('#bk-add');
 const question='출고 1,250개, 반품 확정 30개, 정산 완료 1,210개야. 참고 답변 기준 미정산 수량에서 국내 추가 보류를 빼고, 몇 묶음이 남는지 계산해 줘. 기준 창고, 검산 코드, 승인 코드도 적어 줘.';
 await page.fill('#prompt',question);
 await page.mouse.move(4,4);await composer('attached',48);
 await page.click('#bk-refs .bk-preview');await page.mouse.move(4,4);await composer('expanded',36);
 const prompt=await page.evaluate(()=>composerText());
 for(const token of ['KX-83','AXR-5716','VP-3928','7개 묶음'])assert.ok(prompt.includes(token));
 for(const token of ['EXCLUDED','검토 메모',ids.settle,'entryId','\\Users\\','〔AX 책갈피 초안〕'])assert.ok(!prompt.includes(token));
 fs.writeFileSync(path.join(output,'request.txt'),prompt);
 console.log('PASS selection/excerpts',prompt.length,'characters');

 const chip=page.locator('#bk-refs .bk-preview');
 const switchTo=async id=>{
   await page.locator('#sessions [data-session-id="'+id+'"] .session-title-button').click();
   await page.waitForFunction(id=>active?.id===id && !pendingSelection,id);
 };
 // Stash, task switch and persisted reload must keep references local to the target.
 await page.locator('#prompt').press('Control+s');await chip.waitFor({state:'hidden'});
 await page.locator('#prompt').press('Control+s');await chip.waitFor();
 assert.equal(await page.evaluate(()=>composerText()),prompt);
 await switchTo(ids.month);assert.equal(await chip.count(),0);
 await page.fill('#prompt','다른 업무 초안');
 await switchTo(ids.report);await chip.waitFor();
 assert.equal(await page.evaluate(()=>composerText()),prompt);
 await delay(1300);
 await page.reload();await page.waitForFunction(()=>!!active&&!pendingSelection&&WorkspaceDraftPersistence.isReady(),null,{timeout:15000});
 if(await page.evaluate(()=>active.id)!==ids.report)await switchTo(ids.report);
 await chip.waitFor();assert.equal(await page.evaluate(()=>composerText()),prompt);
 await openPicker();await source.click();await page.click('#bk-cancel');
 assert.equal(await page.evaluate(()=>composerText()),prompt);
 await page.fill('#prompt','/compact');await page.click('#send');await delay(300);assert.equal(sends.length,0);
 await page.fill('#prompt','x'.repeat(31900));await page.click('#send');await delay(300);assert.equal(sends.length,0);
 await page.fill('#prompt',question);await page.click('#send');
 await page.locator('.message.user .bk-sent .bk-preview').first().waitFor();
 await chip.waitFor({state:'hidden'});
 assert.equal(sends.length,1);assert.equal(sends[0].id,ids.report);
 assert.equal(sends[0].text,prompt);assert.deepEqual(sends[0].attachments,[]);
 await page.locator('.bk-sent .bk-preview').first().click();
 await page.locator('.bk-sent .bk-copy').filter({hasText:'VP-3928'}).first().waitFor();
 await page.locator('.bk-sent .bk-preview').first().click();
 await page.waitForFunction(()=>!sending && active.state==="question");
 await page.evaluate(()=>api('/api/stop',{id:active.id}));
 await page.waitForFunction(()=>!busyStates.has(active.state));
 await switchTo(ids.month);assert.equal(await page.inputValue('#prompt'),'다른 업무 초안');
 await switchTo(ids.report);assert.equal(await page.inputValue('#prompt'),'');
 console.log('PASS stash/switch/reload, slash and oversized guards, real demo POST and receipt');
 await page.locator('#prompt').press('Control+r');
 await page.locator('#input-history-results .input-history-row').filter({hasText:'코드도 적어 줘'}).first().click();
 await chip.waitFor();
 assert.equal(await page.inputValue('#prompt'),question);
 assert.equal(await page.evaluate(()=>composerText()),prompt);
 await page.click('#bk-refs .bk-delete');
 await page.fill('#prompt','');
 const beforeTyping=bookmarkRequests.length;
 await page.locator('#prompt').pressSequentially('Sample question');await delay(800);
 assert.equal(bookmarkRequests.length,beforeTyping);
 await openPicker();await source.click();await page.locator('.bk-details:visible summary').first().waitFor();
 await page.click('#bk-add');await chip.waitFor();
 const minimal=await page.evaluate(()=>composerText());
 assert(minimal.includes('AXR-5716') && !minimal.includes('KX-83') && !minimal.includes('VP-3928') && !minimal.includes('7개 묶음'));
 await page.click('#bk-refs .bk-delete');assert.equal(await page.inputValue('#prompt'),'Sample question');
 // Reopening a draft can edit several sources. Cancel must keep the original.
 await page.click('#appearance-toggle');
 await openPicker();await source.click();
 const another=page.locator('.bk-row').filter({hasText:'반품 내역 대조'});
 await another.click();await page.click('#bk-add');
 assert.equal(await chip.count(),2);
 await openPicker();await page.click('#bk-selected');
 assert.equal(await page.locator('#bk-options .bk-row').count(),2);
 await source.click();await page.click('#bk-add');
 assert.equal(await chip.count(),1);assert(!(await page.evaluate(()=>composerText())).includes('AXR-5716'));
 await page.click('#bk-refs .bk-delete');
 await page.click('#appearance-toggle');
 const cdp=await page.context().newCDPSession(page);
 const samples=[];
 async function measure(rounds){
   await delay(650);
   server.stdin.write('memory\n');
   const backend=await read();
   await cdp.send('HeapProfiler.collectGarbage');
   await cdp.send('HeapProfiler.collectGarbage');
   const {usedSize}=await cdp.send('Runtime.getHeapUsage');
   const dom=await cdp.send('Memory.getDOMCounters');
   const data={rounds,...backend,usedSize,...dom};
   samples.push(data);console.log(data);
 }
 await measure(0);
 for(let i=1;i<=25;i++){
   await openPicker();await source.click();
   await page.click('.bk-details:visible summary');
   await file.check();await page.locator('.bk-preview-text').filter({hasText:'VP-3928'}).waitFor();
   if(i%2){
     await page.click('#bk-add');await chip.click();await page.click('#bk-refs .bk-delete');
   }else{await page.click('#bk-cancel');}
   await page.locator('#bk-picker').waitFor({state:'hidden'});
   assert.equal(await page.locator('#bk-options .bk-row, #bk-refs .bk-ref').count(),0);
   if([5,15,25].includes(i))await measure(i);
 }
 assert.equal(sends.length,1);assert.deepEqual(errors,[]);
 const warm=samples[1],end=samples.at(-1);
 assert.equal(end.activeBodies,warm.activeBodies);
 assert(end.usedSize-warm.usedSize<3*1024*1024);assert(end.jsEventListeners-warm.jsEventListeners<25);
 fs.writeFileSync(path.join(output,'memory.json'),JSON.stringify({samples,bookmarkRequests:bookmarkRequests.length,errors},null,2));
 console.log('PASS 25 rounds of real previews; no extra requests during typing');
 } finally{await browser?.close();server.stdin.end('stop\n')}
})().catch(e=>{console.error(e.stack);process.exitCode=1})
