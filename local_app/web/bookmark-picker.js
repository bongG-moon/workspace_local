"use strict";

globalThis.WorkspaceBookmarkPicker = (() => {
  function node(tag, id, text, cls) {
    const item = el(tag, text, cls);
    if (id) item.id = "bk-" + id;
    if (tag === "button") item.type = "button";
    return item;
  }
  const dialog = node("dialog", "picker"), head = el("div", null, "dialog-head");
  const dismiss = node("button", "dismiss", null, "icon-button");
  dismiss.setAttribute("aria-label", "닫기");
  dismiss.append(materialIcon("close"));
  head.append(node("h2", "heading", "책갈피에서 가져오기"), dismiss);
  dialog.setAttribute("aria-labelledby", "bk-heading");
  const lead = node("div", "lead"), target = el("strong");
  const chosen = node("button", "selected", null, "text-button");
  const description = el("span");
  description.append(target, "에서 참고할 답변을 선택하세요.");
  lead.append(description, chosen);
  const find = node("div", "find"), input = el("input"), search = node("button", "search", "전체에서 찾기", "text-button");
  input.type = "search";
  input.autocomplete = "off";
  input.placeholder = "업무 이름이나 답변 내용으로 검색";
  input.setAttribute("aria-label", "책갈피 검색");
  find.append(materialIcon("search"), input, search);
  const options = node("div", "options"), empty = node("div", "empty"), error = node("div", "error");
  empty.setAttribute("role", "status");
  error.setAttribute("role", "alert");
  const pages = node("div", "pages"), prev = node("button", "prev", "이전 결과", "text-button");
  const next = node("button", "next", "더 찾기", "text-button");
  pages.append(prev, next);
  const footer = node("div", "footer"), note = el("span");
  const cancel = node("button", "cancel", "취소", "quiet-button"), add = node("button", "add", "추가", "primary-button");
  footer.append(note, cancel, add);
  dialog.append(head, lead, find, options, empty, pages, error, footer);
  document.body.append(dialog);

  // Only selected answers outlive a results page. Never update the caller's
  // snapshots when inspecting them or when an optional preview fails.
  const keyOf = hit => hit.id + "/" + hit.entryId;
  const picks = new Map(), rows = new Map();
  let owner, request, preparing, cursors, page, following, query, selectedOnly, results;
  function valid() {
    if (!dialog.open || !owner) return false;
    if (owner.valid()) return true;
    close();
    return false;
  }
  function dayLabel(seconds) {
    if (!seconds) return "";
    const day = new Date(seconds * 1000), today = new Date(), yesterday = new Date();
    yesterday.setDate(today.getDate() - 1);
    if (day.toDateString() === today.toDateString()) return "오늘";
    if (day.toDateString() === yesterday.toDateString()) return "어제";
    const year = day.getFullYear() === today.getFullYear() ? "" : day.getFullYear() + "년 ";
    return year + (day.getMonth() + 1) + "월 " + day.getDate() + "일";
  }
  function updateFooter() {
    const entries = [...picks.values()], busy = entries.some(item => item.request);
    const files = entries.flatMap(item => item.ref?.excerpts || []);
    chosen.hidden = !entries.length && !selectedOnly;
    chosen.disabled = !!preparing || entries.some(item => !item.ref);
    find.inert = pages.inert = options.inert = !!preparing;
    chosen.setAttribute("aria-pressed", String(selectedOnly));
    chosen.textContent = selectedOnly ? "전체 보기" : "선택한 답변 " + picks.size + "/5";
    add.disabled = !!preparing || busy || (!picks.size && !owner.current.length);
    add.textContent = owner.current.length ? "적용" : picks.size ? picks.size + "개 추가" : "추가";
    note.textContent = preparing ? "선택한 파일의 텍스트 사본을 준비하고 있어요…" :
      busy ? "선택한 내용을 확인하고 있어요…" :
      !entries.length ? "답변을 선택하면 함께 가져올 파일을 확인하고 뺄 수 있어요." :
      files.some(file => file.deferred) ? "선택한 결과의 텍스트 사본을 이 업무에 저장해요. AI가 필요할 때 읽습니다." :
      entries.some(item => item.ref?.context || item.ref?.excerpts.length) ?
        "선택한 글만 가져와요. 원본 파일과 접근 권한은 제외돼요." : "답변 내용만 가져와요. 원본 파일은 제외돼요.";
  }
  function controlsFor(pick, controls) {
    const {canQuestion, canPrevious, files} = pick.meta;
    const select = el("select", null, "bk-context");
    select.setAttribute("aria-label", "가져올 대화 범위");
    for (const [value, name] of [["none", "답변만"], ["question", "답변과 원래 질문"], ["previous", "답변과 원래 질문, 직전 질문과 답변"]]) {
      if (value === "question" && !canQuestion || value === "previous" && !canPrevious) continue;
      const option = el("option", name);
      option.value = value;
      select.append(option);
    }
    if (canQuestion || canPrevious) {
      const label = el("label", null, "bk-range");
      label.append(el("span","대화 범위"),select);
      controls.append(label);
    }
    if (files.length) {
      const heading=el("div", null, "bk-file-heading");
      heading.append(el("span","관련 파일"), el("span",null,"bk-file-count"));
      if (files.length > 3) heading.append(el("span","최대 3개"));
      controls.append(heading);
    }
    for (const file of files) {
      const label = el("label"), box = el("input", null, "bk-file");
      box.type = "checkbox";
      box.value = file.key;
      label.append(box, el("span", file.kind === "input" ? "첨부 발췌" : file.origin === "link" ? "답변 링크" : "결과"), file.name);
      controls.append(label);
    }
    controls.onchange = () => {
      if (preparing) return;
      const keys = [...controls.querySelectorAll(".bk-file:checked")].map(box => box.value);
      preview(pick, select.value, keys);
    };
  }
  function updateRow(key) {
    const view = rows.get(key), pick = picks.get(key);
    if (!view) return;
    const {hit, row, details, summary, controls, copy} = view;
    row.disabled = !!hit.missing && !pick;
    row.setAttribute("aria-pressed", String(!!pick));
    row.setAttribute("aria-busy", String(!!pick?.request));
    details.hidden = !pick?.ref;
    controls.hidden = !pick?.meta;
    if (!pick?.ref) {
      details.open = false;
      controls.replaceChildren();
      controls.onchange = null;
      copy.replaceChildren();
      return;
    }
    const {ref, meta, pending} = pick;
    summary.textContent = !meta ? "가져올 내용 확인 및 변경" : "내용 미리보기";
    if (!meta && ref.excerpts.length) summary.append(el("span", "파일 " + ref.excerpts.length + "개", "bk-file-count"));
    if (ref.truncated || ref.excerpts.some(item => item.truncated)) summary.append(el("span", "일부만 포함", "bk-truncated"));
    if (meta && !controls.onchange) controlsFor(pick, controls);
    const select = controls.querySelector(".bk-context"), keys = pending?.keys || ref.fileKeys;
    if (select) select.value = pending?.mode || ref.contextMode;
    const count = controls.querySelector(".bk-file-count");
    if (count) count.textContent = keys.length + "/" + meta.files.length + "개 선택";
    for (const box of controls.querySelectorAll(".bk-file")) {
      box.checked = keys.includes(box.value);
      box.disabled = !box.checked && keys.length >= 3;
    }
    copy.replaceChildren();
    if (pick.stale) copy.append(el("div", "담아 둔 내용을 유지했어요. 범위를 바꾸려면 선택을 해제한 뒤 다시 선택해 주세요."));
    if (pick.request) copy.append(el("div", "내용을 확인하고 있어요…"));
    function show(name, text, truncated) {
      const title = el("strong", name);
      if (truncated) title.append(el("span", "일부만 포함", "bk-truncated"));
      copy.append(title, el("div", text, "bk-preview-text"));
    }
    if (ref.context) show(!ref.revision ? "관련 대화" : ref.contextMode === "question" ? "원래 질문" : "이전 대화와 원래 질문", ref.context);
    show("답변", ref.answer);
    for (const item of ref.excerpts) show(item.name + (item.deferred ? " (앞부분 미리보기)" : ""), item.text, item.truncated);
  }
  async function preview(pick, mode = "none", keys = [], inspect = false) {
    const {id, entryId, ref} = pick, key = keyOf(pick);
    if (!valid() || preparing || picks.get(key) !== pick) return;
    if (inspect && !ref.revision) {
      pick.stale = true;
      updateRow(key);
      return;
    }
    pick.request?.abort();
    const controller = pick.request = new AbortController();
    const body = {targetId: owner.targetId, id, entryId};
    if (ref) Object.assign(body, {revision: ref.revision, context: mode, files: keys});
    else body.autoFiles = true;
    if (!inspect) pick.pending = {mode, keys};
    error.textContent = "";
    updateRow(key);
    updateFooter();
    const current = () => picks.get(key) === pick && pick.request === controller && valid();
    try {
      const result = await api("/api/bookmark/preview", body, controller.signal);
      if (!current()) return;
      if (id !== result.id || entryId !== result.entryId || ref && (result.revision !== ref.revision || result.answer !== ref.answer)) {
        throw new Error("원래 답변이 달라졌어요. 다시 선택해 주세요.");
      }
      const {title, revision, answer, context, excerpts, truncated, canQuestion, canPrevious, files} = result;
      pick.meta = {canQuestion, canPrevious, files};
      if (!inspect) {
        for (const file of excerpts) {
          if (!file.deferred) continue;
          const saved = ref?.excerpts.find(old => old.deferred && old.key === file.key && old.digest === file.digest);
          if (saved?.path) file.path = saved.path;
        }
        pick.ref = {id, entryId, title, revision, answer, context, excerpts, truncated,
          contextMode: mode, fileKeys: excerpts.map(file => file.key)};
      }
    } catch (failure) {
      if (!current()) return;
      error.textContent = failure.message || "답변을 확인할 수 없어요.";
      if (!ref) picks.delete(key);
      else if (inspect) pick.stale = true;
    } finally {
      if (!controller.signal.aborted && pick.request === controller && valid()) {
        pick.request = pick.pending = null;
        updateRow(key);
        updateFooter();
        const view=rows.get(key);
        if (!ref && pick.ref && view?.row === document.activeElement)
          view.item.scrollIntoView({block:view.item.offsetHeight > options.clientHeight ? "start" : "nearest", inline:"nearest"});
      }
    }
  }
  function makeRow(hit) {
    const key = keyOf(hit), item = el("div", null, "bk-option"), row = node("button", "", null, "bk-row");
    const box = el("span", null, "bk-box"), details = el("details", null, "bk-details"), summary = el("summary");
    const controls = el("div", null, "bk-controls"), copy = el("div", null, "bk-content");
    const title = hit.title || "새 업무", snippet = hit.missing ? "원래 답변이 보관 범위를 벗어났어요." : hit.snippet || "";
    box.append(materialIcon("check"));
    row.append(box, el("strong", title), el("time", dayLabel(hit.bookmarkedAt || hit.createdAt || hit.updated)), el("span", snippet, "bk-answer"));
    details.append(summary, copy);
    item.append(row, controls, details);
    rows.set(key, {hit, item, row, details, summary, controls, copy, text: (title + " " + snippet).toLowerCase()});
    updateRow(key);
    details.ontoggle = () => {
      const pick = picks.get(key);
      if (!details.open || !details.isConnected) return;
      item.scrollIntoView({block:"start", inline:"nearest"});
      if (pick?.ref && !pick.meta && !pick.request && !pick.stale) preview(pick, "none", [], true);
    };
    row.onclick = () => {
      if (!valid() || preparing || !row.isConnected) return;
      const pick = picks.get(key);
      error.textContent = "";
      if (pick) {
        pick.request?.abort();
        picks.delete(key);
        updateRow(key);
        updateFooter();
        filter();
      } else if (picks.size >= 5) error.textContent = "답변은 최대 5개까지 선택할 수 있어요.";
      else {
        const entry = {id: hit.id, entryId: hit.entryId};
        picks.set(key, entry);
        preview(entry);
      }
    };
    return item;
  }
  function display() {
    const hits = selectedOnly ? [...picks.values()].map(({ref}) => ({
      id: ref.id, entryId: ref.entryId, title: ref.title, snippet: ref.answer.slice(0, 230)
    })) : results;
    rows.clear();
    options.replaceChildren(...hits.map(makeRow));
    options.scrollTop = 0;
    filter();
  }
  function filter() {
    const keyword = input.value.trim(), dirty = keyword !== query;
    search.hidden = selectedOnly || !dirty;
    find.hidden = selectedOnly;
    prev.hidden = !page;
    next.hidden = !following;
    pages.hidden = selectedOnly || dirty || prev.hidden && next.hidden;
    let count = 0;
    for (const [key, view] of rows) {
      view.item.hidden = selectedOnly ? !picks.has(key) : dirty && !view.text.includes(keyword.toLowerCase());
      if (!view.item.hidden) count++;
    }
    empty.textContent = count ? "" : selectedOnly ? "선택한 답변이 없어요." : dirty ? "전체 책갈피에서 찾아보세요." :
      page || following ? "이 페이지에는 일치하는 책갈피가 없어요." : keyword ? "일치하는 책갈피가 없어요." : "다른 업무에 저장한 책갈피가 없어요.";
  }
  async function load(index = null) {
    if (!valid()) return;
    const keyword = input.value.trim();
    if (Array.from(keyword).length > 160) {
      error.textContent = "검색어를 160자 이내로 줄여 주세요.";
      return;
    }
    request?.abort();
    const controller = request = new AbortController(), body = {kind: "work", query: keyword};
    if (index !== null && cursors[index]) body.cursor = cursors[index];
    error.textContent = "";
    empty.textContent = "책갈피를 불러오고 있어요…";
    search.hidden = pages.hidden = true;
    try {
      const result = await api("/api/bookmarks", body, controller.signal);
      if (request !== controller || !valid()) return;
      query = keyword;
      page = index ?? 0;
      following = result.cursor;
      cursors.length = page + 1;
      cursors[page] = result.pageCursor;
      cursors[page + 1] = following;
      results = result.items.filter(hit => hit.id !== owner.targetId);
      if (!selectedOnly) display();
      if (result.skipped) error.textContent = "일부 업무를 읽지 못해 검색 결과에서 제외했어요.";
    } catch (failure) {
      if (request !== controller || !valid()) return;
      filter();
      error.textContent = failure.message || "책갈피를 불러오지 못했어요.";
      search.hidden = false;
    } finally {
      if (request === controller) request = null;
    }
  }
  chosen.onclick = () => {
    selectedOnly = !selectedOnly;
    updateFooter();
    display();
  };
  prev.onclick = () => load(page - 1);
  next.onclick = () => load(page + 1);
  search.onclick = () => load();
  input.oninput = () => {
    request?.abort();
    request = null;
    error.textContent = "";
    filter();
  };
  input.onkeydown = event => {
    if (event.key !== "Enter" || event.isComposing || event.keyCode === 229 || event.repeat || event.defaultPrevented) return;
    event.preventDefault();
    load();
  };
  // Never write a file merely by opening a bookmark. Prepare only the checked
  // result snapshots when the user applies them. A cancelled or superseded
  // response must not mutate a draft belonging to another destination.
  async function prepareFiles(refs, signal) {
    const selections = [];
    for (const {id, entryId, revision, excerpts} of refs) {
      const files = excerpts.filter(f => f.deferred && !f.path).map(({key,digest}) => ({key,digest}));
      if (files.length) selections.push({id, entryId, revision, files});
    }
    const {copies} = await api("/api/bookmark/prepare-files", {targetId:owner.targetId, selections}, signal);
    const missing = "파일 사본을 확인할 수 없어요. 선택한 파일을 다시 확인해 주세요.";
    if (!Array.isArray(copies) || copies.length !== selections.reduce((sum,s) => sum + s.files.length, 0))
      throw new Error(missing);
    const pending = [];
    for (const ref of refs) {
      for (const file of ref.excerpts) {
        if (!file.deferred || file.path) continue;
        const match = copies.filter(c => c?.id === ref.id && c.entryId === ref.entryId && c.key === file.key);
        if (match.length !== 1 || !owner.validCopy(match[0].path,file.digest)) throw new Error(missing);
        pending.push([file,match[0].path]);
      }
    }
    if (!signal.aborted) for (const [file,path] of pending) file.path = path;
  }
  add.onclick = async () => {
    if (!valid() || add.disabled) return;
    const refs = [...picks.values()].map(pick => pick.ref);
    const controller = preparing = new AbortController();
    error.textContent = "";
    try {
      if (refs.some(ref => ref.excerpts.some(f => f.deferred && !f.path))) {
        updateFooter();
        await prepareFiles(refs, controller.signal);
      }
      if (preparing === controller && valid() && owner.apply(refs)) close();
    } catch (failure) {
      if (preparing === controller && valid()) error.textContent = failure.message || "답변을 추가할 수 없어요.";
    } finally {
      if (preparing === controller && valid()) {
        preparing = null;
        updateFooter();
      }
    }
  };
  function close() {
    owner = null;
    preparing?.abort();
    preparing = null;
    request?.abort();
    request = null;
    for (const pick of picks.values()) pick.request?.abort();
    picks.clear();
    rows.clear();
    results = [];
    cursors = [];
    page = 0;
    following = query = null;
    selectedOnly = false;
    input.value = target.textContent = error.textContent = empty.textContent = "";
    options.replaceChildren();
    if (dialog.open) dialog.close();
  }
  dismiss.onclick = cancel.onclick = close;
  dialog.addEventListener("close", () => { if (!dialog.open && owner) close(); });
  function open(destination) {
    if (!destination.valid() || dialog.open) return;
    close();
    owner = destination;
    for (const ref of owner.current) picks.set(keyOf(ref), {id: ref.id, entryId: ref.entryId, ref});
    target.textContent = owner.title || "현재 업무";
    find.hidden = false;
    updateFooter();
    showDialog(dialog.id);
    input.focus();
    load();
  }
  return {open, close};
})();
