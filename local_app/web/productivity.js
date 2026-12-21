"use strict";

// Panels share the active task lifecycle. Only explicit continuation creates a summary.
globalThis.WorkspaceProductivityActions = (() => {
  let generation = 0, fileGeneration = 0, context = null, runs = [], priorFocus = null;
  const changes = $("changes-dialog"), branch = $("branch-dialog");
  let closeExplorer = null, comparison = null, mode = "unified", selectedHunk = 0, candidateContext = null;
  const current = ticket => ticket === generation && context === active?.id && !appClosed;
  const compacting = () => typeof contextCompacting === "function" && contextCompacting();
  const canBranch = () => !compacting() && !!active?.sessionId && active?.branch?.status !== "pending" && ["idle", "done"].includes(active.state) && !boot.demo && !sending;
  const pendingContinuations = new Set(), noticeClaims = new Map(), noticeAttempts = new WeakMap();
  const meter = $("context-meter"), panel = $("context-panel"), notice = $("context-notice");
  const control = $("context-control"), check = $("context-check");
  let checkOwner = null, meterOwner = null, noticeOwner = null, introOwner = null;
  let detailHost = null, displayedBreakdown = null;
  let expanded = false, pinned = false, leaveTimer;
  const switching = () => typeof pendingSelection !== "undefined" && !!pendingSelection;
  const isContinuing = sid => pendingContinuations.has(sid);
  function workView() {
    return !!active && active.kind !== "chat" && !appClosed && !boot.demo &&
      !globalThis.WorkspaceModes?.isChat() && !globalThis.WorkspaceCapabilities?.isOpen() &&
      !globalThis.WorkspaceExtensions?.isOpen?.();
  }
  function canContinue() {
    const retained = !!active?.sessionId && active?.branch?.status !== "pending" &&
      ["error", "stopped"].includes(active.state) && active.connectionStopped === true &&
      !["stopping", "failed"].includes(active.stopState) && !boot.demo && !sending;
    return workView() && (canBranch() || retained) && active.trusted !== false &&
      !active.choice && !$("requests").children.length && !!(active.lastRunId || active.messages?.length >= 2);
  }
  function sameTurn(a,b) {
    return !!a && !!b && a.id === b.id && a.sessionId === b.sessionId && a.runId === b.runId;
  }
  function sameReading(a,b) {
    return sameTurn(a,b) && a.used === b.used && a.capacity === b.capacity && a.compactWindow === b.compactWindow &&
      a.estimated === b.estimated && a.autoCompacted === b.autoCompacted;
  }
  // Only use the most recent root model's measured input. Missing readings
  // (e.g. immediately after /compact) must never look like an empty window.
  function reading() {
    if (!active?.contextUsage || !active.sessionId || !workView()) return null;
    const {usedTokens:used,windowTokens,modelWindowTokens} = active.contextUsage;
    if (!Number.isSafeInteger(used) || !Number.isSafeInteger(windowTokens) ||
        windowTokens <= 0 || used <= 0 || used > windowTokens) return null;
    // Match claim_context_notice. A smaller auto-compact window is detail only.
    const capacity = Number.isSafeInteger(modelWindowTokens) && modelWindowTokens > windowTokens
      ? modelWindowTokens : windowTokens;
    const ratio = 100 * used / capacity;
    return {id:active.id, sessionId:active.sessionId, runId:active.lastRunId || null,
      used, capacity, compactWindow:capacity > windowTokens ? windowTokens : null,
      autoCompacted:active.contextCompacted === true && active.contextAutoCompacted === true,
      estimated:active.contextUsage.estimated === true, percent:Math.round(ratio), ratio, critical:ratio >= 90};
  }
  function closeContextPanel() {
    if (!expanded) return;
    clearTimeout(leaveTimer);
    expanded = pinned = false;
    panel.hidden = true;
    clearBreakdown();
    delete notice.dataset.detail;
    meter.setAttribute("aria-expanded","false");
    meter.setAttribute("aria-controls",noticeOwner ? "context-notice" : "context-panel");
  }
  const groupLabels = {messages:"대화와 결과", tools:"도구 정의", system:"시스템 지침",
    skills:"스킬", memory:"지침 파일", other:"기타"};
  const scopeLabels = {user:"사용자 공통", project:"업무 폴더", managed:"조직 공통", auto:"자동 기억", unknown:"출처 미확인"};
  function clearBreakdown() {
    if (!displayedBreakdown) return;
    displayedBreakdown = null;
    detailHost.hidden = true;
    detailHost.replaceChildren();
    panel.scrollTop = 0;
  }
  function liveBreakdown() {
    if (switching() || active?.trusted !== true || active.connection?.connected !== true ||
        active.connectionStopped || active.pendingRunId || !["idle","done"].includes(active.state)) return null;
    const detail = active.contextUsage?.breakdown;
    return detail && (Object.keys(detail.groups || {}).length || detail.files?.length) ? detail : null;
  }
  function breakdownSection(id, icon, title, description) {
    const section = el("details"), summary = el("summary"), label = el("span",title);
    const svg = document.createElementNS("http://www.w3.org/2000/svg","svg");
    const use = document.createElementNS(svg.namespaceURI,"use");
    section.id = id;
    svg.setAttribute("class","icon");
    svg.setAttribute("aria-hidden","true");
    use.setAttribute("href","#i-" + icon);
    svg.append(use);
    label.append(el("small",description));
    summary.append(svg,label);
    const body = el("div",null,"context-detail-body");
    section.append(summary,body);
    detailHost.append(section);
    return body;
  }
  function instructionFiles(detail) {
    // The controller supplies display names only. Never show a path in their place.
    return Array.isArray(detail?.files) ? detail.files.filter(file =>
      typeof file?.name === "string" && file.name && !/[\\/:]/.test(file.name) &&
      Number.isSafeInteger(file.tokens) && file.tokens >= 0) : [];
  }
  function renderInstructions(body,detail) {
    const files = instructionFiles(detail);
    body.replaceChildren();
    if (!files.length) {
      body.append(el("p","현재 연결에서 지침 파일 목록을 받지 못했어요.","context-detail-note"));
      return;
    }
    body.append(el("p","현재 대화에 포함된 지침 파일과 예상 토큰 수예요. 각 규칙이 답변에 반영됐는지는 알 수 없어요.","context-detail-note"));
    for (const file of files) {
      const row = el("div",null,"context-file"), label = el("span");
      label.append(el("bdi",file.name),el("small",scopeLabels[file.scope] || scopeLabels.unknown));
      row.append(label,el("span",file.tokens.toLocaleString("ko-KR") + " 토큰"));
      body.append(row);
    }
    if (detail.limited) body.append(el("p","일부 파일만 표시해요.","context-detail-note"));
  }
  function renderUsageItems(body,detail,sample) {
    const groups = Object.keys(groupLabels).filter(key => Number.isSafeInteger(detail.groups?.[key]) &&
      detail.groups[key] > 0).sort((a,b) => detail.groups[b] - detail.groups[a]);
    body.replaceChildren();
    const note = text => body.append(el("p",text,"context-detail-note"));
    if (!groups.length) { note("현재 연결에서 항목별 사용량을 확인할 수 없어요."); return; }
    for (const key of groups) {
      const tokens = detail.groups[key], row = el("div",null,"context-group");
      const track = el("span",null,"context-track"), fill = el("span");
      track.setAttribute("aria-hidden","true");
      fill.style.width = Math.min(100,100 * tokens / sample.used) + "%";
      track.append(fill);
      row.append(el("span",groupLabels[key]),track,el("span",tokens.toLocaleString("ko-KR")));
      body.append(row);
    }
    note("대기 중인 도구와 압축용 여유 공간은 제외한 추정치예요.");
    if (detail.groups.tools > sample.used / 2 && globalThis.WorkspaceCustomizations?.open) {
      const tools = el("button","연결 도구 보기","context-show-tools");
      tools.type = "button";
      tools.onclick = () => {
        if (!expanded || displayedBreakdown?.items !== body || liveBreakdown() !== detail ||
            !sameReading(sample,reading())) return;
        closeContextPanel();
        return globalThis.WorkspaceCustomizations.open("mcp",sample.id);
      };
      body.append(tools);
    } else if (detail.groups.messages > sample.used / 2) {
      note("대화와 결과가 절반 이상이에요. 아래에서 대화를 압축하거나 새 업무로 이어갈 수 있어요.");
    }
  }
  // Keep the native disclosures and their keyboard focus across same-turn
  // refinements. Opening either section uses only the already-received reading.
  function renderBreakdown(sample, detail) {
    if (!detail) return clearBreakdown();
    if (displayedBreakdown?.detail === detail && sameReading(displayedBreakdown.sample,sample)) return;
    if (!detailHost) {
      detailHost = el("div",null,"context-details");
      $("context-recent-auto").after(detailHost);
    }
    if (!displayedBreakdown) {
      detailHost.hidden = false;
      displayedBreakdown = {
        items:breakdownSection("context-usage-items","report","사용 항목","항목별 예상 토큰 수"),
        rules:breakdownSection("context-instructions","book-open","적용 지침","AI가 참고하는 업무 규칙과 메모")
      };
    }
    displayedBreakdown.sample = sample;
    displayedBreakdown.detail = detail;
    renderUsageItems(displayedBreakdown.items,detail,sample);
    renderInstructions(displayedBreakdown.rules,detail);
  }
  function hideNotice() {
    if (noticeOwner) closeContextPanel();
    noticeOwner = null;
    notice.hidden = true;
    meter.setAttribute("aria-controls","context-panel");
  }
  function resetContextNotices() {
    // A claim sent before /clear or compaction may arrive after the next turn.
    noticeClaims.delete(active.id);
    noticeAttempts.delete(active);
    hideNotice();
  }
  function canCompress() {
    return !switching() && !isContinuing(active?.id) && typeof canCompactContext === "function" && canCompactContext();
  }
  function updateContextButtons() {
    const compactDisabled = !canCompress();
    const handoffDisabled = switching() || !canContinue() || isContinuing(active.id);
    $("context-compact").disabled = $("context-notice-compact").disabled = compactDisabled;
    $("context-handoff").disabled = $("context-continue").disabled = handoffDisabled;
  }
  function setNoticeReading(sample) {
    noticeOwner = sample;
    notice.dataset.critical = String(sample.critical);
    const percent = sample.percent;
    $("context-notice-title").textContent = sample.critical
      ? "컨텍스트가 " + (100 - percent) + "% 남았어요" : "컨텍스트를 " + percent + "% 사용했어요";
  }
  function ownsCheck() {
    return !!checkOwner && active?.id === checkOwner.id && active.sessionId === checkOwner.sessionId &&
      (active.lastRunId || null) === checkOwner.runId;
  }
  function waitingForUsage(eligible) {
    const pending = eligible && active.contextPending === true && !!active.lastRunId && !active.contextCompacted;
    if (checkOwner && (!eligible || !ownsCheck() || checkOwner.pending !== pending)) {
      if (checkOwner.timer != null) clearTimeout(checkOwner.timer);
      checkOwner = null;
    }
    if (eligible && !checkOwner) {
      const owner = {id:active.id, sessionId:active.sessionId, runId:active.lastRunId || null, pending};
      checkOwner = owner;
      control.dataset.level = "normal";
      // Only reveal the manual fallback. A late summary still belongs to this turn.
      if (pending) owner.timer = setTimeout(() => {
        if (owner !== checkOwner || !ownsCheck()) return;
        owner.timer = null;
        updateMeter(reading());
      }, 10000);
    }
    return checkOwner?.timer != null;
  }
  function formatPercent(percent) {
    return percent === 0 ? "1% 미만" : percent + "%";
  }
  function updateMeter(sample) {
    const compressing = compacting() && workView();
    if (meterOwner && (!sameReading(meterOwner,sample) || compressing)) {
      // The session window may refine the first reading after this response.
      // Keep an open panel or an already claimed warning at the same level.
      if (compressing || !sameTurn(meterOwner,sample)) closeContextPanel();
      if (noticeOwner) {
        if (!compressing && sameTurn(noticeOwner,sample) && noticeOwner.critical === sample.critical &&
            sample.ratio > 60) setNoticeReading(sample);
        else hideNotice();
      }
      meterOwner = null;
    }
    const eligible = !sample && !compressing && workView() && !switching() &&
      typeof canRequestContextUsage === "function" && canRequestContextUsage();
    const waiting = waitingForUsage(eligible);
    const hidden = !sample && !compressing && !waiting;
    const offerCheck = eligible && !waiting;
    if (check.hidden === offerCheck) check.hidden = !offerCheck;
    if (meter.hidden !== hidden) meter.hidden = hidden;
    if (control.hidden !== (hidden && !offerCheck)) control.hidden = hidden && !offerCheck;
    if (hidden) return;
    if (compressing || waiting) {
      const label = compressing ? "압축 중" : "확인 중";
      if (!meter.disabled || $("context-percent").textContent !== label) {
        meter.disabled = true;
        control.dataset.level = "normal";
        $("context-ring").setAttribute("stroke-dasharray","68 100");
        $("context-percent").textContent = label;
        meter.setAttribute("aria-label",compressing ? "대화 압축 중" : "컨텍스트 사용량 확인 중");
      }
      return;
    }
    if (expanded || noticeOwner) updateContextButtons();
    if (expanded && !panel.hidden) renderBreakdown(sample,liveBreakdown());
    if (meterOwner) return;
    meterOwner = sample;
    meter.disabled = false;
    const {used,capacity,percent,ratio,compactWindow} = sample;
    const prefix = (sample.estimated ? "약 " : "") + used.toLocaleString("ko-KR") + " / ";
    control.dataset.level = ratio >= 80 ? "high" : "normal";
    const display = formatPercent(percent);
    $("context-percent").textContent = $("context-value").textContent = display;
    meter.setAttribute("aria-label","컨텍스트 사용량 " + display + (compactWindow ? ", 모델 전체 기준, 상세 보기" : ", 상세 보기"));
    $("context-ring").setAttribute("stroke-dasharray",ratio + " 100");
    $("context-count").textContent = $("context-notice-count").textContent =
      prefix + capacity.toLocaleString("ko-KR") + " 토큰";
    $("context-basis").hidden = $("context-notice-basis").hidden = !compactWindow;
    $("context-model").hidden = $("context-notice-model").hidden = !compactWindow;
    $("context-model").textContent = $("context-notice-model").textContent = compactWindow
      ? "자동 압축 기준 " + compactWindow.toLocaleString("ko-KR") + " 토큰" : "";
    $("context-recent-auto").hidden = !sample.autoCompacted;
    $("context-remaining").textContent = percent === 0 ? "99% 초과 남음" : (100 - percent) + "% 남음";
    $("context-fill").style.width = $("context-notice-fill").style.width = ratio + "%";
  }
  function showContextPanel(clicked = false) {
    if (switching() || meter.disabled || !sameReading(meterOwner,reading())) return;
    clearTimeout(leaveTimer);
    updateContextButtons();
    expanded = true;
    meter.setAttribute("aria-expanded","true");
    // Hovering the warning still shows the totals inline. A deliberate
    // click can also open the full breakdown and the same two actions.
    const detail = liveBreakdown();
    if (noticeOwner && !(detail && (clicked || pinned))) notice.dataset.detail = "true";
    else {
      delete notice.dataset.detail;
      meter.setAttribute("aria-controls","context-panel");
      renderBreakdown(meterOwner,detail);
      panel.hidden = false;
    }
  }
  function leaveContextPanel() {
    if (!expanded || pinned) return;
    clearTimeout(leaveTimer);
    leaveTimer = setTimeout(() => {
      if (!pinned && !panel.contains(document.activeElement)) closeContextPanel();
    },160);
  }
  meter.addEventListener("pointerenter", e => { if (e.pointerType !== "touch" && !e.buttons) showContextPanel(); });
  meter.addEventListener("pointerleave",leaveContextPanel);
  for (const box of [panel,notice]) {
    box.addEventListener("pointerenter", () => { if (expanded) clearTimeout(leaveTimer); });
    box.addEventListener("pointerleave",leaveContextPanel);
  }
  check.onclick = () => {
    if (check.hidden || !workView() || switching() || !ownsCheck()) return;
    return requestContextUsage();
  };
  meter.onclick = () => {
    if (pinned) return closeContextPanel();
    showContextPanel(true);
    pinned = expanded;
  };
  function outsidePanel(e) {
    if (expanded && !control.contains(e.target) && !notice.contains(e.target)) closeContextPanel();
  }
  document.addEventListener?.("pointerdown",outsidePanel,true);
  document.addEventListener?.("focusin",outsidePanel,true);
  document.addEventListener?.("keydown", e => {
    if (!expanded || e.key !== "Escape" || e.isComposing) return;
    const restore = panel.contains(document.activeElement);
    closeContextPanel();
    if (restore) meter.focus({preventScroll:true});
    if (restore || document.activeElement === meter) {
      e.preventDefault();
      e.stopPropagation();
    }
  },true);
  globalThis.addEventListener?.("blur",closeContextPanel);

  function updateNotice() {
    const sample = reading();
    updateMeter(sample);
    if (!sample || !meterOwner || sample.ratio <= 60 || !canContinue() ||
        isContinuing(sample.id)) {
      if (noticeOwner) hideNotice();
      return;
    }
    if (noticeOwner || document.hidden || switching() || document.querySelector?.("dialog[open]")) return;
    const {id,critical,runId} = sample;
    const claim = noticeClaims.get(id);
    if (claim?.pending) return;
    if (claim) {
      noticeClaims.delete(id);
      if (sameTurn(claim,sample) && claim.critical === critical) {
        closeContextPanel();
        setNoticeReading(sample);
        active.contextNoticeShown = true;
        if (critical) active.contextCriticalNoticeShown = true;
        meter.setAttribute("aria-controls","context-notice");
        updateContextButtons();
        notice.hidden = false;
        return;
      }
    }
    if ((critical ? active.contextCriticalNoticeShown : active.contextNoticeShown) ||
        sameReading(noticeAttempts.get(active),sample)) return;
    const owner = active;
    noticeAttempts.set(owner,sample);
    const pending = {pending:true};
    noticeClaims.set(id,pending);
    api("/api/session/context-notice",{id,critical,runId}).then(response => {
      if (noticeClaims.get(id) !== pending) return;
      noticeClaims.delete(id);
      if (response.show) {
        // A switch can finish before the acknowledgement. Retain only the
        // small reading, never the old conversation or any of its nodes.
        noticeClaims.set(id,sample);
        if (noticeClaims.size > 32) {
          for (const [key,item] of noticeClaims) if (!item.pending) { noticeClaims.delete(key); break; }
        }
      }
      if (owner.sessionId === sample.sessionId && owner.lastRunId === runId) {
        if (response.contextNoticeShown) owner.contextNoticeShown = true;
        if (response.contextCriticalNoticeShown) owner.contextCriticalNoticeShown = true;
      }
      if (active?.id === id) updateNotice();
    }).catch(() => { if (noticeClaims.get(id) === pending) noticeClaims.delete(id); });
  }
  function renderHandoffIntro() {
    const info = active?.handoff;
    if (!info && introOwner === null) return;
    const intro = $("handoff-origin");
    intro.hidden = !info || !workView();
    if (intro.hidden) {
      if (introOwner !== null) {
        introOwner = null;
        $("handoff-summary").replaceChildren();
        $("handoff-source-open").textContent = "";
      }
      return;
    }
    if (introOwner !== active.id) {
      introOwner = active.id;
      const body = $("handoff-summary");
      body.replaceChildren();
      const recovered = info.source === "app-history";
      const fromHistory = info.summaryMethod === "history-summary";
      const answer = info.summaryMethod === "answer-excerpt";
      if(answer) body.append(el("div",info.summary,"answer-branch-text"));
      else renderText(body, info.summary, {workspaceDetached:recovered || fromHistory});
      if($("handoff-origin-label"))$("handoff-origin-label").textContent = answer
        ? "선택한 답변까지 가져온 AX 대화 발췌" : recovered
        ? "앱에 남은 기록에서 이어받은 내용" : fromHistory
        ? "이전 업무의 앱 대화 기록으로 만든 요약" : "이전 업무에서 가져온 요약 (Handoff)";
      intro.open = !active.messages?.length;
      $("handoff-source-open").textContent = info.sourceTitle ? `이전 업무 보기 · ${info.sourceTitle}` : "이전 업무 보기";
    }
    $("handoff-source-open").hidden = !sessions.some(row => row.id === info.sourceTaskId);
  }
  function update(checkNotice = true) {
    if($("branch-origin")) {
      $("branch-origin").hidden = !active?.branch || (!!globalThis.WorkspaceCapabilities?.isOpen()||!!globalThis.WorkspaceExtensions?.isOpen?.());
      const pending = active?.branch?.status === "pending";
      $("branch-origin-status").textContent = active?.branch?.scope === "answer"
        ? (pending ? "첫 요청부터 선택한 답변까지의 대화를 이어받아요" : "선택한 답변에서 분기한 업무")
        : (pending ? "첫 요청부터 이전 업무의 마지막 답변까지 이어받아요" : "이전 대화를 그대로 가져온 업무 (Branch)");
      $("branch-source-open").hidden = !sessions.some(row => row.id === active?.branch?.sourceTaskId);
    }
    $("branch-open").hidden = !active || (!!globalThis.WorkspaceCapabilities?.isOpen()||!!globalThis.WorkspaceExtensions?.isOpen?.());
    const busy = pendingContinuations.has(active?.id);
    $("branch-open").disabled = !canOpenBranch();
    if (branch.open) {
      $("handoff-create").disabled = !canContinue() || busy;
      $("branch-create").disabled = !canBranch() || busy;
    }
    renderHandoffIntro();
    if (checkNotice) updateNotice();
    else updateMeter(reading());
    $("changes-open").disabled = !active;
  }
  function release() {
    generation++; fileGeneration++; context = null; runs = [];candidateContext=null;
    resetComparison(); $("changes-files").replaceChildren();
    $("changes-run").replaceChildren(); $("changes-file-name").textContent = "";
    $("changes-run").onchange = null;
  }
  function close() { closeContextPanel(); closeExplorer?.(); if(changes.open) changes.close(); if(branch.open) branch.close(); release(); }
  function contextChanged() { hideNotice(); close(); update(false); }
  function resetComparison() {
    comparison = null; selectedHunk = 0;
    $("changes-content").replaceChildren();
    $("changes-tools").hidden = true;
  }
  function hunkRange(hunk) {
    return `@@ -${hunk.beforeStart},${hunk.beforeCount} +${hunk.afterStart},${hunk.afterCount} @@`;
  }
  function cell(row, side, showEnding) {
    const kind = row?.kind || "blank", node = el("div", null, "patch-cell patch-" + kind);
    const number = (value, label) => {
      const n = el("span", value ?? "", "patch-number");
      if(value != null) n.title = label + " " + value + "행";
      node.append(n);
    };
    if(side !== "after") number(row?.beforeLine, "요청 전");
    if(side !== "before") number(row?.afterLine, "요청 후");
    const mark = {add:"+", remove:"−"}[kind] || "";
    const code = el("code", row?.text ?? "", "patch-code");
    if(row?.highlights?.length) {
      const characters = Array.from(row.text);
      code.replaceChildren();
      let offset = 0;
      for(const [start, end] of row.highlights) {
        code.append(characters.slice(offset, start).join(""),
          el("mark", characters.slice(start, end).join(""), "patch-edit"));
        offset = end;
      }
      code.append(characters.slice(offset).join(""));
    }
    if(row && kind !== "context" && (row.ending === "" || showEnding)) {
      code.append(el("small", {"\r\n":"CRLF","\n":"LF","\r":"CR","":"줄바꿈 없음"}[row.ending], "patch-ending"));
    }
    node.append(el("span", mark, "patch-sign"), code);
    return node;
  }
  function splitRows(host, rows, showEnding) {
    const pair = (before, after) => {
      const row = el("div", null, "patch-pair");
      row.append(cell(before,"before",showEnding), cell(after,"after",showEnding)); host.append(row);
    };
    let index = 0;
    while(index < rows.length) {
      if(rows[index].kind === "context") {
        pair(rows[index], rows[index]); index++; continue;
      }
      const removed = [], added = [];
      while(index < rows.length && rows[index].kind !== "context") {
        const item = rows[index++];
        (item.kind === "remove" ? removed : added).push(item);
      }
      let left = 0, right = 0;
      const appendUntil = (leftEnd, rightEnd) => {
        while(left < leftEnd || right < rightEnd) {
          const before = left < leftEnd ? removed[left++] : null;
          const after = right < rightEnd ? added[right++] : null;
          pair(before, after);
        }
      };
      const oldOffsets = new Map(removed.map((item, i) => [item.beforeLine, i]));
      for(const [j, item] of added.entries()) {
        const i = oldOffsets.get(item.pairedBeforeLine);
        if(i === undefined || i < left) continue;
        appendUntil(i, j);
        pair(removed[left++], added[right++]);
      }
      appendUntil(removed.length, added.length);
    }
  }
  function chooseHunk(index, scroll) {
    const hunks = comparison?.value.hunks;
    if(!hunks?.[index]) return;
    selectedHunk = index;
    const blocks = $("changes-content").querySelectorAll(".patch-hunk");
    blocks.forEach((block, i) => block.firstElementChild.setAttribute("aria-pressed", String(i === index)));
    $("changes-position").textContent = `${index + 1} / ${hunks.length}`;
    $("changes-prev").disabled = index === 0;
    $("changes-next").disabled = index === hunks.length - 1;
    $("changes-question").disabled = !hunks[index].rows.some(row => row.kind !== "context");
    if(scroll) blocks[index]?.scrollIntoView({block:"nearest",inline:"nearest"});
  }
  function renderComparison() {
    if(!comparison) return;
    const {value} = comparison, content = $("changes-content"), split = mode === "split";
    const body = document.createDocumentFragment();
    const header = el("div", null, split ? "patch-head patch-pair" : "patch-head");
    if(split) header.append(el("span","− 요청 전"), el("span","+ 요청 후"));
    else header.append(el("span","전","patch-number"), el("span","후","patch-number"), el("span",""), el("span","내용"));
    body.append(header);
    // Show explicit line endings when the displayed edits use different styles.
    const endings = new Set(value.hunks.flatMap(h => h.rows.filter(r => r.kind !== "context").map(r => r.ending)));
    value.hunks.forEach((hunk, i) => {
      const block = el("section", null, "patch-hunk");
      const heading = el("button", `구간 ${i+1}   ${hunkRange(hunk)}`, "patch-heading");
      heading.type = "button"; heading.onclick = () => chooseHunk(i, false);
      block.append(heading);
      if(split) splitRows(block, hunk.rows, endings.size > 1);
      else for(const row of hunk.rows) block.append(cell(row, "unified", endings.size > 1));
      body.append(block);
    });
    content.dataset.mode = mode; content.replaceChildren(body);
    $("changes-unified").setAttribute("aria-pressed", String(!split));
    $("changes-split").setAttribute("aria-pressed", String(split));
    $("changes-tools").hidden = false; chooseHunk(selectedHunk, selectedHunk > 0);
  }
  $("changes-unified").onclick = () => { mode = "unified"; renderComparison(); };
  $("changes-split").onclick = () => { mode = "split"; renderComparison(); };
  $("changes-prev").onclick = () => chooseHunk(selectedHunk - 1, true);
  $("changes-next").onclick = () => chooseHunk(selectedHunk + 1, true);
  $("changes-question").onclick = () => {
    if(!comparison || !current(comparison.ticket) || $("changes-question").disabled) return;
    const {value,run,file} = comparison, hunk = value.hunks[selectedHunk];
    const edits = hunk.rows.filter(row => row.kind !== "context");
    const sample = edits.slice(0,8).map(row => (row.kind === "add" ? "+" : "-") + row.text.slice(0,180));
    if(edits.length > sample.length || edits.some(row => row.text.length > 180) || value.truncated) sample.push("… (일부 발췌)");
    const origin=run.attribution==="observed"?"명령 실행 중 확인된 미확정 폴더 변경이에요. 다른 업무나 외부 편집의 변경일 수 있어요.\n":"";
    const text = `${origin}${file.name}의 요청 전후 변경 구간을 설명해 주세요.\n요청 ${run.runId}  ${hunkRange(hunk)}\n${sample.join("\n")}`;
    const input = $("prompt"), next = input.value ? input.value + "\n\n" + text : text;
    if(input.disabled || input.readOnly || input.closest?.("[inert]") || next.length > (input.maxLength > 0 ? input.maxLength : 32000)) {
      toast("현재 입력창에 변경 구간을 추가할 수 없어요."); return;
    }
    close(); input.value = next; saveDraft();
    input.dispatchEvent(new Event("input", {bubbles:true}));
    input.focus(); input.setSelectionRange(next.length, next.length);
  };
  async function selectFile(file, run, ticket) {
    if (!current(ticket)) return;
    const request = ++fileGeneration;
    for(const button of $("changes-files").children) button.setAttribute("aria-current", String(button.dataset.file === file.id));
    $("changes-file-name").textContent = file.name;
    $("changes-note").textContent = "저장된 내용을 비교하고 있어요…";
    resetComparison();
    // File switching also invalidates a slower earlier response.
    const selected = file.id;
    $("changes-content").dataset.file = selected;
    try {
      const candidateQuery=candidateContext?`&candidate=${encodeURIComponent(candidateContext)}`:"";
      const value = await api(`/api/changes/file?id=${encodeURIComponent(context)}&run=${encodeURIComponent(run.runId)}&file=${encodeURIComponent(selected)}${candidateQuery}`);
      if(!current(ticket) || request !== fileGeneration) return;
      const reasons = {observation_incomplete:"일부 범위만 확인되어 전후 내용을 확정할 수 없어요.",text_not_captured:"문서 형식이나 크기 제한으로 텍스트를 저장하지 않은 파일이에요.",diff_input_limit:"행 수가 많아 텍스트 비교 범위를 넘었어요.",diff_work_limit:"내용이 복잡해 비교 범위를 넘었어요."};
      let note = reasons[value.reason] || "텍스트 비교를 제공하지 않는 파일이에요.";
      if(value.status === "text") {
        if(Array.isArray(value.hunks)) {
          const rows = value.hunks.flatMap(h => h.rows);
          note = rows.length ? `표시된 줄  +${rows.filter(r => r.kind === "add").length} 추가  −${rows.filter(r => r.kind === "remove").length} 삭제` :
            value.truncated ? "표시할 수 있는 변경 줄이 없어요." : "빈 파일이에요.";
          if(rows.length) { comparison = {ticket, value, run, file}; renderComparison(); }
        } else {
          note = "저장된 요청 전후 비교";
          $("changes-content").replaceChildren(el("pre", String(value.diff || ""), "patch-legacy"));
        }
      }
      if(value.truncated) note += " 표시 한도를 넘어 뒷부분을 생략했어요.";
      $("changes-note").textContent = note;
    } catch(e) { if(current(ticket) && request === fileGeneration) $("changes-note").textContent = e.message; }
  }
  function renderRun(ticket, targetPath) {
    fileGeneration++;
    const run = runs.find(row => row.runId === $("changes-run").value);
    $("changes-run").title = run?.runId || "";
    $("changes-intro").textContent = !run ? "" : run.attribution === "observed"
      ? "명령 실행 중 발견한 변경이며, 아직 이 업무의 결과로 확정되지 않았어요. 다른 업무나 외부 편집 내용일 수 있어요."
      : !["tool","confirmed"].includes(run.attribution) ? "이전 버전에서 폴더 전체를 비교한 기록이에요. 다른 업무에서 바꾼 파일도 있을 수 있어요."
      : "요청 시작과 종료 시점에 저장한 내용이에요. 같은 파일을 함께 편집했다면 다른 작업의 변경도 포함될 수 있어요.";
    $("changes-files").replaceChildren(); resetComparison(); $("changes-file-name").textContent = "";
    const files = run?.files || [];
    $("changes-layout").hidden = !files.length; $("changes-empty").hidden = !!files.length;
    $("changes-empty").textContent = run?.status === "capturing" ? "업무가 끝나면 전후 변경을 비교할 수 있어요." : "이 요청에서 비교할 파일 변경을 확인하지 못했어요. 이전 기록이나 제외된 파일은 포함되지 않아요.";
    $("changes-summary").textContent = `${files.length}개 파일`;
    if(run?.before?.limited || run?.after?.limited || run?.before?.errors || run?.after?.errors) $("changes-summary").textContent += " · 일부 범위만 확인";
    for(const file of files) {
      const button = el("button", null, "change-file"); button.type = "button"; button.dataset.file = file.id;
      button.append(el("span", {created:"추가",modified:"변경",deleted:"삭제"}[file.change] || "확인", "change-kind"), el("strong", file.name));
      button.title = file.name; button.onclick = () => selectFile(file, run, ticket);
      $("changes-files").append(button);
    }
    if(targetPath != null && run?.status !== "capturing") {
      const selected = files.find(file => samePath(file.name, targetPath));
      if(selected) selectFile(selected, run, ticket);
      else {
        $("changes-layout").hidden = true; $("changes-empty").hidden = false;
        $("changes-empty").textContent = "이 요청에 선택한 파일의 전후 비교 기록이 없어요.";
      }
    } else if(files.length) selectFile(files[0], run, ticket);
  }
  function samePath(name, target) {
    const root = (active.workspace || "").replaceAll("\\","/").replace(/\/+$/,"");
    const windows = /^([a-z]:(?:\/|$)|\/\/)/i.test(root);
    const normalize = path => windows ? path.replaceAll("\\","/").toLowerCase() : path;
    const path = normalize(String(target));
    return path === normalize(name) || path === normalize(root + "/" + name);
  }
  async function openChanges({sessionId, runId, path, opener, popup = false, candidateId} = {}) {
    if(globalThis.WorkspaceModes?.isChat())return;
    if(!active || appClosed || (sessionId != null && sessionId !== active.id) || ((path != null||candidateId != null) && !runId)) return;
    const trigger = opener || document.activeElement;
    close(); priorFocus = trigger; context = active.id; candidateContext=candidateId||null;const ticket = ++generation;
    $("changes-intro").textContent = "파일을 선택하면 요청 전후의 내용을 비교할 수 있어요.";
    $("changes-empty").hidden = false; $("changes-empty").textContent = "변경 기록을 불러오고 있어요…";
    $("changes-layout").hidden = true; $("changes-summary").textContent = "";
    if(globalThis.WorkspaceResultExplorer?.openCustom) {
      const node = $("changes-review");
      setPanel("results");
      closeExplorer = globalThis.WorkspaceResultExplorer.openCustom({
        title:"파일 변경 비교", expanded:true, popup, node, opener:trigger, onClose:() => {
          if(generation !== ticket) return;
          changes.append(node); closeExplorer = null; release();
        }
      });
    } else showDialog("changes-dialog");
    try {
      const query = (runId ? `&run=${encodeURIComponent(runId)}` : "")+(candidateId?`&candidate=${encodeURIComponent(candidateId)}`:"");
      const response = await api(`/api/changes?id=${encodeURIComponent(context)}${query}`);
      if(!current(ticket)) return;
      runs = (response.runs || []).slice(0, 8);
      if(runId) runs = runs.filter(run => run.runId === runId);
      for(const run of runs) { const option = el("option", `${when(run.finishedAt || run.startedAt)} · ${run.runId.slice(0,8)}`); option.value = run.runId; $("changes-run").append(option); }
      $("changes-run").disabled = !runs.length||!!candidateId;
      globalThis.WorkspaceAppearance?.enhanceSelect?.($("changes-run"));
      $("changes-run").onchange = () => renderRun(ticket);
      renderRun(ticket, path);
      if(runId && !runs.length) $("changes-empty").textContent = "이 요청의 비교 기록을 찾을 수 없어요. 기록이 만료되었거나 저장되지 않았어요.";
      if(response.errors) $("changes-summary").textContent += " · 일부 기록을 읽지 못했어요";
    } catch(e) { if(current(ticket)) $("changes-empty").textContent = e.message; }
  }
  function setContinuationStatus(id, message = "", error = false) {
    for (const key of ["handoff-status", "branch-status"]) {
      const node = $(key);
      node.dataset.error = String(key === id && error);
      node.textContent = key === id ? message : "";
    }
    $("branch-shared-note").hidden = error;
    if (error) $(id).scrollIntoView({block:"nearest"});
  }
  function canOpenBranch() {
    return workView() && (canBranch() || canContinue()) && !pendingContinuations.has(active.id);
  }
  function openContinuationMenu(summaryOnly = false) {
    if (!canOpenBranch()) return;
    close(); priorFocus = summaryOnly ? meter : document.activeElement; context = active.id; const ticket = ++generation;
    $("branch-source-title").textContent = active.title;
    $("branch-source-path").textContent = active.workspace;
    $("handoff-create").disabled = !canContinue();
    setContinuationStatus();
    $("branch-title").textContent = summaryOnly ? "새 업무로 이어가기" : "업무 분기";
    $("continuation-choices").hidden = $("branch-choice").hidden = summaryOnly;
    $("branch-create").disabled = !canBranch();
    showDialog("branch-dialog");
    return ticket;
  }
  function openBranch() {
    if (openContinuationMenu() !== undefined) $(canBranch() ? "branch-create" : "handoff-create").focus();
  }
  async function createHandoff(direct = false) {
    if (!canContinue() || pendingContinuations.has(active.id) ||
        (typeof pendingSelection !== "undefined" && pendingSelection)) return;
    const sid = active.id, workspace = active.workspace;
    if (direct) {
      if (openContinuationMenu(true) === undefined) return;
      hideNotice();
    } else if (!branch.open || context !== sid) return;
    const ticket = generation;
    const sameView = () => current(ticket) && branch.open && workView();
    const selection = typeof selectionGeneration !== "undefined" ? selectionGeneration : null;
    pendingContinuations.add(sid);
    setContinuationStatus("handoff-status", "이전 업무의 진행 내용과 남은 일을 정리하고 있어요…");
    update();
    try {
      const {session,reused} = await api("/api/session/continue", {id:sid});
      if (!sessions.some(row => row.id === session.id)) {
        sessions.unshift(sessionMetadata(session));
        renderSessions();
      }
      if (sameView() && (selection === null || selection === selectionGeneration) &&
          !(typeof pendingSelection !== "undefined" && pendingSelection)) {
        // The destination can be reconnected between the two HTTP replies.
        const expectedTask = item => {
          if (!sameView()) return false;
          if (item?.id === session.id && item.workspace === workspace) return true;
          setContinuationStatus("handoff-status", "이어갈 업무의 위치가 바뀌었어요. 업무 목록에서 폴더를 확인해 주세요." +
            `\n원본 폴더  ${workspace}\n연결된 폴더  ${item?.workspace || "확인 불가"}`, true);
          return false;
        };
        if (expectedTask(session) && await selectSession(session.id, {canActivate:expectedTask}) !== false) {
          if (branch.open) branch.close();
          toast(reused ? "이전에 이어간 업무를 열었어요." : "새 업무에서 이어갈 내용을 정리했어요.");
        }
      } else if (!appClosed && active?.id === sid) toast(reused ? "업무 목록에서 이전에 이어간 업무를 확인해 주세요." : "업무 목록에 이어갈 새 업무를 추가했어요.");
    } catch (e) {
      if (sameView()) setContinuationStatus("handoff-status", e.message, true);
      else if (!appClosed && active?.id === sid) toast(e.message);
    } finally {
      pendingContinuations.delete(sid);
      update();
    }
  }
  $("branch-create").onclick = async () => {
    if (!branch.open || context !== active?.id || !workView() || !canBranch() ||
        $("branch-choice").hidden || pendingContinuations.has(context) ||
        (typeof pendingSelection !== "undefined" && pendingSelection)) return;
    const ticket = generation, sid = context;
    const sameView = () => current(ticket) && branch.open && workView();
    const selection = typeof selectionGeneration !== "undefined" ? selectionGeneration : null;
    pendingContinuations.add(sid);
    update(false);
    setContinuationStatus("branch-status", "이전 대화 기록으로 새 업무를 만들고 있어요…");
    let created = false;
    try {
      const {session} = await api("/api/session/branch", {id:sid});
      created = true;
      if (!sessions.some(row => row.id === session.id)) {
        sessions.unshift({...session, messages:undefined, artifacts:undefined});
        renderSessions();
      }
      if (!sameView() || (selection !== null && selection !== selectionGeneration) ||
          (typeof pendingSelection !== "undefined" && pendingSelection)) return;
      if (await selectSession(session.id, {canActivate:sameView}) !== false) {
        if (branch.open) branch.close();
        toast("새 업무를 만들었어요. 첫 요청부터 이전 대화 기록을 이어받아요.");
      }
    } catch (e) {
      if (sameView()) {
        if (created) {
          branch.close();
          toast("새 업무를 만들었어요. 업무 목록에서 열어 주세요.");
        } else setContinuationStatus("branch-status", e.message, true);
      }
    } finally {
      pendingContinuations.delete(sid);
      update(false);
    }
  };
  for(const dialog of [changes, branch]) dialog.addEventListener("close", () => { if(changes.open || branch.open || closeExplorer) return; release(); if(priorFocus?.isConnected) priorFocus.focus(); });
  $("changes-close").onclick = () => closeExplorer ? closeExplorer() : changes.close();
  $("branch-close").onclick = $("branch-cancel").onclick = () => branch.close();
  $("changes-open").onclick = openChanges; $("branch-open").onclick = () => openContinuationMenu();
  $("handoff-create").onclick = () => createHandoff();
  function contextAction(source, handoff) {
    const fromNotice = source === "notice";
    const owner = fromNotice ? noticeOwner : meterOwner;
    if (!sameReading(owner,reading()) || (!fromNotice && panel.hidden) ||
        switching() || isContinuing(owner.id) || document.querySelector?.("dialog[open]")) return;
    if (handoff) {
      if (!canContinue()) return;
      closeContextPanel();
      return createHandoff(true);
    }
    if (!canCompress()) return;
    closeContextPanel();
    hideNotice();
    return compactContext();
  }
  $("context-compact").onclick = () => contextAction("meter",false);
  $("context-handoff").onclick = () => contextAction("meter",true);
  $("context-notice-compact").onclick = () => contextAction("notice",false);
  $("context-continue").onclick = () => contextAction("notice",true);
  $("context-stay").onclick = hideNotice;
  $("handoff-source-open").onclick = () => {
    const id = active?.handoff?.sourceTaskId;
    if(id) selectSession(id).catch(e => toast(e.message));
  };
  document.addEventListener?.("visibilitychange", updateNotice);
  document.addEventListener?.("close", updateNotice, true);
  if($("branch-source-open")) $("branch-source-open").onclick = () => {
    const source = active?.branch?.sourceTaskId;
    if(source) selectSession(source).catch(e => toast(e.message));
  };
  update();
  function instructionNames() {
    const detail = liveBreakdown();
    const files = instructionFiles(detail);
    if (!files.length) return [];
    const names = files.map(file => (scopeLabels[file.scope] || scopeLabels.unknown) + "   " + file.name);
    if (detail.limited) names.push("일부 지침만 표시합니다.");
    return names;
  }
  return {openChanges, openBranch, canBranch, canOpenBranch, contextChanged, update, close, closeContextPanel, resetContextNotices, isContinuing, instructionNames};
})();
