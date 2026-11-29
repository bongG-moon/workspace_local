"use strict";

// A local index of the currently mounted requests. No transcript fetches,
// response copies, per-token rebuilds or per-scroll layout scans are needed.
globalThis.WorkspaceConversationNav = (() => {
  const area = document.getElementById("work-area");
  const conversation = document.getElementById("conversation");
  const task = document.getElementById("task-view");
  const app = document.querySelector(".app");
  if (!area || !conversation || !task || !app) return {refresh(){}, close(){}};
  const make = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const icon = name => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    const use = document.createElementNS(svg.namespaceURI, "use");
    svg.setAttribute("class", "icon"); svg.setAttribute("aria-hidden", "true");
    use.setAttribute("href", "#i-" + name); svg.append(use); return svg;
  };
  const nav = make("nav", "conversation-nav");
  nav.id = "conversation-nav"; nav.setAttribute("aria-label", "대화 바로가기"); nav.hidden = true;
  const rail = make("div", "conversation-nav-rail");
  const compact = make("button", "conversation-nav-compact");
  compact.type = "button"; compact.append(icon("chat"), make("span", "", "대화 목록"));
  compact.setAttribute("aria-label", "현재 불러온 대화 목록 열기"); compact.setAttribute("aria-expanded", "false");
  const preview = make("div", "conversation-nav-preview");
  preview.id = "conversation-nav-preview"; preview.setAttribute("role", "tooltip"); preview.hidden = true;
  const previewMeta = make("span", "conversation-nav-preview-meta");
  const previewTitle = make("strong", "conversation-nav-preview-title");
  const previewAnswer = make("p", "conversation-nav-preview-answer");
  preview.append(previewMeta, previewTitle, previewAnswer);
  const panel = make("section", "conversation-nav-panel");
  panel.id = "conversation-nav-panel"; panel.hidden = true; panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", "대화 바로가기 목록");
  const head = make("div", "conversation-nav-head"), heading = make("strong", "", "대화 목록");
  const closeButton = make("button", "conversation-nav-close");
  closeButton.type = "button"; closeButton.setAttribute("aria-label", "대화 목록 닫기"); closeButton.append(icon("close"));
  head.append(heading, closeButton);
  const scope = make("p", "conversation-nav-scope", "현재 불러온 요청을 표시해요.");
  const list = make("div", "conversation-nav-list");
  panel.append(head, scope, list); compact.setAttribute("aria-controls", panel.id);
  nav.append(rail, compact, preview, panel); area.parentElement.append(nav);

  const keys = new WeakMap();
  let serial = 0, sid = null, entries = [], groups = [], current = null;
  let frame = null, positionFrame = null, observer = null, resize = null, observingSize = false;
  let mounted = false, geometry = null, popupGeometry = null, returnFocus = null, pressed = null;
  let dirty = true, highlight = null, highlightTimer = null;
  let railFrame = null, railBrowsing = false, railPointer = null, previewGroup = null, previewTimer = null, visibleCapacity = 0, railHeight = 0;
  const emphasized = new Set();
  const TICK_HEIGHT = 14, NAV_TOP_INSET = 24, NAV_BOTTOM_GAP = 8;
  const keyFor = node => { if (!keys.has(node)) keys.set(node, ++serial); return keys.get(node); };
  const sessionId = () => typeof active !== "undefined" ? active?.id || null : null;
  const allowed = () => !!sessionId() && !(typeof appClosed !== "undefined" && appClosed) &&
    !document.hidden && !task.hidden && !task.inert && !conversation.hidden &&
    !app.matches(".catalog-open,.extension-open,.mini-mode") && !document.querySelector("dialog[open]");
  const requestNodes = () => [...conversation.children].filter(node => node.matches("article.message.user:not([hidden])"));
  const titleFor = node => node.dataset.navPreview || boundedText(node.querySelector(".message-body"), 120) || "첨부 자료 요청";
  const live = entry => sid === sessionId() && entry?.node.isConnected && entry.node.parentElement === conversation;

  function boundedText(body, limit) {
    if (!body) return "";
    const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    let text = "", node, visited = 0;
    while (text.length < limit && visited++ < 256 && (node = walker.nextNode())) {
      if (node.parentElement?.closest("button,script,style,[aria-hidden='true']")) continue;
      const part = (node.nodeValue || "").slice(0, limit - text.length).replace(/\s+/g, " ");
      text += (text ? " " : "") + part;
    }
    return text.slice(0, limit).trim();
  }
  function answerFor(entry) {
    // Read only a small excerpt on demand. Never clone an answer or walk all
    // response/table text when indexing requests or receiving streamed tokens.
    let node = entry.node.nextElementSibling, visited = 0;
    while (node && visited++ < 150) {
      if (node.matches("article.message.user:not([hidden])")) break;
      if (node.matches("article.message.assistant:not([hidden])")) {
        const text = boundedText(node.querySelector(".message-body"), 280);
        if (text) return text;
      }
      node = node.nextElementSibling;
    }
    return "아직 표시할 답변이 없어요.";
  }
  function shapeTicks() {
    for (const button of emphasized) {
      button.removeAttribute("data-distance"); button.classList.remove("is-previewed");
    }
    emphasized.clear();
    const index = previewGroup?.start ?? entries.findIndex(entry => entry.node === current);
    for (let distance = -3; distance <= 3; distance++) {
      const button = groups[index + distance]?.button;
      if (!button || index < 0) continue;
      button.dataset.distance = String(Math.abs(distance)); emphasized.add(button);
    }
    if (previewGroup) {previewGroup.button.classList.add("is-previewed");emphasized.add(previewGroup.button);}
  }
  function updateRailEdges() {
    if (!mounted || nav.classList.contains("conversation-nav-narrow")) return;
    const maximum = rail.scrollHeight - rail.clientHeight;
    rail.classList.toggle("has-earlier", rail.scrollTop > 1);
    rail.classList.toggle("has-later", maximum - rail.scrollTop > 1);
  }
  function revealCurrent(force = false) {
    if (!geometry || nav.classList.contains("conversation-nav-narrow") || (!force && (railBrowsing || pressed))) return;
    const index = entries.findIndex(entry => entry.node === current);
    if (index < 0) return;
    // Fixed row sizes let the rail follow the request without measuring every
    // button. Explicit rail browsing keeps its own scroll position until exit.
    const height = railHeight;
    const top = index * TICK_HEIGHT, bottom = top + TICK_HEIGHT;
    if (!force && top >= rail.scrollTop + TICK_HEIGHT && bottom <= rail.scrollTop + height - TICK_HEIGHT) return;
    const desired = index * TICK_HEIGHT + TICK_HEIGHT / 2 - height / 2;
    rail.scrollTop = Math.max(0, Math.min(desired, entries.length * TICK_HEIGHT - height));
    updateRailEdges();
  }
  function markCurrent(node) {
    if (current === node) return;
    current = node;
    const index = entries.findIndex(entry => entry.node === node);
    for (const group of groups) {
      const selected = group.start <= index && index <= group.end;
      if (selected) group.button.setAttribute("aria-current", "location");
      else group.button.removeAttribute("aria-current");
    }
    for (const button of list.children) {
      if (button._entry?.node === node) button.setAttribute("aria-current", "location");
      else button.removeAttribute("aria-current");
    }
    shapeTicks(); revealCurrent();
  }
  function updateCurrent() {
    positionFrame = null;
    if (!mounted || !allowed() || sid !== sessionId()) return;
    if (globalThis.WorkspaceStream?.isFollowing()) {markCurrent(entries.at(-1)?.node);return;}
    // A short final answer cannot always align its request with the top edge.
    // At the scroll end, keep the final request selected instead of its predecessor.
    if (area.scrollTop > 0 && area.scrollHeight - area.clientHeight - area.scrollTop <= 2) {
      markCurrent(entries.at(-1)?.node); return;
    }
    // IO alone misses a jump from above its band to below it. Binary search
    // requests only: at most eight request bounds with the existing 150 cap.
    // A single RAF coalesces scroll/IO; streamed tokens do not call this.
    const top = area.getBoundingClientRect().top + 13;
    let low = 0, high = entries.length - 1, found = 0;
    while (low <= high) {
      const middle = (low + high) >> 1;
      if (entries[middle].node.getBoundingClientRect().top <= top) {found = middle;low = middle + 1;}
      else high = middle - 1;
    }
    markCurrent(entries[found]?.node || null);
  }
  function schedulePosition() {
    if (mounted && positionFrame === null) positionFrame = requestAnimationFrame(updateCurrent);
  }
  function observeRequests() {
    observer?.disconnect(); area.removeEventListener("scroll", schedulePosition);
    if (mounted) area.addEventListener("scroll", schedulePosition, {passive:true});
    if (!globalThis.IntersectionObserver || !mounted) return;
    observer ||= new IntersectionObserver(schedulePosition, {root:area, rootMargin:"-12px 0px -65% 0px", threshold:0});
    for (const entry of entries) observer.observe(entry.node);
  }
  function closePanel(restore = false) {
    panel.hidden = true; list.replaceChildren(); compact.setAttribute("aria-expanded", "false");
    if (returnFocus) returnFocus.setAttribute("aria-expanded", "false");
    if (restore && returnFocus?.isConnected && !nav.hidden) returnFocus.focus({preventScroll:true});
    returnFocus = null;
  }
  function hidePreview() { clearTimeout(previewTimer); previewTimer = null; preview.hidden = true; previewGroup = null; shapeTicks(); }
  function queuePreview(group) {
    hidePreview();
    if (!panel.hidden || !allowed() || !live(entries[group.start])) return;
    previewGroup = group; shapeTicks();
    previewTimer = setTimeout(() => {
      previewTimer = null;
      if (previewGroup === group) showPreview(group);
    }, 150);
  }
  function placePopup(element, button) {
    // The rail may extend beside an expanded composer. Its tooltip must stay
    // inside the real conversation viewport, not cover the input or queue.
    const clip = popupGeometry;
    if (!clip) return;
    const rect = button.getBoundingClientRect();
    const width = Math.min(element === panel ? 300 : 360, Math.max(180, clip.width - 42), innerWidth - 24);
    const left = Math.max(12, Math.min(rect.right + 8, clip.right - width - 8, innerWidth - width - 12));
    const height = element === panel ? Math.min(390, clip.height - 24) : Math.min(156, clip.height - 16);
    const targetTop = element === panel ? rect.top : rect.top + rect.height / 2 - height / 2;
    const top = Math.max(clip.top + 8, Math.min(targetTop, clip.bottom - height - 8));
    element.style.left = left + "px"; element.style.top = top + "px"; element.style.width = width + "px";
    element.style.maxHeight = Math.max(100, height) + "px";
  }
  function showPreview(group) {
    if (!panel.hidden || !allowed() || !live(entries[group.start])) return;
    const first = entries[group.start];
    previewGroup = group; shapeTicks();
    previewMeta.textContent = `${group.start + 1}번째 요청`;
    previewTitle.textContent = first.title;
    previewAnswer.textContent = answerFor(first);
    placePopup(preview, group.button); preview.hidden = false;
  }
  function jump(entry) {
    if (!allowed() || !live(entry)) { closePanel(); refresh(); return; }
    globalThis.WorkspaceStream?.pause();
    closePanel(); hidePreview();
    // Measure only the selected request once. Do not measure every answer or table.
    area.scrollTo({top:area.scrollTop + entry.node.getBoundingClientRect().top - area.getBoundingClientRect().top - 12,
      behavior:"instant"});
    entry.node.tabIndex = -1; entry.node.focus({preventScroll:true});
    railBrowsing = false; markCurrent(entry.node); revealCurrent(true);
    if (highlight) highlight.classList.remove("conversation-nav-target");
    clearTimeout(highlightTimer); highlight = entry.node; highlight.classList.add("conversation-nav-target");
    highlightTimer = setTimeout(() => { highlight?.classList.remove("conversation-nav-target"); highlight = null; }, 900);
  }
  function focusChoice(button) {
    if (!button) return;
    if (button.parentElement === rail) {
      railBrowsing = true;
      const index = groups.findIndex(group => group.button === button);
      const height = railHeight;
      const top = index * TICK_HEIGHT, bottom = top + TICK_HEIGHT;
      if (top < rail.scrollTop + TICK_HEIGHT) rail.scrollTop = Math.max(0, top - TICK_HEIGHT);
      else if (bottom > rail.scrollTop + height - TICK_HEIGHT) rail.scrollTop = bottom - height + TICK_HEIGHT;
      updateRailEdges();
    }
    button.focus({preventScroll:true});
    if (button.parentElement !== list) return;
    // Only the chosen option is measured. Keep keyboard focus visible inside
    // the popup without scrolling the conversation behind it.
    const rect = button.getBoundingClientRect(), clip = list.getBoundingClientRect();
    if (rect.top < clip.top) list.scrollTop += rect.top - clip.top;
    else if (rect.bottom > clip.bottom) list.scrollTop += rect.bottom - clip.bottom;
  }
  function openPanel(start, end, button) {
    if (!allowed()) return;
    closePanel(); hidePreview(); returnFocus = button;
    heading.textContent = start === 0 && end === entries.length - 1 ? "대화 목록" : `${start + 1}–${end + 1}번째 요청`;
    scope.textContent = `현재 불러온 요청 ${entries.length}개`;
    for (const entry of entries.slice(start,end + 1)) {
      const item = make("button", "conversation-nav-item"); item.type = "button"; item._entry = entry;
      const index = entries.indexOf(entry);
      item.append(make("span", "conversation-nav-number", String(index + 1)), make("span", "conversation-nav-text", entry.title));
      item.setAttribute("aria-label", `${index + 1}번째 요청으로 이동: ${entry.title}`);
      if (entry.node === current) item.setAttribute("aria-current", "location");
      item.onclick = () => jump(entry); list.append(item);
    }
    button.setAttribute("aria-expanded", "true");
    placePopup(panel, button); panel.hidden = false;
    focusChoice(list.querySelector('[aria-current="location"]') || list.firstElementChild || closeButton);
  }
  function renderGroups() {
    // Short histories stay centered and grow equally upward and downward.
    // Full histories use the entire stable region without fetching more requests.
    const availableHeight = geometry.height - NAV_TOP_INSET - NAV_BOTTOM_GAP;
    railHeight = Math.min(entries.length * TICK_HEIGHT, availableHeight);
    visibleCapacity = Math.max(1, Math.floor(availableHeight / TICK_HEIGHT));
    rail.style.height = railHeight + "px";
    const next = [];
    for (let start = 0; start < entries.length; start++) {
      const end = start, key = entries[start].key;
      let group = groups.find(item => item.key === key);
      if (!group) {
        const button = make("button", "conversation-nav-tick"); button.type = "button";
        button.append(make("span", "conversation-nav-line"));
        group = {button, key, start, end};
        button.onmouseenter = () => {railBrowsing = true;queuePreview(group);}; button.onmouseleave = hidePreview;
        button.onfocus = () => queuePreview(group); button.onblur = hidePreview;
        button.onclick = () => jump(entries[group.start]);
      }
      group.start = start; group.end = end;
      const label = `${start + 1}번째 요청으로 이동: ${entries[start].title}`;
      group.button.setAttribute("aria-label", label); group.button.setAttribute("aria-describedby", preview.id);
      group.button.removeAttribute("aria-haspopup"); group.button.removeAttribute("aria-controls");
      next.push(group);
    }
    for (const group of groups) if (!next.includes(group)) group.button.remove();
    next.forEach((group, index) => { if (rail.children[index] !== group.button) rail.insertBefore(group.button, rail.children[index] || null); });
    groups = next;
    const previous = current; current = null; markCurrent(previous);
    updateRailEdges();
  }
  function deactivate() {
    mounted = false; nav.hidden = true; closePanel(); hidePreview(); observer?.disconnect(); area.removeEventListener("scroll",schedulePosition);
    if (positionFrame !== null) {cancelAnimationFrame(positionFrame);positionFrame = null;}
    if (railFrame !== null) {cancelAnimationFrame(railFrame);railFrame = null;}
    railBrowsing = false; railPointer = null;
    if (observingSize) { resize?.disconnect(); observingSize = false; }
  }
  function sync() {
    frame = null;
    if (pressed) { dirty = true; return; }
    const nextId = sessionId();
    if (nextId !== sid) { closePanel(); hidePreview(); current = null; entries = []; groups.forEach(g=>g.button.remove()); groups=[]; sid = nextId; dirty = true; railBrowsing = false; rail.scrollTop = 0; }
    if (!allowed()) { deactivate(); return; }
    let changed = false;
    if (dirty) {
      const nodes = requestNodes();
      changed = nodes.length !== entries.length || nodes.some((node,index) => entries[index]?.node !== node || entries[index]?.title !== titleFor(node));
      if (changed) { closePanel(); entries = nodes.map(node => ({node,key:keyFor(node),title:titleFor(node)})); }
      dirty = false;
    }
    if (entries.length < 2) { deactivate(); return; }
    const rect = area.getBoundingClientRect();
    if (rect.width < 100 || rect.height < 120) { deactivate(); return; }
    const narrow = rect.width < 600 || innerWidth <= 700;
    // Use the designed empty-input footprint, never the first observed
    // height: startup can already contain a restored draft, attachments or queue.
    const reserve = parseFloat(getComputedStyle(nav).getPropertyValue("--conversation-nav-composer-reserve")) || 145;
    const bottom = narrow ? rect.bottom : Math.min(area.parentElement.getBoundingClientRect().bottom, innerHeight) - reserve;
    const height = bottom - rect.top;
    if (height < 120) { deactivate(); return; }
    const resized = !geometry || geometry.width !== rect.width || geometry.height !== height || geometry.left !== rect.left || geometry.top !== rect.top;
    const clipChanged = !popupGeometry || popupGeometry.height !== rect.height || popupGeometry.top !== rect.top;
    popupGeometry = {left:rect.left,right:rect.right,top:rect.top,bottom:rect.bottom,width:rect.width,height:rect.height};
    geometry = {...popupGeometry,bottom,height};
    nav.classList.toggle("conversation-nav-narrow", narrow);
    nav.style.left = (rect.left + (narrow ? 8 : 4)) + "px";
    nav.style.top = (narrow ? bottom - 42 : rect.top + NAV_TOP_INSET) + "px";
    nav.style.height = (narrow ? 32 : height - NAV_TOP_INSET - NAV_BOTTOM_GAP) + "px";
    nav.hidden = false;
    if (changed || resized || !mounted) { closePanel(); hidePreview(); renderGroups(); }
    else if (clipChanged) { closePanel(); hidePreview(); }
    const previouslyMounted = mounted; mounted = true;
    updateRailEdges();
    if (changed || !previouslyMounted) observeRequests();
    if (changed || resized || clipChanged || !previouslyMounted) schedulePosition();
    if (!observingSize && globalThis.ResizeObserver) {resize ||= new ResizeObserver(() => schedule(false));resize.observe(area);observingSize = true;}
  }
  function schedule(rebuild) {
    dirty ||= !!rebuild;
    if (frame === null) frame = requestAnimationFrame(sync);
  }
  function refresh() { schedule(true); }
  compact.onclick = () => panel.hidden ? openPanel(0,entries.length - 1,compact) : closePanel(true);
  closeButton.onclick = () => closePanel(true);
  rail.addEventListener("scroll", () => {
    if (railFrame !== null) return;
    railFrame = requestAnimationFrame(() => {
      railFrame = null; updateRailEdges(); hidePreview();
      // Native scrolling can finish after pointerenter. Retarget the tooltip
      // to the actual stationary pointer, rather than showing the old row.
      if (railPointer && allowed()) {
        const target = document.elementFromPoint(railPointer.x, railPointer.y)?.closest(".conversation-nav-tick");
        const group = groups.find(item => item.button === target);
        if (group && target.parentElement === rail) {queuePreview(group);return;}
      }
      const focused = document.activeElement;
      if (focused?.parentElement === rail && focused.matches(":focus-visible")) {
        const index = groups.findIndex(group => group.button === focused), top = index * TICK_HEIGHT - rail.scrollTop;
        if (top >= 0 && top + TICK_HEIGHT <= rail.clientHeight) queuePreview(groups[index]);
      }
    });
  }, {passive:true});
  rail.addEventListener("pointermove", event => {
    if (event.pointerType !== "touch") railPointer = {x:event.clientX,y:event.clientY};
  }, {passive:true});
  rail.addEventListener("wheel", () => {railBrowsing = true;}, {passive:true});
  rail.addEventListener("touchstart", () => {railBrowsing = true;}, {passive:true});
  rail.addEventListener("mouseleave", () => {railPointer = null;if (!pressed && !rail.contains(document.activeElement)) railBrowsing = false;hidePreview();});
  area.addEventListener("pointerdown", () => {railBrowsing = false;}, {passive:true});
  area.addEventListener("wheel", () => {railBrowsing = false;}, {passive:true});
  nav.addEventListener("pointerdown", event => {
    if (event.button === 0) pressed = event.target.closest("button");
  });
  nav.addEventListener("click", event => {
    const button = event.target.closest("button");
    if (event.detail && button !== pressed) {event.preventDefault();event.stopImmediatePropagation();}
    pressed = null; if (dirty) schedule(false);
  }, true);
  document.addEventListener("pointerup", () => {
    if (!pressed) return;
    // Native click follows pointerup before this task. Never replay an action.
    setTimeout(() => {pressed = null;if (dirty) schedule(false);}, 0);
  });
  document.addEventListener("pointercancel", () => {pressed = null;hidePreview();schedule(false);});
  document.addEventListener("pointerdown", event => {if (!nav.contains(event.target)) {closePanel();hidePreview();}}, true);
  nav.addEventListener("keydown", event => {
    if (event.key === "Escape") {event.preventDefault();closePanel(true);hidePreview();return;}
    if (!['ArrowUp','ArrowDown','Home','End'].includes(event.key)) return;
    const container = event.target.closest(".conversation-nav-list") || event.target.closest(".conversation-nav-rail");
    if (!container) return;
    const buttons = [...container.querySelectorAll("button")], index = buttons.indexOf(event.target);
    if (index < 0) return;
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : Math.max(0,Math.min(buttons.length - 1,index + (event.key === 'ArrowUp' ? -1 : 1)));
    event.preventDefault(); focusChoice(buttons[next]);
  });
  globalThis.addEventListener("blur", () => {pressed = null;railBrowsing = false;railPointer = null;closePanel();hidePreview();});
  globalThis.addEventListener("resize", () => schedule(false), {passive:true});
  document.addEventListener("visibilitychange", () => schedule(false));
  document.addEventListener("toggle", event => {if (event.target.tagName === "DIALOG") schedule(false);}, true);
  document.addEventListener("close", event => {if (event.target.tagName === "DIALOG") schedule(false);}, true);
  if (globalThis.MutationObserver) {
    new MutationObserver(refresh).observe(conversation, {childList:true});
    const visibility = new MutationObserver(() => schedule(false));
    visibility.observe(task, {attributes:true,attributeFilter:['hidden','inert']});
    visibility.observe(conversation, {attributes:true,attributeFilter:['hidden']});
    visibility.observe(app, {attributes:true,attributeFilter:['class','style']});
  }
  schedule(true);
  return {refresh, close:() => {deactivate();}, snapshot:() => ({sessionId:sid,requests:entries.length,groups:groups.length,
    visible:!nav.hidden,compact:nav.classList.contains("conversation-nav-narrow"),current:entries.findIndex(entry=>entry.node===current),observed:mounted?entries.length:0,
    visibleCapacity,railScrollTop:rail.scrollTop,earlier:rail.classList.contains("has-earlier"),later:rail.classList.contains("has-later")})};
})();
