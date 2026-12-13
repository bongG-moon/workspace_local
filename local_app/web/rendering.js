"use strict";

// Coalesce transport fragments in order. Completed data is accepted immediately;
// only replacement of a selected response body waits until selection is released.
globalThis.WorkspaceStream = (() => {
  const area = $("work-area"), latest = $("latest-response"), conversation = $("conversation");
  const pending = new Map();
  const TEXT_LIMIT = 100000, PENDING_LIMIT = 100000, PENDING_MESSAGES = 16;
  // Only the latest display snapshot for a selected body is retained. These
  // limits match the transcript bounds; selection never grows a second history.
  const selectedBodies = new Map(), SELECTED_TEXT_LIMIT = 500000, SELECTED_BODY_LIMIT = 150;
  let selectedCharacters = 0, selectionObserver = null;
  let selectionGesture = null, selectionReleaseTimer = null;
  let timer = null, scrollFrame = null, epoch = 0, following = true, pendingCharacters = 0;
  let observer = null, observing = false, suspended = false, readingTop = 0;
  let intentUntil = 0, direction = 0, dragging = false, touchY = null;
  const atBottom = () => area.scrollHeight - area.scrollTop - area.clientHeight <= 4;
  const visible = () => !!active && !suspended && !globalThis.WorkspaceCapabilities?.isOpen() && !globalThis.WorkspaceExtensions?.isOpen?.();
  const readingSelection = () => {
    const selection = globalThis.getSelection?.();
    return selection && !selection.isCollapsed &&
      (area.contains?.(selection.anchorNode) || area.contains?.(selection.focusNode));
  };
  function selectedBody(body) {
    // A native selection is initially collapsed and can collapse again while
    // the pointer crosses blocks. Do not replace nodes under that held gesture.
    if (selectionGesture?.sessionId === active?.id && selectionGesture.epoch === epoch) return true;
    const selection = globalThis.getSelection?.();
    if (!selection || selection.isCollapsed) return false;
    if (body.contains?.(selection.anchorNode) || body.contains?.(selection.focusNode)) return true;
    // A selection can span whole messages without either endpoint inside them.
    for (let i = 0; i < (selection.rangeCount || 0); i++) {
      try { if (selection.getRangeAt(i).intersectsNode(body)) return true; } catch (_) { /* A detached range is not a reading selection. */ }
    }
    return false;
  }
  function forgetSelected(body) {
    const entry = selectedBodies.get(body);
    if (entry) { selectedCharacters -= entry.text.length; selectedBodies.delete(body); }
    if (!selectedBodies.size) { selectionObserver?.disconnect(); selectionObserver = null; }
  }
  function pruneSelected() {
    for (const [body, entry] of selectedBodies)
      if (entry.sessionId !== active?.id || entry.epoch !== epoch || !body.isConnected || !conversation.contains?.(body)) forgetSelected(body);
  }
  function flushSelected() {
    pruneSelected();
    for (const [body, entry] of selectedBodies) {
      if (selectedBody(body)) continue;
      forgetSelected(body);entry.apply(entry.text);
    }
    changed();
  }
  function deferSelected(body, text, apply, force = false) {
    pruneSelected();
    if (force || !body?.isConnected || !conversation.contains?.(body) || !selectedBody(body)) { forgetSelected(body);return false; }
    const previous = selectedBodies.get(body), retained = selectedCharacters - (previous?.text.length || 0);
    // Hard display bounds take precedence over keeping an oversized selection.
    // The caller renders normally at that boundary; no final text is discarded.
    if (text.length > TEXT_LIMIT || retained + text.length > SELECTED_TEXT_LIMIT || (!previous && selectedBodies.size >= SELECTED_BODY_LIMIT)) { forgetSelected(body);return false; }
    selectedBodies.set(body, {text, apply, sessionId:active?.id, epoch});selectedCharacters = retained + text.length;
    if (!selectionObserver && globalThis.MutationObserver) {
      selectionObserver = new MutationObserver(pruneSelected);
      selectionObserver.observe(conversation, {childList:true, subtree:true});
    }
    return true;
  }
  // Browser/OLE dragging of selected text, links or images can leave native
  // input stuck on some WebView2 host-input runtimes. A selection can cross
  // transcript, header and sidebar, or remain in chrome after a task switch:
  // the drag source is not necessarily inside the current conversation.
  // Keep selection/copy and ordinary input native, but only allow application
  // drag sources registered by their owning module. MIME data is not available
  // yet in capture phase and draggable markup alone is not ownership.
  function guardApplicationDrag(event) {
    if (event.defaultPrevented) return;
    const source = event.target?.nodeType === 3 ? event.target.parentElement : event.target;
    if (source?.isConnected &&
        (globalThis.WorkspaceAttachments?.isDragSource?.(source) ||
         globalThis.WorkspaceWorkflow?.isDragSource?.(source))) return;
    event.preventDefault();
  }
  conversation.addEventListener?.("dragstart", guardApplicationDrag, true);
  document.addEventListener?.("dragstart", guardApplicationDrag, true);
  function cancelSelectionRelease() {
    if (selectionReleaseTimer !== null) clearTimeout(selectionReleaseTimer);
    selectionReleaseTimer = null;
  }
  function endSelectionGesture(event, afterDispatch = false) {
    if (!selectionGesture || (event?.pointerId !== undefined && selectionGesture.pointerId !== undefined &&
        event.pointerId !== selectionGesture.pointerId)) return;
    if (afterDispatch) {
      // Keep the original target through the browser's pointerup/mouseup/click
      // dispatch. Replacing it in capture phase can swallow a normal link click.
      if (selectionReleaseTimer !== null) return;
      const gesture = selectionGesture;
      selectionReleaseTimer = setTimeout(() => {
        if (selectionGesture !== gesture) return;
        selectionReleaseTimer = null;selectionGesture = null;flushSelected();
      }, 0);
      return;
    }
    cancelSelectionRelease();
    selectionGesture = null;flushSelected();
  }
  document.addEventListener?.("pointerdown", event => {
    if (event.isPrimary === false) return;
    // Retire a missed release before accepting another gesture. No native or
    // DOM capture is acquired and no click/up event is invented.
    cancelSelectionRelease();selectionGesture = null;
    const source = event.target?.nodeType === 3 ? event.target.parentElement : event.target;
    if (event.button === 0 && event.isPrimary !== false && conversation.contains?.(source) &&
        !globalThis.WorkspaceAttachments?.isDragSource?.(source) &&
        !source?.closest?.('button,input,textarea,select,summary,[contenteditable="true"]')) {
      // A press only holds rendering through click dispatch. A real selection
      // or upward scroll can still pause following while the pointer is down.
      selectionGesture = {pointerId:event.pointerId, sessionId:active?.id, epoch};
    }
    flushSelected();
  }, {capture:true, passive:true});
  document.addEventListener?.("pointerup", event => endSelectionGesture(event, true), {capture:true, passive:true});
  document.addEventListener?.("pointercancel", endSelectionGesture, {capture:true, passive:true});
  document.addEventListener?.("pointermove", event => {
    if (event.buttons === 0 && selectionReleaseTimer === null) endSelectionGesture(event);
  }, {capture:true, passive:true});
  globalThis.addEventListener?.("blur", () => endSelectionGesture());
  function badge() { latest.hidden = !visible() || following; }
  function cancelScroll() {
    if (scrollFrame !== null) globalThis.cancelAnimationFrame?.(scrollFrame);
    scrollFrame = null;
  }
  function clearIntent() { intentUntil = 0; direction = 0; dragging = false; touchY = null; }
  function observeLayout() {
    if (document.hidden || !visible()) {
      observer?.disconnect(); observing = false; cancelScroll(); return;
    }
    if (observing || !globalThis.ResizeObserver) return;
    // One observer for the current task and viewport, not one per message.
    observer ||= new ResizeObserver(changed);
    observer.observe(area);
    const content = $("task-view"); if (content) observer.observe(content);
    observing = true;
  }
  function changed() {
    badge();
    observeLayout();
    if (document.hidden || !visible() || !following || selectionGesture || dragging || touchY !== null || scrollFrame !== null) return;
    const ticket = epoch, sid = active?.id;
    scrollFrame = requestAnimationFrame(() => {
      scrollFrame = null;
      if (ticket !== epoch || sid !== active?.id || document.hidden || !visible()) return;
      // A frame queued before pointerdown must also respect the temporary hold.
      if (selectionGesture) return;
      if (readingSelection()) { pause(); return; }
      if (following && !dragging && touchY === null) area.scrollTop = area.scrollHeight;
      badge();
    });
  }
  function flush() {
    clearTimeout(timer); timer = null;
    const entries = [...pending.values()];
    pending.clear(); pendingCharacters = 0;
    for (const entry of entries) if (entry.sessionId === active?.id && entry.epoch === epoch) entry.apply(entry.data);
    changed();
  }
  function enqueue(data, apply) {
    const key = streamKey(data), incoming = String(data.text || "");
    const text = incoming.slice(0, TEXT_LIMIT);
    // A hidden WebView may suspend RAF and heavily throttle timers. Bounded
    // synchronous pressure flushing prevents its transport buffer growing.
    if (pendingCharacters + text.length > PENDING_LIMIT || (!pending.has(key) && pending.size >= PENDING_MESSAGES)) flush();
    const previous = pending.get(key);
    if (previous) {
      const available = TEXT_LIMIT - previous.data.text.length;
      const addition = text.slice(0, available);
      previous.data.text += addition; pendingCharacters += addition.length;
      previous.data.uiTruncated ||= !!data.uiTruncated || incoming.length > available;
    } else {
      pending.set(key, {data:{...data, text, uiTruncated:!!data.uiTruncated || incoming.length > TEXT_LIMIT}, apply, sessionId:active?.id, epoch});
      pendingCharacters += text.length;
    }
    if (timer !== null) return;
    const ticket = epoch;
    timer = setTimeout(() => {
      timer = null;
      // Flush transport data on the existing batch timer. RAF is only a visual
      // scroll optimization, never the owner of delivery or retained text.
      if (ticket === epoch) flush();
    }, 40);
  }
  function finish(data) {
    const key = streamKey(data), entry = pending.get(key);
    if (entry) pendingCharacters -= entry.data.text.length;
    pending.delete(key);
    if (!pending.size) { clearTimeout(timer); timer = null; }
  }
  function reset() {
    epoch++; pending.clear(); pendingCharacters = 0; clearTimeout(timer); timer = null;
    cancelSelectionRelease();selectionGesture = null;
    selectedBodies.clear();selectedCharacters = 0;selectionObserver?.disconnect();selectionObserver = null;
    cancelScroll(); observer?.disconnect(); observing = false; clearIntent();
    suspended = false; readingTop = 0; following = true; latest.hidden = true;
  }
  function jump() {
    if (readingSelection()) globalThis.getSelection?.().removeAllRanges();
    flushSelected();
    clearIntent(); following = true;
    if (visible() && !document.hidden) area.scrollTop = area.scrollHeight;
    changed();
  }
  function pause() { clearIntent(); following = false; cancelScroll(); badge(); }
  // Find-in-page and drag/copy selection are reading intent too. Revealing an
  // offscreen response may resize the transcript; do not pull that selection
  // back to the latest response when the layout observer runs.
  document.addEventListener?.("selectionchange", () => {
    flushSelected();
    if (!visible() || document.hidden) return;
    if (readingSelection()) pause();
  });
  function suspend() {
    if (!suspended) readingTop = area.scrollTop;
    suspended = true; clearIntent(); observeLayout(); badge();
  }
  function resume() {
    const wasSuspended = suspended; suspended = false;
    if (wasSuspended && !following) area.scrollTop = readingTop;
    changed();
  }
  function nestedInput(target) {
    for (let node = target; node && node !== area; node = node.parentElement || node.parentNode) {
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(node.tagName) || node.isContentEditable) return true;
      if (node.nodeType !== 1 && !node.tagName) continue;
      const style = globalThis.getComputedStyle?.(node);
      if (style && /auto|scroll/.test(style.overflowY) && node.scrollHeight > node.clientHeight + 1) return true;
    }
    return false;
  }
  function intent(value) {
    direction = value; intentUntil = Date.now() + 1000;
    if (value < 0) { following = false; cancelScroll(); badge(); }
  }
  area.addEventListener?.("scroll", () => {
    if (!visible() || document.hidden) return;
    // Browser layout/focus/programmatic scrolls do not revoke follow intent.
    if (dragging) following = atBottom();
    else if (Date.now() < intentUntil && direction > 0 && atBottom()) following = true;
    badge();
  }, {passive:true});
  area.addEventListener?.("wheel", event => {
    if (!visible() || nestedInput(event.target) || !event.deltaY || event.ctrlKey) return;
    intent(Math.sign(event.deltaY));
  }, {passive:true});
  area.addEventListener?.("keydown", event => {
    if (!visible() || event.defaultPrevented || nestedInput(event.target) || event.altKey || event.metaKey) return;
    if (["ArrowUp","PageUp","Home"].includes(event.key)) intent(-1);
    else if (["ArrowDown","PageDown","End"].includes(event.key)) intent(1);
    else if (event.key === " " && !/^(BUTTON|A|SUMMARY)$/.test(event.target?.tagName)) intent(event.shiftKey ? -1 : 1);
  });
  area.addEventListener?.("pointerdown", event => {
    if (!visible() || event.button !== 0 || event.target !== area) return;
    const rect = area.getBoundingClientRect?.(); if (!rect) return;
    const edge = rect.left + (area.clientLeft || 0) + area.clientWidth;
    if (event.clientX >= edge && event.clientX <= rect.right && area.scrollHeight > area.clientHeight) {
      pause(); dragging = true;
    }
  }, {passive:true});
  function endDrag() {
    if (!dragging) return;
    dragging = false; following = atBottom(); clearIntent(); changed();
  }
  document.addEventListener?.("pointerup", endDrag, {passive:true});
  document.addEventListener?.("pointercancel", endDrag, {passive:true});
  area.addEventListener?.("touchstart", event => {
    if (visible() && !nestedInput(event.target) && event.touches?.length === 1) touchY = event.touches[0].clientY;
  }, {passive:true});
  area.addEventListener?.("touchmove", event => {
    if (touchY === null || event.touches?.length !== 1) return;
    const next = event.touches[0].clientY, delta = touchY - next; touchY = next;
    if (delta) intent(Math.sign(delta));
  }, {passive:true});
  function endTouch() { if (touchY !== null) { touchY = null; changed(); } }
  area.addEventListener?.("touchend", endTouch, {passive:true});
  area.addEventListener?.("touchcancel", endTouch, {passive:true});
  globalThis.addEventListener?.("resize", changed, {passive:true});
  document.addEventListener?.("visibilitychange", () => {
    if (document.hidden) endSelectionGesture();
    cancelScroll(); clearIntent();
    if (pending.size) flush(); else changed();
  });
  globalThis.addEventListener?.("pagehide", reset);
  latest.onclick = jump;
  return {enqueue, flush, finish, reset, changed, jump, pause, suspend, resume, deferSelected, pruneSelected, isFollowing:() => following};
})();
