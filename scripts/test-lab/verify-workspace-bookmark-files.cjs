/* Run node scripts/test-lab/verify-workspace-bookmark-files.cjs [output] from the repository root.
 * Production UI and synthetic workspaces only.
 * File previews and copies are mocked to exercise asynchronous picker responses.
 * No files are copied or sent to a model.
 */
'use strict';
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const {spawn}=require('node:child_process'), readline=require('node:readline');
const modules=path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules');
const {chromium}=require(process.env.WORKSPACE_PLAYWRIGHT_PATH||(fs.existsSync(modules)?path.join(modules,'playwright'):'playwright'));
const output=path.resolve(process.argv[2]||'build/validation/bookmark-picker-automation');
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
 await delay(450);
 if(await page.evaluate(()=>document.documentElement.dataset.theme)!=='dark')await page.click('#appearance-toggle');
 const sends=[];
 page.on('request',r=>{
    const api=new URL(r.url()).pathname;
    if(api==='/api/send')sends.push(r.postDataJSON());
 });
 const openPicker=async()=>{
   await page.click('#bk-open');await page.click('#bk-choose');
   await page.locator('#bk-picker .bk-row').first().waitFor();
 };
 const source=page.locator('#bk-picker .bk-row').filter({hasText:'예시 정산 차이 검증'});

 const hint=page.locator('.bk-file-count').first();
 const add=page.locator('#bk-add'), inputs=page.locator('.bk-file'),chip=page.locator('#bk-refs .bk-preview');
 const previews=[],copies=[];
 let malformed=false,hold=null;
 const names=['업무현황.html','업무자산.md','비교표.xlsx','참고.csv'];
 const files=names.map((name,i)=>({name,key:(i+1).toString().repeat(32),kind:i<3?'result':'input',auto:i<2,origin:i<2?'link':i===2?'artifact':'input'}));
 const pathFor=key=>'C:/test/attachments/'+ids.report+'/'+key+'/AX-ref-'+('d'.repeat(16))+'.txt';
 await page.route('**/api/bookmark/preview',async route=>{
   const body=route.request().postDataJSON();previews.push(body);
   const selected=body.autoFiles?files.filter(f=>f.auto):files.filter(f=>body.files.includes(f.key));
   await route.fulfill({json:{id:body.id,entryId:body.entryId,title:'예시 정산 차이 검증',revision:'c'.repeat(64),canQuestion:true,canPrevious:true,
     answer:'출고 수량과 반품 실적을 확인했습니다. 자세한 내용은 업무현황과 업무자산을 참고하세요.',
     context:body.context&&body.context!=='none'?'이전 기준':'',files,
     excerpts:selected.map(f=>({name:f.name,key:f.key,truncated:false,text:f.kind==='result'?'RESULT_PREVIEW':'INPUT_EXCERPT',
       ...(f.kind==='result'?{deferred:true,digest:'d'.repeat(64)}:{})}))}});
 });
 await page.route('**/api/bookmark/prepare-files',async route=>{
   const body=route.request().postDataJSON();copies.push(body);
   if(hold)await hold;
   const result=body.selections.flatMap(s=>s.files.map(f=>({id:s.id,entryId:s.entryId,key:f.key,path:pathFor(f.key)})));
   if(malformed)result[0].entryId='other';
   await route.fulfill({json:{copies:result}}).catch(()=>{});
 });
 const pick=async()=>{
   await openPicker();await source.click();await hint.waitFor();
   assert.equal(await inputs.count(),4);
   assert.equal(await page.locator('.bk-file:checked').count(),2);
   assert.equal(await page.locator('.bk-details[open]').count(),0);
   assert.equal(await page.locator('.bk-context').inputValue(),'none');
   assert.equal(await hint.innerText(),'2/4개 선택');
 };
 const wait=()=>page.waitForFunction(()=>!document.getElementById('bk-add').disabled);
 await pick();
 assert.equal(previews[0].autoFiles,true);assert.equal(copies.length,0);
 const capture=async name=>{
   await delay(350);await page.mouse.move(3,3);
   await page.locator('#bk-picker').screenshot({path:path.join(output,name+'.png'),scale:'css',animations:'disabled'});
   assert(await page.locator('#bk-picker').evaluate(n=>n.clientWidth>=n.scrollWidth-1));
 };
 await capture('automatic');
 await page.setViewportSize({width:480,height:690});await capture('narrow');
 await page.setViewportSize({width:1450,height:925});
 await inputs.nth(2).check();await wait();
 assert(await inputs.nth(3).isDisabled());
 await inputs.nth(2).uncheck();await wait();
 await inputs.nth(1).uncheck();await wait();
 await inputs.nth(3).check();await wait();
 await page.selectOption('select.bk-context','question');await wait();
 assert.equal(previews.at(-1).context,'question');assert(!previews.at(-1).autoFiles);
 assert.deepEqual(previews.at(-1).files,[files[0].key,files[3].key]);
 await page.click('.bk-details:visible summary');
 await page.locator('.bk-preview-text').filter({hasText:'RESULT_PREVIEW'}).first().waitFor();
 assert((await page.locator('.bk-content:visible').innerText()).includes('앞부분 미리보기'));
 assert.equal(copies.length,0);
 malformed=true;await add.click();await page.locator('#bk-error:not(:empty)').waitFor();
 assert.equal(await chip.count(),0);assert.equal(await page.locator('.bk-file:checked').count(),2);
 malformed=false;await add.click();await chip.waitFor();
 assert.equal(copies.length,2);
 assert.equal(copies[1].targetId,ids.report);
 assert.deepEqual(copies[1].selections[0].files,[{key:files[0].key,digest:'d'.repeat(64)}]);
 const prompt=await page.evaluate(()=>composerText());
 for(const token of ['INPUT_EXCERPT','이전 기준','업무현황.html',pathFor(files[0].key)])assert(prompt.includes(token));
 for(const token of ['RESULT_PREVIEW','업무자산.md',pathFor(files[1].key),'d'.repeat(64),'"digest"','"key"'])assert(!prompt.includes(token));
 await chip.click();await page.locator('.bk-copy').filter({hasText:'RESULT_PREVIEW'}).waitFor();
 assert((await chip.innerText()).includes('파일 2개'));
 assert((await page.locator('.bk-copy').innerText()).includes('앞부분 미리보기'));
 await page.fill('#prompt','테스트 질문');
 const saved=await page.evaluate(()=>composerText());
 await page.locator('#prompt').press('Control+s');await chip.waitFor({state:'hidden'});
 await page.locator('#prompt').press('Control+s');await chip.waitFor();
 assert.equal(await page.evaluate(()=>composerText()),saved);
 await openPicker();await page.click('.bk-details:visible summary');
 await page.waitForFunction(()=>!!document.querySelector('.bk-controls .bk-file'));
 assert(!previews.at(-1).autoFiles);
 await page.selectOption('select.bk-context','none');await wait();await add.click();
 await page.locator('#bk-picker').waitFor({state:'hidden'});
 assert.equal(copies.length,2);
 await page.click('#bk-refs .bk-delete');
 const roundTrip=await page.evaluate(text=>{
   const host=document.createElement('div');
   const ok=WorkspaceBookmarkReferences.renderSent(host,text,{});
   const question=WorkspaceBookmarkReferences.restore(text);
   host.querySelector('.bk-preview').click();
   return {ok,question,same:WorkspaceBookmarkReferences.compose(question)===text,
     names:host.textContent.includes('업무현황.html') && host.textContent.includes('파일 2개'),
     hidden:!host.textContent.includes('C:/test/')};
 },saved);
 assert.deepEqual(roundTrip,{ok:true,question:'테스트 질문',same:true,names:true,hidden:true});
 const malformedDraft=await page.evaluate(()=>{
   const bk=WorkspaceBookmarkReferences,draft=bk.compose('검사',true),marker='〔AX 책갈피 초안〕\n';
   const snapshot=JSON.parse(draft.split(marker)[1]);
   const file=snapshot.refs[0].excerpts.find(item=>item.deferred),path=file.path;
   const variations=[path.replace('AX-ref-','AX-ref-F'),path.replace('test/','../'),
     path.replace('.txt','.md'),path+'\n',path.replace(active.id,'other'),
     path.replace('C:/','./'),path.replace('attachments/',''),path.replace('test/','test//')];
   return variations.every(bad=>{
     file.path=bad;
     const text='검사\n\n'+marker+JSON.stringify(snapshot);
     let failed=false;
     try{bk.recovered(text)}catch{failed=true}
     return failed && bk.restore(text)===text && bk.compose('검사')==='검사';
   });
 });
 assert(malformedDraft);
 await pick();
 let release;hold=new Promise(resolve=>release=resolve);
 await add.click();await page.locator('#bk-add:disabled').waitFor();
 await page.click('#bk-cancel');await page.locator('#bk-picker').waitFor({state:'hidden'});
 await pick();release();await delay(150);assert.equal(await chip.count(),0);
 await inputs.nth(0).uncheck();await wait();await inputs.nth(1).uncheck();await wait();
 await add.click();await chip.waitFor();
 assert.equal(copies.length,3);assert(!(await page.evaluate(()=>composerText())).includes('관련파일'));
 await page.click('#bk-refs .bk-delete');
 const cdp=await page.context().newCDPSession(page);
 const samples=[];
 for(let cycle=1;cycle<=15;cycle++){
   await pick();await add.click();await chip.click();
   await page.locator('.bk-copy').filter({hasText:'RESULT_PREVIEW'}).waitFor();
   await page.click('#bk-refs .bk-delete');
   assert.equal(await page.locator('#bk-options .bk-row, #bk-refs .bk-ref').count(),0);
   if(cycle===5||cycle===15){
     await delay(700);
     await cdp.send('HeapProfiler.collectGarbage');await cdp.send('HeapProfiler.collectGarbage');
     const {usedSize}=await cdp.send('Runtime.getHeapUsage');
     const dom=await cdp.send('Memory.getDOMCounters');
     samples.push({cycle,usedSize,...dom});
   }
 }
 console.log('UI heap with mocked file responses',samples);
 fs.writeFileSync(path.join(output,'file-ui-memory.json'),JSON.stringify(samples,null,2));
 assert(samples[1].usedSize-samples[0].usedSize<3*1024*1024);
 assert(samples[1].jsEventListeners-samples[0].jsEventListeners<25);
 assert.equal(sends.length,0);assert.deepEqual(errors,[]);
 console.log('PASS automatic selection, manual override, retry after mismatch, stash, unchanged snapshots, receipt round-trip, late response after cancel, answer only');
 } finally{await browser?.close();server.stdin.end('stop\n')}
})().catch(e=>{console.error(e.stack);process.exitCode=1})
