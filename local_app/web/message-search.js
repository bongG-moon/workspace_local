"use strict";

// The sidebar and the first view of the dialog retain their local title/folder
// filters. Reading saved messages requires an explicit action, never a keystroke.
globalThis.WorkspaceMessageSearch = (() => {
  const sidebar = $("session-search"), dialog = $("tasks-dialog"), input = $("task-search");
  function button(id, text, className = "text-button") {
    const node = el("button", text, className);
    if (id) node.id = id;
    node.type = "button";
    return node;
  }
  const all = button("message-search-all", "전체 보기");
  const open = button("message-search-open", "대화 내용 찾기");
  all.prepend(materialIcon("bookmark"));
  open.append(el("kbd", "Enter"));
  for (const node of [all, open]) {
    node.setAttribute("aria-haspopup", "dialog");
    node.setAttribute("aria-controls", dialog.id);
  }
  document.querySelector(".message-search-wrap").append(all, open);
  const scopes = el("div", null, "message-scopes");
  scopes.setAttribute("role", "group");
  scopes.setAttribute("aria-label", "검색 범위");
  const tabs = {
    sessions: button("message-scope-sessions", "업무"),
    messages: button("message-scope-messages", "대화 내용"),
    bookmarks: button("message-scope-bookmarks", "책갈피")
  };
  scopes.append(...Object.values(tabs));
  const panel = el("section", null, "message-search-panel");
  panel.hidden = true;
  const status = el("div", null, "message-search-status"), list = el("div", null, "message-search-list");
  status.id = "message-search-status";
  status.setAttribute("role", "status");
  list.id = "message-search-list";
  const submit = button("message-search-submit", null);
  const pages = el("div", null, "message-search-pages");
  const prev = button("message-search-prev", "이전 결과"), next = button("message-search-next", "더 찾기");
  pages.append(prev, next);
  panel.append(status, submit, list, pages);
  input.after(scopes, panel);

  let scope = "sessions", mode = "", request = null, savedQuery = "";
  let cursors = [null], index = 0, following = null, bookmarkQuery = null;
  const bookmarkKey = hit => JSON.stringify([hit.id, hit.entryId]);
  const showingResults = () => scope !== "sessions";
  function clearPage() {
    request?.controller.abort();
    request = null;
    bookmarkQuery = null;
    list.replaceChildren();
    list.setAttribute("aria-busy", "false");
    status.textContent = "";
    submit.hidden = pages.hidden = true;
    cursors = [null];
    index = 0;
    following = null;
  }
  function present(target) {
    clearPage();
    scope = target;
    const book = target === "bookmarks", chat = currentMode === "chat";
    dialog.dataset.searchScope = target;
    for (const [name, tab] of Object.entries(tabs)) tab.setAttribute("aria-pressed", String(name === target));
    panel.hidden = !showingResults();
    $("all-sessions").hidden = showingResults();
    $("tasks-empty").hidden = true;
    input.placeholder = book ? "책갈피에서 찾기" : showingResults() ? "대화 내용 찾기" :
      chat ? "대화 이름으로 검색" : "업무 이름이나 저장 위치로 검색";
    input.setAttribute("aria-label", showingResults() ? input.placeholder : chat ? "전체 대화 검색" : "전체 업무 검색");
    panel.setAttribute("aria-label", tabs[target].textContent + " 검색 결과");
    dialog.scrollTop = 0;
  }
  function reset() {
    present("sessions");
    savedQuery = input.value = "";
  }
  function sync() {
    const hidden = !sidebar.value.trim();
    if (open.hidden !== hidden) open.hidden = hidden;
    if (mode === currentMode && !appClosed) return;
    mode = currentMode;
    if (showingResults()) {
      if (dialog.open) dialog.close();
      reset();
    }
    const noun = mode === "chat" ? "대화" : "업무";
    tabs.sessions.textContent = noun;
    $("tasks-close").setAttribute("aria-label", "전체 " + noun + " 닫기");
    $("all-sessions").setAttribute("aria-label", "전체 " + noun + " 목록");
    all.setAttribute("aria-label", "전체 " + noun + "와 책갈피 보기");
  }

  function dayLabel(seconds) {
    if (!seconds) return "";
    const day = new Date(seconds * 1000), today = new Date(), yesterday = new Date();
    yesterday.setDate(today.getDate() - 1);
    if (day.toDateString() === today.toDateString()) return "오늘";
    if (day.toDateString() === yesterday.toDateString()) return "어제";
    const prefix = day.getFullYear() === today.getFullYear() ? "" : day.getFullYear() + "년 ";
    return prefix + (day.getMonth() + 1) + "월 " + day.getDate() + "일";
  }
  function excerpt(snippet, query) {
    const text = el("span", null, "message-search-snippet");
    const needle = query.replace(/\s+/g, " ").toLowerCase();
    // Keep excerpts as plain text and avoid hiding a literal Markdown query.
    const plain = snippet.replace(/^#{1,6}\s+/, "").replace(/\*\*([^*]+)\*\*/g, "$1");
    if (!needle || plain.toLowerCase().includes(needle)) snippet = plain;
    const offset = needle ? snippet.toLowerCase().indexOf(needle) : -1;
    if (offset === -1) text.textContent = snippet;
    else {
      // Leave room for the match on narrow screens, even in a long paragraph.
      const before = Array.from(snippet.slice(0, offset));
      text.append(document.createTextNode((before.length > 18 ? "…" : "") + before.slice(-18).join("")),
        el("mark", snippet.slice(offset, offset + needle.length)), document.createTextNode(snippet.slice(offset + needle.length)));
    }
    return text;
  }
  function hitRow(hit, query) {
    const row = el("div", null, "message-search-row");
    const link = button("", null, "message-search-hit");
    const title = hit.title || (mode === "chat" ? "새 대화" : "새 업무");
    const when = dayLabel((scope === "bookmarks" && hit.bookmarkedAt) || hit.createdAt || hit.updated);
    const meta = el("span", null, "message-search-meta");
    if (scope === "messages") meta.append(el("span", hit.role === "user" ? "질문" : "답변"));
    if (when) meta.append(el("time", when));
    link.append(meta, el("strong", title));
    if (hit.missing) {
      link.append(el("span", "원래 답변이 보관 범위를 벗어났어요.", "message-search-snippet"));
      link.disabled = true;
    } else {
      link.append(excerpt(hit.snippet || "", query));
      link.onclick = async () => {
        if (appClosed || !dialog.open || !row.isConnected || currentMode !== mode) return;
        const fromSidebar = scope === "messages" && sidebar.value.trim() === query;
        dialog.close();
        try {
          const arrived = await openMessageTarget(hit);
          // Do not leave the left pane saying "nothing found" after a body-only hit.
          // Keep useful filters and any newer edit the user has already started.
          if (arrived && fromSidebar && sidebar.value.trim() === query && !dialog.open &&
              currentMode === mode && !$("sessions").querySelector(".session-title-button")) {
            sidebar.value = "";
            sidebar.dispatchEvent(new Event("input", {bubbles:true}));
          }
        }
        catch (error) { toast(error.message || "원래 위치를 찾을 수 없어요."); }
      };
    }
    if (scope === "bookmarks") {
      row.bookmarkKey = bookmarkKey(hit);
      const remove = button("", null, "icon-button remove-message-bookmark");
      remove.append(materialIcon("bookmark"));
      remove.setAttribute("aria-label", title + " 책갈피 해제");
      remove.title = "책갈피 해제";
      remove.onclick = async () => {
        if (remove.disabled || !dialog.open || appClosed || currentMode !== mode) return;
        remove.disabled = true;
        try { await setMessageBookmark(hit, false); }
        finally { remove.disabled = false; }
      };
      row.append(remove);
    }
    row.append(link);
    return row;
  }

  function promptSearch() {
    clearPage();
    const book = scope === "bookmarks";
    if (input.value.trim() || book) {
      submit.textContent = book ? (input.value.trim() ? "책갈피에서 찾기" : "전체 책갈피 보기") : "대화 내용 찾기";
      submit.append(el("kbd", "Enter"));
      submit.hidden = false;
    } else status.textContent = "찾을 단어나 문장을 입력해 주세요.";
  }

  function bookmarkChanged(saved, kind) {
    if (!dialog.open || appClosed || scope !== "bookmarks" || kind !== mode || mode !== currentMode ||
        bookmarkQuery !== input.value.trim()) return;
    if (!saved.bookmarked) {
      const key = bookmarkKey(saved);
      // The list may have been read before the change, even when it arrives later.
      request?.removed.add(key);
      const row = [...list.children].find(node => node.bookmarkKey === key);
      if (!row) return;
      const focus = row.nextElementSibling || row.previousElementSibling;
      const focused = document.activeElement === document.body || row.contains?.(document.activeElement);
      row.remove();
      if (!list.children.length && !request) status.textContent = "이 페이지에 남은 책갈피가 없어요.";
      if (focused) (focus?.querySelector("button") || input).focus({preventScroll:true});
      return;
    }
    // A new bookmark sorts first and won't be in an existing server cursor.
    // Keep later pages in place and start a fresh scan on return to page one.
    cursors[0] = null;
    if ((request?.page ?? index) !== 0) return;
    request?.controller.abort();
    request = null;
    void load(null, true);
  }

  async function load(page = null, preservePosition = false) {
    if (!dialog.open || !showingResults() || appClosed || request) return;
    const query = input.value.trim(), book = scope === "bookmarks";
    if (!query && !book) return promptSearch();
    if (query.length > 320 || (query.length > 160 && Array.from(query).length > 160)) {
      clearPage();
      status.textContent = "검색어를 160자 이내로 줄여 주세요.";
      return;
    }
    const body = {kind: mode, query};
    if (page !== null) body.cursor = page > index ? following : cursors[page];
    else page = 0;
    if (book) bookmarkQuery = query;
    const pending = {controller:new AbortController(), page, removed:new Set()};
    request = pending;
    const current = () => request === pending && dialog.open && !appClosed && currentMode === mode;
    list.setAttribute("aria-busy", "true");
    status.textContent = book ? "책갈피를 불러오고 있어요…" : "저장된 대화를 찾고 있어요…";
    submit.hidden = true;
    prev.disabled = next.disabled = true;
    try {
      const result = await api(book ? "/api/bookmarks" : "/api/message-search", body, pending.controller.signal);
      if (!current()) return;
      // Only keep the current page's snippets and opaque continuation positions.
      cursors[page] = result.pageCursor || body.cursor || null;
      cursors.length = page + 1;
      index = page;
      following = result.cursor;
      prev.hidden = index === 0;
      next.hidden = !following;
      pages.hidden = prev.hidden && next.hidden;
      const items = book ? result.items.filter(hit => !pending.removed.has(bookmarkKey(hit))) : result.items;
      const old = preservePosition ? new Map([...list.children].map(row => [row.bookmarkKey, row])) : null;
      const top = list.scrollTop, dialogTop = dialog.scrollTop;
      reconcileRows(list, items.map(hit => old?.get(bookmarkKey(hit)) || hitRow(hit, query)));
      list.scrollTop = preservePosition ? top : 0;
      dialog.scrollTop = preservePosition ? dialogTop : 0;
      status.textContent = result.skipped ? "일부 대화를 읽지 못해 검색 결과에서 제외했어요." :
        items.length ? "" : following ? "여기까지 일치하는 내용이 없어요." :
        index ? "이후 일치하는 내용이 없어요." : book && !query ? "아직 책갈피를 지정한 답변이 없어요." : "검색 결과가 없어요.";
    } catch (error) {
      if (!current()) return;
      status.textContent = error.message || "목록을 불러오지 못했어요.";
      if (pages.hidden) { submit.textContent = "다시 찾기"; submit.hidden = false; }
    } finally {
      if (request === pending) {
        request = null;
        list.setAttribute("aria-busy", "false");
        prev.disabled = next.disabled = false;
      }
    }
  }

  function select(target) {
    if (target === scope) return;
    if (target === "bookmarks") { savedQuery = input.value; input.value = ""; }
    else if (scope === "bookmarks") input.value = savedQuery;
    present(target);
    if (showingResults()) load();
    else renderAllSessions();
  }
  for (const [name, tab] of Object.entries(tabs)) tab.onclick = () => select(name);
  prev.onclick = () => load(index - 1);
  next.onclick = () => load(index + 1);
  submit.onclick = () => load();
  all.onclick = () => $("tasks-open").click();
  open.onclick = () => {
    if (appClosed || dialog.open || !sidebar.value.trim()) return;
    input.value = sidebar.value;
    present("messages");
    showDialog("tasks-dialog");
    input.focus();
    load();
  };
  function onEnter(field, run) {
    let composing = false;
    field.addEventListener("compositionstart", () => { composing = true; });
    field.addEventListener("compositionend", () => { composing = false; });
    field.addEventListener("blur", () => { composing = false; });
    field.addEventListener("keydown", event => {
      if (event.key !== "Enter" || event.defaultPrevented || event.repeat || composing || event.isComposing ||
          event.keyCode === 229 || event.altKey || event.ctrlKey || event.shiftKey || event.metaKey) return;
      if (field === sidebar ? !field.value.trim() : !showingResults()) return;
      event.preventDefault();
      run();
    });
  }
  onEnter(sidebar, open.onclick);
  onEnter(input, () => load());
  sidebar.addEventListener("input", sync);
  input.addEventListener("input", () => { if (showingResults()) promptSearch(); });
  dialog.addEventListener("close", () => { if (!dialog.open) reset(); });
  $("tasks-open").addEventListener("click", reset, true);
  reset();
  sync();
  return {sync, showingResults, bookmarkChanged};
})();
