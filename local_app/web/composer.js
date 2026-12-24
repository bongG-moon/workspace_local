"use strict";

// Completion is scoped to the active task. Catalog browsing never supplies input candidates.
globalThis.WorkspaceComposer = (() => {
  const input = $("prompt"), box = $("composer-suggestions"), list = $("composer-suggestion-list");
  let generation = 0, controller = null, timer = null, composing = false;
  let current = null, rows = [], selected = 0, dismissed = false;
  const preparations = new Map();
  const currentPreparation = () => preparations.get(active?.id);
  const preparationAttempts = new Set();
  const pathKey = value => String(value).replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
  function fileReference(path, workspace = active?.workspace || "") {
    const full = path.replace(/\\/g, "/"), root = workspace.replace(/\\/g, "/").replace(/\/+$/, "");
    const reference = root && pathKey(full).startsWith(pathKey(root) + "/") ? full.slice(root.length + 1) : full;
    return "@" + (/[\s"]/u.test(reference) ? JSON.stringify(reference) : reference);
  }

  function trigger() {
    if(globalThis.WorkspaceModes?.isChat())return null;
    if (sending || choiceSubmission || appClosed || composing || input.readOnly) return null;
    const value = input.value, cursor = typeof input.selectionStart === "number" ? input.selectionStart : value.length;
    if (typeof input.selectionEnd === "number" && input.selectionEnd !== cursor) return null;
    const before = value.slice(0, cursor), slash = before.match(/(?:^|\s)\/([^\s\\]{0,200})$/u);
    const quoted = !slash && before.match(/(?:^|\s)@"((?:[^"\\\n]|\\.){0,512})$/u);
    const file = !slash && !quoted && before.match(/(?:^|\s)@([^\s@"]{0,512})$/u);
    const terminal = !slash && !quoted && !file && /^\s*!/.test(value);
    if (!slash && !file && !quoted && !terminal) return null;
    const kind = terminal ? "terminal" : slash ? "slash" : "file";
    // A nested Claude skill can contain '/' (apps/web:deploy). Replace the
    // whole slash token, not just the part after its last directory separator.
    const start = terminal ? 0 : slash ? cursor - slash[1].length - 1 : before.lastIndexOf(quoted ? '@"' : "@");
    let end = cursor + value.slice(cursor).match(/^[^\s]*/u)[0].length;
    if (quoted) {
      end = value.length;
      for (let index = cursor; index < value.length; index++) {
        if (value[index] === "\\") { index++; continue; }
        if (value[index] === '"') { end = index + 1; break; }
        if (value[index] === "\n") { end = index; break; }
      }
    }
    return {kind, query:(slash ? slash[1] : quoted ? quoted[1].replace(/\\(["\\])/g, "$1") : file ? file[1] : "").trim(), start, end, cursor, value,
      sessionId:active?.id || null, workspace:active?.workspace || "", selection:selectionGeneration};
  }
  function same(value) {
    const now = trigger();
    return now && value && ["kind","query","start","end","cursor","value","sessionId","workspace","selection"].every(key => now[key] === value[key]);
  }
  function close() {
    generation++; clearTimeout(timer); if (controller) controller.abort(); controller = null;
    current = null; rows = []; selected = 0; box.hidden = true; list.replaceChildren();
    input.setAttribute("aria-expanded", "false"); input.setAttribute("aria-activedescendant", "");
    $("composer-connect").hidden = true; $("composer-native").hidden = true;
  }
  function activeOption() {
    if(current?.kind==="slash" && rows.length)
      $("composer-suggestion-note").textContent=(readyCommand()
        ? "Enter 실행 / Tab 이름만 입력 / ↑ ↓ 다른 후보 선택 / Esc 닫기"
        : current.selectionHint);
    for (const [index, node] of [...list.children].entries()) node.setAttribute("aria-selected", String(index === selected));
    const node = list.children[selected];
    input.setAttribute("aria-activedescendant", node?.id || ""); node?.scrollIntoView?.({block:"nearest"});
  }
  // Match only an explicitly typed, complete guide command. Selecting a partial
  // name, a different candidate, a skill or an inline token still just inserts it.
  function readyCommand(){
    return current?.direct && rows[selected]?.supported &&
      rows[selected].invocation.toLowerCase()==="/"+current.direct;
  }
  function render(response = {}) {
    list.replaceChildren(); box.hidden = false; input.setAttribute("aria-expanded", "true");
    $("composer-suggestion-title").textContent = current?.kind === "terminal" ? "터미널 실행 명령(!)"
      : current?.kind === "file" ? "파일 참조" : "스킬·빠른 요청(/명령)";
    $("composer-suggestion-context").textContent = `${active ? basename(active.workspace) : "공통 스킬"} · ${rows.length ? `${rows.length}개 후보` : active ? "현재 업무 기준" : "업무 선택 전"}`;
    $("composer-connect").hidden = !active || current?.kind !== "slash" || response.connectRequired !== true || Boolean(currentPreparation());
    $("composer-connect").disabled = Boolean(currentPreparation());
    $("composer-connect").textContent = currentPreparation() ? "빠른 요청 불러오는 중…" : "빠른 요청 불러오기";
    $("composer-native").hidden = current?.kind !== "terminal" && !rows.some(row => row.supported === false);
    $("composer-suggestion-note").textContent = rows.length
      ? "↑ ↓ / Ctrl+N·P 이동 · Tab / Enter 선택 · Esc 닫기" + (response.discovery ? " · 설치 스킬의 실행 가능 여부는 전송 시 Claude가 확인합니다." : "") + (response.limited ? " · 검색어를 더 입력해 주세요." : "")
      : response.message || (currentPreparation() && active ? "빠른 요청 목록을 자동으로 불러오고 있어요. 질문은 전송하지 않습니다."
      : !active ? "설치된 공통 스킬에서 일치하는 항목을 찾지 못했어요. 업무를 선택하면 해당 폴더의 빠른 요청도 확인할 수 있어요."
      : response.connectRequired ? "연결에서 빠른 요청 목록을 확인하지 못했어요. ‘빠른 요청 불러오기’로 다시 시도할 수 있어요."
      : response.message || (response.limited
        ? current?.kind === "file" ? "파일 목록을 일부만 확인했어요. 자료 추가에서 필요한 파일을 직접 선택할 수 있어요." : "스킬·빠른 요청 목록을 충분히 확인하지 못했어요. 스킬 등록 위치와 연결 상태를 확인해 주세요."
        : current?.kind === "file" ? "일치하는 파일이 없어요. 자료 추가로 다른 위치의 파일도 선택할 수 있어요."
        : current?.query ? "일치하는 빠른 요청이 없어요. 스킬이 현재 업무 폴더나 공통 스킬 위치에 등록되었는지 확인해 주세요." : "사용자 호출 가능한 스킬·빠른 요청 목록이 비어 있어요. 스킬 등록 위치와 공개 설정을 확인해 주세요."));
    current.selectionHint=$("composer-suggestion-note").textContent;
    const ticket = generation;
    rows.forEach((row, index) => {
      const button = el("button", null, "composer-suggestion" + (row.supported === false ? " unavailable" : ""));
      button.type = "button"; button.id = `composer-option-${ticket}-${index}`; button.setAttribute("role", "option");
      button.tabIndex = -1; button.setAttribute("aria-disabled", String(row.supported === false));
      const symbol = el("span", current?.kind === "file" ? "@" : "/", "completion-symbol"); symbol.setAttribute("aria-hidden", "true");
      const copy = el("span", null, "completion-copy"), title = el("strong");
      const label = row.label || row.invocation || basename(row.path), query = current?.query || "";
      const match = query ? label.toLocaleLowerCase().indexOf(query.toLocaleLowerCase()) : -1;
      if (match < 0) title.textContent = label;
      else title.append(document.createTextNode(label.slice(0, match)), el("mark", label.slice(match, match + query.length)), document.createTextNode(label.slice(match + query.length)));
      copy.append(title);
      if (row.description) copy.append(el("small", row.description));
      button.append(symbol, copy, el("span", row.supported === false ? (row.axKind||"터미널") : current?.kind === "file" ? "파일" : row.source === "ax" ? (row.axKind || "앱") : row.source === "workspace" ? "설정" : row.source === "installed" ? (row.scope === "folder" ? "폴더 스킬" : "공통 스킬") : "Claude", "completion-kind"));
      if (row.source === "installed") button.title = "설치 정보에서 찾은 스킬입니다. 선택하면 이름만 입력하며, 실행 가능 여부는 전송 시 Claude가 확인합니다.";
      if (row.supported === false) button.append(el("small", row.reason || "이 앱에서 실행 지원을 확인하지 못했습니다.", "completion-unavailable"));
      button.onmousedown = event => event.preventDefault();
      button.onclick = () => choose(index, ticket); list.append(button);
    });
    activeOption();
  }
  async function refresh() {
    if(globalThis.WorkspaceConnectionRestart?.isCurrent()){close();return;}
    const request = trigger(); if (!request) { close(); return; }
    const ticket = ++generation; if (controller) controller.abort(); controller = new AbortController();
    current = request; rows = []; selected = 0; render({message:"목록을 확인하고 있어요."});
    if (request.kind === "terminal") {
      render({message:"!로 시작하는 실행 명령은 원본 Claude Code의 셸 모드에서 실행하세요. /로 부르는 빠른 요청과는 달라요. 입력 내용은 그대로 유지됩니다."}); return;
    }
    if (request.kind === "file" && !request.sessionId) {
      render({message:"업무를 선택하면 그 폴더의 파일을 바로 추천해요. ‘새 업무’에서 폴더를 선택해 주세요."}); return;
    }
    try {
      const response = await api("/api/completions", {id:request.sessionId, kind:request.kind, query:request.query,
        ...(request.kind === "file" ? {attachments:[...attachments]} : {})}, controller.signal);
      if (ticket !== generation || !same(request)) return;
      const seen = new Set();
      rows = (Array.isArray(response.items) ? response.items : []).slice(0,40).filter(row => {
        if (!row || typeof row.id !== "string" || seen.has(row.id)) return false;
        if (request.kind === "file" ? typeof row.path !== "string" : typeof row.invocation !== "string") return false;
        seen.add(row.id); return true;
      }).map(row => ({...row, supported:request.kind === "file" ? row.supported !== false : row.supported === true}));
      if(request.kind==="slash" && request.start===0)rows=commandChoices(request,rows);
      render({...response,limited:response.limited === true || (Array.isArray(response.items) && response.items.length > 40)});
      if (request.kind === "slash" && response.connectRequired === true && active?.trusted
          && !(request.start===0 && globalThis.WorkspaceChatTools?.isLocal?.(request.query))
          && !currentPreparation() && !preparationAttempts.has(active.id) && !busyStates.has(active.state)) {
        return prepareConnection({automatic:true});
      }
    } catch (err) {
      if (err.name === "AbortError" || ticket !== generation || !same(request)) return;
      rows = request.kind==="slash" && request.start===0 ? commandChoices(request,[]) : [];
      render({message:err.message});
    }
  }
  function commandChoices(request,items){
    const choices=globalThis.WorkspaceChatTools?.suggest(request.query,items)??items;
    const name=request.query.toLowerCase();
    if(!name||request.cursor!==request.value.length||!active)return choices;
    const reference=findCommandReference(name);
    if(!reference)return choices;
    // Even if the lookup failed, /mcp must never complete to /mcp-skills.
    const exact=choices.findIndex(row=>row.invocation.toLowerCase()==="/"+name);
    // A partial match for an installed skill must never turn into a reset.
    if(exact<0&&choices.length&&["new","reset"].includes(name))return choices;
    request.direct=name;
    if(exact>0)choices.unshift(...choices.splice(exact,1));
    if(exact<0)choices.unshift({id:"guide-"+name,label:"/"+name,invocation:"/"+name,
      description:reference.label,supported:true,source:"ax",axKind:reference.type});
    return choices.slice(0,40);
  }
  function schedule() {
    globalThis.WorkspaceInlineControls?.close();
    dismissed = false;
    close(); current = trigger(); if (!current) return;
    render({message:current.kind === "file" ? "파일을 찾고 있어요." : "사용 가능한 빠른 요청을 찾고 있어요."});
    timer = setTimeout(refresh, 140);
  }
  function choose(index, ticket = generation) {
    const row = rows[index], request = current;
    if (!row || ticket !== generation || !same(request)) { close(); return; }
    if (!row.supported) return toast(row.reason || "이 항목은 설정의 원본 Claude Code에서 확인해 주세요.");
    let replacement = "";
    if (request.kind === "file") {
      const exists = attachments.some(path => pathKey(path) === pathKey(row.path));
      if (!exists && attachments.length >= 12) return toast("자료는 한 번에 12개까지 추가할 수 있어요.");
      if (!exists) attachments = [...attachments, row.path];
      replacement = fileReference(row.path, request.workspace)
        + (/^\s/.test(request.value.slice(request.end)) ? "" : " ");
    } else {
      const invocation = row.invocation.replace(/^\/+/, "");
      if (!invocation || /[\s\x00-\x1f]/u.test(invocation)) return toast("호출 이름을 확인하지 못했어요. 원본 Claude Code에서 확인해 주세요.");
      replacement = "/" + invocation + (request.value.slice(request.end).startsWith(" ") ? "" : " ");
    }
    const value = request.value.slice(0, request.start) + replacement + request.value.slice(request.end), cursor = request.start + replacement.length;
    close(); input.value = value; input.focus();
    if (input.setSelectionRange) input.setSelectionRange(cursor, cursor); else input.selectionStart = input.selectionEnd = cursor;
    renderAttachments(); saveDraft();
  }
  function keydown(event) {
    if (event.defaultPrevented) return false;
    if (composing || event.isComposing || event.keyCode === 229) return true;
    if (box.hidden) return false;
    const plain = !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey;
    const controlKey = typeof event.key === "string" ? event.key.toLowerCase() : "";
    if (event.key === "Escape" && plain) { event.preventDefault(); dismissed = true; close(); return true; }
    if (!rows.length) return false;
    if ((plain && ["ArrowDown","ArrowUp"].includes(event.key))
        || (event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey && ["n","p"].includes(controlKey))) {
      const next = event.key === "ArrowDown" || controlKey === "n";
      event.preventDefault(); selected = (selected + (next ? 1 : rows.length - 1)) % rows.length; activeOption(); return true;
    }
    if (event.key==="Enter" && plain && readyCommand() && same(current)) {
      close();
      return false; // Let submit() apply the normal guards and route exactly once.
    }
    if (["Enter","Tab"].includes(event.key) && plain) { event.preventDefault(); choose(selected); return true; }
    return false;
  }
  $("composer-connect").onmousedown = event => event.preventDefault();
  async function prepareConnection({automatic=false} = {}) {
    if (!active || currentPreparation() || sending || choiceSubmission || connectionPreparing || globalThis.WorkspaceConnectionRestart?.isCurrent() || appClosed) return;
    if (!active.trusted) { chooseFolder(true); $("folder-form").dataset.afterTrust = "commands"; return; }
    const context = {id:active.id, selection:selectionGeneration},operation=beginTaskOperation("completion",active.id); preparations.set(context.id,context);
    preparationAttempts.add(context.id);
    $("composer-connect").disabled = true; $("composer-connect").textContent = "빠른 요청 불러오는 중…";
    try {
      // Completion and Shift+Tab can ask for the same connection in one key
      // sequence. Share only the in-flight request for this exact task/view.
      context.promise = globalThis.WorkspaceCapabilities?.waitForPreparation?.(context.id) || globalThis.WorkspaceInlineControls?.waitForPreparation?.()
        || api("/api/connect", {id:context.id,...(automatic?{automatic:true}:{})});
      const response = await context.promise;
      if (active?.id !== context.id || selectionGeneration !== context.selection || appClosed) return;
      active.connection = response.connection; renderConnection(response.connection);
      if (!automatic) input.focus();
      if (!dismissed && document.activeElement === input && trigger()) await refresh();
    } catch (err) {
      if (active?.id === context.id && selectionGeneration === context.selection && !appClosed) {
        if (current && document.activeElement === input) render({message:err.message, connectRequired:true});
        else if (!automatic) toast(err.message);
      }
    } finally {
      endTaskOperation(operation);
      if (preparations.get(context.id) === context) {
        preparations.delete(context.id);
        $("composer-connect").disabled = Boolean(currentPreparation()); $("composer-connect").textContent = currentPreparation() ? "빠른 요청 불러오는 중…" : "빠른 요청 불러오기";
        if (current?.kind === "slash" && !box.hidden && active?.id === context.id && !active.connection?.connected) $("composer-connect").hidden = false;
      }
    }
  }
  $("composer-connect").onclick = prepareConnection;
  $("composer-native").onmousedown = event => event.preventDefault();
  $("composer-native").onclick = () => { close(); $("native").onclick(); };
  function removeFileReference(path) {
    const references = new Set([fileReference(path), fileReference(path, "")]);
    for (const reference of references) {
      const escaped = reference.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      input.value = input.value.replace(new RegExp(`(^|\\s)${escaped}(?=\\s|$)`, "giu"), "$1");
    }
    saveDraft(); close();
  }
  function beforeSubmit() {
    const blocked=globalThis.WorkspaceChatTools?.blockedCommand?.(input.value);
    if(blocked){toast(blocked);return false;}
    if (/^\s*!/.test(input.value)) {
      refresh(); toast("! 셸 명령은 ‘원본 Claude Code 열기’에서 실행해 주세요. 입력 내용은 보존했어요."); return false;
    }
    return true;
  }
  const priorInput = input.oninput;
  input.oninput = event => { priorInput?.call(input, event); saveDraft(); schedule(); };
  input.oncompositionstart = () => { composing = true; close(); };
  input.oncompositionend = () => { composing = false; schedule(); };
  input.onclick = schedule;
  input.onfocus = () => { if (box.hidden) schedule(); };
  input.onkeyup = event => { if (["ArrowLeft","ArrowRight","Home","End"].includes(event.key)) schedule(); };
  input.onblur = event => { if (!box.contains?.(event?.relatedTarget)) close(); };
  box.onfocusout = event => { if (event.relatedTarget !== input && !box.contains?.(event.relatedTarget)) close(); };
  input.setAttribute("aria-autocomplete", "list"); input.setAttribute("aria-controls", "composer-suggestion-list"); input.setAttribute("aria-expanded", "false");
  function connectionChanged() {
    if (!dismissed && document.activeElement === input && trigger()) return refresh();
    close();
  }
  function waitForPreparation() {
    return currentPreparation()?.promise || null;
  }
  return {refresh, keydown, close, beforeSubmit, removeFileReference, prepareConnection, waitForPreparation, connectionChanged, contextChanged:close};
})();
