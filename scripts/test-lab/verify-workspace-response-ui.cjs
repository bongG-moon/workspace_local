/* Actual shipped frontend with isolated in-memory responses. No installed app,
 * personal state, backend server, CLI process, or external service is used.
 * NODE_PATH=<existing Playwright node_modules> node this-file --output <dir>
 */
'use strict';
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),crypto=require('node:crypto');
const {chromium}=require('playwright');
const {fixture}=require('./verify-workspace-sidebar-layout.cjs');
const output=path.resolve(process.argv.includes('--output')?process.argv[process.argv.indexOf('--output')+1]:'outputs/response-ui-footer-qa');
const inspectionOnly=process.argv.includes('--inspect');
fs.mkdirSync(output,{recursive:true});
const now=1796040000,runOne='response-fixture-one',runTwo='response-fixture-two';
const evidence=[
 {runId:runOne,kind:'assistant',title:'AI 설명',text:'예시 표의 합계를 검사합니다.\n```powershell\n$total = 120 + 156 + 192\n```'},
 {runId:runOne,kind:'task',title:'추가 작업',text:JSON.stringify({task_id:'example-task',status:'completed',summary:'python -X utf8 -B "C:/fixture/run.py" observe --images',output_file:''},null,2)},
 {runId:runOne,kind:'tool_input',tool:'Read',toolUseId:'read-one',title:'Read 호출',text:'{\n  "file_path": "C:/fixture/report.csv"\n}'},
 {runId:runOne,kind:'tool_result',tool:'Read',toolUseId:'read-one',title:'Read 결과',text:'month,total\nJuly,120\nAugust,156\nSeptember,192',isError:false},
 {runId:runOne,kind:'tool_input',tool:'Skill',toolUseId:'skill-one',title:'Skill 호출',text:'{"skill":"company:report-check"}'},
 {runId:runOne,kind:'tool_result',tool:'Skill',toolUseId:'skill-one',title:'Skill 결과',text:'예시 점검 절차를 확인했습니다.',isError:false},
 {runId:runOne,kind:'tool_input',tool:'PowerShell',toolUseId:'shell-one',title:'PowerShell 호출',text:'{"command":"Write-Output (120 + 156 + 192)","description":"예시 합계 검사"}'},
 {runId:runOne,kind:'tool_result',tool:'PowerShell',toolUseId:'shell-one',title:'PowerShell 결과',text:'TOTAL=468\nCHECK=PASS',isError:false},
 {runId:runOne,kind:'result',title:'CLI 결과',text:'예시 검증 완료\nCLI 보고 소요 시간: 12.4초'},
 {runId:runTwo,kind:'assistant',title:'AI 설명',text:'두 번째 예시 요청은 명령 실행 없이 문서를 확인합니다.'},
 {runId:runTwo,kind:'tool_input',tool:'mcp__example_docs__search',toolUseId:'mcp-two',title:'mcp__example_docs__search 호출',text:'{"query":"example summary"}'},
 {runId:runTwo,kind:'tool_result',tool:'mcp__example_docs__search',toolUseId:'mcp-two',title:'mcp__example_docs__search 결과',text:'두 번째 요청의 예시 요약 자료\n{\n  "total": 468,\n  "status": "PASS"\n}',isError:false},
 {runId:runTwo,kind:'result',title:'CLI 결과',text:'예시 요약 완료\nCLI 보고 소요 시간: 2.1초'}
].map((record,index)=>({...record,seq:index+1,time:now+index,parentToolUseId:'',truncated:false}));
const metadata={count:evidence.length,lastSeq:evidence.length,revision:1,truncated:false,available:true};
const taskSeq=evidence.find(row=>row.kind==='task').seq,readResultSeq=evidence.find(row=>row.tool==='Read'&&row.kind==='tool_result').seq,lastFirstSeq=evidence.filter(row=>row.runId===runOne).at(-1).seq;

async function run(){
 const browser=await chromium.launch({headless:true,channel:'msedge'});
 let f;
 try{
  f=await fixture(browser);const {page,rows,calls,errors}=f;
  const progressCalls=[];
  const shortRun='response-fixture-short',shortEvidence=[{seq:1,runId:shortRun,kind:'assistant',title:'AI 설명',text:'네, 테스트 메시지가 잘 도착했습니다. 이번에도 실행한 작업은 없습니다.',time:now,parentToolUseId:'',truncated:false},{seq:2,runId:shortRun,kind:'result',title:'CLI 결과',text:'응답 완료\nCLI 보고 소요 시간: 4초',time:now+4,parentToolUseId:'',truncated:false}];
  const shortMetadata={count:2,lastSeq:2,revision:1,available:true,truncated:false};
  await page.route('**/api/progress?**',async route=>{
   const url=new URL(route.request().url()),runId=url.searchParams.get('runId');
   progressCalls.push(runId||'all');
   const short=url.searchParams.get('id')===rows[1].id,records=(short?shortEvidence:evidence).filter(row=>!runId||row.runId===runId);
   await route.fulfill({json:{records,companions:[],hasMore:false,nextBefore:null,truncated:false,progress:short?shortMetadata:metadata}});
  });
  const session=rows[0];
  Object.assign(session,{title:'응답 표시 검증용 예시',state:'done',lastRunId:runTwo,progress:metadata,
   messages:[
    {role:'user',text:'예시 표의 합계를 확인해줘.',createdAt:now,runId:runOne,runTiming:{runId:runOne,status:'done',durationMs:12400,startedAt:now,finishedAt:now+12.4}},
    {role:'assistant',text:'자료를 읽고 합계 수식을 확인하겠습니다.',createdAt:now+.5,runId:runOne},
    {role:'assistant',text:'예시 표의 합계는 **468**이며, 검사를 통과했습니다.',createdAt:now+12.4,runId:runOne},
    {role:'user',text:'두 번째 예시: 문서에서 합계 확인 결과를 요약해줘.',createdAt:now+20,runId:runTwo,runTiming:{runId:runTwo,status:'done',durationMs:2100,startedAt:now+20,finishedAt:now+22.1}},
    {role:'assistant',text:'두 번째 요청의 예시 요약입니다. 표의 합계는 정확합니다.',createdAt:now+22.1,runId:runTwo}
   ],
   toolActivity:[
    {id:'read-one',runId:runOne,tool:'Read',action:'자료 읽기',target:'C:/fixture/report.csv',state:'completed',startedAt:now+1,finishedAt:now+2},
    {id:'skill-one',runId:runOne,tool:'Skill',action:'스킬 사용',target:'company:report-check',state:'completed',startedAt:now+3,finishedAt:now+4},
    {id:'shell-one',runId:runOne,tool:'PowerShell',action:'명령 실행',target:'Write-Output (120 + 156 + 192)',state:'completed',startedAt:now+5,finishedAt:now+6},
    {id:'mcp-two',runId:runTwo,tool:'mcp__example_docs__search',action:'연결 도구 호출',target:'example summary',state:'completed',startedAt:now+20,finishedAt:now+21}
   ],
   executions:[{id:'shell-one',runId:runOne,tool:'PowerShell',command:'Write-Output (120 + 156 + 192)',description:'예시 합계 검사',state:'completed',output:'TOTAL=468\nCHECK=PASS',startedAt:now+5,finishedAt:now+6,truncated:false}],
   artifacts:[],observedChanges:[]});
  await page.evaluate(id=>selectSession(id),session.id);
  await page.waitForFunction(()=>active?.id==='group-1');
  await page.evaluate(()=>WorkspaceLayout.closeInspector());
  const snapshots=[],panelCaptures=[];
  const snapshot=async(name,width,theme,bottom=false)=>{
   await page.setViewportSize({width,height:1000});
   if(await page.evaluate(()=>document.documentElement.dataset.theme)!==theme){await page.locator('#appearance-toggle').click();await page.waitForFunction(value=>document.documentElement.dataset.theme===value,theme);}
   await page.evaluate(atBottom=>{WorkspaceLayout.dismissOverlays();const area=document.getElementById('work-area');area.scrollTop=atBottom?area.scrollHeight:0;document.getElementById('toast').hidden=true;},bottom);
   await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
   await page.screenshot({path:path.join(output,name+'.png'),animations:'disabled'});
   const metrics=await page.evaluate(()=>({width:innerWidth,documentOverflow:document.documentElement.scrollWidth>innerWidth,workOverflow:$('work-area').scrollWidth>$('work-area').clientWidth,
    latestButtonOutsideWorkArea:$('latest-response').hidden?null:$('latest-response').getBoundingClientRect().top>=$('work-area').getBoundingClientRect().bottom-1,
    toolLabels:[...document.querySelectorAll('.tool-identity')].map(node=>({text:node.innerText,color:getComputedStyle(node).color,background:getComputedStyle(node).backgroundColor})),
    requestPanels:[...document.querySelectorAll('.progress-request-view')].map(node=>({runId:node.dataset.progressRunId,text:node.querySelector('.progress-summary')?.innerText,visible:!node.hidden})),
    wholeRecordVisible:!$('progress-view').hidden,wholeRecordLabel:$('progress-view').querySelector('.progress-summary')?.innerText}));
   assert.equal(metrics.documentOverflow,false,'Document must fit '+width+'px in '+theme);
   assert.equal(metrics.workOverflow,false,'Work area must fit '+width+'px in '+theme);
   assert.notEqual(metrics.latestButtonOutsideWorkArea,false,'Latest-response control must not overlap the readable work area at '+width+'px in '+theme);
   snapshots.push({name,theme,...metrics});return metrics;
  };
  const capturePanel=async(name,panel,anchorSeq=null,width=1440,theme='light')=>{
   await page.setViewportSize({width,height:1000});
   if(await page.evaluate(()=>document.documentElement.dataset.theme)!==theme)await page.locator('#appearance-toggle').click();
   if(anchorSeq!==null)assert.equal(await panel.locator('[data-seq="'+anchorSeq+'"]').count(),1,'Capture must show the requested stored event');
   await panel.scrollIntoViewIfNeeded();
   await panel.evaluate(node=>{const area=document.getElementById('work-area');area.scrollTop+=node.getBoundingClientRect().top-area.getBoundingClientRect().top-12;});
   await panel.evaluate((node,seq)=>{const scroller=node.querySelector('.progress-scroll'),anchor=seq===null?null:node.querySelector('[data-seq="'+seq+'"]');scroller.scrollTop=anchor?anchor.getBoundingClientRect().top-scroller.getBoundingClientRect().top+scroller.scrollTop:0;},anchorSeq);
   await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
   await panel.screenshot({path:path.join(output,name+'.png'),animations:'disabled'});
   panelCaptures.push({name,path:path.join(output,name+'.png'),anchorSeq,width,theme,scope:await panel.getAttribute('data-progress-run-id')||'all',mode:await panel.locator('.progress-filters [aria-pressed="true"]').innerText()});
  };
  const verifyRaw=async(panel,expected)=>{
   const actual=await panel.locator('.progress-raw-record[data-seq]').evaluateAll(nodes=>nodes.map(node=>({seq:Number(node.dataset.seq),kind:node.dataset.kind,text:node.querySelector('.progress-raw-text')?.textContent})));
   assert.deepEqual(actual,expected.map(({seq,kind,text})=>({seq,kind,text})),'Raw mode preserves every stored event and text in chronological order');
   assert.equal(await panel.locator('.progress-command-record').count(),0,'Raw command input and output must remain separate sequence entries');
   return actual;
  };
  const verifyReadable=async(panel)=>{
   const records=panel.locator('.progress-records'),text=await records.innerText();
   assert.equal(await records.locator('pre,code,.progress-call-details').count(),0,'Readable records must not render code, raw payloads or expandable call details');
   const summaries=await records.locator('.progress-record-summary').allTextContents();
   assert(summaries.length>0&&summaries.every(value=>value.trim().length>0&&value.length<=300),'Readable records contain short meaningful summaries');
   for(const forbidden of ['task_id','example-task','output_file','python -X utf8 -B','C:/fixture/run.py','Write-Output (','echo example','$total =','```','"file_path"','month,total','July,120','TOTAL=468','CHECK=PASS','"status":','"command":'])assert(!text.includes(forbidden),'Readable records must not dump '+forbidden);
   return {summaries,text};
  };
  const inspectFooter=async(runId)=>page.evaluate(run=>{
   const nodes=[...$('conversation').children],panel=nodes.find(node=>node.classList.contains('request-record-slot')&&node.dataset.runId===run);
   const own=nodes.filter(node=>node.dataset.runId===run&&!node.classList.contains('request-record-slot')&&!node.classList.contains('request-timing'));
   const last=own.at(-1),index=nodes.indexOf(panel),question=nodes.find(node=>node.classList.contains('user')&&node.dataset.runId===run);
   const nextQuestion=nodes.slice(nodes.indexOf(question)+1).find(node=>node.classList.contains('user')&&node.dataset.runId!==run);
   const summary=panel.querySelector('.progress-summary'),detail=panel.querySelector('details'),style=getComputedStyle(detail),metadata=panel.querySelector('.request-metadata');
   return {runId:run,lastContentBeforeFooter:!!last&&nodes.indexOf(last)<index,footerBeforeNextRequest:!nextQuestion||index<nodes.indexOf(nextQuestion),
    standaloneTimings:nodes.filter(node=>node.classList.contains('request-timing')&&node.dataset.runId===run).length,
    timingCount:metadata.querySelectorAll('.request-timing').length,metadataText:metadata.innerText,summaryText:summary.innerText,
    metadataDescribed:summary.getAttribute('aria-describedby')===metadata.id,expanded:detail.open,
    collapsedBorder:style.borderTopWidth,collapsedBackground:style.backgroundColor,summaryHeight:summary.getBoundingClientRect().height,
    selectedHint:panel.querySelector('.progress-count')?.innerText||''};
  },runId);
  const verifyFooter=async(runId,completed=true)=>{
   const result=await inspectFooter(runId);assert(result.lastContentBeforeFooter,'Request footer follows its last answer/activity');
   assert(result.footerBeforeNextRequest,'Request footer must stay before the next question');assert.equal(result.standaloneTimings,0);
   assert.equal(result.timingCount,completed?1:0);assert.equal(result.selectedHint,'');assert(!result.summaryText.includes('선택한 요청'));
   assert.equal(result.metadataDescribed,true);assert(result.summaryText.includes('이번 요청 기록'));
   if(!result.expanded){assert.equal(result.collapsedBorder,'0px');assert.equal(result.collapsedBackground,'rgba(0, 0, 0, 0)');assert(result.summaryHeight>=32&&result.summaryHeight<=66);}
   return result;
  };
  const footerLayouts=[];
  for(const theme of ['light','dark'])for(const width of [1440,700,320]){
   await snapshot('response-footer-collapsed-'+width+'-'+theme,width,theme);
   footerLayouts.push({width,theme,first:await verifyFooter(runOne),second:await verifyFooter(runTwo)});
  }
  await snapshot('response-desktop-light',1440,'light');
  if(inspectionOnly){fs.writeFileSync(path.join(output,'response-ui-inspection.json'),JSON.stringify({snapshots,pageErrors:errors},null,2));console.log(JSON.stringify({inspection:true,output,snapshots}));return;}
  const first=page.locator('.progress-request-view[data-progress-run-id="'+runOne+'"]'),second=page.locator('.progress-request-view[data-progress-run-id="'+runTwo+'"]');
  assert.equal(await first.count(),1);assert.equal(await second.count(),1);
  assert.equal(progressCalls.length,0,'Collapsed request records must not fetch history');
  await first.locator('.progress-summary').click();
  await first.locator('.progress-records').waitFor();
  await page.waitForFunction(()=>document.querySelector('.progress-request-view[data-progress-run-id="response-fixture-one"] .progress-records')?.textContent.includes('추가 작업 완료'));
  const readableFirst=await verifyReadable(first);
  assert(readableFirst.text.includes('추가 작업자의 완료 보고를 받았어요.'));
  assert(readableFirst.text.includes('report.csv'),'The file-read summary identifies the file without dumping JSON');
  assert(!(await first.innerText()).includes('두 번째 요청의 예시 요약 자료'));
  assert.equal(await second.locator('details.progress-detail').evaluate(node=>node.open),false);
  assert.equal(await first.evaluate(node=>node.parentElement.closest('#conversation')!==null),true,'Request records stay in the conversation');
  await second.locator('.progress-summary').click();
  await page.waitForFunction(()=>document.querySelector('.progress-request-view[data-progress-run-id="response-fixture-two"] .progress-records')?.textContent.includes('mcp__example_docs__search'));
  const readableSecond=await verifyReadable(second);
  assert(!readableSecond.text.includes('추가 작업 완료'));
  assert.equal(await first.locator('details.progress-detail').evaluate(node=>node.open),true);
  await capturePanel('request-summary-example',first);
  await capturePanel('request-summary-task-light',first,taskSeq,700,'light');
  await capturePanel('request-summary-task-dark',first,taskSeq,700,'dark');
  await first.getByRole('button',{name:'원문 출력',exact:true}).click();
  const rawFirst=await verifyRaw(first,evidence.filter(row=>row.runId===runOne));
  await capturePanel('request-raw-task-dark',first,taskSeq,700,'dark');
  await capturePanel('request-raw-task-light',first,taskSeq,700,'light');
  await capturePanel('request-raw-task-example',first,taskSeq);
  await capturePanel('request-raw-code-read-example',first);
  await capturePanel('request-raw-read-skill-example',first,readResultSeq);
  await second.getByRole('button',{name:'원문 출력',exact:true}).click();
  const rawSecond=await verifyRaw(second,evidence.filter(row=>row.runId===runTwo));
  assert(rawSecond.length>0&&rawSecond.every(row=>!row.text.includes('Write-Output')),'A request without shell execution still has its assistant and MCP raw output');
  await capturePanel('request-raw-no-shell-example',second);
  await snapshot('response-raw-desktop-light',1440,'light');
  await snapshot('response-raw-700-light',700,'light');
  await snapshot('response-raw-320-light',320,'light');
  await snapshot('response-raw-desktop-dark',1440,'dark');
  await snapshot('response-raw-700-dark',700,'dark');
  await snapshot('response-raw-320-dark',320,'dark');
  await first.getByRole('button',{name:'전체 내역',exact:true}).click();
  await page.evaluate(progress=>{WorkspaceProgressView.metadata(progress);WorkspaceToolActivity.sync();setStatus('done');},metadata);
  assert.equal(await first.locator('details.progress-detail').evaluate(node=>node.open),true);
  assert.equal(await page.locator('#progress-view').evaluate(node=>node.hidden),false);
  assert((await page.locator('#progress-view .progress-summary').innerText()).includes('전체'));
  assert(!(await first.locator('.progress-records').innerText()).includes('12400ms'));
  assert((await first.locator('.progress-records').innerText()).includes('12.4초'));
  await snapshot('response-open-desktop-light',1440,'light');
  await snapshot('response-open-700-light',700,'light');
  await snapshot('response-open-320-light',320,'light');
  await snapshot('response-open-desktop-dark',1440,'dark');
  await snapshot('response-open-700-dark',700,'dark');
  await snapshot('response-open-320-dark',320,'dark');
  await page.setViewportSize({width:1440,height:1000});
  await first.getByRole('button',{name:'원문 출력',exact:true}).click();
  await second.getByRole('button',{name:'전체 내역',exact:true}).click();
  await page.evaluate(()=>{WorkspaceStream.pause();$('work-area').scrollTop=180;document.querySelector('.progress-request-view[data-progress-run-id="response-fixture-one"] .progress-scroll').scrollTop=90;});
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const readingBefore=await page.evaluate(()=>({top:$('work-area').scrollTop,recordTop:document.querySelector('.progress-request-view[data-progress-run-id="response-fixture-one"] .progress-scroll').scrollTop,following:WorkspaceStream.isFollowing()}));
  await page.evaluate(id=>selectSession(id),session.id);
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const readingAfter=await page.evaluate(()=>({top:$('work-area').scrollTop,recordTop:document.querySelector('.progress-request-view[data-progress-run-id="response-fixture-one"] .progress-scroll').scrollTop,following:WorkspaceStream.isFollowing()}));
  assert.equal(readingBefore.following,false);assert.equal(readingAfter.following,false);
  assert(Math.abs(readingAfter.top-readingBefore.top)<=1,'Selecting the same session preserves the work-area reading position');
  const recordScrollStable=Math.abs(readingAfter.recordTop-readingBefore.recordTop)<=1;
  assert.equal(await first.locator('details.progress-detail').evaluate(node=>node.open),true);
  assert.equal(await first.getByRole('button',{name:'원문 출력',exact:true}).getAttribute('aria-pressed'),'true','Raw mode survives selecting the same session');
  assert.equal(await second.getByRole('button',{name:'전체 내역',exact:true}).getAttribute('aria-pressed'),'true','Another request preserves its independent readable mode');
  await verifyRaw(first,evidence.filter(row=>row.runId===runOne));
  await first.getByRole('button',{name:'전체 내역',exact:true}).click();
  await first.locator('.progress-scroll').evaluate(node=>{node.scrollTop=45;});
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  await first.getByRole('button',{name:'원문 출력',exact:true}).click();
  assert.equal(await first.locator('.progress-scroll').evaluate(node=>node.scrollTop),readingBefore.recordTop,'Returning to raw mode restores its own reading position');
  await first.getByRole('button',{name:'전체 내역',exact:true}).click();
  assert.equal(await first.locator('.progress-scroll').evaluate(node=>node.scrollTop),45,'Returning to readable mode restores its separate reading position');
  await first.getByRole('button',{name:'원문 출력',exact:true}).click();
  const restoredOrder=await page.evaluate(run=>{
   const nodes=[...$('conversation').children].filter(node=>node.dataset.runId===run);
   const replies=nodes.filter(node=>node.classList.contains('assistant'));
   const activities=nodes.filter(node=>node.classList.contains('tool-activity-card'));
   const executions=nodes.filter(node=>node.classList.contains('execution-card'));
   return {replyCount:replies.length,activityCount:activities.length,executionCount:executions.length,progress:nodes.indexOf(replies[0]),activity:nodes.indexOf(activities[0]),execution:nodes.indexOf(executions[0]),answer:nodes.indexOf(replies[1])};
  },runOne);
  assert.equal(restoredOrder.replyCount,2);assert.equal(restoredOrder.activityCount,1);
  assert(restoredOrder.progress<restoredOrder.activity&&restoredOrder.activity<restoredOrder.answer,'Saved activity must appear between its timestamped progress and final answer');
  assert.equal(restoredOrder.executionCount,1);
  assert(restoredOrder.progress<restoredOrder.execution&&restoredOrder.execution<restoredOrder.answer,'Saved command/output card must appear after its preceding explanation and before the final answer');
  const colors=await page.evaluate(()=>Object.fromEntries(['tool','skill','mcp'].map(kind=>{
   const label=document.querySelector('.tool-activity-summary-tools .tool-identity[data-tool-kind="'+kind+'"]');
   return [kind,{text:label?.innerText,color:label?getComputedStyle(label).color:null,background:label?getComputedStyle(label).backgroundColor:null}];
  })));
  assert(colors.tool.text.includes('Read'));assert(colors.skill.text.includes('Skill'));assert(colors.mcp.text.includes('mcp__example_docs__search'));
  assert.equal(new Set(Object.values(colors).map(value=>value.color+'|'+value.background)).size,3,'Recorded tool, Skill and MCP identity colors remain distinct');
  const live=await page.evaluate(start=>{
   const run='response-fixture-live',emit=(type,data)=>handleEvent({type,data});
   emit('status',{state:'running',runId:run});
   emit('queued_user',{requestId:'request-fixture-live',runId:run,text:'실시간 배치 확인용 예시 요청'});
   const liveFooter=document.querySelector('.request-record-slot[data-run-id="'+run+'"]'),liveTiming=liveFooter.querySelector('.request-timing');
   const liveMetadata={text:liveFooter.querySelector('.request-metadata').innerText,completed:liveTiming.dataset.completed,clockDisplay:getComputedStyle(liveTiming.querySelector('.icon')).display};
   emit('assistant_delta',{runId:run,messageId:'live-progress',createdAt:start+.5,text:'실시간 첫 진행 설명입니다.'});
   const original={id:'live-read',runId:run,tool:'Read',action:'자료 읽기',target:'C:/fixture/live.csv',state:'requested',startedAt:start+1};
   emit('tool_activity',original);
   emit('assistant',{runId:run,messageId:'live-progress',createdAt:start+.5,text:'실시간 첫 진행 설명입니다.'});
   emit('assistant',{runId:run,messageId:'live-middle',createdAt:start+2,text:'실시간 중간 설명입니다.'});
   const first=document.querySelector('.tool-activity-card[data-run-id="'+run+'"]');
   emit('tool_activity',{...original,state:'completed',finishedAt:start+3});
   emit('tool_activity',{id:'live-shell',runId:run,tool:'Bash',action:'명령 실행',target:'echo example',state:'completed',startedAt:start+4,finishedAt:start+4.5});
   emit('execution',{id:'live-shell',runId:run,tool:'Bash',command:'echo example',description:'실시간 예시 출력',state:'completed',output:'example',startedAt:start+4,finishedAt:start+4.5});
   emit('assistant',{runId:run,messageId:'live-final',createdAt:start+5,text:'실시간 최종 답변입니다.'});
   emit('status',{state:'done',runId:run});
   const doneAwaitingTiming={text:liveFooter.querySelector('.request-metadata').innerText,hidden:liveFooter.querySelector('.request-metadata').hidden,sameTimingNode:liveTiming===liveFooter.querySelector('.request-timing'),clockDisplay:getComputedStyle(liveTiming.querySelector('.icon')).display};
   WorkspaceRequestTiming.render({runId:run,status:'done',durationMs:5000,startedAt:start,finishedAt:start+5});
   const nodes=[...$('conversation').children].filter(node=>node.dataset.runId===run),replies=nodes.filter(node=>node.classList.contains('assistant')),groups=nodes.filter(node=>node.classList.contains('tool-activity-card'));
   const execution=nodes.find(node=>node.classList.contains('execution-card'));
   return {liveMetadata,doneAwaitingTiming,sameTimingNode:liveTiming===liveFooter.querySelector('.request-timing'),completedMetadata:liveFooter.querySelector('.request-metadata').innerText,footerLast:nodes.at(-1)===liveFooter,sameFirstGroup:first===groups[0],groupCount:groups.length,replyCount:replies.length,positions:[nodes.indexOf(replies[0]),nodes.indexOf(groups[0]),nodes.indexOf(replies[1]),nodes.indexOf(groups[1]),nodes.indexOf(execution),nodes.indexOf(replies[2])],states:groups.map(node=>({state:node.dataset.activityState,expanded:node.querySelector('.tool-activity-toggle').getAttribute('aria-expanded')}))};
  },now+30);
  assert(live.liveMetadata.text.includes('응답 중'));assert(!live.liveMetadata.text.includes('소요'));assert.equal(live.liveMetadata.completed,'false');assert.equal(live.liveMetadata.clockDisplay,'none');assert.equal(live.doneAwaitingTiming.hidden,false);assert.equal(live.doneAwaitingTiming.sameTimingNode,true);assert(live.doneAwaitingTiming.text.includes('응답 완료'));assert(!live.doneAwaitingTiming.text.includes('소요'));assert.equal(live.doneAwaitingTiming.clockDisplay,'none');assert.equal(live.sameTimingNode,true);assert(live.completedMetadata.includes('5초 소요'));assert.equal(live.footerLast,true);
  assert.equal(live.groupCount,2);assert.equal(live.replyCount,3);assert.equal(live.sameFirstGroup,true);
  assert(live.positions.every((position,index)=>position>=0&&(!index||position>live.positions[index-1])),'Live tools stay between the explanations where they started');
  assert(live.states.every(value=>value.expanded==='true'&&value.state==='completed'),'Completion must not collapse or hide an open live activity group');
  assert.equal(await first.locator('details.progress-detail').evaluate(node=>node.open),true,'Old request disclosure survives later live responses');
  await snapshot('response-live-desktop-light',1440,'light');
  const wholeSummary=page.locator('#progress-view .progress-summary');
  await wholeSummary.scrollIntoViewIfNeeded();
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const wholeSummaryHit=await wholeSummary.evaluate(node=>{const rect=node.getBoundingClientRect(),hit=document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2);return {centerHitsSummary:!!hit&&(hit===node||node.contains(hit)),centerHitId:hit?.id||'',centerHitText:hit?.innerText||''};});
  if(!wholeSummaryHit.centerHitsSummary)await page.screenshot({path:path.join(output,'response-all-history-toggle-obstruction.png'),animations:'disabled'});
  assert.equal(wholeSummaryHit.centerHitsSummary,true,'Whole history summary center must be clickable without another button covering it');
  await wholeSummary.click();
  await page.waitForFunction(()=>$('progress-view').querySelector('.progress-records')?.textContent.includes('추가 작업 완료')&&$('progress-view').querySelector('.progress-records')?.textContent.includes('mcp__example_docs__search'));
  assert.equal(await first.locator('details.progress-detail').evaluate(node=>node.open),true);
  assert.equal(await second.locator('details.progress-detail').evaluate(node=>node.open),true);
  assert.equal(await page.locator('#progress-view details.progress-detail').evaluate(node=>node.open),true);
  await snapshot('response-all-history-open-light',1440,'light',true);
  const whole=page.locator('#progress-view');
  const readableWhole=await verifyReadable(whole);
  assert.equal(await whole.getByRole('button',{name:'전체 내역',exact:true}).getAttribute('aria-pressed'),'true','Whole history starts in its independent readable mode');
  await whole.getByRole('button',{name:'원문 출력',exact:true}).click();
  const rawWhole=await verifyRaw(whole,evidence);
  assert((await whole.locator('.progress-saved-record').innerText()).includes('개별 시점은 확인할 수 없습니다'),'Saved command fallback is clearly distinguished from original events');
  assert((await whole.locator('.progress-legacy-record').innerText()).includes('입력과 결과 원문은 포함되지 않습니다'),'Legacy activity summary is not presented as an original event');
  assert.equal(await second.getByRole('button',{name:'전체 내역',exact:true}).getAttribute('aria-pressed'),'true','Whole history mode does not change a request mode');
  await capturePanel('whole-history-raw-two-requests-example',whole,lastFirstSeq);
  await snapshot('response-all-history-raw-light',1440,'light',true);
  await snapshot('response-all-history-raw-dark',1440,'dark',true);
  await page.locator('#latest-response').click();
  await page.waitForFunction(()=>WorkspaceStream.isFollowing()&&$('work-area').scrollHeight-$('work-area').scrollTop-$('work-area').clientHeight<=4);
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const latestJump=await page.evaluate(()=>({following:WorkspaceStream.isFollowing(),bottomGap:$('work-area').scrollHeight-$('work-area').scrollTop-$('work-area').clientHeight,buttonHidden:$('latest-response').hidden}));
  assert.equal(latestJump.following,true);assert(latestJump.bottomGap<=4);assert.equal(latestJump.buttonHidden,true);
  const pressedTarget=first.getByRole('button',{name:'전체 내역',exact:true});
  await pressedTarget.scrollIntoViewIfNeeded();await page.evaluate(()=>WorkspaceStream.pause());
  await first.locator('.progress-scroll').evaluate(node=>{node.scrollTop=90;});
  const pointerBefore=await pressedTarget.evaluate(node=>{
   window.__footerPressedTarget=node;window.__footerPressedClicks=0;node.addEventListener('click',()=>window.__footerPressedClicks++);
   const panel=node.closest('.request-record-slot'),rect=node.getBoundingClientRect();
   return {x:rect.x,y:rect.y,width:rect.width,height:rect.height,innerTop:panel.querySelector('.progress-scroll').scrollTop};
  });
  await page.mouse.move(pointerBefore.x+pointerBefore.width/2,pointerBefore.y+pointerBefore.height/2);await page.mouse.down();
  const pointerDuring=await page.evaluate(start=>{
   handleEvent({type:'assistant',data:{runId:'response-fixture-one',messageId:'late-old-answer',createdAt:start+13,text:'뒤늦게 도착한 예시 추가 설명입니다.'}});
   syncRequestRecords();WorkspaceRequestTiming.sync('response-fixture-one');
   const node=window.__footerPressedTarget,panel=node.closest('.request-record-slot'),rect=node.getBoundingClientRect();
   return {sameNode:node===panel.querySelector('.progress-filters button'),focused:document.activeElement===node,x:rect.x,y:rect.y,innerTop:panel.querySelector('.progress-scroll').scrollTop};
  },now);
  assert.equal(pointerDuring.sameNode,true);assert.equal(pointerDuring.focused,true);assert.equal(pointerDuring.innerTop,pointerBefore.innerTop);
  assert(Math.abs(pointerDuring.x-pointerBefore.x)<=1&&Math.abs(pointerDuring.y-pointerBefore.y)<=1,'A pressed record-mode button keeps its screen position during late response insertion');
  await page.mouse.up();assert.equal(await pressedTarget.getAttribute('aria-pressed'),'true');
  const pointerRefresh={before:pointerBefore,during:pointerDuring,clickCount:await page.evaluate(()=>window.__footerPressedClicks)};
  assert.equal(pointerRefresh.clickCount,1);await verifyFooter(runOne);await verifyReadable(first);
  const stopped=await page.evaluate(start=>{
   const run='response-fixture-stopped';
   handleEvent({type:'status',data:{state:'running',runId:run}});
   handleEvent({type:'queued_user',data:{requestId:'request-fixture-stopped',runId:run,text:'답변 전에 중지된 예시 요청'}});
   handleEvent({type:'status',data:{state:'stopped',runId:run}});
   WorkspaceRequestTiming.render({runId:run,status:'stopped',durationMs:1500,startedAt:start,finishedAt:start+1.5});
   syncRequestRecords();WorkspaceRequestTiming.sync();
   const observer=new MutationObserver(()=>{});observer.observe($('conversation'),{childList:true});
   for(let index=0;index<5;index++){syncRequestRecords();WorkspaceRequestTiming.sync();}
   const reorders=observer.takeRecords().length;observer.disconnect();
   const nodes=[...$('conversation').children].filter(node=>node.dataset.runId===run);
   return {reorders,order:nodes.map(node=>node.classList.contains('user')?'user':node.classList.contains('request-record-slot')?'record':node.classList.contains('request-timing')?'timing':'other'),recordVisible:!nodes.find(node=>node.classList.contains('request-record-slot')).hidden};
  },now+40);
  assert.deepEqual(stopped.order,['user','record']);assert.equal(stopped.reorders,0);assert.equal(stopped.recordVisible,true);await verifyFooter('response-fixture-stopped');
  const failed=await page.evaluate(start=>{
   const run='response-fixture-error';handleEvent({type:'status',data:{state:'running',runId:run}});
   handleEvent({type:'queued_user',data:{requestId:'request-fixture-error',runId:run,text:'응답 없이 오류로 끝난 예시 요청'}});
   handleEvent({type:'status',data:{state:'error',runId:run}});
   WorkspaceRequestTiming.render({runId:run,status:'error',durationMs:2300,startedAt:start,finishedAt:start+2.3});
   const panel=document.querySelector('.request-record-slot[data-run-id="'+run+'"]');
   return {text:panel.querySelector('.request-metadata').innerText,openable:!!panel.querySelector('summary'),assistantCount:[...$('conversation').children].filter(node=>node.classList.contains('assistant')&&node.dataset.runId===run).length};
  },now+50);
  assert(failed.text.includes('오류로 종료'));assert.equal(failed.openable,true);assert.equal(failed.assistantCount,0);await verifyFooter('response-fixture-error');
  const shortSession=rows[1];Object.assign(shortSession,{title:'간단한 대화 배치 예시',state:'done',lastRunId:shortRun,progress:shortMetadata,
   messages:[{role:'user',text:'테스트입니다',createdAt:now,runId:shortRun,runTiming:{runId:shortRun,status:'done',durationMs:4000,startedAt:now,finishedAt:now+4}},
    {role:'assistant',text:'네, 테스트 메시지가 잘 도착했습니다. 이번에도 실행한 작업은 없습니다.',createdAt:now+4,runId:shortRun}],
   toolActivity:[],executions:[],artifacts:[],observedChanges:[]});
  await page.evaluate(id=>selectSession(id),shortSession.id);await page.evaluate(()=>WorkspaceLayout.closeInspector());
  const shortPanel=page.locator('.progress-request-view[data-progress-run-id="'+shortRun+'"]'),shortCaptures=[];
  for(const theme of ['light','dark']){
   await snapshot('response-footer-simple-'+theme,1100,theme);
   const metrics=await verifyFooter(shortRun);assert(metrics.metadataText.includes('4초 소요'));
   await page.locator('#conversation').screenshot({path:path.join(output,'request-footer-simple-'+theme+'.png'),animations:'disabled'});
   shortCaptures.push({theme,expanded:false,metrics});
  }
  await shortPanel.locator('.progress-summary').click();await shortPanel.locator('.progress-records').waitFor();
  assert.equal(await shortPanel.locator('.progress-records pre').count(),0);
  for(const theme of ['dark','light']){
   await snapshot('response-footer-simple-open-'+theme,1100,theme);
   await page.locator('#conversation').screenshot({path:path.join(output,'request-footer-simple-open-'+theme+'.png'),animations:'disabled'});
   shortCaptures.push({theme,expanded:true,metrics:await verifyFooter(shortRun)});
  }
  assert.deepEqual(errors,[]);
  assert.equal(calls.some(call=>['/api/connect','/api/create','/api/send'].includes(call.path)),false);
  const report={passed:true,fixture:'Actual frontend; synthetic requests, tool evidence and API. No user state or CLI.',sourceHashes:Object.fromEntries(['app.js','request-timing.js','progress-view.js','progress-view.css','request-timing.css'].map(file=>[file,crypto.createHash('sha256').update(fs.readFileSync(path.resolve('local_app/web',file))).digest('hex')])),checks:['readable records contain short human summaries with no JSON command CSV code-fence dump','task command notification is summarized as additional work completed','inline request scope','request footers follow final answer before next request','compact borderless request metadata row at 320 700 1440','completed timing is inside request record summary with accessible description','independent disclosure','lazy history fetch','raw assistant task Read Skill MCP and PowerShell input/output exact original text and sequence','raw multiline JSON and fenced code unchanged','non-shell request raw output is not empty','request and whole raw scope match stored events','independent readable/raw modes survive same-session restore and retain separate reading positions','record visibility after status refresh','current backend duration summary uses seconds in both modes','readable and raw light and dark at 320 700 1440','same-session work-area and request-record reading scroll retained','timestamped restored order including execution card','live interleave and late tool result including execution card','open activity retained on completion','recorded English tool names and distinct kind colors','all history real center click and simultaneous open with request records','latest-response real click enables following and reaches bottom after layout settles','stopped request without assistant retains record with timing inside summary without repeated reorder','live metadata has no invented duration or visible clock and becomes a stable completed duration','mouse press through late response insertion keeps record button and click delivery','error without assistant keeps its request record available','no page errors','no work execution'],readable:{first:readableFirst.summaries,second:readableSecond.summaries,whole:readableWhole.summaries},raw:{first:rawFirst.map(row=>row.seq),second:rawSecond.map(row=>row.seq),whole:rawWhole.map(row=>row.seq)},panelCaptures,footerLayouts,shortCaptures,progressCalls,readingBefore,readingAfter,restoredOrder,live,stopped,failed,pointerRefresh,wholeSummaryHit,latestJump,colors,snapshots,pageErrors:errors};
  report.functionalChecksPassed=recordScrollStable;report.passed=wholeSummaryHit.centerHitsSummary&&recordScrollStable;
  report.readingWarnings=recordScrollStable?[]:[{control:'request record scroll',before:readingBefore.recordTop,after:readingAfter.recordTop,detail:'The same-session selection changed the scroll position inside an open request record.'}];
  report.pointerWarnings=wholeSummaryHit.centerHitsSummary?[]:[{control:'whole history summary',coveredBy:wholeSummaryHit.centerHitId,detail:'Center click is covered; the exposed title at the left remains clickable.'}];
  fs.writeFileSync(path.join(output,'response-ui-checks.json'),JSON.stringify(report,null,2));console.log(JSON.stringify({passed:report.passed,functionalChecksPassed:report.functionalChecksPassed,pointerWarnings:report.pointerWarnings,readingWarnings:report.readingWarnings,output,checks:report.checks,snapshots:snapshots.map(({name,documentOverflow,workOverflow})=>({name,documentOverflow,workOverflow}))}));
  if(!report.passed)process.exitCode=1;
 }finally{if(f)await f.finish();await browser.close();}
}
run().catch(error=>{console.error(error);process.exitCode=1;});
