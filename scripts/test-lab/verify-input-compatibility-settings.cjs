/* Real shipped page/modules in a fresh headless browser, with authenticated local route fixtures.
 * This checks settings rendering and HTTP state handling, not native mouse delivery or Win10 compatibility.
 * No persistent browser profile, native input, product server, Claude request, or user data is used.
 */
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),crypto=require('node:crypto');
const assert=require('node:assert/strict');
const {chromium}=require(process.env.WORKSPACE_PLAYWRIGHT_PATH||path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'));
const repo=path.resolve(__dirname,'../..'),web=path.join(repo,'local_app/web');
const outputIndex=process.argv.indexOf('--output');
if(outputIndex<0||!process.argv[outputIndex+1])throw new Error('Specify --output <new evidence directory>');
const output=path.resolve(process.argv[outputIndex+1]);
if(fs.existsSync(output)&&fs.readdirSync(output).length)throw new Error('Evidence directory must be new or empty');
fs.mkdirSync(output,{recursive:true});
const origin='http://input-compatibility.test',token=crypto.randomBytes(24).toString('hex');
const calls=[],pageErrors=[],checks=[],screenshots=[],geometry=[];
const sourceFiles=['local_app/web/index.html','local_app/web/app.js','local_app/web/app.css','local_app/web/input-compatibility.js','local_app/web/input-compatibility.css'];
const hashes=()=>sourceFiles.map(file=>({file,sha256:crypto.createHash('sha256').update(fs.readFileSync(path.join(repo,file))).digest('hex')}));
const sourceHashes=hashes();
const rows=[{id:'fixture-work',kind:'work',title:'설정 화면 시험',workspace:'C:/fixture/settings',state:'idle',trusted:true,created:1,updated:1,seq:0,messages:[],requests:[],artifacts:[],toolActivity:[],executions:[]}];
const desktop={preferences:{enabled:false},inbox:[],unreadCount:0};
let enabled=true,automatic=true,legacyOff=false,applied=false,available=true,canEnable=true,override=null,failRead=false,failWrite=false,pendingWrite=null;
const snapshot=()=>({mode:automatic?'auto':legacyOff?'legacy-off':enabled?'on':'off',enabled,applied,requested:override===null?enabled:override,
  restartRequired:typeof applied==='boolean'&&applied!==(override===null?enabled:override),
  available,canEnable,override,automatic:automatic&&override===null,requestedKnown:true,source:override!==null?'environment':automatic?'default':'preference',
  reason:canEnable?null:'앱의 현재 입력 상태를 확인하지 못해 다시 켤 수 없어요.',warning:null,
  environment:{fixture:true}});
const result={schemaVersion:1,startedUtc:new Date().toISOString(),complete:false,passed:false,
  scope:'Headless full-page settings integration with mocked HTTP. No native input or product environment validation.',
  nativeInputUsed:false,productionProfileUsed:false,realBackendUsed:false,
  sourceHashes,checks,screenshots,geometry,pageErrors};
let browser,context,page;
async function record(name,fn){await fn();checks.push({name,passed:true});}
async function click(suffix){await page.locator('#input-compatibility-'+suffix).evaluate(el=>el.click());}
async function idle(){await page.waitForFunction(()=>document.getElementById('input-compatibility-section')?.getAttribute('aria-busy')==='false');}
async function state(){return page.locator('#input-compatibility-section').evaluate(section=>{
  const el=name=>document.getElementById('input-compatibility-'+name);
  return {current:el('current').textContent,saved:el('saved').textContent,next:el('next').textContent,
    draft:el('toggle').getAttribute('aria-pressed'),message:el('message').textContent,reason:el('reason').textContent,
    restart:!el('restart').hidden,disabled:Object.fromEntries(['auto','toggle','save','restore','refresh'].map(name=>[name,el(name).getAttribute('aria-disabled')==='true'])),
    busy:section.getAttribute('aria-busy'),focused:document.activeElement?.id};
});}
async function refresh(){await page.evaluate(()=>WorkspaceInputCompatibility.refresh());await idle();}
async function shot(name){
  await page.locator('#input-compatibility-section').scrollIntoViewIfNeeded();
  await page.evaluate(()=>document.fonts.ready);
  const file=name+'.png';await page.locator('#input-compatibility-section').screenshot({path:path.join(output,file)});
  screenshots.push({file,sha256:crypto.createHash('sha256').update(fs.readFileSync(path.join(output,file))).digest('hex')});
}
(async()=>{
  try{
    browser=await chromium.launch({headless:true,executablePath:process.env.WORKSPACE_BROWSER||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
    context=await browser.newContext({viewport:{width:1440,height:1000},deviceScaleFactor:1,serviceWorkers:'block'});
    page=await context.newPage();page.setDefaultTimeout(10000);
    result.browserVersion=browser.version();
    page.on('pageerror',error=>pageErrors.push(error.message));
    await page.route('**/*',async route=>{
      const request=route.request(),url=new URL(request.url()),name=url.pathname;
      if(url.origin!==origin)return route.abort('blockedbyclient');
      if(!name.startsWith('/api/')){
        const file=path.resolve(web,name==='/'?'index.html':name.slice(1));
        if(!file.startsWith(web+path.sep)||!fs.existsSync(file)||!fs.statSync(file).isFile())return route.fulfill({status:404,body:'missing fixture asset'});
        return route.fulfill({body:fs.readFileSync(file),contentType:({'.html':'text/html','.js':'text/javascript','.css':'text/css','.woff':'font/woff','.woff2':'font/woff2','.png':'image/png','.svg':'image/svg+xml','.ico':'image/x-icon'})[path.extname(file)]||'application/octet-stream'});
      }
      const authenticated=request.headers().authorization==='Bearer '+token;
      const body=request.postData()?request.postDataJSON():null;
      calls.push({path:name,method:request.method(),authenticated,body:name==='/api/input-compatibility'?body:undefined});
      if(!authenticated)return route.fulfill({status:401,json:{error:'Fixture authentication required'}});
      if(name==='/api/input-compatibility'){
        if(request.method()==='POST'){
          if(pendingWrite)await pendingWrite;
          if(failWrite)return route.fulfill({status:503,json:{error:'시험용 저장 실패'}});
          if(!body||Object.keys(body).length!==1||!['auto','on','off'].includes(body.mode))return route.fulfill({status:400,json:{error:'Invalid fixture preference'}});
          if(body.mode!=='off'&&(!available||!canEnable||override!==null))return route.fulfill({status:400,json:{error:'Unconfirmed fixture input state'}});
          enabled=body.mode!=='off';automatic=body.mode==='auto';legacyOff=false;
        }else if(failRead)return route.fulfill({status:503,json:{error:'시험용 상태 조회 실패'}});
        return route.fulfill({json:snapshot()});
      }
      let value={ok:true};
      if(name==='/api/bootstrap')value={sessions:rows,demo:false,appearance:{theme:'light'},executionMode:'normal',chatAttachmentPolicy:{extensions:['.txt']},sessionGroups:{groups:[],assignments:{},revision:0},appUpdate:{autoCheck:false},runtime:{entry:'fixture'},inputCompatibility:snapshot()};
      else if(name==='/api/drafts')value=request.method()==='GET'?{entries:[],selectedId:'home'}:{revision:1};
      else if(name==='/api/attention')value={items:[],total:0,native:{},desktop,sessions:rows};
      else if(name==='/api/notifications')value={desktop};
      else if(name==='/api/session')value=rows[0];
      else if(name==='/api/files')value={files:[]};
      else if(name==='/api/results')value={artifacts:[],lastRunId:null};
      else if(name==='/api/dispatch')value={queue:[],schedules:[],policy:{},steer:{supported:false}};
      else if(name==='/api/events'){await new Promise(resolve=>setTimeout(resolve,150));value={events:[]};}
      return route.fulfill({json:value});
    });
    await page.goto(origin+'/#token='+token);
    await page.waitForFunction(()=>globalThis.WorkspaceStartupHealth?.snapshot().missing.length===0);
    await record('full shipped page opens settings with authenticated request',async()=>{
      await page.locator('#settings-open').evaluate(el=>el.click());
      await page.waitForFunction(()=>document.getElementById('input-compatibility-current')?.textContent==='기존 방식');
      const s=await state();assert.equal(s.saved,'자동');assert.equal(s.next,'호환 방식');assert.equal(s.disabled.toggle,false);
      assert.equal(calls.filter(row=>row.path==='/api/input-compatibility').length,1);
      assert.ok(calls.every(row=>row.authenticated));
    });
    await record('default use can be saved off before manual reenable',async()=>{
      await click('restore');await click('save');await idle();const s=await state();
      assert.equal(enabled,false);assert.equal(automatic,false);assert.equal(s.saved,'사용 안 함');assert.equal(s.next,'기존 방식');
    });
    const initialPosts=calls.filter(row=>row.path==='/api/input-compatibility'&&row.method==='POST').length;
    await record('draft remains separate from saved, current, and next states',async()=>{
      await click('toggle');const s=await state();assert.equal(s.draft,'true');
      assert.equal(s.saved,'사용 안 함');assert.equal(s.current,'기존 방식');assert.equal(s.next,'기존 방식');
      assert.equal(calls.filter(row=>row.path==='/api/input-compatibility'&&row.method==='POST').length,initialPosts);
    });
    await record('one explicit save, busy guard, focus retention, and restart notice',async()=>{
      let release;pendingWrite=new Promise(resolve=>{release=resolve;});
      await page.locator('#input-compatibility-save').evaluate(el=>el.focus());await click('save');
      await page.waitForFunction(()=>document.getElementById('input-compatibility-section').getAttribute('aria-busy')==='true');
      await click('save');await click('restore');await click('toggle');
      const s=await state();assert.equal(s.focused,'input-compatibility-save');assert.equal(s.disabled.save,true);assert.equal(s.draft,'true');
      release();pendingWrite=null;await idle();
      assert.equal(calls.filter(row=>row.path==='/api/input-compatibility'&&row.method==='POST').length,initialPosts+1);
      const saved=await state();assert.equal(saved.saved,'항상 사용');assert.equal(saved.current,'기존 방식');assert.equal(saved.next,'호환 방식');assert.equal(saved.restart,true);
      assert.equal(saved.message,'선택을 저장했어요.');
      assert.match(await page.locator('#input-compatibility-restart').textContent(),/완전히 종료한 뒤 다시 실행/);
      await shot('allowed-on-awaiting-restart');
    });
    await record('restore persists off without automatic restart or work interruption',async()=>{
      await click('restore');await click('save');await idle();const s=await state();assert.equal(enabled,false);assert.equal(s.saved,'사용 안 함');assert.equal(s.next,'기존 방식');
      assert.equal(calls.some(row=>['/api/quit','/api/stop','/api/create','/api/send','/api/connect','/api/native/restart'].includes(row.path)),false);
    });
    await record('unconfirmed host still allows saved preference to be disabled',async()=>{
      enabled=true;applied=true;available=false;canEnable=false;await refresh();
      assert.equal((await state()).disabled.restore,false);await click('restore');await click('save');await idle();
      const s=await state();assert.equal(s.saved,'사용 안 함');assert.equal(s.current,'호환 방식');assert.equal(s.next,'기존 방식');assert.equal(s.restart,true);assert.equal(s.disabled.toggle,true);
      await click('toggle');assert.equal((await state()).draft,'false');
      await shot('unconfirmed-host-off-awaiting-restart');
    });
    await record('failed save has unknown state and no false success',async()=>{
      enabled=false;applied=false;available=true;canEnable=true;await refresh();
      failWrite=true;await click('toggle');await click('save');await idle();
      const s=await state();assert.equal(enabled,false);assert.equal(s.saved,'확인하지 못함');assert.equal(s.current,'확인하지 못함');assert.equal(s.next,'확인하지 못함');
      assert.equal(s.disabled.save,true);assert.equal(s.disabled.refresh,false);assert.match(s.message,/저장을 확인하지 못했어요/);assert.doesNotMatch(s.message,/저장했어요/);
      await shot('failed-save-unknown');failWrite=false;await refresh();assert.equal((await state()).saved,'사용 안 함');
    });
    await record('failed read is unknown and refresh recovers',async()=>{
      failRead=true;await refresh();const s=await state();assert.equal(s.saved,'확인하지 못함');assert.equal(s.disabled.toggle,true);assert.match(s.message,/확인하지 못했어요/);
      failRead=false;await click('refresh');await idle();assert.equal((await state()).saved,'사용 안 함');
    });
    await record('test override keeps its next-run value while saving off',async()=>{
      override=true;enabled=true;applied=true;canEnable=false;await refresh();await click('restore');await click('save');await idle();
      const s=await state();assert.equal(s.saved,'사용 안 함');assert.equal(s.current,'호환 방식');assert.equal(s.next,'호환 방식');
      assert.equal(s.disabled.toggle,true);assert.match(s.message,/시험용 실행 설정이 우선/);
      override=null;enabled=false;applied=false;canEnable=true;await refresh();
    });
    await record('legacy setting is preserved until the user pins it or chooses automatic',async()=>{
      legacyOff=true;await refresh();assert.equal((await state()).saved,'이전 설정(끔)');
      assert.match((await state()).reason,/입력 복구에 성공/);await shot('legacy-off');
      await click('restore');assert.equal(legacyOff,true);await click('save');await idle();
      assert.equal((await state()).saved,'사용 안 함');assert.equal(legacyOff,false);
      await click('auto');assert.equal(enabled,false);await click('save');await idle();
      assert.equal((await state()).saved,'자동');assert.equal(enabled,true);assert.equal(automatic,true);
      applied=true;await refresh();
    });
    for(const width of [1440,360])for(const theme of ['light','dark']){
      await record(`settings layout ${width}px ${theme} has no horizontal overflow`,async()=>{
        await page.setViewportSize({width,height:1000});await page.evaluate(theme=>{document.documentElement.dataset.theme=theme;},theme);
        await page.locator('#input-compatibility-section').scrollIntoViewIfNeeded();
        await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
        const data=await page.evaluate(()=>{
          const measure=id=>{const el=document.getElementById(id),r=el.getBoundingClientRect();return {x:r.x,right:r.right,width:r.width,clientWidth:el.clientWidth,scrollWidth:el.scrollWidth};};
          return {viewport:innerWidth,documentOverflow:document.documentElement.scrollWidth-innerWidth,dialog:measure('settings-dialog'),section:measure('input-compatibility-section'),controls:['auto','toggle','save','restore','refresh'].map(name=>({name,...measure('input-compatibility-'+name)}))};
        });
        assert.ok(data.documentOverflow<=2);assert.ok(data.dialog.x>=-1&&data.dialog.right<=width+1);assert.ok(data.dialog.scrollWidth-data.dialog.clientWidth<=2);assert.ok(data.section.scrollWidth-data.section.clientWidth<=2);
        assert.ok(data.controls.every(control=>control.x>=data.dialog.x&&control.right<=data.dialog.right+1));
        geometry.push({width,theme,...data});await shot(`settings-${width}-${theme}`);
      });
    }
    await record('50 settings reopen cycles issue one GET each without background polling',async()=>{
      const session=await context.newCDPSession(page);
      await session.send('Performance.enable');
      const heap=async()=>{
        await session.send('HeapProfiler.collectGarbage');
        const metrics=await session.send('Performance.getMetrics');
        return metrics.metrics.find(metric=>metric.name==='JSHeapUsedSize')?.value??null;
      };
      const beforeHeap=await heap();
      const reads=()=>calls.filter(row=>row.path==='/api/input-compatibility'&&row.method==='GET').length;
      const beforeReads=reads();
      for(let iteration=0;iteration<50;iteration++){
        await page.locator('#settings-close').evaluate(el=>el.click());
        await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(resolve)));
        const before=reads();
        await page.locator('#settings-open').evaluate(el=>el.click());
        await page.waitForFunction(()=>document.getElementById('input-compatibility-toggle').getAttribute('aria-disabled')==='false');
        await idle();assert.equal(reads(),before+1,`GET count for reopen ${iteration+1}`);
      }
      await page.locator('#settings-close').evaluate(el=>el.click());
      const lastRead=reads();await page.evaluate(()=>new Promise(resolve=>setTimeout(resolve,350)));
      assert.equal(reads(),lastRead,'closed settings must not poll');
      const afterHeap=await heap();await session.detach();
      result.reopenCycles={count:50,settingsGetRequests:reads()-beforeReads,closedObservationMs:350,closedAdditionalGets:reads()-lastRead};
      result.heap={source:'CDP Performance.getMetrics JSHeapUsedSize after explicit GC',beforeBytes:beforeHeap,afterBytes:afterHeap,
        deltaBytes:beforeHeap===null||afterHeap===null?null:afterHeap-beforeHeap,
        limitation:'Short fixture check with 50 reopen cycles. Not a long-term leak or native process memory assessment.'};
    });
    await record('all API calls authenticated, no script errors, shipped sources unchanged',async()=>{
      assert.ok(calls.every(row=>row.authenticated));assert.deepEqual(pageErrors,[]);assert.deepEqual(hashes(),sourceHashes);
    });
    result.complete=true;result.passed=true;
  }catch(error){result.error={name:error.name,message:error.message};process.exitCode=1;}
  finally{
    result.finishedUtc=new Date().toISOString();result.settingsRequests=calls.filter(row=>row.path==='/api/input-compatibility');
    result.sideEffectRequests=calls.filter(row=>['/api/quit','/api/stop','/api/create','/api/send','/api/connect','/api/native/restart'].includes(row.path));
    await context?.close().catch(()=>{});await browser?.close().catch(()=>{});
    fs.writeFileSync(path.join(output,'settings-checks.json'),JSON.stringify(result,null,2)+'\n');
    console.log(JSON.stringify({complete:result.complete,passed:result.passed,checks:checks.length,screenshots:screenshots.length,pageErrors,error:result.error}));
  }
})();
