/* Production HTML/CSS/JS in Edge with isolated API fixtures. No native app or
 * user session is touched. --baseline captures the former pointer-focus leak.
 * node scripts/test-lab/verify-workspace-session-actions-ui.cjs [--touch]
 */
'use strict';
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const assert=require('node:assert/strict'),Module=require('node:module');
const moduleRoot=path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules');
if(fs.existsSync(moduleRoot)){process.env.NODE_PATH=[process.env.NODE_PATH,moduleRoot].filter(Boolean).join(path.delimiter);Module._initPaths();}
const {chromium}=require(process.env.WORKSPACE_PLAYWRIGHT_PATH||'playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const baseline=process.argv.includes('--baseline'),touch=process.argv.includes('--touch');
const output=path.resolve(process.argv.includes('--output')?process.argv[process.argv.indexOf('--output')+1]:'outputs/session-actions-ui-20261209');
const row=id=>`#sessions [data-session-id="${id}"]`,title=id=>`${row(id)} > .session`;
const actions=['rename','pin','remove'],checks=[];
async function styles(page,id){return page.locator(row(id)).evaluate(node=>({
  focused:node.contains(document.activeElement),hovered:node.matches(':hover'),
  titlePadding:getComputedStyle(node.querySelector('.session')).paddingRight,
  actions:Object.fromEntries(['rename','pin','remove'].map(name=>{const style=getComputedStyle(node.querySelector('.session-'+name));return [name,{opacity:style.opacity,pointerEvents:style.pointerEvents}];}))
}));}
function expectActions(value,visible,names=actions){for(const name of names){assert.equal(value.actions[name].opacity,visible?'1':'0',JSON.stringify({name,...value}));assert.equal(value.actions[name].pointerEvents,visible?'auto':'none');}}
async function select(page,id){await page.locator(title(id)).click();await page.waitForFunction(id=>active?.id===id&&!pendingSelection,id);}

(async()=>{
 fs.mkdirSync(output,{recursive:true});
 const browser=await chromium.launch({headless:true,executablePath:process.env.WORKSPACE_BROWSER||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 try{
  if(touch)process.argv.push('--sidebar-access');
  const f=await fixture(browser),{page,rows,calls}=f;
  try{
   const a='group-1',b='group-2',c='group-3';
   await page.route('**/api/session/update',async route=>{const body=route.request().postDataJSON(),item=rows.find(r=>r.id===body.id);Object.assign(item,body);calls.push({path:'/api/session/update',body});await route.fulfill({json:{session:item}});});
   if(touch){
    assert.equal(await page.evaluate(()=>matchMedia('(hover:none)').matches),true);
    await page.locator(title(a)).tap();await page.waitForFunction(()=>active?.id==='group-1');
    expectActions(await styles(page,a),true);expectActions(await styles(page,b),true);
    await page.locator(row(b)+' > .session-rename').tap();await page.locator('#rename-dialog').waitFor({state:'visible'});
    assert.equal(await page.locator('#rename-input').inputValue(),rows.find(r=>r.id===b).title);
    await page.locator('#rename-cancel').tap();checks.push('touch actions stay visible and open the correct task');
   }else{
    await select(page,a);await page.locator(title(b)).hover();
    const previous=await styles(page,a),hovered=await styles(page,b);
    assert.equal(previous.focused,true);assert.equal(previous.hovered,false);assert.equal(hovered.hovered,true);
    if(baseline){
     expectActions(previous,true);expectActions(hovered,true);
     await page.locator('#sidebar-panel').screenshot({path:path.join(output,'baseline-pointer-focus.png')});
     fs.writeFileSync(path.join(output,'baseline.json'),JSON.stringify({previous,hovered},null,2));
     console.log(JSON.stringify({reproduced:true,previous,hovered}));return;
    }
    expectActions(previous,false);expectActions(hovered,true);assert.equal(previous.titlePadding,'8px');
    checks.push('old pointer focus hides actions when another row is hovered');
    // Native/modal restoration may focus an old control. Keep focus functional,
    // but do not paint its mouse-only action strip after another task opens.
    await select(page,b);await page.locator(title(a)).evaluate(node=>node.focus({preventScroll:true}));
    expectActions(await styles(page,a),false);expectActions(await styles(page,b),true);
    checks.push('automatic old-row focus does not retain a second action strip');
    for(let round=0;round<10;round++)for(const id of [a,b,c]){
     await select(page,id);await page.mouse.move(1000,150);
     assert.equal(await page.locator('#sessions .session.active').count(),1);
     assert.equal(await page.locator(title(id)).getAttribute('aria-current'),'page');
     for(const other of [a,b,c])expectActions(await styles(page,other),false);
    }
    checks.push('30 rapid task selections retain one active row and no stale actions');
    // Keyboard Tab reveals a full action strip even without hover, and does not
    // remove focus from the controls. Pointer use hides the previous strip again.
    await page.locator(title(a)).focus();await page.keyboard.press('Tab');
    assert.equal(await page.locator(row(a)+' > .session-rename').evaluate(n=>n===document.activeElement),true);
    expectActions(await styles(page,a),true);
    await page.keyboard.press('Enter');await page.locator('#rename-dialog').waitFor({state:'visible'});
    assert.equal(await page.locator('#rename-input').inputValue(),rows.find(r=>r.id===a).title);
    await page.keyboard.press('Escape');await page.locator('#rename-dialog').waitFor({state:'hidden'});
    await select(page,b);expectActions(await styles(page,a),false);
    checks.push('keyboard Tab and Enter retain accessible rename controls');
    // A pinned icon is an intentional persistent state indicator, not a stale
    // action strip. Rename/delete and spare title padding still collapse.
    await page.locator(row(b)+' > .session-pin').click();
    await page.waitForFunction(id=>!sessionOrderSaving&&sessions.find(r=>r.id===id)?.pinned,b);
    await page.mouse.move(1000,150);const pinned=await styles(page,b);
    expectActions(pinned,true,['pin']);expectActions(pinned,false,['rename','remove']);assert.equal(pinned.titlePadding,'56px');
    checks.push('pin operation works and only the persistent pinned indicator remains');
    await page.locator(title(c)).hover();await page.locator(row(c)+' > .session-remove').click();
    await page.locator('#action-dialog').waitFor({state:'visible'});
    assert.match(await page.locator('#action-dialog').innerText(),/발표 자료 요약/);
    await page.keyboard.press('Escape');await page.locator('#action-dialog').waitFor({state:'hidden'});
    checks.push('delete opens confirmation for its own task without deleting');
    for(const theme of ['light','dark']){
     await page.evaluate(theme=>{document.documentElement.dataset.theme=theme;document.documentElement.dataset.appearance=theme;},theme);
     await select(page,a);await page.locator(title(c)).hover();
     expectActions(await styles(page,a),false);expectActions(await styles(page,c),true);
     await page.locator('#sidebar-panel').screenshot({path:path.join(output,'fixed-'+theme+'.png')});
    }
    checks.push('light and dark sidebar computed visibility matches');
   }
   assert.deepEqual(f.errors,[]);
   const report={passed:true,touch,checks,errors:f.errors};
   fs.writeFileSync(path.join(output,touch?'touch-results.json':'results.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report));
  }finally{await f.finish();}
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
