// Test-build-only diagnostic controls. Disabled by default; bounded in-memory capture.
(() => {
  let enabled=false, rows=[], started=0, observer=null;
  const record=(kind,fields={})=>{if(enabled){if(rows.length>=5000)rows.shift();rows.push({ms:performance.now()-started,kind,...fields});}};
  const target=e=>{const b=e.target.closest?.('.inline-queue-delete,.inline-queue-apply,.inline-queue-handle');return b?{target:b.matches('.inline-queue-delete')?'delete':b.matches('.inline-queue-apply')?'apply':'drag',disabled:b.disabled}:null;};
  const listener=e=>{const t=target(e);if(t)record(e.type,{...t,delay:Math.max(0,performance.now()-e.timeStamp)});};
  const originalFetch=globalThis.fetch;
  globalThis.fetch=async function(input,options){
    if(!enabled||typeof input!=='string'||input!='/api/dispatch')return originalFetch.apply(this,arguments);
    let action='other';try{const a=JSON.parse(options?.body||'{}').action;if(['cancel','apply_now','reorder','steer','enqueue'].includes(a))action=a;}catch{}
    const begin=performance.now();record('request',{action});
    try{const result=await originalFetch.apply(this,arguments);record('response',{action,status:result.status,duration:performance.now()-begin});return result;}
    catch(e){record('failure',{action,duration:performance.now()-begin});throw e;}
  };
  const panel=document.createElement('div');panel.id='test-diagnostic-panel';panel.style.cssText='position:fixed;bottom:8px;right:8px;z-index:20000;background:#252638;color:white;border:1px solid #999;border-radius:10px;padding:8px;font:12px sans-serif;max-width:480px;box-shadow:0 2px 12px #0004';
  panel.innerHTML='<strong>AX Workspace Test · 4ced4e9-test2</strong> <button id="test-diag-toggle">진단 시작</button> <button id="test-diag-save">진단 저장</button><div id="test-diag-status">진단 꺼짐 · 별도 테스트 저장 공간</div>';
  document.body.append(panel);
  const toggle=panel.querySelector('#test-diag-toggle'),status=panel.querySelector('#test-diag-status');
  function stop(){enabled=false;for(const type of ['pointerdown','pointerup','pointercancel','click'])document.removeEventListener(type,listener,true);observer?.disconnect();observer=null;toggle.textContent='진단 시작';}
  toggle.onclick=async()=>{toggle.disabled=true;try{if(enabled){stop();await api('/api/test-diagnostics',{action:'stop'});status.textContent='진단 중지 · 저장 가능';}else{await api('/api/test-diagnostics',{action:'start'});rows=[];started=performance.now();enabled=true;for(const type of ['pointerdown','pointerup','pointercancel','click'])document.addEventListener(type,listener,true);try{observer=new PerformanceObserver(list=>{for(const e of list.getEntries())record('longtask',{duration:e.duration});});observer.observe({entryTypes:['longtask']});}catch{}toggle.textContent='진단 중지';status.textContent='기록 중 · 문제를 재현한 뒤 진단 저장';}}catch{stop();status.textContent='진단 연결 실패 · 다시 시도해 주세요';}finally{toggle.disabled=false;}};
  panel.querySelector('#test-diag-save').onclick=async()=>{stop();try{const result=await api('/api/test-diagnostics',{action:'save',events:rows});status.textContent='저장 완료: '+result.path;}catch{status.textContent='저장 실패 · 다시 시도해 주세요';}};
})();
