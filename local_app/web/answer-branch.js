"use strict";

// One action on the last completed foreground answer per request. Keep no
// additional transcript. Only AX entry IDs cross the preview/commit boundary.
globalThis.WorkspaceAnswerBranch = (() => {
  const entries = new WeakMap();
  const maxExcerpt = 5000; // Match task_handoff.MAX_NOTE, measured in Unicode code points.
  let pending = false;
  function mount(article, message) {
    if (message.workspaceDetached || message.role === "user" && /^\s*\/(?:clear|reset|new)(?:\s|$)/i.test(message.text)) {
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
      button.append(materialIcon("branch"));
      button.setAttribute("aria-label", "여기서 분기");
      button.setAttribute("aria-haspopup", "dialog");
      button.onclick = () => start(row, button);
      label.append(button);
      row.button = button;
    }
  }
  function review(preview, native) {
    const dialog = el("dialog", null, "answer-branch-dialog");
    dialog.id = "answer-branch-dialog";
    dialog.setAttribute("aria-labelledby", "answer-branch-title");
    dialog.setAttribute("aria-describedby", "answer-branch-scope answer-branch-warning");
    const heading = el("h2", "여기서 분기");
    heading.append(el("span", " (/branch)", "ax-aside-shortcut"));
    heading.id = "answer-branch-title";
    const scope = el("p", native
      ? "선택한 답변까지의 Claude 기록을 이어받아요. 이후 대화는 제외해요."
      : preview.fallbackReason || "선택한 답변의 원본 기록을 확인할 수 없어요.");
    scope.id = "answer-branch-scope";
    dialog.append(heading, el("strong", preview.sourceTitle), scope);
    let excerpt;
    if (native) {
      const point = el("div", null, "answer-branch-point");
      const caption = el("div", null, "answer-branch-caption");
      caption.append(el("strong", "분기 지점 미리보기"), el("span", "화면 기준 메시지 " + preview.messageCount + "개"));
      point.append(caption);
      for (const [label, value] of [["질문", preview.question], ["답변", preview.answer]]) {
        const row = el("div", null, "answer-branch-line");
        row.append(el("span", label), el("span", value));
        point.append(row);
      }
      dialog.append(point);
    } else {
      // No implicit downgrade. Review the exact text before accepting the excerpt path.
      const detail = el("p", "첫 요청에 아래 발췌문만 전달할 수 있어요(최대 5,000자). 이후 대화와 첨부 파일은 제외해요.");
      detail.id = "answer-branch-detail";
      dialog.setAttribute("aria-describedby", "answer-branch-scope answer-branch-detail answer-branch-warning");
      excerpt = el("div", preview.summary, "answer-branch-text");
      excerpt.tabIndex = 0;
      excerpt.setAttribute("role", "region");
      excerpt.setAttribute("aria-label", "새 업무의 첫 요청에 포함할 대화 발췌");
      dialog.append(detail, excerpt);
    }
    const warning = el("div", null, "answer-branch-warning");
    warning.id = "answer-branch-warning";
    warning.append(el("strong", "원래 업무와 같은 폴더를 사용해요."), el("span", preview.workspace),
      el("span", "파일은 현재 상태로 유지돼요. 수정하면 두 업무에 모두 반영돼요."));
    const actions = el("div", null, "dialog-actions");
    const cancel = el("button", "취소", "quiet-button");
    const create = el("button", native ? "이 답변에서 분기" : "발췌문으로 시작", "send-button");
    cancel.type = create.type = "button";
    cancel.onclick = () => dialog.close("cancel");
    create.onclick = () => dialog.close("create");
    actions.append(cancel, create);
    dialog.append(warning, actions);
    document.body.append(dialog);
    return new Promise(resolve => {
      dialog.onclose = () => {
        // A concurrent application notice may have been moved into this dialog.
        const notice = dialog.querySelector("#toast");
        if (notice) document.body.append(notice);
        // This dialog is transient. Don't retain the preview after dismissing it.
        const index = modalStack.indexOf(dialog);
        if (index !== -1) modalStack.splice(index, 1);
        dialog.remove();
        resolve(dialog.returnValue === "create");
      };
      showDialog(dialog.id);
      cancel.focus();
      if (excerpt) excerpt.scrollTop = excerpt.scrollHeight;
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
      const native = preview.summaryMethod === "native-branch";
      const validScope = native
        ? Number.isInteger(preview.messageCount) && preview.messageCount >= 2 &&
          [preview.question, preview.answer].every(value => typeof value === "string" && value.trim())
        : preview.summaryMethod === "answer-excerpt" && typeof preview.summary === "string" &&
          preview.summary.length <= maxExcerpt * 2 && preview.summary.trim() && Array.from(preview.summary).length <= maxExcerpt;
      if (preview.id !== id || preview.entryId !== entryId || preview.workspace !== workspace ||
          !preview.confirmationToken || !validScope) {
        throw new Error("선택한 답변의 범위를 다시 확인해 주세요.");
      }
      if (!await review(preview, native) || !current()) return;
      const {session} = await api("/api/session/answer-branch", {id,entryId,confirmationToken:preview.confirmationToken});
      created = true;
      const expected = item => {
        const origin = native ? item?.branch : item?.handoff;
        return item?.id && item.id !== id && item.id === session.id && item.workspace === workspace &&
          (!native || origin?.scope === "answer") && origin?.sourceTaskId === id && origin.sourceEntryId === entryId;
      };
      if (!expected(session)) throw new Error("새 업무의 출처나 폴더를 다시 확인해 주세요.");
      if (!sessions.some(item => item.id === session.id)) {
        sessions.unshift(sessionMetadata(session));
        renderSessions();
      }
      if (current() && await selectSession(session.id, {canActivate:expected}) !== false) {
        toast(native ? "선택한 답변에서 새 업무를 만들었어요." : "대화 발췌문으로 새 업무를 만들었어요.");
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
