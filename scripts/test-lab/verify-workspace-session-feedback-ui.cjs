/* Shipped renderer with isolated HTTP/session fixtures. No Claude request or user data.
 * --sidebar-ref <commit> --expect-unread reproduces the old silent-result bug.
 */
'use strict';
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const assert=require('node:assert/strict'),Module=require('node:module');
const moduleRoot=path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules');
if(fs.existsSync(moduleRoot)){process.env.NODE_PATH=[process.env.NODE_PATH,moduleRoot].filter(Boolean).join(path.delimiter);Module._initPaths();}
const {chromium}=require(process.env.WORKSPACE_PLAYWRIGHT_PATH||'playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const output=path.resolve(process.argv.includes('--output')?process.argv[process.argv.indexOf('--output')+1]:'outputs/session-feedback-ui');
const baseline=process.argv.includes('--expect-unread'),checks=[],reads=[];
const timing=runId=>({runId,status:'done',startedAt:100,finishedAt:102,durationMs:2000});
const receipt=(revision,seenRevision,runId)=>({revision,seenRevision,runId});
const user=(runId,complete=true)=>({role:'user',text:'/compact',runId,...(complete?{runTiming:timing(runId)}:{})});
const title=id=>`#sessions [data-session-id="${id}"] > .session`;
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function select(page,id){await page.locator(title(id)).click();await page.waitForFunction(id=>active?.id===id&&!pendingSelection,id);await page.mouse.move(1100,100);}
async function run(){
 fs.mkdirSync(output,{recursive:true});
 const browser=await chromium.launch({headless:true,executablePath:process.env.WORKSPACE_BROWSER||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 let test;
 try{
  test=await fixture(browser);const {page,rows}=test,a=rows[0],b=rows[1];
  Object.assign(a,{state:'done',lastRunId:'compact-restored',messages:[user('compact-restored')],resultReceipt:receipt(1,0,'compact-restored')});
  Object.assign(b,{state:'done',lastRunId:'other-result',messages:[user('other-result')],resultReceipt:receipt(1,0,'other-result')});
  await page.route('**/api/session/result-read',async route=>{
   const body=route.request().postDataJSON(),row=rows.find(item=>item.id===body.id);
   assert.ok(row);assert.ok(body.revision<=row.resultReceipt.revision);
   reads.push({...body});row.resultReceipt.seenRevision=Math.max(row.resultReceipt.seenRevision,body.revision);
   await route.fulfill({json:{id:row.id,resultReceipt:row.resultReceipt}});
  });
  await select(page,a.id);
  const footer=page.locator('.request-record-slot .request-metadata .request-timing[data-state="done"]');
  await footer.waitFor({state:'visible'});
  assert.equal(await page.locator('#conversation > .request-timing').count(),0);
  assert.equal(await page.locator('#conversation .message.assistant').count(),0);
  await pause(650);
  if(baseline){
   assert.equal(reads.length,0,'old renderer fails to acknowledge a visible nested completion');
   assert.equal(await page.evaluate(()=>WorkspaceResultReceipts.unread(active)),true);
   checks.push('Reproduced: visible silent /compact completion stays unread with the release renderer.');
   await page.screenshot({path:path.join(output,'silent-command-unread-before.png')});
   return;
  }
  await page.waitForFunction(()=>!WorkspaceResultReceipts.unread(active));
  assert.deepEqual(reads,[{id:a.id,revision:1}]);
  assert.equal(b.resultReceipt.seenRevision,0,'unopened task remains unread');
  checks.push('Restored silent command is read after its actual nested completion is visible; other task is untouched.');
  for(const theme of ['light','dark']){
   await page.evaluate(theme=>{document.documentElement.dataset.theme=theme;},theme);
   await page.screenshot({path:path.join(output,`silent-command-read-${theme}.png`)});
  }

  // A new live result must wait for terminal evidence, not a running user bubble.
  await select(page,b.id);
  Object.assign(a,{state:'running',lastRunId:'compact-live',messages:[user('compact-live',false)]});
  await select(page,a.id);const prior=reads.filter(row=>row.id===a.id).length;
  await pause(450);assert.equal(reads.filter(row=>row.id===a.id).length,prior);
  Object.assign(a,{state:'done',resultReceipt:receipt(2,1,'compact-live'),messages:[user('compact-live')]});
  await page.evaluate(({record,read})=>handleEvent({type:'result',data:{lastRunId:record.runId,runTiming:record,resultReceipt:read}}),{record:timing('compact-live'),read:a.resultReceipt});
  await page.waitForFunction(()=>active?.resultReceipt?.seenRevision===2);
  assert.equal(reads.filter(row=>row.id===a.id&&row.revision===2).length,1);
  checks.push('Live silent completion clears once, only after the terminal result is rendered.');

  // A modal obscuring the transcript must not mark the command as read.
  await page.evaluate(()=>showDialog('help-dialog'));
  a.resultReceipt=receipt(3,2,'compact-modal');a.lastRunId='compact-modal';a.messages=[user('compact-modal')];
  await page.evaluate(row=>{active.messages=row.messages;active.lastRunId=row.lastRunId;renderMessage(row.messages[0]);handleEvent({type:'result',data:{lastRunId:row.lastRunId,runTiming:row.messages[0].runTiming,resultReceipt:row.resultReceipt}});},a);
  await pause(450);assert.equal(reads.filter(row=>row.revision===3&&row.id===a.id).length,0);
  await page.evaluate(()=>document.getElementById('help-dialog').close());
  await page.waitForFunction(()=>active?.resultReceipt?.seenRevision===3);
  checks.push('An open modal prevents reading; closing it acknowledges the visible completion.');

  // Ordinary answers keep their existing requirement: the answer itself is read.
  await select(page,b.id);
  a.lastRunId='ordinary-answer';a.resultReceipt=receipt(4,3,a.lastRunId);
  a.messages=[{...user(a.lastRunId),text:Array.from({length:100},(_,i)=>`긴 요청 본문 ${i+1}`).join('\n\n')},
   {role:'assistant',runId:a.lastRunId,text:'일반 답변 읽음 검증: 이 답변이 보일 때 읽음 처리합니다.'}];
  await select(page,a.id);
  await page.evaluate(()=>{$('work-area').scrollTop=0;WorkspaceResultReceipts.changed({content:true});});
  await pause(450);assert.equal(reads.filter(row=>row.revision===4&&row.id===a.id).length,0);
  await page.locator('.message.assistant').scrollIntoViewIfNeeded();
  await page.evaluate(()=>WorkspaceResultReceipts.changed());
  await page.waitForFunction(()=>active?.resultReceipt?.seenRevision===4);
  checks.push('Ordinary assistant results still require the answer to be visible, and clear after scrolling to it.');
  assert.deepEqual(test.errors,[]);
 }finally{
  fs.writeFileSync(path.join(output,'results.json'),JSON.stringify({baseline,checks,reads,errors:test?.errors||[]},null,2));
  await browser.close();
 }
}
run().then(()=>console.log(JSON.stringify({baseline,checks:checks.length,reads:reads.length,output}))).catch(error=>{console.error(error);process.exitCode=1;});
