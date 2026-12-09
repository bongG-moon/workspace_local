/* Shipped renderer + isolated HTTP fixtures. No Claude or installed app state. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict'),Module=require('node:module');
const moduleRoot=path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules');
if(fs.existsSync(moduleRoot)){process.env.NODE_PATH=[process.env.NODE_PATH,moduleRoot].filter(Boolean).join(path.delimiter);Module._initPaths();}
const {chromium}=require(process.env.WORKSPACE_PLAYWRIGHT_PATH||'playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const output=path.resolve(process.argv.includes('--output')?process.argv[process.argv.indexOf('--output')+1]:'outputs/background-notifications-ui');
const checks=[];
async function run(){
 fs.mkdirSync(output,{recursive:true});
 const browser=await chromium.launch({headless:true,executablePath:process.env.WORKSPACE_BROWSER||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 let test;
 try{
  test=await fixture(browser);const {page,rows}=test,first=rows[0],second=rows[1];
  Object.assign(first,{title:'문서 파싱 업무',state:'running',lastRunId:'new-request',messages:[{role:'user',text:'새 요청은 계속 진행 중입니다.',runId:'new-request'}]});
  const desktop={revision:1,preferences:{enabled:true,completed:true,attention:true,errors:true},nativeAvailable:true,
   inbox:['completed','error','cancelled'].map((state,i)=>({id:String(i+1).repeat(64),sessionId:first.id,title:first.title,
    kind:state==='completed'?'completed':'error',backgroundState:state,summary:'70페이지 문서 파싱 '+(i+1),
    message:'백그라운드 작업 상태',createdAt:Date.now()/1000-i,read:false,delivery:'requested'}))};
  desktop.inbox.push({id:'4'.repeat(64),sessionId:second.id,title:'일반 작업',kind:'completed',createdAt:Date.now()/1000-4,read:false,delivery:'requested'});
  const snapshot=()=>({...desktop,unreadCount:desktop.inbox.filter(row=>!row.read).length});
  await page.route('**/api/attention',route=>route.fulfill({json:{items:[],total:0,native:{},desktop:snapshot(),sessions:rows}}));
  await page.route('**/api/notifications',async route=>{
   const body=route.request().postDataJSON();
   if(body?.action==='read')for(const row of desktop.inbox)if((body.notificationIds||[body.notificationId]).includes(row.id))row.read=true;
   if(body?.action==='configure')Object.assign(desktop.preferences,body.preferences);
   desktop.revision++;await route.fulfill({json:{desktop:snapshot()}});
  });
  await page.reload();await page.waitForFunction(()=>globalThis.WorkspaceDesktop&&globalThis.WorkspaceStartupHealth?.snapshot().missing.length===0);
  await page.locator('#desktop-open').click();
  await page.waitForFunction(()=>document.querySelectorAll('#desktop-items .desktop-item').length===4);
  const statuses=await page.locator('#desktop-items .inbox-state').allTextContents();
  assert.deepEqual(statuses,['백그라운드 작업 완료','백그라운드 작업 실패','백그라운드 작업 중단','작업 완료']);
  assert.equal(await page.locator('#desktop-items .inbox-request-summary').count(),3);
  checks.push('Background completion, error and cancellation have distinct labels and summaries; ordinary completion is unchanged.');
  for(const theme of ['light','dark']){
   await page.evaluate(theme=>{document.documentElement.dataset.theme=theme;},theme);
   await page.screenshot({path:path.join(output,`background-inbox-${theme}.png`)});
  }
  await page.getByRole('tab',{name:'완료 2',exact:true}).click();
  assert.equal(await page.locator('#desktop-items .desktop-item').count(),2);
  await page.getByRole('tab',{name:'확인 필요 2',exact:true}).click();
  assert.equal(await page.locator('#desktop-items .desktop-item').count(),2);
  checks.push('Existing completed/error inbox filters include the appropriate background outcomes.');
  await page.getByRole('tab',{name:'전체 4',exact:true}).click();
  await page.locator('#desktop-items .inbox-task').first().click();
  await page.waitForFunction(id=>active?.id===id&&!pendingSelection,first.id);
  assert.equal(await page.evaluate(()=>active.state),'running');
  assert.equal(await page.evaluate(()=>active.lastRunId),'new-request');
  assert.equal(desktop.inbox[0].read,true);
  assert.equal(desktop.inbox[3].read,false);
  checks.push('Opening a background receipt navigates to its original task, preserves the newer running request and leaves other task receipts unread.');
  assert.deepEqual(test.errors,[]);
 }finally{
  fs.writeFileSync(path.join(output,'results.json'),JSON.stringify({checks,errors:test?.errors||[]},null,2));
  await browser.close();
 }
}
run().then(()=>console.log(JSON.stringify({checks:checks.length,output}))).catch(error=>{console.error(error);process.exitCode=1;});
