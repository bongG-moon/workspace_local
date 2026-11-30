'use strict';
// Controlled browser tests. These do not replay physical Windows input.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '../../..');
const stage = path.resolve(process.argv[2] || path.join(root, 'build/click-diagnostic-0.23.49-r5'));
const out = path.resolve(process.argv[3] || path.join(root, 'outputs/ax-click-diagnostic-0.23.49-r5'));
const source = fs.readFileSync(path.join(stage, 'local_app/web/click-diagnostic.js'), 'utf8');
const checks = [], errors = [], fixtures = [];
const check = (name, fn) => { fn(); checks.push(name); console.log('PASS ' + name); };
(async () => {
  const browser = await chromium.launch({headless:true, channel:'msedge'});
  async function fixture(before) {
    const page = await browser.newPage(); fixtures.push(page); page.on('pageerror', error => errors.push(String(error)));
    await page.setContent('<!doctype html><main><button id="new-work">private business content</button></main>');
    if (before) await page.evaluate(before);
    await page.addScriptTag({content: source});
    await page.evaluate(() => {
      window.emit = type => document.querySelector('#new-work').dispatchEvent(new PointerEvent(type, {
        bubbles: true, pointerId: 9, pointerType: 'mouse', isPrimary: true, button: 0,
        buttons: type === 'pointerdown' ? 1 : 0, clientX: 20, clientY: 20
      }));
    });
    return page;
  }
  const start = (page, id, mode = 'detailed') => page.evaluate(({id,mode}) => AXClickDiagnostic.start(id, Date.now()+10000,{observationMode:mode}),{id,mode});
  const snapshot = page => page.evaluate(() => AXClickDiagnostic.snapshot());
  const settle = page => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  function mockCounts() {
    window.countMap = new Map(['pointerdown','pointerup','pointercancel','mousedown','mouseup','click','gotpointercapture','lostpointercapture'].map(kind => [kind,10]));
    Object.defineProperty(performance,'eventCounts',{get(){return window.countMap;},configurable:true});
  }
  try {
    const real = await fixture();
    await real.locator('#new-work').click(); await settle(real);
    let report = await start(real,'actual');
    check('Session baseline excludes already settled browser events',()=>{
      assert.equal(report.diagnosticVersion,'click-5'); assert.equal(report.format,4);
      assert.equal(report.browserEventCounts.status,'available'); assert.equal(report.browserEventCounts.deltas.pointerup,0);
      assert.equal(report.independentObserver.counts.pointerup,0);
    });
    await real.locator('#new-work').click(); await settle(real); report = await snapshot(real);
    check('Browser-native counts and early listener independently observe trusted browser events',()=>{
      assert.equal(report.browserEventCounts.deltas.pointerup,1);
      assert.equal(report.browserEventCounts.deltas.mouseup,1);
      assert.equal(report.independentObserver.trustedCounts.pointerup,1);
      assert.equal(report.independentObserver.untrustedCounts.pointerup,0);
      assert.equal(report.channelEvidence.rows.pointerup.observation,'counts_equal_not_paired');
      assert.ok(report.observerCosts.early.callbacks>=5); assert.ok(report.observerCosts.phases.callbacks>=20);
      assert.ok(!JSON.stringify(report).includes('private business content'));
    });
    await real.evaluate(()=>emit('pointerup')); await settle(real); report = await snapshot(real);
    check('Synthetic listener events stay separate from browser trusted counts',()=>{
      assert.equal(report.independentObserver.counts.pointerup,2);
      assert.equal(report.independentObserver.trustedCounts.pointerup,1);
      assert.equal(report.independentObserver.untrustedCounts.pointerup,1);
      assert.equal(report.browserEventCounts.deltas.pointerup,1);
    });
    const frozen = await real.evaluate(()=>AXClickDiagnostic.stop('user','actual'));
    await real.locator('#new-work').click(); await settle(real); report=await snapshot(real);
    check('Stopped snapshots freeze both observation channels despite later page input',()=>{
      assert.deepEqual(report.browserEventCounts.deltas,frozen.browserEventCounts.deltas);
      assert.deepEqual(report.independentObserver.counts,frozen.independentObserver.counts);
      assert.equal(report.browserEventCounts.frozenAtStop,true);
    });
    report=await start(real,'light','lightweight');
    await real.evaluate(()=>{
      Element.prototype.getBoundingClientRect=function(){throw new Error('layout read forbidden');};
      document.elementFromPoint=function(){throw new Error('hit test forbidden');};
      emit('pointerdown'); emit('mousedown'); emit('pointerup'); emit('mouseup'); emit('click');
    });
    await real.waitForTimeout(420); report=await snapshot(real);
    check('Lightweight press lifecycle works with geometry and hit testing forbidden',()=>{
      assert.equal(report.observationMode,'lightweight'); assert.equal(report.pressSummary.releaseObserved,1);
      assert.equal(report.counters.clicks,1); assert.equal(report.observerCosts.phases.errors,0);
      assert.equal(report.events.find(e=>e.kind==='pointerdown').hit,null);
      assert.equal(report.events.find(e=>e.kind==='press_checkpoint').before.omitted,'lightweight_observation');
      assert.ok(!report.events.some(e=>e.kind==='click_settled'));
    });
    const beforeRetry=report;
    report=await start(real,'light','detailed');
    check('A same-session retry cannot silently change the selected observation mode',()=>{
      assert.equal(report.observationMode,'lightweight'); assert.equal(report.counters.clicks,beforeRetry.counters.clicks);
    });
    const invalid=await real.evaluate(()=>AXClickDiagnostic.start('bad-options',Date.now()+10000,{observationMode:'unknown'}));
    check('Invalid mode does not discard an active session',()=>{assert.equal(invalid.startError,'invalid_options');assert.equal(invalid.sessionId,'light');assert.equal(invalid.recording,true);});
    await real.evaluate(()=>{emit('pointerdown');});await real.waitForTimeout(1050);report=await snapshot(real);
    check('Lightweight held presses remain explicitly unresolved',()=>{assert.equal(report.pressSummary.releaseNotObserved,1);});
    await real.evaluate(()=>emit('pointerup')); await real.waitForTimeout(420);report=await snapshot(real);
    check('Lightweight late release corrects the unresolved count',()=>{assert.equal(report.pressSummary.releaseNotObserved,0);assert.equal(report.pressSummary.releaseObserved,2);});

    const unsupported=await fixture(()=>{
      Object.defineProperty(performance,'eventCounts',{value:undefined,configurable:true});
      window.PerformanceObserver=class {static supportedEntryTypes=[];};
    });
    await start(unsupported,'unsupported');await unsupported.locator('#new-work').click();report=await snapshot(unsupported);
    check('Unsupported browser counters and timing do not block ordinary recording',()=>{
      assert.equal(report.browserEventCounts.status,'unsupported'); assert.equal(report.eventTiming.status,'unsupported');
      assert.equal(report.counters.clicks,1);assert.equal(report.recording,true);
      assert.equal(report.channelEvidence.rows.pointerup.observation,'browser_count_unavailable');
    });
    await unsupported.evaluate(()=>AXClickDiagnostic.setNativeCoverage({sessionId:'unsupported',rawStatus:'disabled_by_user',verdict:'raw_disabled_by_user',rawAreaSampled:false,sampledAtUtcMs:Date.now()}));report=await snapshot(unsupported);
    check('Intentionally disabled native observation is distinct from an unavailable collector',()=>{
      assert.equal(report.nativeCoverage.sample.rawStatus,'disabled_by_user');assert.equal(report.coverageVerdict,'web_only_selected');
    });
    await unsupported.evaluate(()=>AXClickDiagnostic.setNativeCoverage({sessionId:'unsupported',rawStatus:'active',verdict:'raw_area_not_sampled_lightweight',rawAreaSampled:false,rawTotalDown:3,rawTotalUp:3,rawWebDown:0,rawWebUp:0,sampledAtUtcMs:Date.now()}));report=await snapshot(unsupported);
    check('Lightweight native totals are never mislabeled as web-area observations',()=>{
      assert.equal(report.nativeCoverage.webAreaObserved,false);assert.equal(report.nativeCoverage.sample.rawTotalUp,3);assert.equal(report.coverageVerdict,'both_observed_without_area');
    });
    const denied=await fixture(()=>{Object.defineProperty(performance,'eventCounts',{get(){throw new Error('not readable');},configurable:true});});
    await start(denied,'denied');await denied.evaluate(()=>emit('pointerup'));report=await snapshot(denied);
    check('A throwing browser counter getter is reported without losing listener evidence',()=>{
      assert.equal(report.browserEventCounts.status,'unavailable');assert.ok(report.browserEventCounts.sampleErrors>0);assert.equal(report.independentObserver.counts.pointerup,1);
    });

    const mocked=await fixture(mockCounts);await start(mocked,'baseline');
    await mocked.evaluate(()=>countMap.set('pointerup',13));report=await snapshot(mocked);
    check('A browser-only increase is a channel discrepancy, not an input-loss verdict',()=>{
      assert.equal(report.browserEventCounts.deltas.pointerup,3);assert.equal(report.channelEvidence.rows.pointerup.observation,'browser_and_listener_counts_differ');
      assert.ok(!JSON.stringify(report.channelEvidence).includes('input_lost'));
    });
    await mocked.evaluate(()=>countMap.set('pointerup',12));report=await snapshot(mocked);
    check('Counter rollback above its baseline still invalidates the affected delta',()=>{
      assert.equal(report.browserEventCounts.status,'counter_reset_or_unavailable');assert.equal(report.browserEventCounts.deltas.pointerup,null);
      assert.ok(report.browserEventCounts.invalidKinds.includes('pointerup'));assert.equal(report.browserEventCounts.deltas.mousedown,0);
    });
    await mocked.evaluate(()=>countMap.set('pointerup',20));report=await snapshot(mocked);
    check('A reset counter cannot silently become trustworthy again within one session',()=>{assert.equal(report.browserEventCounts.deltas.pointerup,null);});
    report=await start(mocked,'rebased');
    check('A new session takes a fresh baseline and clears prior counter invalidation',()=>{assert.equal(report.browserEventCounts.deltas.pointerup,0);assert.deepEqual(report.browserEventCounts.invalidKinds,[]);});
    await mocked.evaluate(()=>{countMap=new Map(countMap);});report=await snapshot(mocked);
    check('Changing the browser counter source invalidates session comparisons',()=>{assert.equal(report.browserEventCounts.status,'source_changed');assert.equal(report.browserEventCounts.deltas.pointerup,null);});

    const blocked=await fixture(()=>{
      const original=window.addEventListener;let registrations=0;
      window.addEventListener=function(kind,listener,options){
        if(kind==='pointerup'&&++registrations===2) original.call(this,kind,event=>event.stopImmediatePropagation(),{capture:true});
        return original.call(this,kind,listener,options);
      };
    });
    await start(blocked,'blocked'); await blocked.evaluate(()=>{emit('pointerdown');emit('pointerup');});report=await snapshot(blocked);
    check('An intermediate window listener cannot erase evidence from the earlier independent observer',()=>{
      assert.equal(report.independentObserver.counts.pointerup,1);assert.equal(report.counters.windowPointerUp,0);
      assert.equal(report.channelEvidence.rows.pointerup.observation,'listener_channels_differ');
    });
    const faulty=await fixture();await start(faulty,'faulty');
    await faulty.evaluate(()=>{document.elementFromPoint=function(){throw new Error('test failure');};emit('pointerdown');emit('pointerup');});report=await snapshot(faulty);
    check('Detailed observer exceptions are bounded, counted and independent of minimal evidence',()=>{
      assert.equal(report.independentObserver.counts.pointerdown,1);assert.equal(report.independentObserver.counts.pointerup,1);
      assert.equal(report.observerCosts.phases.errors,2);assert.equal(report.recording,true);
      assert.equal(report.counters.windowPointerDown,1);
    });

    const timing=await fixture(()=>{
      window.mockTimingObservers=[];
      window.PerformanceObserver=class {
        static supportedEntryTypes=['event'];
        constructor(callback){this.callback=callback;this.records=[];mockTimingObservers.push(this);}
        observe(options){this.options=options;}
        takeRecords(){return this.records.splice(0);}
        disconnect(){this.disconnected=true;}
      };
    });
    await start(timing,'timing');await timing.evaluate(()=>{
      const base=AXClickDiagnostic.snapshot().clock.startedPerformanceMs;
      mockTimingObservers[0].callback({getEntries:()=>[{name:'pointerup',startTime:base-10,duration:20},
        ...Array.from({length:180},()=>({name:'pointerup',startTime:base+1,duration:24,processingStart:base+2,processingEnd:base+3,interactionId:7,target:document.querySelector('#new-work')}))]});
    });report=await snapshot(timing);
    check('Event timing uses bounded primitive samples, rejects pre-session entries and records omissions',()=>{
      assert.equal(report.eventTiming.status,'active');assert.equal(report.eventTiming.entries.length,160);assert.equal(report.eventTiming.omitted,20);assert.equal(report.eventTiming.ignoredOutsideSession,1);
      assert.equal(report.eventTiming.durationThresholdMs,16);assert.ok(!('target' in report.eventTiming.entries[0]));
    });
    await start(timing,'new-timing');await timing.evaluate(()=>mockTimingObservers[0].callback({getEntries:()=>[{name:'pointerup',startTime:performance.now(),duration:50}]}));report=await snapshot(timing);
    check('Late callbacks from retired timing observers cannot contaminate a new session',()=>{assert.equal(report.eventTiming.entries.length,0);assert.equal(report.sessionId,'new-timing');});
    await timing.evaluate(()=>{const base=performance.now();mockTimingObservers[1].records=[{name:'mouseup',startTime:base,duration:24}];AXClickDiagnostic.stop('user','new-timing');});report=await snapshot(timing);
    check('Stopping drains already queued timing entries and freezes observation',()=>{assert.equal(report.eventTiming.status,'stopped');assert.equal(report.eventTiming.entries.length,1);assert.equal(report.recording,false);});

    await start(unsupported,'bounded','lightweight');await unsupported.evaluate(()=>{for(let i=0;i<400;i++)emit('pointerup');});report=await snapshot(unsupported);
    check('Early primitive history is bounded while aggregate counts continue',()=>{assert.equal(report.independentObserver.events.length,256);assert.equal(report.independentObserver.omitted,144);assert.equal(report.independentObserver.counts.pointerup,400);});
    check('All fixtures remain free of uncaught page errors',()=>assert.deepEqual(errors,[]));
    fs.mkdirSync(out,{recursive:true});
    fs.writeFileSync(path.join(out,'web-evidence-verification.json'),JSON.stringify({passed:true,diagnosticVersion:'click-5',
      sourceSha256:crypto.createHash('sha256').update(source).digest('hex'),checks,
      scope:'Controlled headless Edge fixtures, including actual browser-dispatched input, intentionally blocked listeners, mocked unavailable/reset counters and mocked timing reports. No physical Windows input delivery or problem-PC reproduction claim.'},null,2));
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
