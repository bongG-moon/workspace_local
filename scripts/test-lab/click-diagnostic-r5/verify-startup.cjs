'use strict';
// Isolated real-browser startup/recording checks. No app API or user data.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '../../..');
const stage = path.resolve(process.argv[2] || path.join(root, 'build/click-diagnostic-0.23.49-r5'));
const output = process.argv[3] ? path.resolve(process.argv[3]) : null;
const source = fs.readFileSync(path.join(stage, 'local_app/web/click-diagnostic.js'), 'utf8');
const checks = [];
const check = (label, callback) => { callback(); checks.push(label); console.log('PASS ' + label); };

(async () => {
  const browser = await chromium.launch({headless:true, channel:'msedge'});
  const page = await browser.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(String(error)));
  try {
    await page.setContent('<!doctype html><html><body><main><button id="new-work">업무 버튼</button><label><input id="trust" type="checkbox">신뢰</label></main></body></html>');
    const absent = await page.evaluate(() => typeof window.AXClickDiagnostic);
    check('Delayed module is absent before loading', () => assert.equal(absent,'undefined'));
    await page.evaluate(() => {
      const native = {frame:requestAnimationFrame, timeout:setTimeout, interval:setInterval, clear:clearInterval};
      window.__timing = {frames:0, timeouts:0, intervals:0, activeIntervals:new Set()};
      window.requestAnimationFrame = fn => { __timing.frames++; return native.frame.call(window,fn); };
      window.setTimeout = (...args) => { __timing.timeouts++; return native.timeout.apply(window,args); };
      window.setInterval = (...args) => { __timing.intervals++; const id=native.interval.apply(window,args); __timing.activeIntervals.add(id); return id; };
      window.clearInterval = id => { __timing.activeIntervals.delete(id); return native.clear.call(window,id); };
      window.__lateObservers=[];
      window.PerformanceObserver=class {
        static supportedEntryTypes=['longtask'];
        constructor(callback){ this.callback=callback; __lateObservers.push(callback); }
        observe(){}
        disconnect(){}
      };
    });
    await page.addScriptTag({content:source});
    let snap = await page.evaluate(() => AXClickDiagnostic.snapshot());
    check('Ready module identifies version and never-started state', () => {
      assert.equal(snap.diagnosticVersion,'click-5'); assert.equal(snap.ready,true);
      assert.equal(snap.sessionId,''); assert.equal(snap.hasRecording,false); assert.equal(snap.recording,false);
      assert.equal(snap.eventCount,0); assert.equal(snap.evidence.input,'not_recorded');
      assert.equal(snap.evidence.testHandler,'not_recorded'); assert.equal(snap.evidence.frameCallback,'not_recorded');
      assert.equal(snap.evidence.physicalDisplay,'not_recorded');
    });
    const uncaptured = await page.evaluate(() => {
      for(let i=0;i<46;i++) AXClickDiagnostic.test('host_script');
      return {snap:AXClickDiagnostic.snapshot(), timing:{...__timing,activeIntervals:__timing.activeIntervals.size}};
    });
    check('46 test attempts without capture do not become recorded evidence or callbacks', () => {
      assert.equal(uncaptured.snap.hasRecording,false); assert.equal(uncaptured.snap.testCount,0);
      assert.equal(uncaptured.snap.eventCount,0); assert.equal(uncaptured.snap.counters.testHandler,0);
      assert.equal(uncaptured.snap.evidence.input,'not_recorded');
      assert.deepEqual(uncaptured.timing,{frames:0,timeouts:0,intervals:0,activeIntervals:0});
    });
    snap = await page.evaluate(() => AXClickDiagnostic.start('expired',Date.now()-1));
    check('Expired start cannot create a recording', () => {
      assert.equal(snap.startError,'expired');assert.equal(snap.recording,false);assert.equal(snap.hasRecording,false);assert.equal(snap.sessionId,'');
    });
    const invalid = await page.evaluate(() => [AXClickDiagnostic.start('',Date.now()+10000),AXClickDiagnostic.start('valid',NaN)]);
    check('Invalid native start arguments fail without capturing', () => {
      assert.equal(invalid[0].startError,'invalid_session'); assert.equal(invalid[1].startError,'invalid_deadline');
      assert.equal(invalid[0].hasRecording,false); assert.equal(invalid[1].hasRecording,false);
    });
    snap = await page.evaluate(() => AXClickDiagnostic.start('session-a',Date.now()+10000));
    check('Ready start acknowledges exact native session', () => {
      assert.equal(snap.sessionId,'session-a');assert.equal(snap.recording,true);assert.equal(snap.hasRecording,true);assert.equal(snap.eventCount,1);
    });
    await page.locator('#click-diagnostic-test').click();
    await page.locator('#trust').click();
    await page.waitForTimeout(220);
    const beforeRetry = await page.evaluate(() => AXClickDiagnostic.snapshot());
    snap = await page.evaluate(() => AXClickDiagnostic.start('session-a',Date.now()+10000));
    check('Same-session retries preserve clicks, test handlers and initial start', () => {
      assert.equal(snap.testCount,1);assert.ok(snap.counters.clicks>=2);assert.ok(snap.counters.testFrameCallbacks>=1);
      assert.equal(snap.eventCount,beforeRetry.eventCount);assert.deepEqual(snap.counters,beforeRetry.counters);
      assert.deepEqual(snap.events,undefined);assert.equal(beforeRetry.events.filter(row=>row.kind==='start').length,1);
    });
    snap = await page.evaluate(() => AXClickDiagnostic.stop('host_stop','session-a'));
    const stopped = await page.evaluate(() => AXClickDiagnostic.snapshot());
    check('Stop preserves a valid completed capture', () => {
      assert.equal(snap.recording,false); assert.equal(snap.hasRecording,true); assert.equal(snap.sessionId,'session-a');
      assert.equal(stopped.events.at(-1).kind,'stop'); assert.equal(stopped.evidence.input,'page_received_some_input');
    });
    const afterStop = await page.evaluate(() => {
      const before={frames:__timing.frames,timeouts:__timing.timeouts,intervals:__timing.intervals};
      for(let i=0;i<46;i++)AXClickDiagnostic.test('host_script');
      AXClickDiagnostic.mark();
      document.querySelector('#trust').click();
      const observed=document.querySelector('#click-diagnostic-observed');observed.value='not_visible';observed.dispatchEvent(new Event('change',{bubbles:true}));
      document.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
      document.dispatchEvent(new WheelEvent('wheel',{bubbles:true}));
      for(const callback of __lateObservers)callback({getEntries:()=>[{duration:777}]});
      const after={frames:__timing.frames,timeouts:__timing.timeouts,intervals:__timing.intervals};
      return {before,after,active:__timing.activeIntervals.size};
    });
    await page.waitForTimeout(1150);
    snap = await page.evaluate(() => AXClickDiagnostic.snapshot());
    check('Stopped events, counters, observation and callbacks stay frozen', () => {
      assert.deepEqual(snap.events,stopped.events);assert.deepEqual(snap.counters,stopped.counters);
      assert.equal(snap.testCount,stopped.testCount);assert.equal(snap.visualObservation,stopped.visualObservation);
      assert.equal(snap.elapsedMs,stopped.elapsedMs);assert.deepEqual(afterStop.before,afterStop.after);assert.equal(afterStop.active,0);
    });
    snap = await page.evaluate(() => AXClickDiagnostic.start('session-a',Date.now()+10000));
    check('Late retry cannot reopen a stopped session', () => {
      assert.equal(snap.recording,false);assert.equal(snap.eventCount,stopped.eventCount);assert.equal(snap.testCount,stopped.testCount);
    });
    snap = await page.evaluate(() => AXClickDiagnostic.start('session-b',Date.now()+10000));
    check('Fresh session resets only its capture evidence', () => {
      assert.equal(snap.recording,true);assert.equal(snap.sessionId,'session-b');assert.equal(snap.testCount,0);
      assert.equal(snap.eventCount,1);assert.equal(snap.counters.clicks,0);assert.equal(snap.visualObservation,'unknown');
    });
    snap = await page.evaluate(() => AXClickDiagnostic.stop('host_cancel','session-a'));
    check('Stale-session stop cannot stop a newer capture', () => {
      assert.equal(snap.recording,true);assert.equal(snap.sessionId,'session-b');assert.equal(snap.eventCount,1);
    });
    snap = await page.evaluate(() => AXClickDiagnostic.start('session-a',Date.now()+10000));
    check('Retired-session start cannot erase a newer capture', () => {
      assert.equal(snap.startError,'stale_session');assert.equal(snap.recording,true);
      assert.equal(snap.sessionId,'session-b');assert.equal(snap.eventCount,1);
    });
    await page.evaluate(() => AXClickDiagnostic.stop('host_stop','session-b'));
    snap = await page.evaluate(() => AXClickDiagnostic.snapshot());
    check('A captured session with no input is distinct from never recorded', () => {
      assert.equal(snap.hasRecording,true);assert.equal(snap.recording,false);
      assert.equal(snap.evidence.input,'page_input_not_observed');assert.equal(snap.evidence.testHandler,'test_callback_not_observed');
      assert.equal(snap.counters.clicks,0);assert.equal(snap.eventCount,2);
    });
    const legacy = await page.evaluate(() => {
      const first=AXClickDiagnostic.start();AXClickDiagnostic.test();const second=AXClickDiagnostic.start();AXClickDiagnostic.stop();return {first,second};
    });
    check('No-argument lab starts remain fresh and backwards compatible', () => {
      assert.equal(legacy.first.recording,true);assert.notEqual(legacy.first.sessionId,legacy.second.sessionId);assert.equal(legacy.second.testCount,0);
    });

    // This page executes the module while the parser is still loading. The API
    // exists before DOMContentLoaded, so the native retry must wait for ready.
    const earlyPage=await browser.newPage();
    earlyPage.on('pageerror', error=>errors.push(String(error)));
    try {
      const inline=source.replace(/<\/script/gi,'<\\/script');
      await earlyPage.setContent('<!doctype html><html><head><script>'+inline+'</script><script>window.earlyStart=AXClickDiagnostic.start("early-session",Date.now()+10000);</script></head><body><main></main></body></html>');
      const early = await earlyPage.evaluate(() => ({attempt:earlyStart,now:AXClickDiagnostic.snapshot()}));
      check('API before DOM panel readiness does not claim a start', () => {
        assert.equal(early.attempt.ready,false);assert.equal(early.attempt.startError,'not_ready');
        assert.equal(early.attempt.recording,false);assert.equal(early.attempt.hasRecording,false);assert.equal(early.attempt.sessionId,'');
        assert.equal(early.now.ready,true);assert.equal(early.now.hasRecording,false);
      });
      const readyStart = await earlyPage.evaluate(() => AXClickDiagnostic.start('early-session',Date.now()+10000));
      check('Retry after DOM panel readiness starts the requested session', () => {
        assert.equal(readyStart.ready,true);assert.equal(readyStart.recording,true);assert.equal(readyStart.sessionId,'early-session');
      });
      const detached = await earlyPage.evaluate(() => {
        AXClickDiagnostic.stop('host_stop','early-session');document.querySelector('#click-diagnostic-panel').remove();return AXClickDiagnostic.start('detached-session',Date.now()+10000);
      });
      check('Detached panel cannot claim a newer session', () => {
        assert.equal(detached.ready,false);assert.equal(detached.recording,false);assert.equal(detached.sessionId,'early-session');assert.equal(detached.startError,'not_ready');
      });
    } finally { await earlyPage.close(); }
    check('No browser script errors', () => assert.deepEqual(errors,[]));
    const report={passed:true,diagnosticVersion:'click-5',scope:'Isolated Edge startup/state tests; no production app API, user data or actual Windows input-loss claims.',checks,sourceSha256:require('node:crypto').createHash('sha256').update(source).digest('hex')};
    if(output){fs.mkdirSync(output,{recursive:true});fs.writeFileSync(path.join(output,'startup-web-verification.json'),JSON.stringify(report,null,2));}
    console.log(JSON.stringify(report));
  } finally { await page.close();await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
