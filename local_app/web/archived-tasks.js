"use strict";
globalThis.WorkspaceArchivedTasks = (() => {
  let mounted = null;
  function mount(hooks) {
    if (mounted) return mounted;
    const dialog = document.createElement("dialog");
    dialog.id = "archived-tasks-dialog";
    dialog.className = "archived-tasks-dialog";
    dialog.setAttribute("aria-labelledby", "archived-tasks-title");
    dialog.innerHTML = `<div class="dialog-head"><div><h2 id="archived-tasks-title">보관한 업무</h2><p>목록에서 지운 업무를 복원하거나 완전히 삭제할 수 있어요.</p></div><button type="button" class="icon-button" id="archived-tasks-close" aria-label="보관한 업무 닫기"><svg class="icon" aria-hidden="true"><use href="#i-close"/></svg></button></div><label class="sr-only" for="archived-tasks-query">보관한 업무 검색</label><input id="archived-tasks-query" type="search" maxlength="200" placeholder="업무 이름이나 폴더로 검색" autocomplete="off"><p id="archived-tasks-status" class="archived-tasks-status" role="status" aria-live="polite"></p><div id="archived-tasks-list" class="archived-tasks-list"></div><div class="archived-tasks-footer"><small>복원만으로 Claude를 실행하거나 예약을 재개하지 않습니다.</small><div><button type="button" class="quiet-button" id="archived-tasks-prev">이전</button><button type="button" class="quiet-button" id="archived-tasks-next">다음</button></div></div>`;
    document.body.append(dialog);
    const find = id => document.getElementById(id);
    const list = find("archived-tasks-list"), status = find("archived-tasks-status"), query = find("archived-tasks-query");
    const close = find("archived-tasks-close"), prev = find("archived-tasks-prev"), next = find("archived-tasks-next");
    let ticket = 0, timer = null, offset = 0, total = 0, busy = false, caller = null;
    const isClosed = () => hooks.isClosed?.() === true;
    function controls(loading = false) {
      prev.disabled = loading || busy || offset === 0;
      next.disabled = loading || busy || offset + 50 >= total;
      query.disabled = busy; close.disabled = busy;
      for (const button of list.querySelectorAll("button")) button.disabled = loading || busy;
    }
    const currentView = version => version === ticket && dialog.open && !isClosed();
    async function restore(id, version) {
      if (busy || !currentView(version)) return;
      busy = true; controls(); status.textContent = "업무 기록을 확인하고 있어요…";
      try {
        const result = await hooks.api("/api/sessions/restore", {id});
        if (isClosed()) return;
        dialog.close();
        await hooks.onRestore?.(result);
        hooks.toast?.("업무를 목록으로 복원했어요. 연결은 직접 이어갈 때 시작됩니다.");
      } catch (error) { if (dialog.open) status.textContent = error.message || "업무를 복원하지 못했습니다."; }
      finally { busy = false; controls(); }
    }
    async function remove(row, button, version) {
      if (busy || !currentView(version)) return;
      busy = true;
      let result;
      try {
        const confirmed = await hooks.confirmAction({
          title: "업무를 완전히 삭제할까요?",
          message: `“${row.title || "새 업무"}”\n${row.workspace || ""}\n\n이 업무의 대화 기록, 초안, 책갈피와 전용 첨부 사본이 삭제됩니다.\n삭제한 업무는 복원할 수 없어요.\n\n업무 폴더와 원본 파일, Claude Code 자체 기록은 유지됩니다.`,
          confirmLabel: "완전 삭제", danger: true, archiveDelete: true, returnFocus: button
        });
        if (!confirmed || !currentView(version)) return;
        controls(); status.textContent = "업무를 삭제하고 있어요…";
        result = await hooks.api("/api/sessions/delete", {id: row.id, confirmed: true});
        if (result?.ok !== true || result.deletedId !== row.id) throw new Error(result?.message || "업무 삭제 결과를 확인하지 못했어요.");
      } catch (error) {
        if (currentView(version)) status.textContent = error.message || "업무를 삭제하지 못했습니다.";
        return;
      } finally {
        busy = false;
        if (currentView(version)) controls();
      }
      // A committed deletion also invalidates cached drafts if this view closed.
      hooks.onDelete?.(row.id);
      if (!currentView(version)) return;
      list.replaceChildren(); query.focus();
      hooks.toast?.(result.message || (result.cleanupPending ? "업무를 삭제했어요. 남은 앱 데이터는 다음 실행 때 정리합니다." : "업무를 완전히 삭제했어요."));
      await load();
    }
    async function load() {
      if (!dialog.open || busy || isClosed()) return;
      const current = ++ticket;
      controls(true); status.textContent = "보관한 업무를 찾고 있어요…";
      try {
        const result = await hooks.api(`/api/sessions/archived?q=${encodeURIComponent(query.value.trim())}&offset=${offset}&limit=50`);
        if (!currentView(current)) return;
        total = result.total || 0;
        if (offset && offset >= total) {
          offset = Math.max(0, Math.floor((total - 1) / 50) * 50);
          return load();
        }
        list.replaceChildren();
        for (const row of result.sessions || []) {
          const article = document.createElement("article"); article.className = "archived-task";
          const info = document.createElement("div"), title = document.createElement("strong"), path = document.createElement("small"), date = document.createElement("small");
          title.textContent = row.title || "새 업무"; path.textContent = row.workspace || "";
          const value = new Date(Number(row.updated || row.created) * 1000);
          date.textContent = Number.isFinite(value.getTime()) ? `최근 사용 ${value.toLocaleDateString()}` : "";
          info.append(title, path, date);
          const button = document.createElement("button"); button.type = "button"; button.className = "quiet-button";
          button.textContent = "목록에 복원"; button.setAttribute("aria-label", `${row.title || "새 업무"} 목록에 복원`);
          button.onclick = () => restore(row.id, current);
          const trash = document.createElement("button"); trash.type = "button"; trash.className = "icon-button archived-task-delete";
          trash.title = "완전 삭제"; trash.setAttribute("aria-label", `${title.textContent} 완전 삭제`);
          const icon = document.createElement("span"); icon.className = "session-remove-icon"; icon.setAttribute("aria-hidden", "true");
          trash.append(icon); trash.onclick = () => remove(row, trash, current);
          article.append(info, button, trash); list.append(article);
        }
        status.textContent = result.warning || (total ? `${total}개 중 ${offset + 1}–${Math.min(offset + 50, total)}개 · 현재 업무 ${result.activeCount}/${result.activeLimit}` : "보관한 업무가 없습니다.");
      } catch (error) { if (current === ticket && dialog.open) { list.replaceChildren(); status.textContent = error.message || "목록을 불러오지 못했습니다."; } }
      finally { if (current === ticket) controls(); }
    }
    function open() {
      if (dialog.open || busy || isClosed()) return;
      caller = document.activeElement; offset = 0; query.value = "";
      hooks.showDialog ? hooks.showDialog(dialog.id) : dialog.showModal();
      query.focus(); load();
    }
    close.onclick = () => dialog.close();
    dialog.addEventListener("cancel", event => { if (busy) event.preventDefault(); });
    dialog.addEventListener("close", () => {
      ticket++; clearTimeout(timer); list.replaceChildren();
      if (!busy && caller?.isConnected && !caller.disabled) caller.focus({preventScroll: true});
      caller = null;
    });
    query.oninput = () => { clearTimeout(timer); ticket++; offset = 0; controls(true); timer = setTimeout(load, 250); };
    prev.onclick = () => { offset = Math.max(0, offset - 50); load(); };
    next.onclick = () => { offset += 50; load(); };
    const trigger = find("archivedTasksOpen"); if (trigger) trigger.onclick = open;
    mounted = {open}; return mounted;
  }
  return {mount, open: () => mounted?.open()};
})();
