/* Real shipped UI with synthetic activity records. No CLI or user data.
 * NODE_PATH=<playwright node_modules> node this-file --output <evidence-dir>
 * deviceScaleFactor is a Chromium rendering check, not a native Windows DPI test.
 */
'use strict';
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const output=process.argv.includes('--output')?path.resolve(process.argv[process.argv.indexOf('--output')+1]):null;
if(output)fs.mkdirSync(output,{recursive:true});
const measurements=[],checks=[];
async function settle(page){await page.evaluate(async()=>{await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));await Promise.all(document.getAnimations().filter(a=>a.effect?.getComputedTiming().iterations!==Infinity).map(a=>a.finished.catch(()=>{})));});}
async function prepare(page){
 await page.locator('#sessions [data-session-id="outside"] .session').click();
 await page.waitForFunction(()=>active?.id==='outside');
 await page.evaluate(()=>{
  document.getElementById('conversation').replaceChildren();active.state='running';active.lastRunId='density-audit';
  WorkspaceExecutionView.reset(active.id);WorkspaceToolActivity.reset(active.id);
  for(const [id,state]of [['done','completed'],['pending','requested']])WorkspaceExecutionView.render({id,runId:'density-audit',state,tool:'PowerShell',description:'현재 폴더의 파일 목록 조회',command:'Get-ChildItem -LiteralPath C:/fixture',output:'synthetic output'});
  for(const [id,state,target]of [['read','completed','생산보고서.html'],['run','running','Get-ChildItem -LiteralPath C:/fixture'],['empty','completed','']])WorkspaceToolActivity.render({id,runId:'density-audit',state,tool:id==='read'?'Read':'PowerShell',action:id==='read'?'자료 읽기':'명령 실행',target});
  WorkspaceProgressView.reset(active.id,{count:81,lastSeq:81,available:true},'density-audit');
  document.getElementById('work-area').scrollTop=0;
 });
 await page.waitForFunction(()=>getComputedStyle(document.getElementById('task-view')).opacity==='1');
}
async function geometry(page){return page.evaluate(()=>{
 const boxes=selector=>[...document.querySelectorAll(selector)].map(n=>{const r=n.getBoundingClientRect(),s=getComputedStyle(n);return {width:r.width,height:r.height,lineHeight:s.lineHeight,padding:s.padding,color:s.color,background:s.backgroundColor,border:s.borderColor};});
 const markers=[...document.querySelectorAll('.tool-activity-marker,.execution-marker,.tool-activity-symbol,.progress-symbol')].map(n=>{
  const r=n.getBoundingClientRect(),icon=n.querySelector('svg'),i=icon.getBoundingClientRect();
  return {kind:n.className,width:r.width,height:r.height,icon:[i.width,i.height],centerOffset:[i.x+i.width/2-r.x-r.width/2,i.y+i.height/2-r.y-r.height/2],href:icon.querySelector('use').getAttribute('href')};
 });
 const brand=document.querySelector('.sidebar .brand-mark'),b=brand.getBoundingClientRect(),star=brand.querySelector('svg').getBoundingClientRect(),s=getComputedStyle(brand),toggle=getComputedStyle(document.getElementById('appearance-toggle'));
 return {rows:boxes('.tool-activity-row'),action:boxes('.tool-activity-action'),target:boxes('.tool-activity-target:not([hidden])'),execution:boxes('.execution-summary'),progress:boxes('.progress-summary'),markers,
  brand:{width:b.width,height:b.height,star:[star.width,star.height],shadow:s.boxShadow,image:s.backgroundImage,surface:s.backgroundColor,border:s.borderColor,color:s.color,headerSurface:toggle.backgroundColor,headerBorder:toggle.borderColor,headerColor:toggle.color},
  overflow:document.documentElement.scrollWidth>innerWidth};
});}
async function interactions(page){
 const summary=page.locator('.execution-summary').first(),detail=page.locator('.execution-detail').first();
 assert.equal(await detail.locator('.execution-content').textContent(),'');
 // The whole row is the native summary hit area, including its blank edge.
 await summary.click({position:{x:3,y:3}});
 await page.waitForFunction(()=>document.querySelector('.execution-detail').open);
 await detail.locator('.execution-output').waitFor();
 assert.equal(await detail.locator('.execution-output').textContent(),'synthetic output');
 assert.match(await detail.locator('.execution-content').textContent(),/Get-ChildItem -LiteralPath C:\/fixture/);
 await summary.focus();await page.keyboard.press('Space');
 await page.waitForFunction(()=>!document.querySelector('.execution-detail').open);
 await page.keyboard.press('Enter');
 await page.waitForFunction(()=>document.querySelector('.execution-detail').open);
 await summary.click();
 await page.waitForFunction(()=>!document.querySelector('.execution-detail').open);
 const transitions=await page.evaluate(()=>{
  const row=document.querySelector('[data-activity-id="run"]'),icon=row.querySelector('svg'),use=icon.querySelector('use');
  WorkspaceToolActivity.render({id:'run',runId:'density-audit',state:'completed',tool:'PowerShell',action:'명령 실행',target:'Get-ChildItem -LiteralPath C:/fixture'});
  return {sameRow:row===document.querySelector('[data-activity-id="run"]'),sameIcon:icon===row.querySelector('svg'),sameUse:use===icon.querySelector('use'),href:use.getAttribute('href'),label:row.querySelector('.tool-activity-state').textContent};
 });
 assert.deepEqual(transitions,{sameRow:true,sameIcon:true,sameUse:true,href:'#i-check',label:'결과 수신'});
 const allStates=await page.evaluate(()=>{
  WorkspaceToolActivity.reset(active.id);document.querySelector('.tool-activity-card').remove();
  for(const state of ['requested','running','completed','error','interrupted'])WorkspaceToolActivity.render({id:state,runId:'states',state,tool:'PowerShell',action:'명령 실행',target:'긴 파일 이름과 명령어가 있어도 화면 밖으로 벗어나지 않는지 확인합니다 '.repeat(8)});
  return [...document.querySelectorAll('.tool-activity-row')].map(row=>({state:row.dataset.state,href:row.querySelector('use').getAttribute('href'),label:row.querySelector('.tool-activity-state').textContent,hidden:row.querySelector('.tool-activity-marker').getAttribute('aria-hidden')}));
 });
 assert.deepEqual(allStates.map(r=>r.href),['#i-clock','#i-activity-running','#i-check','#i-activity-error','#i-activity-interrupted']);
 assert.ok(allStates.every(r=>r.hidden==='true'&&r.label));
 await page.setViewportSize({width:480,height:1050});
 const longRows=await page.locator('.tool-activity-row').evaluateAll(rows=>rows.map(row=>{const r=row.getBoundingClientRect(),t=row.querySelector('.tool-activity-target'),b=t.getBoundingClientRect();return {contained:b.left>=r.left&&b.right<=r.right,ellipsis:getComputedStyle(t).textOverflow,title:t.title};}));
 assert.ok(longRows.every(r=>r.contained&&r.ellipsis==='ellipsis'&&r.title.length));
 return {summaryMouseKeyboard:true,lazyContent:true,stableStatusDom:transitions,allStates,longTargets:longRows.length};
}
async function iconSheet(page,dpr,theme){
 const content=await page.evaluate(()=>{
  const library=document.querySelector('.icon-library').outerHTML,brand=document.querySelector('.sidebar .brand').outerHTML,top=document.querySelector('.top-actions').outerHTML;
  const activity=document.querySelector('.tool-activity-card').outerHTML,ids=[...document.querySelectorAll('symbol')].map(s=>s.id);
  const masks=['session-pin-icon','session-drag-grip','task-folder-icon'];
  const html=library+`<main class="compact-icon-audit app"><h1>공통 아이콘과 상태 표시</h1><div class="audit-head"><aside class="sidebar">${brand}</aside>${top}</div><div class="audit-grid">${ids.map(id=>`<article><svg class="icon"><use href="#${id}"/></svg><svg class="icon small"><use href="#${id}"/></svg><small>${id}</small></article>`).join('')}</div><div class="audit-masks">${masks.map(name=>`<span><span class="${name}" aria-hidden="true"></span>${name}</span>`).join('')}</div><div id="conversation">${activity}</div></main>`;
  return {html,styles:[...document.querySelectorAll('link[rel="stylesheet"]')].map(n=>n.outerHTML).join('')};
 });
 const sheet=await page.context().newPage(),web=path.resolve(__dirname,'../../local_app/web');
 await sheet.setViewportSize({width:1440,height:1150});
 await sheet.route('http://workspace.test/**',route=>{const file=path.resolve(web,new URL(route.request().url()).pathname.slice(1));if(!file.startsWith(web+path.sep)||!fs.existsSync(file))return route.fulfill({status:404,body:''});return route.fulfill({body:fs.readFileSync(file),contentType:({'.css':'text/css','.woff2':'font/woff2','.woff':'font/woff'})[path.extname(file)]||'application/octet-stream'});});
 const style='body{display:block!important;height:auto!important;overflow:auto!important}.compact-icon-audit.app{display:block;max-width:1260px;margin:auto;padding:24px;height:auto;min-height:0}.compact-icon-audit h1{font-size:22px;margin-bottom:18px}.audit-head{display:flex;align-items:center;justify-content:space-between;gap:20px;margin-bottom:22px;height:50px}.audit-head .sidebar{height:auto;width:230px;flex:none;padding:8px;border:0;min-height:0}.audit-head .top-actions{width:auto}.audit-grid{display:grid;grid-template-columns:repeat(8,1fr);gap:8px}.audit-grid article{display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:14px;border:1px solid var(--line);border-radius:8px;padding:8px}.audit-grid .icon{width:24px;height:24px}.audit-grid .icon.small{width:16px;height:16px}.audit-grid small{flex-basis:100%;text-align:center;font-size:10px}.audit-masks{display:flex;gap:20px;padding:14px 0}.audit-masks>span{display:flex;align-items:center;gap:8px;font-size:11px}.compact-icon-audit #conversation{padding:0;max-width:none}.compact-icon-audit .tool-activity-card{max-width:none}';
 await sheet.setContent(`<html data-theme="${theme}"><head><base href="http://workspace.test/">${content.styles}<style>${style}</style></head><body>${content.html}</body></html>`);
 await sheet.evaluate(()=>document.fonts.ready);await settle(sheet);
 const symbols=await sheet.locator('.audit-grid article').evaluateAll(rows=>rows.map(row=>{const svg=row.querySelector('svg'),b=svg.getBBox();return {id:svg.querySelector('use').getAttribute('href'),bounds:[b.x,b.y,b.width,b.height],stroke:getComputedStyle(svg).strokeWidth};}));
 assert.ok(symbols.every(s=>s.bounds[2]>0&&s.bounds[3]>=0&&s.bounds.every(Number.isFinite)));
 if(output)await sheet.screenshot({path:path.join(output,`icons-after-${theme}-${dpr*100}pct.png`),fullPage:true,animations:'disabled'});
 await sheet.close();
 return symbols;
}
(async()=>{const browser=await chromium.launch({channel:'msedge',headless:true});try{
 for(const dpr of [1,1.25,1.5]){
  const f=await fixture({newContext:options=>browser.newContext({...options,deviceScaleFactor:dpr})}),{page}=f;
  try{
   await prepare(page);
   for(const theme of ['light','dark']){
    await page.evaluate(theme=>WorkspaceAppearance.start({theme}),theme);
    for(const width of [1440,800]){
     await page.setViewportSize({width,height:1050});await page.evaluate(()=>document.fonts.ready);await settle(page);
     const m=await geometry(page);measurements.push({dpr,width,theme,...m});
     assert.ok(m.action.every(r=>r.lineHeight==='21px'));assert.ok(m.target.every(r=>r.lineHeight==='21px'));
     assert.ok(m.rows.slice(0,2).every(r=>Math.abs(r.height-53)<1));
     assert.ok(m.execution.every(r=>Math.abs(r.height-m.progress[0].height)<1));
     assert.ok(m.execution.every(r=>r.height>=37&&r.height<=39));
     assert.ok(m.markers.every(r=>r.width===r.height&&r.centerOffset.every(n=>Math.abs(n)<.05)));
     assert.equal(m.brand.shadow,'none');assert.equal(m.brand.image,'none');
     assert.equal(m.brand.surface,m.brand.headerSurface);assert.equal(m.brand.border,m.brand.headerBorder);assert.equal(m.brand.color,m.brand.headerColor);
     if(width===1440){assert.equal(m.brand.width,27);assert.equal(m.brand.height,27);assert.deepEqual(m.brand.star,[19,19]);}
     assert.equal(m.overflow,false);
     if(output)await page.screenshot({path:path.join(output,`density-after-${width}-${theme}-${dpr*100}pct.png`),animations:'disabled'});
    }
   }
   checks.push({dpr,interactions:await interactions(page)});
   await page.setViewportSize({width:1440,height:1150});
   for(const theme of ['light','dark']){
    await page.evaluate(theme=>WorkspaceAppearance.start({theme}),theme);await settle(page);
    checks.at(-1)[theme+'Symbols']=await iconSheet(page,dpr,theme);
   }
   assert.equal(f.calls.filter(c=>['/api/connect','/api/send','/api/create','/api/execute'].includes(c.path)).length,0);
  }finally{await f.finish();}
 }
 if(output)fs.writeFileSync(path.join(output,'compact-activity-validation.json'),JSON.stringify({scope:'Shipped source, synthetic records, Chromium DPR 1 / 1.25 / 1.5. Not a Windows DPI, native input, or operating PC test.',measurements,checks},null,2));
 console.log(JSON.stringify({ok:true,layouts:measurements.length,scales:checks.length,summaryHeight:measurements[0].execution[0].height,toolRows:measurements[0].rows.map(r=>r.height)}));
}finally{await browser.close();}})().catch(error=>{console.error(error);process.exitCode=1;});
