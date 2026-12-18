"use strict";

// Only the active transcript owns buttons. Keep no copy of a response or index
// of old conversations. Session IDs and entry IDs are opaque, never selectors.
globalThis.WorkspaceMessageTargets = (() => {
  const conversation = document.getElementById("conversation");
  const pending = new Set();
  let highlighted = null, highlightTimer = null, jumpSerial = 0;
  const key = hit => hit.id + ":" + hit.entryId;
  function articleFor(hit) {
    if (active?.id !== hit.id || !hit.entryId) return null;
    return [...conversation.children].find(node => node.dataset.entryId === hit.entryId &&
      node.classList.contains("message") && !node.hidden && (!hit.role || node.classList.contains(hit.role)));
  }
  function paint(button, marked, busy) {
    if (!button) return;
    const label = marked ? "책갈피 해제" : "답변에 책갈피 추가";
    button.setAttribute("aria-label", label);
    button.setAttribute("aria-pressed", String(marked));
    button.setAttribute("aria-disabled", String(busy));
  }
  function mount(article, message) {
    if (!message.entryId) return;
    article.dataset.entryId = message.entryId;
    if (message.role !== "assistant" || !message.text || message.pending || message.interrupted) return;
    const label = article.querySelector(".message-label");
    if (!label) return;
    let button = label.querySelector(".answer-bookmark");
    if (!button) {
      button = el("button", null, "answer-bookmark");
      button.type = "button";
      button.append(materialIcon("bookmark"));
      label.append(button);
    }
    paint(button, message.bookmarked === true, pending.has(key({id:active?.id, entryId:message.entryId})));
  }
  async function setBookmark(hit, marked) {
    if (appClosed || !hit.id || !hit.entryId || pending.has(key(hit))) return false;
    const {id, entryId} = hit, mode = currentMode;
    const button = () => articleFor(hit)?.querySelector(".answer-bookmark");
    pending.add(key(hit));
    const trigger = button();
    if (trigger) {
      globalThis.WorkspaceSessionTooltip?.hide();
      trigger.setAttribute("aria-disabled", "true");
    }
    try {
      const saved = await api("/api/bookmark", {id, entryId, bookmarked:marked});
      if (saved?.id !== id || saved.entryId !== entryId || saved.bookmarked !== marked)
        throw new Error("책갈피 저장 상태를 확인할 수 없어요.");
      if (active?.id === id) {
        const entry = active.messages?.find(row => row.entryId === entryId);
        if (entry) entry.bookmarked = marked;
        paint(button(), marked, false);
      }
      globalThis.WorkspaceMessageSearch?.bookmarkChanged?.(saved, mode);
      return true;
    } catch (error) {
      if (!appClosed) toast(error.message || "책갈피를 변경하지 못했어요.");
      return false;
    } finally {
      pending.delete(key(hit));
      button()?.setAttribute("aria-disabled", "false");
    }
  }
  conversation.addEventListener("click", event => {
    const button = event.target.closest?.(".answer-bookmark");
    if (!button || !active || pendingSelection || button.getAttribute("aria-disabled") === "true") return;
    const article = button.closest("article.message.assistant");
    if (article?.parentElement !== conversation || !article.dataset.entryId) return;
    void setBookmark({id:active.id, entryId:article.dataset.entryId}, button.getAttribute("aria-pressed") !== "true");
  });
  function clearHighlight() {
    clearTimeout(highlightTimer);
    highlighted?.classList.remove("message-search-target");
    highlighted = null;
  }
  async function open(hit) {
    const serial = ++jumpSerial, mode = currentMode;
    if (appClosed || !hit?.id || !hit.entryId) return false;
    const unavailable = () => { toast("원래 메시지가 현재 대화의 표시 범위에 없어요."); return false; };
    if (hit.missing) return unavailable();
    // A jump within this conversation must not reset selection, draft, stream
    // or an approval in progress. Switching uses the normal guarded selection.
    if (active?.id !== hit.id || secondaryViewOpen() || pendingSelection) {
      let missing = false;
      try {
        const selected = await selectSession(hit.id, {canActivate:item => {
          if (serial !== jumpSerial || currentMode !== mode || sessionKind(item) !== mode || item.id !== hit.id) return false;
          missing = !item.messages?.some(row => row.entryId === hit.entryId && row.role === hit.role);
          return !missing;
        }});
        if (!selected) return missing ? unavailable() : false;
      } catch (error) {
        if (!appClosed && serial === jumpSerial) toast(error.message);
        return false;
      }
    }
    const generation = selectionGeneration;
    if (serial !== jumpSerial || pendingSelection || active?.id !== hit.id || !articleFor(hit)) return unavailable();
    globalThis.WorkspaceStream?.pause();
    // Let the newly mounted dialogue and composer take their final positions.
    await new Promise(resolve => requestAnimationFrame(resolve));
    if (appClosed || serial !== jumpSerial || generation !== selectionGeneration || pendingSelection ||
        active?.id !== hit.id || currentMode !== mode || secondaryViewOpen() || document.querySelector("dialog[open]")) return false;
    const article = articleFor(hit);
    if (!article) return unavailable();
    const area = $("work-area");
    area.scrollTo({top:area.scrollTop + article.getBoundingClientRect().top - area.getBoundingClientRect().top - 16, behavior:"instant"});
    article.tabIndex = -1;
    article.focus({preventScroll:true});
    clearHighlight();
    highlighted = article;
    article.classList.add("message-search-target");
    highlightTimer = setTimeout(clearHighlight, 1450);
    return true;
  }
  return {mount, open, setBookmark};
})();

async function openMessageTarget(hit) { return WorkspaceMessageTargets.open(hit); }
async function setMessageBookmark(hit, bookmarked) { return WorkspaceMessageTargets.setBookmark(hit, bookmarked); }
