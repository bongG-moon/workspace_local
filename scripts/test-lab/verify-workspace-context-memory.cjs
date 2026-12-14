/* On each build use an independent demo profile and the same navigation workload.
 * node scripts/test-lab/verify-workspace-context-memory.cjs [--baseline <checkout>] [--output <dir>]
 * --baseline points at a checkout containing local_app/ without the header meter.
 * Only the demo browser receives a synthetic session and token sample.
 */
'use strict';
const fs=require('node:fs'), path=require('node:path'), os=require('node:os'), assert=require('node:assert/strict');
const {spawn}=require('node:child_process'), {once}=require('node:events'), readline=require('node:readline');
const modules=path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules');
if(fs.existsSync(modules)){process.env.NODE_PATH=[process.env.NODE_PATH,modules].filter(Boolean).join(path.delimiter);require('node:module').Module._initPaths();}
const {chromium}=require(process.env.WORKSPACE_PLAYWRIGHT_PATH||'playwright');
const repo=path.resolve(__dirname,'../..'),args=process.argv.slice(2);
const option=(name,fallback)=>args.includes(name)?args[args.indexOf(name)+1]:fallback;
const output=path.resolve(option('--output',path.join(repo,'build/validation/context-memory-053')));
const baseline=args.includes('--baseline'), source=path.resolve(option('--baseline',repo));
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function run(){
  const server=spawn(process.env.PYTHON||'python',['-X','utf8','-B',path.join(__dirname,'serve-message-library-fixture.py'),'--source',source],
    {cwd:repo,windowsHide:true,stdio:['pipe','pipe','inherit']});
  const lines=readline.createInterface({input:server.stdout})[Symbol.asyncIterator]();
  const read=async()=>{const line=await lines.next();if(line.done)throw Error('fixture exited');return JSON.parse(line.value)};
  const samples=[], errors=[], requests={};
  let browser;
  try {
    const {ids,url}=await read();
    browser=await chromium.launch({headless:true,...(process.env.WORKSPACE_BROWSER?{executablePath:process.env.WORKSPACE_BROWSER}:{channel:'msedge'})});
    const page=await browser.newPage({viewport:{width:1540,height:962}});
    page.on('pageerror',e=>errors.push(e.message));
    page.on('response',r=>{if(r.status()>=400)errors.push(new URL(r.url()).pathname+' '+r.status())});
    page.on('request',r=>{const p=new URL(r.url()).pathname;requests[p]=(requests[p]||0)+1});
    page.setDefaultTimeout(6500);
    await page.goto(url);
    await page.waitForFunction(()=>globalThis.WorkspaceStartupHealth?.snapshot().missing.length===0 && sessions.length===5);
    await page.evaluate(async()=>{await document.fonts.ready;if(!boot.demo)throw Error('expected demo server');boot.demo=false});
    const cdp=await page.context().newCDPSession(page);
    async function measure(stage){
      await delay(600);
      await cdp.send('HeapProfiler.collectGarbage');
      const {usedSize}=await cdp.send('Runtime.getHeapUsage'), dom=await cdp.send('Memory.getDOMCounters');
      const connected=await page.evaluate(()=>document.getElementsByTagName('*').length);
      server.stdin.write('memory\n');
      const sample={stage,heapBytes:usedSize,...dom,connected,...await read()};
      samples.push(sample);console.log(JSON.stringify(sample));
    }
    async function navigate(pairs){
      for(let i=0;i<pairs;i++){
        await page.evaluate(async ids=>{
          for(const id of ids){
            if(!await selectSession(id)||active.id!==id)throw Error('navigation interrupted');
            Object.assign(active,{trusted:true,sessionId:'test-'+id,contextUsage:{usedTokens:198000,windowTokens:1000000,percent:20}});
            handleEvent({type:'status',data:{state:'done',runId:active.lastRunId}});
            if(document.getElementById('context-model'))handleEvent({type:'context_usage',data:{
              sessionId:active.sessionId,runId:active.lastRunId,
              contextUsage:{usedTokens:198000,windowTokens:220000,modelWindowTokens:1000000,percent:20}
            }});
          }
        },[ids.large,ids.tasks]);
      }
    }
    const meter=page.locator('#context-meter'),panel=page.locator('#context-panel');
    async function exercise(times){
      const target=baseline?page.locator('#session-id-copy'):meter;
      for(let i=0;i<times;i++){
        await target.hover();
        if(!baseline)await panel.waitFor({state:'visible'});
        if(i%2===0)await page.keyboard.press('Escape');
        await page.mouse.move(10,90);
        if(!baseline)await panel.waitFor({state:'hidden'});
      }
    }
    await navigate(4);
    assert.equal(await meter.count(),baseline?0:1);
    if(!baseline){
      assert.equal(await page.locator('#context-percent').textContent(),'20%');
      assert.equal(await page.locator('#context-ring').getAttribute('stroke-dasharray'),'19.8 100');
      assert.equal(await page.locator('#context-control').getAttribute('data-level'),'normal');
      assert.equal(await page.locator('#context-notice').isVisible(),false);
      await meter.hover();
      await panel.waitFor({state:'visible'});
      assert.equal(await page.locator('#context-basis').isVisible(),true);
      assert.equal(await page.locator('#context-basis').innerText(),'모델 전체 기준');
      assert.equal(await page.locator('#context-notice-basis').textContent(),'모델 전체 기준');
      assert.equal(await page.locator('#context-count').innerText(),'198,000 / 1,000,000 토큰');
      assert.equal(await page.locator('#context-remaining').innerText(),'80% 남음');
      assert.equal(await page.locator('#context-model').isVisible(),true);
      assert.equal(await page.locator('#context-model').innerText(),'자동 압축 기준 220,000 토큰');
      await page.mouse.move(10,90);
      await panel.waitFor({state:'hidden'});
    }
    await exercise(4);
    await measure('warm');
    for(let n=1;n<=3;n++){await navigate(10);await measure('switch'+n*20)}
    for(let n=1;n<=3;n++){await exercise(30);await measure('hover'+n*30)}
    await delay(2400);
    await measure('settled');
    for(const route of ['/api/session/context-notice','/api/session/continue','/api/send'])assert.equal(requests[route]||0,0,route);
    assert.deepEqual(errors,[]);
    fs.mkdirSync(output,{recursive:true});
    fs.writeFileSync(path.join(output,baseline?'before.json':'after.json'),JSON.stringify({browser:browser.version(),samples,requests,errors},null,2));
  } finally {
    await browser?.close();
    server.stdin.end('stop\n');
    if(server.exitCode===null)await once(server,'exit');
  }
}
run().catch(e=>{console.error(e);process.exitCode=1});
