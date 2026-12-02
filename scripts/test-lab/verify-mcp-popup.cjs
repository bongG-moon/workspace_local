/* Full shipped page in a fresh headless browser with authenticated HTTP fixtures.
 * This checks MCP popup rendering and local UI requests, not a live MCP server,
 * Claude session, native input delivery, or an installed product profile.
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
const origin='http://mcp-popup.test',token=crypto.randomBytes(24).toString('hex');
const calls=[],pageErrors=[],consoleErrors=[],checks=[],screenshots=[],geometry=[];
const sourceFiles=['local_app/web/index.html','local_app/web/app.js','local_app/web/app.css',
  'local_app/web/customizations.js','local_app/web/composer.js','local_app/web/appearance.js'];
const hashes=()=>sourceFiles.map(file=>({file,sha256:crypto.createHash('sha256').update(fs.readFileSync(path.join(repo,file))).digest('hex')}));
const sourceHashes=hashes();
const servers=[{name:'sample-files',status:'connected',description:'시험용 자료 검색 연결'},
  {name:'sample-calendar',status:'needs-auth',description:'시험용 일정 연결'},
  {name:'sample-report',status:'failed',description:'시험용 보고서 연결'}];
const tools=Array.from({length:35},(_,index)=>({name:`mcp__sample-files__read_${index+1}`,
  kind:'mcp',server:'sample-files',description:`시험용 자료 읽기 ${index+1}`}));
let reported=true,runtimeState='live';
const catalog=()=>({schemaVersion:1,sessionId:'fixture-work',status:runtimeState,notice:'시험용 연결 보고',
  runtime:{state:runtimeState,groups:{mcp:{reported,items:reported?servers:[],limited:false},
    tools:{reported:true,items:tools,limited:false}}},installed:{state:'discovered',skills:[]},warnings:[]});
const customization=()=>({scope:'local',settingsPath:'C:/fixture/mcp/.claude/settings.local.json',revision:'fixture-revision',
  notice:'시험용 저장 설정',skills:[{name:'sample-report-skill',description:'시험용 자료 요약 스킬',source:'user',visibility:'on',override:null,locked:false}],
  plugins:[{name:'sample-format@fixture',description:'시험용 서식 플러그인',enabled:true,locked:false}]});
const connection={connected:true,model:'fixture-model',skills:[],plugins:[],mcp:servers,tools,slashCommands:[],
  reported:{skills:true,plugins:true,mcp:true,tools:true,commands:true},capabilities:{}};
const row={id:'fixture-work',kind:'work',title:'MCP 팝업 확인용 업무',workspace:'C:/fixture/mcp',state:'done',
  trusted:true,created:1,updated:1,seq:0,messages:[],requests:[],artifacts:[],toolActivity:[],executions:[],connection};
const rows=[row],desktop={preferences:{enabled:false},inbox:[],unreadCount:0};
const result={schemaVersion:1,startedUtc:new Date().toISOString(),complete:false,passed:false,
  scope:'Headless full shipped page with authenticated mocked HTTP. No real backend, Claude, MCP server, native input, or production profile.',
  nativeInputUsed:false,productionProfileUsed:false,realBackendUsed:false,realMcpConnectionUsed:false,
  sourceHashes,checks,screenshots,geometry,pageErrors,consoleErrors};
let browser,context,page;
async function record(name,fn){await fn();checks.push({name,passed:true});}
async function waitMcp(){await page.locator('#customizations-mcp[aria-pressed="true"]').waitFor();
  await page.waitForFunction(()=>!document.getElementById('customizations-connect').disabled);}
async function shot(name){
  await page.evaluate(()=>document.fonts.ready);
  const file=name+'.png';await page.locator('#customizations-dialog').screenshot({path:path.join(output,file),animations:'disabled'});
  screenshots.push({file,sha256:crypto.createHash('sha256').update(fs.readFileSync(path.join(output,file))).digest('hex')});
}
(async()=>{
  try{
    browser=await chromium.launch({headless:true,executablePath:process.env.WORKSPACE_BROWSER||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
    context=await browser.newContext({viewport:{width:1440,height:1000},deviceScaleFactor:1,serviceWorkers:'block'});
    page=await context.newPage();page.setDefaultTimeout(10000);result.browserVersion=browser.version();
    page.on('pageerror',error=>pageErrors.push(error.message));
    page.on('console',message=>{if(message.type()==='error')consoleErrors.push(message.text());});
    await page.route('**/*',async route=>{
      const request=route.request(),url=new URL(request.url()),name=url.pathname;
      if(url.origin!==origin)return route.abort('blockedbyclient');
      if(!name.startsWith('/api/')){
        // Match the product server's favicon alias instead of inventing an asset.
        const file=path.resolve(web,name==='/'?'index.html':name==='/favicon.ico'?'app-icon.ico':name.slice(1));
        if(!file.startsWith(web+path.sep)||!fs.existsSync(file)||!fs.statSync(file).isFile())return route.fulfill({status:404,body:'missing fixture asset'});
        return route.fulfill({body:fs.readFileSync(file),contentType:({'.html':'text/html','.js':'text/javascript','.css':'text/css',
          '.woff':'font/woff','.woff2':'font/woff2','.png':'image/png','.svg':'image/svg+xml','.ico':'image/x-icon'})[path.extname(file)]||'application/octet-stream'});
      }
      const authenticated=request.headers().authorization==='Bearer '+token;
      const body=request.postData()?request.postDataJSON():null;
      calls.push({path:name,query:url.search,method:request.method(),authenticated,
        body:['/api/connect','/api/customizations','/api/send'].includes(name)?body:undefined});
      if(!authenticated)return route.fulfill({status:401,json:{error:'Fixture authentication required'}});
      let value={ok:true};
      if(name==='/api/bootstrap')value={sessions:rows,demo:false,appearance:{theme:'light'},executionMode:'normal',
        chatAttachmentPolicy:{extensions:['.txt']},sessionGroups:{groups:[],assignments:{},revision:0},appUpdate:{autoCheck:false},runtime:{entry:'fixture'}};
      else if(name==='/api/drafts')value=request.method()==='GET'?{entries:[],selectedId:'home'}:{revision:1};
      else if(name==='/api/attention')value={items:[],total:0,native:{},desktop,sessions:rows};
      else if(name==='/api/notifications')value={desktop};
      else if(name==='/api/session')value=row;
      else if(name==='/api/files')value={files:[]};
      else if(name==='/api/results')value={artifacts:[],lastRunId:null};
      else if(name==='/api/dispatch')value={queue:[],schedules:[],policy:{},steer:{supported:false}};
      else if(name==='/api/events'){await new Promise(resolve=>setTimeout(resolve,150));value={events:[]};}
      else if(name==='/api/completions')value={connectRequired:false,limited:false,items:[{id:'fixture-mcp-command',invocation:'/mcp',label:'/mcp',description:'MCP 연결 목록',supported:true}]};
      else if(name==='/api/capabilities')value=catalog();
      else if(name==='/api/customizations'){
        if(request.method()!=='GET')return route.fulfill({status:400,json:{error:'Fixture forbids setting mutations'}});
        value=customization();
      }else if(name==='/api/connect'){
        assert.deepEqual(body,{id:row.id,catalog:true});value={connection};
      }else if(name==='/api/send')return route.fulfill({status:400,json:{error:'Fixture forbids model requests'}});
      return route.fulfill({json:value});
    });
    await page.goto(origin+'/#token='+token);
    await page.waitForFunction(()=>globalThis.WorkspaceStartupHealth?.snapshot().missing.length===0);
    await record('select fixture task and open MCP from actual composer send',async()=>{
      await page.locator('.session-title-button').filter({hasText:row.title}).first().click();
      await page.waitForFunction(()=>document.getElementById('chat-title').textContent==='MCP 팝업 확인용 업무');
      await page.locator('#prompt').fill('/mcp');await page.locator('#send').click();await waitMcp();
      assert.equal(await page.locator('#customizations-dialog').evaluate(el=>el.open),true);
      assert.equal(await page.locator('#prompt').inputValue(),'');
      assert.equal(await page.locator('.customization-mcp-row').count(),3);
      assert.equal(calls.some(call=>call.path==='/api/send'),false);
      assert.equal(calls.some(call=>call.path==='/api/connect'),false);
      assert.equal(calls.filter(call=>call.path==='/api/capabilities').at(-1).query,'?id=fixture-work');
    });
    await record('real DOM shows statuses and lazily expands exact server tools',async()=>{
      const cards=page.locator('.customization-mcp-row');
      assert.match(await cards.nth(0).textContent(),/연결됨/);assert.match(await cards.nth(1).textContent(),/인증 필요/);
      assert.match(await cards.nth(2).textContent(),/연결 실패/);
      const details=cards.first().locator('details');assert.equal(await details.locator('p').count(),0);
      await details.locator('summary').click();await page.waitForFunction(()=>document.querySelector('.customization-mcp-row details').open);
      await page.waitForFunction(()=>document.querySelectorAll('.customization-mcp-row details p').length===30);
      assert.equal(await details.locator('p').count(),30);
      await details.getByRole('button',{name:'도구 더 보기'}).click();assert.equal(await details.locator('p').count(),35);
      await details.locator('summary').click();assert.equal(await details.evaluate(el=>el.open),false);
      await details.locator('summary').click();assert.equal(await details.locator('p').count(),35);
      await details.locator('summary').click();
      assert.equal(await page.locator('#customizations-scope-label').isVisible(),false);
      assert.equal(await page.locator('#customizations-apply').isVisible(),false);
    });
    await record('skill and plugin tabs reuse same dialog without changes or model request',async()=>{
      await page.locator('#customizations-skills').click();await page.getByText('sample-report-skill',{exact:true}).waitFor();
      assert.equal(await page.locator('#customizations-scope-label').isVisible(),true);
      assert.equal(await page.locator('#customizations-connect').isVisible(),false);
      await page.locator('#customizations-plugins').click();await page.getByText('sample-format@fixture',{exact:true}).waitFor();
      await page.locator('#customizations-mcp').click();await waitMcp();
      assert.equal(calls.some(call=>call.path==='/api/customizations'&&call.method==='POST'),false);
      assert.equal(calls.some(call=>call.path==='/api/send'),false);
    });
    await record('explicit connection check calls only selected task and returns to available controls',async()=>{
      await page.locator('#customizations-connect').click();
      await page.waitForFunction(()=>!document.getElementById('customizations-connect').disabled);
      assert.equal(calls.filter(call=>call.path==='/api/connect').length,1);
      assert.deepEqual(calls.find(call=>call.path==='/api/connect').body,{id:row.id,catalog:true});
      assert.equal(await page.locator('.customization-mcp-row').count(),3);
    });
    await record('reported unknown and last seen remain distinct in real DOM',async()=>{
      reported=false;await page.locator('#customizations-refresh').click();
      await page.getByText('서버 목록이 제공되지 않았어요. 연결된 서버가 0개라는 뜻은 아닙니다.',{exact:true}).waitFor();
      reported=true;runtimeState='last-seen';await page.locator('#customizations-refresh').click();
      await page.waitForFunction(()=>document.getElementById('customizations-status').textContent.includes('연결이 종료'));
      assert.match(await page.locator('.customization-mcp-row').first().textContent(),/마지막 확인: 연결됨/);
      runtimeState='live';await page.locator('#customizations-refresh').click();await waitMcp();
    });
    for(const width of [1440,360])for(const theme of ['light','dark']){
      await record(`MCP popup ${width}px ${theme} fits viewport and contains visible controls`,async()=>{
        await page.setViewportSize({width,height:1000});
        await page.evaluate(theme=>{document.documentElement.dataset.theme=theme;document.querySelector('#customizations-dialog .customizations-body').scrollTop=0;},theme);
        await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
        const data=await page.evaluate(()=>{
          const measure=el=>{const r=el.getBoundingClientRect();return {x:r.x,right:r.right,y:r.y,bottom:r.bottom,width:r.width,clientWidth:el.clientWidth,scrollWidth:el.scrollWidth};};
          const dialog=document.getElementById('customizations-dialog'),body=dialog.querySelector('.customizations-body');
          return {viewport:innerWidth,documentOverflow:document.documentElement.scrollWidth-innerWidth,
            dialog:measure(dialog),body:measure(body),rows:[...dialog.querySelectorAll('.customization-mcp-row')].map(measure),
            controls:[...dialog.querySelectorAll('button,input')].filter(el=>el.getClientRects().length&&getComputedStyle(el).visibility!=='hidden').map(el=>({id:el.id,...measure(el)}))};
        });
        assert.ok(data.documentOverflow<=2);assert.ok(data.dialog.x>=-1&&data.dialog.right<=width+1);
        assert.ok(data.dialog.scrollWidth-data.dialog.clientWidth<=2);assert.ok(data.body.scrollWidth-data.body.clientWidth<=2);
        assert.ok(data.rows.every(item=>item.scrollWidth-item.clientWidth<=2));
        assert.ok(data.controls.every(item=>item.x>=data.dialog.x-1&&item.right<=data.dialog.right+1));
        geometry.push({width,theme,...data});await shot(`mcp-popup-${width}-${theme}`);
      });
    }
    await record('no model calls, settings writes, script errors, or source drift',async()=>{
      assert.ok(calls.every(call=>call.authenticated));assert.deepEqual(pageErrors,[]);assert.deepEqual(consoleErrors,[]);
      assert.equal(calls.some(call=>['/api/send','/api/trust','/api/restart-connection','/api/stop'].includes(call.path)),false);
      assert.equal(calls.some(call=>call.path==='/api/customizations'&&call.method==='POST'),false);
      assert.deepEqual(hashes(),sourceHashes);
    });
    result.complete=true;result.passed=true;
  }catch(error){result.error={name:error.name,message:error.message};process.exitCode=1;
    if(page)await page.screenshot({path:path.join(output,'failure-page.png'),fullPage:true}).catch(()=>{});
  }finally{
    result.finishedUtc=new Date().toISOString();result.catalogRequests=calls.filter(call=>['/api/capabilities','/api/customizations','/api/connect'].includes(call.path));
    result.apiRequestCount=calls.length;result.allRequestsAuthenticated=calls.every(call=>call.authenticated);
    await context?.close().catch(()=>{});await browser?.close().catch(()=>{});
    fs.writeFileSync(path.join(output,'mcp-popup-checks.json'),JSON.stringify(result,null,2)+'\n');
    console.log(JSON.stringify({complete:result.complete,passed:result.passed,checks:checks.length,screenshots:screenshots.length,pageErrors,consoleErrors,error:result.error}));
  }
})();
