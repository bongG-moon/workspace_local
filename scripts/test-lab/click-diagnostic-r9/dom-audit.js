(() => {
  if (globalThis.AXClickTrace) return;
  const keyBoundaryEnabled = /*AX_CLICK_TRACE_KEYS*/false;
  const maximum = 2048, rows = [], handlers = [], ids = new Set(['new-chat','send','stop','confirm-folder','trust']);
  let dropped = 0, sequence = 0, press = 0, active = true, observed = 0, maxCostMs = 0;
  let compositionStarts = 0, compositionEnds = 0;
  const start = performance.now(), epoch = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  function put(kind, data) {
    if (!active) return;
    observed++;
    if (rows.length === maximum) { dropped++; return; }
    rows.push({sequence: ++sequence, kind, observedMs: performance.now(), ...data});
  }
  function targetInfo(node) {
    const e = node instanceof Element ? node.closest('button,input,textarea,label') || node : null;
    return e ? {tag: e.tagName, id: ids.has(e.id) ? e.id : null,
      sessionTitle: e.classList.contains('session-title-button'), connected: e.isConnected,
      disabled: typeof e.disabled === 'boolean' ? e.disabled : null} : null;
  }
  function listen(kind, fn) { window.addEventListener(kind, fn, {capture: true, passive: true}); handlers.push([kind,fn]); }
  for (const kind of ['pointerdown','pointerup','pointercancel','mousedown','mouseup','click','gotpointercapture','lostpointercapture']) {
    listen(kind, e => {
      if (!active || ('button' in e && e.button !== 0 && !kind.endsWith('pointercapture'))) return;
      const before = performance.now();
      if (kind === 'pointerdown') press++;
      put(kind, {pressCandidate: press, eventTime: e.timeStamp, trusted: e.isTrusted,
        pointerId: e.pointerId ?? null, pointerType: e.pointerType ?? null, button: e.button, buttons: e.buttons,
        x: e.clientX, y: e.clientY, target: targetInfo(e.target), focused: document.hasFocus(), hidden: document.hidden,
        defaultPrevented: e.defaultPrevented});
      maxCostMs = Math.max(maxCostMs, performance.now() - before);
    });
  }
  for (const kind of ['focus','blur','pagehide','pageshow']) listen(kind, e => {
    if (e.target === window) put(kind, {focused: document.hasFocus(), hidden: document.hidden});
  });
  if (keyBoundaryEnabled) {
    for (const kind of ['keydown','keyup']) listen(kind, e => {
      if (!active) return;
      // Never retain other keys, code/keyCode/scan data, text or input values.
      const key = e.key === 'Escape' ? 'Escape' : e.key === 'Shift' ? 'Shift' : e.key === 'Enter' ? 'Enter' : null;
      if (key === null) return;
      const before = performance.now();
      put(kind, {key, eventTime: e.timeStamp, trusted: e.isTrusted, repeat: e.repeat === true,
        composing: e.isComposing === true, target: targetInfo(e.target),
        focused: document.hasFocus(), hidden: document.hidden, defaultPrevented: e.defaultPrevented});
      maxCostMs = Math.max(maxCostMs, performance.now() - before);
    });
    // Only cumulative start/end counts. Do not read CompositionEvent.data.
    listen('compositionstart', () => { if (active) compositionStarts++; });
    listen('compositionend', () => { if (active) compositionEnds++; });
  }
  function stop() {
    if (!active) return;
    active = false; clearTimeout(deadline);
    for (const [kind, fn] of handlers) window.removeEventListener(kind, fn, true);
    handlers.length = 0;
  }
  const deadline = setTimeout(stop, 300000);
  globalThis.AXClickTrace = Object.freeze({
    take() { return {epoch, now: performance.now(), timeOrigin: performance.timeOrigin, elapsedMs: performance.now()-start,
      events: rows.splice(0), active, observed, dropped, capacity: maximum, maxCostMs,
      keyBoundary: {enabled: keyBoundaryEnabled, allowlist: keyBoundaryEnabled ? ['Escape','Shift','Enter'] : [],
        compositionStarts, compositionEnds, contentsCollected: false},
      focused: document.hasFocus(), hidden: document.hidden, listeners: handlers.length}; },
    stop, mark() { put('user_mark', {}); }
  });
})();
