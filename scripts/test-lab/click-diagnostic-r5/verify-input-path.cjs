'use strict';
// Controlled browser fixtures only. Programmatic input is not physical Windows input.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '../../..');
const stage = path.resolve(process.argv[2] || path.join(root,'build/click-diagnostic-0.23.49-r5'));
const out = path.resolve(process.argv[3] || path.join(root,'outputs/ax-click-diagnostic-0.23.49-r5'));
const source = fs.readFileSync(path.join(stage,'local_app/web/click-diagnostic.js'),'utf8');
const checks = [], measurements = {};
const check = (name, fn) => {fn();checks.push(name);console.log('PASS '+name);};

(async()=>{
 const browser=await chromium.launch({headless:true,channel:'msedge'});
 const pages=[], errors=[];
 async function fixture(before){
  const p=await browser.newPage();pages.push(p);p.on('pageerror',e=>errors.push(String(e)));
  await p.setContent('<!doctype html><body><main><label id="folder-mode-existing"><span id="secret-user-business-text">Use folder</span><input id="trust" type="checkbox"></label><button id="new-work">Business secret text</button><div id="send">Other</div></main></body>');
  if(before) await p.evaluate(before);
  await p.addScriptTag({content:source});
  await p.evaluate(()=>{
   window.emit=(type,id=7,extra={})=>document.querySelector('#new-work').dispatchEvent(new PointerEvent(type,{bubbles:true,pointerId:id,pointerType:'mouse',isPrimary:true,buttons:type==='pointerdown'?1:0,button:0,clientX:20,clientY:80,...extra}));
  });
  return p;
 }
 const start=(p,id)=>p.evaluate(id=>AXClickDiagnostic.start(id,Date.now()+10000),id);
 const snap=p=>p.evaluate(()=>AXClickDiagnostic.snapshot());
 try{
  const p=await fixture();
  await p.locator('#new-work').click();
  let s=await snap(p);
  check('Before capture, input creates no evidence or press state',()=>{assert.equal(s.eventCount,0);assert.equal(s.inputTracking.trackedPresses,0);});
  s=await start(p,'normal');
  check('Observer support and clock provenance are explicit',()=>{
   assert.equal(s.diagnosticVersion,'click-5');assert.equal(s.format,4);
   assert.equal(s.observerSupport.pointerEvents,true);assert.equal(typeof s.observerSupport.longTasks,'boolean');
   for(const key of ['startedPerformanceMs','startedUtcMs','samplePerformanceMs','sampleUtcMs','timeOriginMs'])assert.ok(Number.isFinite(s.clock[key]),key);
  });
  await p.locator('#new-work').click();await p.waitForTimeout(420);s=await snap(p);
  check('Actual browser press joins pointer, compatible mouse and click with all four phases',()=>{
   const d=s.events.find(e=>e.kind==='pointerdown'),u=s.events.find(e=>e.kind==='pointerup'),c=s.events.find(e=>e.kind==='click');
   assert.ok(d.pressId);assert.equal(d.pressId,u.pressId);assert.equal(d.pressId,c.pressId);
   for(const e of [d,u,c]){assert.ok(Object.values(e.phases).every(Number.isFinite));assert.equal(e.phaseObservation,'window_bubble_observed');assert.equal(e.trusted,true);assert.equal(typeof e.isPrimary,'boolean');assert.ok(e.callbackDelayMs>=0);}
   assert.equal(d.isPrimary,true);assert.equal(u.isPrimary,true);
   const end=s.events.find(e=>e.kind==='press_checkpoint');assert.equal(end.observation,'pointer_release_observed');assert.equal(end.mouseDownObserved,true);assert.equal(end.mouseUpObserved,true);assert.equal(end.clickCount,1);
  });
  await start(p,'label');await p.locator('#secret-user-business-text').click();await p.waitForTimeout(420);s=await snap(p);
  check('Label activation creates two click events but one press and one checkbox change',()=>{
   assert.equal(s.counters.presses,1);assert.equal(s.counters.pointerDown,1);assert.equal(s.counters.clicks,2);assert.equal(s.counters.changes,1);
   const clicks=s.events.filter(e=>e.kind==='click');assert.equal(clicks[0].pressId,clicks[1].pressId);
   assert.equal(clicks[1].association,'label_control_activation_candidate');
   assert.equal(s.events.find(e=>e.kind==='press_checkpoint').labelActivationCandidates,1);
   assert.ok(!JSON.stringify(s).includes('secret-user-business-text'));assert.ok(!JSON.stringify(s).includes('Business secret'));
  });
  await start(p,'missing');await p.evaluate(()=>emit('pointerdown'));await p.waitForTimeout(1100);s=await snap(p);
  check('A held or unmatched press is described only as release not observed',()=>{
   const end=s.events.find(e=>e.kind==='press_checkpoint');assert.equal(end.reason,'observation_deadline');assert.equal(end.observation,'release_not_observed');
   assert.equal(s.inputTracking.trackedPresses,1);assert.ok(!JSON.stringify(end).includes('lost_input'));assert.equal(end.before.targetConnected,true);assert.ok(end.before.targetRect.width>0);
  });
  await p.evaluate(()=>emit('pointerup'));await p.waitForTimeout(420);s=await snap(p);
  check('A release after the observation deadline is still linked and recorded',()=>{
   assert.equal(s.events.filter(e=>e.kind==='press_checkpoint').at(-1).observation,'pointer_release_observed');assert.equal(s.inputTracking.trackedPresses,0);
  });
  await start(p,'cancel');await p.evaluate(()=>{emit('pointerdown',11,{pointerType:'touch',isPrimary:false});emit('gotpointercapture',11,{pointerType:'touch',isPrimary:false});emit('pointercancel',11,{pointerType:'touch',isPrimary:false});emit('lostpointercapture',11,{pointerType:'touch',isPrimary:false,clientX:0,clientY:0});});await p.waitForTimeout(420);s=await snap(p);
  check('Nonprimary touch and capture cancellation remain distinguishable',()=>{
   const d=s.events.find(e=>e.kind==='pointerdown'),end=s.events.find(e=>e.kind==='press_checkpoint');
   assert.equal(d.isPrimary,false);assert.equal(d.pointerType,'touch');assert.equal(end.observation,'pointer_cancel_observed');assert.equal(end.boundary.lostCapture,true);
   assert.ok(s.events.some(e=>e.kind==='gotpointercapture'));assert.ok(s.events.some(e=>e.kind==='lostpointercapture'));assert.equal(end.after.hit.element,end.before.hit.element);
  });
  await start(p,'propagation');await p.evaluate(()=>{const b=document.querySelector('#new-work');b.addEventListener('pointerup',e=>e.stopPropagation(),{once:true});emit('pointerdown');emit('pointerup');});await p.waitForTimeout(20);s=await snap(p);
  check('Target propagation stop differs from absence at window/document capture',()=>{
   const u=s.events.find(e=>e.kind==='pointerup');assert.ok(Number.isFinite(u.phases.windowCapture));assert.ok(Number.isFinite(u.phases.documentCapture));assert.equal(u.phases.documentBubble,null);assert.equal(u.phases.windowBubble,null);assert.equal(u.phaseObservation,'document_bubble_not_observed');
  });
  await start(p,'window-stop');await p.evaluate(()=>{window.addEventListener('pointerup',e=>e.stopPropagation(),{capture:true,once:true});emit('pointerdown');emit('pointerup');});await p.waitForTimeout(20);s=await snap(p);
  check('Window-only release remains recorded when document capture is blocked',()=>{
   const u=s.events.find(e=>e.kind==='pointerup');assert.ok(Number.isFinite(u.phases.windowCapture));assert.equal(u.phases.documentCapture,null);assert.equal(u.phaseObservation,'document_capture_not_observed');assert.equal(s.counters.windowPointerUp,1);assert.equal(s.counters.pointerUp,0);assert.equal(s.evidence.input,'page_received_some_input');
  });
  await start(p,'window-only');await p.evaluate(()=>{window.addEventListener('pointerdown',e=>e.stopPropagation(),{capture:true,once:true});emit('pointerdown');});await p.waitForTimeout(20);s=await snap(p);
  check('Window-only input evidence stays consistent when no document input was recorded',()=>{
   assert.equal(s.counters.pointerDown,0);assert.equal(s.counters.clicks,0);assert.equal(s.counters.windowPointerDown,1);assert.equal(s.evidence.input,'page_received_some_input');
  });
  await start(p,'boundary');await p.evaluate(()=>{emit('pointerdown');window.dispatchEvent(new PointerEvent('pointerout',{pointerId:7,relatedTarget:null}));window.dispatchEvent(new Event('blur'));});await p.waitForTimeout(1100);s=await snap(p);
  check('Boundary leave and blur annotate an unresolved press without inventing a release',()=>{
   const end=s.events.find(e=>e.kind==='press_checkpoint');assert.equal(end.boundary.leftDocument,true);assert.equal(end.boundary.blurred,true);assert.equal(end.observation,'release_not_observed');
  });
  await start(p,'disconnected');await p.evaluate(()=>{emit('pointerdown');document.querySelector('#new-work').remove();});await p.waitForTimeout(1100);s=await snap(p);
  check('Disconnected press target is retained as bounded identity and reported after removal',()=>{
   const end=s.events.find(e=>e.kind==='press_checkpoint');assert.equal(end.before.targetConnected,true);assert.equal(end.after.targetConnected,false);assert.equal(end.after.targetRect,null);assert.equal(end.before.target.element,end.after.target.element);
  });
  const fallback=await fixture(()=>{window.PointerEvent=undefined;window.PerformanceObserver=undefined;});await start(fallback,'fallback');await fallback.evaluate(()=>{const b=document.querySelector('#new-work');for(const type of ['mousedown','mouseup','click'])b.dispatchEvent(new MouseEvent(type,{bubbles:true,buttons:type==='mousedown'?1:0,button:0,detail:1}));});await fallback.waitForTimeout(420);s=await snap(fallback);
  check('Unsupported observer capabilities are explicit and compatible mouse remains recorded',()=>{
   assert.equal(s.observerSupport.pointerEvents,false);assert.equal(s.observerSupport.longTasks,false);assert.equal(s.observerSupport.longTaskObserver,'unsupported');assert.equal(s.counters.mouseDown,1);assert.equal(s.counters.mouseUp,1);assert.equal(s.events.find(e=>e.kind==='press_checkpoint').observation,'mouse_release_observed');
  });
  const q=await fixture();await start(q,'timing');
  await q.evaluate(()=>{window.heldEvent=new PointerEvent('pointerdown',{bubbles:true,pointerId:22,pointerType:'unexpected-secret',isPrimary:false,buttons:2,button:2});});await q.waitForTimeout(60);await q.evaluate(()=>document.querySelector('#new-work').dispatchEvent(heldEvent));await q.waitForTimeout(20);s=await snap(q);
  check('Event time and callback time are separate and unknown pointer type is allowlisted',()=>{
   const e=s.events.find(e=>e.kind==='pointerdown');assert.ok(e.callbackDelayMs>=50);assert.equal(e.pointerType,'unknown');assert.equal(e.buttons,2);assert.equal(e.button,2);assert.equal(e.isPrimary,false);assert.ok(!JSON.stringify(s).includes('unexpected-secret'));
  });
  await start(q,'test-sources');await q.locator('#click-diagnostic-test').click();await q.evaluate(()=>AXClickDiagnostic.test('host_script'));await q.waitForTimeout(220);s=await snap(q);
  check('Web button and host-script handler/frame counters are distinct',()=>{
   assert.equal(s.counters.webTestHandler,1);assert.equal(s.counters.hostTestHandler,1);assert.equal(s.counters.webTestFrameCallbacks,1);assert.equal(s.counters.hostTestFrameCallbacks,1);assert.equal(s.counters.testHandler,2);
  });
  await start(q,'bounded');await q.evaluate(()=>{for(let i=0;i<80;i++)emit('pointerdown',100+i,{pointerType:'touch',isPrimary:false});});s=await snap(q);
  check('Tracked presses and pending phase checks have hard limits under a synchronous burst',()=>{
   assert.ok(s.inputTracking.trackedPresses<=24);assert.ok(s.inputTracking.pendingPhaseChecks<=24);assert.equal(s.counters.pressCapacityEvictions,56);assert.ok(s.counters.phaseChecksSkipped>0);
  });
  // Eight open dialogs and repeated deepest allowlisted identities exercise large records.
  await q.evaluate(()=>{
   for(let i=0;i<8;i++){const d=document.createElement('dialog');d.id=['folder-dialog','help-dialog','shortcuts-dialog','settings-dialog','action-dialog','tasks-dialog','attention-dialog','workflow-dialog'][i];d.open=true;document.body.append(d);}
   const custom=document.createElement('secret-employee-company-name');custom.setAttribute('role','button');const child=document.createElement('span');custom.append(child);document.querySelector('main').append(custom);window.largeTarget=child;
  });await q.waitForTimeout(20);
  await q.evaluate(()=>{for(let i=0;i<1600;i++)largeTarget.dispatchEvent(new PointerEvent('pointerup',{bubbles:true,pointerId:100,isPrimary:true,pointerType:'mouse',button:0,buttons:0,clientX:20,clientY:80}));});s=await snap(q);
  const raw=JSON.stringify(s),escaped=JSON.stringify(raw);measurements.webSnapshotUtf8Bytes=Buffer.byteLength(raw);measurements.executeScriptUtf8Bytes=Buffer.byteLength(escaped);measurements.executeScriptCharacters=escaped.length;
  check('1200-entry ring, privacy allowlist and bounded response size survive rich-record overflow',()=>{
   assert.equal(s.eventCount,1200);assert.ok(s.dropped>0);assert.ok(s.counters.phaseChecksSkipped>0);assert.ok(!raw.includes('secret-employee-company-name'));assert.ok(s.events.some(e=>e.target.controlTag==='other'));assert.ok(escaped.length<2*1024*1024);
  });
  await q.evaluate(()=>{
   const label=document.createElement('label');label.id='folder-mode-existing';const child=document.createElement('span');child.id='click-diagnostic-observed';const input=document.createElement('input');input.type='checkbox';input.id='trust';label.append(child,input);document.querySelector('#click-diagnostic-panel').append(label);child.textContent='fixture';window.largeTarget=child;
   const rect=child.getBoundingClientRect();window.largePoint={clientX:rect.x+2,clientY:rect.y+2};
   for(let i=0;i<1300;i++)child.dispatchEvent(new PointerEvent('pointerup',{bubbles:true,pointerId:100,isPrimary:true,pointerType:'mouse',button:0,buttons:0,...largePoint}));
  });s=await snap(q);
  const richer=JSON.stringify(JSON.stringify(s));measurements.richestExecuteScriptCharacters=richer.length;
  fs.mkdirSync(out,{recursive:true});fs.writeFileSync(path.join(out,'synthetic-max-web-snapshot.json'),JSON.stringify(s));
  check('Diagnostic/control identities at all four phases remain below the 2MiB web response cap',()=>assert.ok(richer.length<2*1024*1024,'response chars '+richer.length));
  await q.evaluate(()=>AXClickDiagnostic.stop());const frozen=await snap(q);await q.waitForTimeout(1150);s=await snap(q);
  check('Stop clears all active press/phase work and leaves evidence frozen',()=>{
   assert.equal(s.inputTracking.trackedPresses,0);assert.equal(s.inputTracking.pendingPhaseChecks,0);assert.deepEqual(s.events,frozen.events);assert.deepEqual(s.counters,frozen.counters);
  });
  const unsupported=await fixture(()=>{window.PerformanceObserver=class {static supportedEntryTypes=['longtask'];observe(){throw new Error('unsupported fixture');}disconnect(){}};});s=await start(unsupported,'observer-error');
  check('Observer initialization failure cannot be mistaken for zero observed long tasks',()=>{assert.equal(s.observerSupport.longTasks,true);assert.equal(s.observerSupport.longTaskObserver,'unavailable');});
  const cov=await fixture();
  let live=await cov.evaluate(()=>AXClickDiagnostic.coverage());
  check('Compact coverage before start is distinct from a zero-input captured session',()=>{
   assert.equal(live.hasRecording,false);assert.equal(live.verdict,'not_recorded');assert.ok(!('events' in live));assert.ok(!('clock' in live));
  });
  await start(cov,'coverage-a');
  await cov.evaluate(()=>{
   const event=AXClickDiagnostic.snapshot().events[0];Object.defineProperty(event,'kind',{get(){throw new Error('coverage read full events');}});
   window.compactRuns=[];for(let i=0;i<300;i++)compactRuns.push(AXClickDiagnostic.coverage());
  });
  live=await cov.evaluate(()=>({last:compactRuns.at(-1),size:JSON.stringify(compactRuns.at(-1)).length}));
  check('Repeated coverage never traverses full events and remains under 1KiB',()=>{assert.equal(live.last.recording,true);assert.ok(live.size<1024);});
  await start(cov,'coverage-b');
  let acceptance=await cov.evaluate(()=>AXClickDiagnostic.setNativeCoverage({sessionId:'coverage-a',verdict:'raw_web_observed',rawStatus:'active',rawWebDown:999,rawWebUp:999,sampledAtUtcMs:Date.now()}));
  check('A previous session cannot change the new native coverage display',()=>assert.equal(acceptance,false));
  await cov.evaluate(()=>AXClickDiagnostic.setNativeCoverage({sessionId:'coverage-b',verdict:'raw_web_observed',rawStatus:'active',rawWebDown:1,rawWebUp:1,sampledAtUtcMs:Date.now()-5000}));s=await snap(cov);
  check('A delayed native sample is not made fresh by its late arrival',()=>{assert.equal(s.nativeCoverage.fresh,false);assert.ok(s.nativeCoverage.ageMs>=5000);});
  acceptance=await cov.evaluate(()=>AXClickDiagnostic.setNativeCoverage({sessionId:'coverage-b',verdict:'<img src=x onerror=alert(1)>',rawStatus:'PRIVATE_SECRET_PATH',rawWebDown:-1,rawWebUp:Infinity,rawToolbarDown:'PRIVATE_SECRET_PATH',rawToolbarUp:NaN,rawReceived:3,rawReadFailures:0,sampledAtUtcMs:Date.now(),path:'PRIVATE_SECRET_PATH'}));
  s=await snap(cov);
  check('Native coverage accepts only whitelisted enums and bounded numeric metadata',()=>{
   assert.equal(acceptance,true);assert.equal(s.nativeCoverage.sample.rawStatus,'unknown');assert.equal(s.nativeCoverage.sample.verdict,'web_check_unavailable');assert.equal(s.nativeCoverage.sample.rawWebDown,null);assert.equal(s.nativeCoverage.sample.rawWebUp,null);assert.ok(!JSON.stringify(s).includes('PRIVATE_SECRET_PATH'));assert.ok(!JSON.stringify(s).includes('<img'));
  });
  await cov.evaluate(()=>{AXClickDiagnostic.setNativeCoverage({sessionId:'coverage-b',verdict:'raw_web_not_observed',rawStatus:'active',rawWebDown:0,rawWebUp:0,rawToolbarDown:1,rawToolbarUp:1,rawReceived:2,rawReadFailures:0,sampledAtUtcMs:Date.now()});emit('pointerdown');});await cov.waitForTimeout(1100);s=await snap(cov);
  check('Raw absence retains the web recording and identifies a unique unresolved press',()=>{
   assert.equal(s.recording,true);assert.equal(s.nativeCoverage.observerReady,true);assert.equal(s.nativeCoverage.webAreaObserved,false);assert.equal(s.pressSummary.releaseNotObserved,1);assert.deepEqual(s.pressSummary.unreleasedPressIds,[1]);assert.equal(s.coverageVerdict,'comparison_needed');
  });
  let ui=await cov.locator('.click-diagnostic-coverage').innerText();
  check('Coverage UI distinguishes Windows readiness, web counts and comparison needed',()=>{
   assert.ok(ui.includes('Windows 웹영역: 아직 미관찰'));assert.ok(ui.includes('웹 입력: 누름 1 / 뗌 0'));assert.ok(ui.includes('입력 비교 필요'));
  });
  await cov.evaluate(()=>emit('pointerup'));await cov.waitForTimeout(420);s=await snap(cov);
  check('Late release removes the press from current unresolved count and IDs',()=>{assert.equal(s.pressSummary.releaseNotObserved,0);assert.equal(s.pressSummary.releaseObserved,1);assert.deepEqual(s.pressSummary.unreleasedPressIds,[]);assert.equal(s.coverageVerdict,'insufficient_coverage');});
  await cov.waitForTimeout(2400);await cov.waitForFunction(()=>document.querySelector('.click-diagnostic-coverage').textContent.includes('갱신 대기'),null,{timeout:1500});live=await cov.evaluate(()=>({native:AXClickDiagnostic.snapshot().nativeCoverage,ui:document.querySelector('.click-diagnostic-coverage').textContent}));
  check('Stale Windows coverage remains distinguishable without stopping web recording',()=>{assert.equal(live.native.fresh,false);assert.ok(live.ui.includes('갱신 대기'));});
  await cov.evaluate(()=>{AXClickDiagnostic.setNativeCoverage({sessionId:'coverage-b',verdict:'raw_web_observed',rawStatus:'active',rawWebDown:1,rawWebUp:1,rawToolbarDown:0,rawToolbarUp:0,rawReceived:2,rawReadFailures:0,sampledAtUtcMs:Date.now()});});s=await snap(cov);
  check('Independent observation at both layers is never described as a paired input',()=>{assert.equal(s.coverageVerdict,'both_observed');assert.equal(s.nativeCoverage.webAreaObserved,true);assert.ok(s.nativeCoverage.interpretation.includes('별도로'));});
  acceptance=await cov.evaluate(()=>AXClickDiagnostic.setNativeCoverage({sessionId:'coverage-b',rawStatus:'active',sampledAtUtcMs:1,rawWebDown:0,rawWebUp:0}));
  check('Reordered native coverage cannot replace a newer sample',()=>assert.equal(acceptance,false));
  await cov.evaluate(()=>AXClickDiagnostic.stop());const covFrozen=await snap(cov);await cov.waitForTimeout(40);
  acceptance=await cov.evaluate(()=>AXClickDiagnostic.setNativeCoverage({sessionId:'coverage-b',verdict:'raw_web_observed',rawStatus:'active',rawWebDown:99,sampledAtUtcMs:Date.now()}));s=await snap(cov);
  check('A late status after stop cannot mutate retained coverage or unique press counts',()=>{assert.equal(acceptance,false);assert.deepEqual(s.nativeCoverage,covFrozen.nativeCoverage);assert.deepEqual(s.pressSummary,covFrozen.pressSummary);assert.deepEqual(s.events,covFrozen.events);});
  await start(cov,'full-report-pattern');
  const released=new Set([1,2,9,12,13,14,16,17]);
  for(let i=1;i<=17;i++){
   await cov.evaluate(()=>emit('pointerdown'));
   if(released.has(i))await cov.evaluate(()=>emit('pointerup'));
   else if([3,4,15].includes(i))await cov.waitForTimeout(1100);
  }
  await cov.evaluate(()=>AXClickDiagnostic.stop());s=await snap(cov);
  check('Seventeen presses with twelve incomplete checkpoints yield exactly nine unique unresolved IDs',()=>{
   assert.equal(s.pressSummary.total,17);assert.equal(s.pressSummary.releaseObserved,8);assert.equal(s.pressSummary.releaseNotObserved,9);assert.equal(s.pressSummary.cancelled,0);assert.equal(s.pressSummary.pending,0);
   assert.equal(s.counters.releaseChecksWithoutTermination,12);assert.deepEqual(s.pressSummary.unreleasedPressIds,[3,4,5,6,7,8,10,11,15]);assert.equal(s.nativeCoverage.received,false);
  });
  await start(cov,'unique-capacity');await cov.evaluate(()=>{for(let i=0;i<300;i++)emit('pointerdown',1000+i,{pointerType:'touch'});AXClickDiagnostic.stop();});s=await snap(cov);
  check('Finalized missing press IDs are bounded while the exact unique count is preserved',()=>{assert.equal(s.pressSummary.total,300);assert.equal(s.pressSummary.releaseNotObserved,300);assert.equal(s.pressSummary.unreleasedPressIds.length,256);assert.equal(s.pressSummary.unreleasedIdsOmitted,44);});
  await start(cov,'cancel-unique');await cov.evaluate(()=>{emit('pointerdown');emit('pointercancel');});await cov.waitForTimeout(420);s=await snap(cov);
  check('Cancellation is counted separately from release and unresolved presses',()=>{assert.equal(s.pressSummary.cancelled,1);assert.equal(s.pressSummary.releaseObserved,0);assert.equal(s.pressSummary.releaseNotObserved,0);});
  check('No browser script errors',()=>assert.deepEqual(errors,[]));
  const report={passed:true,diagnosticVersion:'click-5',sourceSha256:crypto.createHash('sha256').update(source).digest('hex'),scope:'Headless Edge controlled input fixtures. No physical Windows input-loss or operating-PC reproduction claim.',checks,measurements};
  fs.mkdirSync(out,{recursive:true});fs.writeFileSync(path.join(out,'web-input-verification.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report));
 }finally{for(const p of pages)await p.close();await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
