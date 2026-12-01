/* Real shipped frontend, synthetic API records only. No user state or tool execution. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const output=path.resolve(process.argv.includes('--output')?process.argv[process.argv.indexOf('--output')+1]:'outputs/unified-tool-cards-20261201/browser');
fs.mkdirSync(output,{recursive:true});
const checks=[],geometry=[],detailCalls=[];
const now=Date.now()/1000,run='unified-card-fixture';
const base=(id,tool,state,extra={})=>({id,runId:run,tool,state,action:'도구 사용',target:'자료 확인',parentToolUseId:'',startedAt:now-12,finishedAt:['completed','error'].includes(state)?now-1:undefined,...extra});
const records=[
 base('shell','PowerShell','completed',{action:'명령 실행',target:'Read monthly summary'}),
 base('read','Read','running',{target:'C:/fixture/report.csv'}),
 base('skill','Skill','completed',{target:'company:report-check'}),
 base('mcp','mcp__example_docs__search','requested',{target:'monthly summary'}),
 base('failed','Read','error',{target:'C:/fixture/missing.csv'}),
 base('unknown','PowerShell','interrupted',{target:'실행 결과 확인',finishedAt:now-2}),
 base('shared','Read','completed',{target:'C:/fixture/root.txt'}),
 base('shared','Read','completed',{parentToolUseId:'worker-one',target:'C:/fixture/child.txt'})
];
const raw=[];
for(const row of records){
 const identity={runId:row.runId,toolUseId:row.id,tool:row.tool,parentToolUseId:row.parentToolUseId,truncated:false};
 raw.push({...identity,seq:raw.length+1,time:row.startedAt,kind:'tool_input',text:JSON.stringify(row.tool==='PowerShell'?{command:'Write-Output "fixture"',description:row.target}:row.tool==='Skill'?{skill:row.target}:{file_path:row.target})});
 if(['completed','error'].includes(row.state))raw.push({...identity,seq:raw.length+1,time:row.finishedAt,kind:'tool_result',isError:row.state==='error',text:row.state==='error'?'File not found':row.parentToolUseId?'CHILD RESULT':row.id==='shared'?'ROOT RESULT':'Recorded fixture output'});
}
const metadata={count:raw.length,lastSeq:raw.length,revision:1,truncated:false,available:true};
async function main(){
 const browser=await chromium.launch({headless:true,channel:'msedge'});let f;
 try{
  f=await fixture(browser);const {page,rows,errors,calls}=f;
  await page.route('**/api/progress/tool?**',async route=>{
   const q=new URL(route.request().url()).searchParams;detailCalls.push(Object.fromEntries(q));
   const found=raw.filter(r=>r.runId===q.get('runId')&&r.toolUseId===q.get('toolUseId')&&r.tool===q.get('tool')&&(r.parentToolUseId||'')===(q.get('parentToolUseId')||''));
   await route.fulfill({json:{records:found,available:!!found.length,truncated:false}});
  });
  await page.route('**/api/progress?**',route=>route.fulfill({json:{records:raw,companions:[],hasMore:false,nextBefore:null,truncated:false,progress:metadata}}));
  Object.assign(rows[0],{title:'통합 도구 카드 검증',state:'running',lastRunId:run,progress:metadata,
   messages:[{role:'user',text:'월간 자료를 확인해줘.',runId:run,createdAt:now-15},{role:'assistant',text:'자료와 검토 기준을 확인하겠습니다.',runId:run,createdAt:now-14}],
   toolActivity:records,executions:[{id:'shell',runId:run,tool:'PowerShell',state:'completed',command:'Write-Output "fixture"',description:'Run approved monthly DOWN COMMENT collection from start',output:'Recorded fixture output',startedAt:now-12,finishedAt:now-1},
    {id:'legacy-shell',runId:run,tool:'Bash',state:'completed',command:'printf legacy',description:'이전 명령 기록',output:'legacy',startedAt:now-10,finishedAt:now-9}],artifacts:[],observedChanges:[]});
  await page.evaluate(id=>selectSession(id),rows[0].id);
  await page.waitForSelector('.tool-call-card');
  await page.evaluate(()=>WorkspaceLayout.closeInspector());
  assert.equal(await page.locator('.tool-call-card').count(),9);checks.push('one card per call including root/child and saved-only shell');
  assert.equal(await page.locator('.execution-card').count(),0);assert.equal(await page.locator('.tool-activity-title').count(),0);checks.push('duplicate activity heading and shell cards removed');
  assert.equal(detailCalls.length,0);checks.push('collapsed cards do not fetch raw details');
  const icons=await page.locator('.tool-call-card').evaluateAll(nodes=>Object.fromEntries(nodes.map(n=>[n.dataset.state,n.querySelector('.tool-call-marker use')?.getAttribute('href')])));
  assert.deepEqual(icons,{completed:'#i-check',running:'#i-activity-running',requested:'#i-clock',error:'#i-activity-error',interrupted:'#i-activity-interrupted'});checks.push('five states use existing icon-only markers');
  const shell=page.locator('.tool-call-card[data-activity-id="shell"]');
  assert.match(await shell.locator('.tool-call-tool').innerText(),/도구.*PowerShell/s);
  assert.match(await page.locator('.tool-call-card[data-activity-id="skill"] .tool-call-tool').innerText(),/스킬.*company:report-check/s);
  assert.match(await page.locator('.tool-call-card[data-activity-id="mcp"] .tool-call-tool').innerText(),/MCP/);checks.push('English tool names and skill/MCP identities visible');
  await shell.locator('summary').click();
  await page.waitForFunction(()=>document.querySelector('[data-activity-id="shell"] .tool-call-output')?.textContent.includes('Recorded fixture output'));
  await page.waitForTimeout(80);
  assert.ok(detailCalls.some(q=>q.toolUseId==='shell'&&q.tool==='PowerShell'&&q.parentToolUseId===''));
  const read=page.locator('.tool-call-card[data-activity-id="read"]');
  await read.locator('summary').click();await page.waitForFunction(()=>document.querySelector('[data-activity-id="read"] .tool-call-input')?.textContent.includes('report.csv'));
  await page.evaluate(()=>{
   const card=document.querySelector('[data-activity-id="read"]');globalThis.fixtureNodes={card,summary:card.querySelector('summary'),details:card.querySelector('details'),output:card.querySelector('.tool-call-output')};
   fixtureNodes.summary.focus();WorkspaceToolActivity.render({id:'read',runId:'unified-card-fixture',tool:'Read',state:'requested',target:'late stale request',startedAt:Date.now()/1000-12});
  });
  assert.equal(await read.getAttribute('data-state'),'running');assert.equal(await read.locator('.tool-call-title').innerText(),'C:/fixture/report.csv');checks.push('late request does not regress confirmed running or replace its description');
  raw.push({seq:raw.length+1,runId:run,toolUseId:'read',tool:'Read',parentToolUseId:'',kind:'tool_result',isError:false,text:Array.from({length:100},(_,i)=>'row '+i).join('\n'),time:now,truncated:false});
  await page.evaluate(finished=>WorkspaceToolActivity.render({id:'read',runId:'unified-card-fixture',tool:'Read',state:'completed',target:'C:/fixture/report.csv',startedAt:finished-12,finishedAt:finished}),now);
  await page.waitForFunction(()=>document.querySelector('[data-activity-id="read"] .tool-call-output')?.textContent.includes('row 99'));
  assert.deepEqual(await page.evaluate(()=>({same:fixtureNodes.card===document.querySelector('[data-activity-id="read"]')&&fixtureNodes.summary===fixtureNodes.card.querySelector('summary')&&fixtureNodes.output===fixtureNodes.card.querySelector('.tool-call-output'),open:fixtureNodes.details.open,focus:document.activeElement===fixtureNodes.summary})),{same:true,open:true,focus:true});checks.push('completion preserves summary, output node, expanded state and focus');
  await page.evaluate(()=>{fixtureNodes.output.scrollTop=150;globalThis.fixtureScroll=fixtureNodes.output.scrollTop;WorkspaceToolActivity.render({id:'read',runId:'unified-card-fixture',tool:'Read',state:'requested',target:'late request'});});
  assert.equal(await read.locator('.tool-call-output').evaluate(n=>n.scrollTop),await page.evaluate(()=>fixtureScroll));checks.push('reader scroll survives late events');
  assert.equal(await read.locator('.tool-call-title').innerText(),'C:/fixture/report.csv');
  const children=page.locator('.tool-call-card[data-activity-id="shared"]');
  assert.equal(await children.count(),2);
  const child=page.locator('.tool-call-card[data-activity-id="shared"][data-parent-tool-use-id="worker-one"]');
  await child.locator('summary').click();await page.waitForFunction(()=>document.querySelector('[data-activity-id="shared"][data-parent-tool-use-id="worker-one"] .tool-call-output')?.textContent==='CHILD RESULT');
  assert.ok(detailCalls.some(q=>q.toolUseId==='shared'&&q.parentToolUseId==='worker-one'));checks.push('child raw detail uses exact parent identity');
  await page.locator('.tool-call-detail[open]').evaluateAll(nodes=>nodes.forEach(n=>n.open=false));
  for(const width of [1440,1024,760]){
   await page.setViewportSize({width,height:1000});await page.evaluate(()=>WorkspaceLayout.dismissOverlays());
   const m=await page.locator('.tool-call-summary').evaluateAll(nodes=>nodes.map(n=>{const r=n.getBoundingClientRect(),parts=[...n.children].filter(c=>getComputedStyle(c).display!=='none').map(c=>c.getBoundingClientRect());return {width:r.width,height:r.height,overflow:n.scrollWidth>n.clientWidth+1,oneLine:parts.every(p=>Math.abs((p.top+p.bottom)/2-(r.top+r.bottom)/2)<4),iconLeft:parts[0].left<parts[1].left};}));
   assert.ok(m.every(x=>!x.overflow&&x.oneLine&&x.iconLeft),JSON.stringify({width,m}));geometry.push({viewport:width,cards:m});
  }
  checks.push('single-line icon-first headers fit desktop and narrow app widths');
  await page.setViewportSize({width:1440,height:1000});
  if(await page.evaluate(()=>document.documentElement.dataset.theme)!=='dark')await page.locator('#appearance-toggle').click();
  await page.evaluate(()=>WorkspaceToolActivity.render({id:'preview-running',runId:'unified-card-fixture',tool:'Read',state:'running',action:'파일 읽기',target:'C:/fixture/next-report.csv',startedAt:Date.now()/1000-3}));
  await page.evaluate(()=>{document.getElementById('toast').hidden=true;document.getElementById('work-area').scrollTop=0;});
  await page.screenshot({path:path.join(output,'unified-tool-cards-actual-ui.png'),animations:'disabled'});
  await page.locator('.tool-call-segment').first().screenshot({path:path.join(output,'unified-tool-cards-detail.png'),animations:'disabled'});
  await shell.locator('summary').click();await shell.screenshot({path:path.join(output,'unified-shell-expanded.png'),animations:'disabled'});
  await page.evaluate(()=>{active.state='done';setStatus('done');WorkspaceRequestTiming.sync();});
  assert.ok(await page.locator('.request-record-slot').count());checks.push('per-request history remains available');
  assert.deepEqual(errors,[]);assert.ok(!calls.some(c=>c.method==='POST'&&/send|execution|approval/.test(c.path)));checks.push('no real tool execution or page errors');
  fs.writeFileSync(path.join(output,'report.json'),JSON.stringify({checks,geometry,detailCalls,pageErrors:errors},null,2));
  console.log(JSON.stringify({passed:checks.length,report:path.join(output,'report.json')}));
 }catch(error){
  if(f){await f.page.screenshot({path:path.join(output,'failure.png'),animations:'disabled'}).catch(()=>{});fs.writeFileSync(path.join(output,'failure.json'),JSON.stringify({message:String(error),checks,detailCalls,pageErrors:f.errors},null,2));}
  throw error;
 }finally{if(f)await f.finish();await browser.close();}
}
main().catch(error=>{console.error(error);process.exitCode=1;});
