"use strict";

// One action on the last completed foreground answer per request. Keep no
// additional transcript. Only AX entry IDs cross the preview/commit boundary.
globalThis.WorkspaceAnswerBranch = (() => {
  const entries = new WeakMap();
  let pending = false;
  function mount(article, message) {
    if (message.workspaceDetached || message.role === "user" && /^\s*\/clear(?:\s|$)/i.test(message.text)) {
      entries.set(article, {boundary:true});
    } else if (message.role === "user" && /^\s*\/[\p{L}\p{N}_:-]+(?:\s|$)/u.test(message.text)) {
      entries.set(article, {command:true,runId:message.runId});
    } else if (message.role === "assistant" && message.entryId && message.runId && message.text?.trim()
        && !message.backgroundReply && !message.background && !message.interrupted && !message.pending) {
      entries.set(article, {id:active?.id, entryId:message.entryId, runId:message.runId});
    }
  }
  function sync(children, records) {
    let allowed = !!active?.sessionId && active.kind !== "chat" && active.trusted && !boot.demo;
    const seen = new Set();
    for (const article of children) {
      const row = entries.get(article);
      if (row?.command) seen.add(row.runId || article.dataset.runId);
    }
    for (let i = children.length - 1; i >= 0; i--) {
      const article = children[i], row = entries.get(article);
      if (!row || row.command) continue;
      if (row.boundary) { allowed = false; continue; }
      const show = allowed && row.id === active.id && !seen.has(row.runId)
        && records.get(row.runId)?.status === "done" && !article.classList.contains("streaming");
      seen.add(row.runId);
      if (!show) { row.button?.remove(); row.button = null; continue; }
      if (row.button) continue;
      const label = article.querySelector(".message-label");
      if (!label) continue;
      const button = el("button", null, "answer-branch-action");
      button.type = "button";
      button.append(materialIcon("branch"), el("span", "여기까지 새 업무로"));
      button.setAttribute("aria-haspopup", "dialog");
      button.onclick = () => start(row, button);
      label.append(button);
      row.button = button;
    }
  }
  function review(preview) {
    const dialog = el("dialog", null, "answer-branch-dialog");
    dialog.id = "answer-branch-dialog";
    dialog.setAttribute("aria-labelledby", "answer-branch-title");
    dialog.setAttribute("aria-describedby", "answer-branch-scope answer-branch-warning");
    const heading = el("h2", "이 답변까지 새 업무로 가져올까요?");
    heading.id = "answer-branch-title";
    const scope = el("p", "AX에 저장된 대화에서 선택한 답변까지 발췌합니다. 이후 대화와 첨부 파일은 가져오지 않아요.");
    scope.id = "answer-branch-scope";
    const text = el("div", preview.summary, "answer-branch-text");
    text.tabIndex = 0;
    text.setAttribute("role", "region");
    text.setAttribute("aria-label", "새 업무의 첫 요청에 포함할 대화 발췌");
    const warning = el("div", null, "answer-branch-warning");
    warning.id = "answer-branch-warning";
    warning.append(el("strong", "원래 업무와 같은 폴더를 사용합니다."), el("span", preview.workspace),
      el("span", "파일은 현재 상태로 유지되며, 새 업무에서 수정하면 원래 업무에도 영향을 줍니다."));
    const actions = el("div", null, "dialog-actions");
    const cancel = el("button", "취소", "quiet-button"), create = el("button", "새 업무 시작", "send-button");
    cancel.type = create.type = "button";
    cancel.onclick = () => dialog.close("cancel");
    create.onclick = () => dialog.close("create");
    actions.append(cancel, create);
    dialog.append(heading, el("strong", preview.sourceTitle), scope, text,
      el("p", "위 내용은 새 업무에서 처음 요청할 때 전달됩니다."), warning, actions);
    document.body.append(dialog);
    return new Promise(resolve => {
      dialog.onclose = () => {
        // A concurrent application notice may have been moved into this dialog.
        const notice = dialog.querySelector("#toast");
        if (notice) document.body.append(notice);
        dialog.remove();
        resolve(dialog.returnValue === "create");
      };
      showDialog(dialog.id);
      cancel.focus();
      text.scrollTop = text.scrollHeight;
    });
  }
  async function start(row, button) {
    if (pending || pendingSelection || sending || appClosed || button !== row.button || !button.isConnected) return;
    const {id,entryId} = row, ticket = selectionGeneration, workspace = active?.workspace;
    const current = () => !appClosed && !pendingSelection && ticket === selectionGeneration &&
      active?.id === id && active.workspace === workspace && currentMode === "work" &&
      !secondaryViewOpen() && row.button === button && button.isConnected;
    if (!current()) return;
    pending = true;
    button.setAttribute("aria-busy", "true");
    let created = false;
    try {
      const preview = await api("/api/session/answer-branch-preview", {id,entryId});
      if (!current()) return;
      if (preview.id !== id || preview.entryId !== entryId || preview.workspace !== workspace ||
          preview.summaryMethod !== "answer-excerpt" || !preview.confirmationToken || !preview.summary) {
        throw new Error("선택한 답변의 범위를 다시 확인해 주세요.");
      }
      if (!await review(preview) || !current()) return;
      const {session} = await api("/api/session/answer-branch", {id,entryId,confirmationToken:preview.confirmationToken});
      created = true;
      const expected = item => item?.id === session.id && item.workspace === workspace &&
        item.handoff?.sourceTaskId === id && item.handoff?.sourceEntryId === entryId;
      if (!expected(session)) throw new Error("새 업무의 출처나 폴더를 다시 확인해 주세요.");
      if (!sessions.some(item => item.id === session.id)) {
        sessions.unshift(sessionMetadata(session));
        renderSessions();
      }
      if (current() && await selectSession(session.id, {canActivate:expected}) !== false) {
        toast("선택한 답변까지의 대화 발췌를 새 업무로 가져왔어요.");
      } else if (!appClosed) toast("업무 목록에 새 업무를 추가했어요.");
    } catch (error) {
      if (!appClosed) toast(created ? "업무 목록에서 새 업무의 위치를 확인해 주세요." : error.message);
    } finally {
      pending = false;
      button.removeAttribute("aria-busy");
    }
  }
  return {mount,sync};
})();
