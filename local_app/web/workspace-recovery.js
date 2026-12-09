"use strict";

// Folder checks belong to the selected view and explicit user actions. Never
// scan the sidebar or poll the filesystem while another task is being read.
globalThis.WorkspaceRecovery = (() => {
  let services, nodes, owner = null, value = null, dialogOwner = null;
  let checkTicket = 0, dialogTicket = 0, checking = false, working = false, pickerOwner = null, controller = null;
  let review = null, reviewTicket = 0, reviewing = false, reviewController = null;
  const current = context => {
    const now = services?.context();
    return !!context && !services.isClosed() && now?.id === context.id &&
      now.generation === context.generation && now.workspace === context.workspace;
  };
  const context = () => {
    const item = services?.context();
    return item?.id && item.kind === "work" && item.workspace ? {...item} : null;
  };
  const valid = data => data && typeof data.workspace === "string" &&
    ["available", "missing", "unavailable"].includes(data.status) &&
    typeof data.canRecover === "boolean" && typeof data.canRecreate === "boolean";
  const sameDialog = (item, ticket) => current(item) && dialogOwner === item &&
    ticket === dialogTicket && nodes.dialog.open;
  const selection = item => ({id:item.id,expectedWorkspace:item.workspace,
    action:nodes.recreate.checked?"recreate":"connect",
    ...(nodes.recreate.checked?{}:{workspace:nodes.path.value.trim()})});
  const selectionKey = body => JSON.stringify(body);
  const reviewedSelection = () => review && dialogOwner && review.key === selectionKey(selection(dialogOwner));

  function clearReview() {
    reviewTicket++;reviewController?.abort();reviewController = null;reviewing = false;review = null;
  }

  function paint() {
    if (!nodes) return;
    const visible = current(owner) && value && (value.status !== "available" || value.pendingTrust);
    nodes.notice.hidden = !visible;
    if (visible) {
      nodes.noticeText.textContent = value.pendingTrust ? "업무 폴더를 다시 연결했어요. 새 위치의 신뢰를 확인해 주세요."
        : value.status === "missing" ? "업무 폴더를 찾을 수 없어요. 대화 기록은 그대로 보관되어 있습니다."
        : value.reason || "업무 폴더에 접근할 수 없어요. 드라이브 연결과 접근 권한을 확인해 주세요.";
      nodes.noticeAction.textContent = value.pendingTrust ? "폴더 신뢰 확인" : value.status === "missing" ? "폴더 다시 연결" : "다시 확인";
      nodes.noticeAction.disabled = checking || working || services.isBlocked();
    }
    if (!nodes.dialog.open) return;
    const recreate = nodes.recreate.checked;
    nodes.newFields.hidden = recreate;
    nodes.path.required = !recreate;
    nodes.reason.textContent = value?.reason || "";
    nodes.reason.hidden = !nodes.reason.textContent;
    nodes.recreate.disabled = working || !value?.canRecreate;
    nodes.connect.disabled = nodes.path.disabled = working;
    nodes.browse.disabled = working || !!pickerOwner;
    nodes.close.disabled = nodes.cancel.disabled = working;
    nodes.refresh.disabled = checking || working || reviewing;
    const inspected = reviewedSelection() ? review.data : null;
    nodes.review.hidden = !inspected;
    if (inspected) {
      nodes.reviewTitle.textContent = inspected.canRecover ? "앱 내 폴더 사용 상태를 확인했어요" : "지금은 연결할 수 없어요";
      nodes.reviewPath.textContent = inspected.workspace;
      nodes.reviewSummary.textContent = inspected.reason || (recreate ? "원래 위치에 빈 폴더를 만듭니다. 삭제된 자료는 복원되지 않습니다."
        : inspected.hasExistingFiles ? "기존 파일은 그대로 유지합니다. 이 폴더의 자료와 설정을 사용하는 것이 맞는지 확인해 주세요."
        : "이 폴더에는 현재 보이는 파일이 없습니다.");
      const peers = inspected.relatedSessions || [];
      nodes.reviewOwners.textContent = peers.slice(0,8).map(row=>{
        const relation = row.relation === "parent" ? "상위 폴더" : row.relation === "child" ? "하위 폴더" : "같은 폴더";
        return `${row.title || "다른 업무"} / ${relation}${row.reason ? " — " + row.reason : row.busy ? " — 사용 중" : " — 실행 중인 작업 없음"}`;
      }).join("\n") + (peers.length > 8 ? `\n그 외 ${peers.length-8}개 업무` : "");
      nodes.reviewOwners.hidden = !peers.length;
    }
    nodes.apply.disabled = checking || working || reviewing || !!pickerOwner || !current(dialogOwner) || services.isBlocked() ||
      !value?.canRecover || (recreate ? !value.canRecreate : !nodes.path.value.trim()) || inspected?.canRecover === false;
    nodes.apply.textContent = working ? "폴더 연결 중…" : reviewing ? "사용 상태 확인 중…" : inspected
      ? recreate ? "확인하고 빈 폴더 만들기" : "확인하고 연결" : "폴더 사용 상태 확인";
    nodes.dialog.setAttribute("aria-busy", String(working || checking || reviewing));
  }

  async function check() {
    const item = context();
    if (!item) { reset(); return null; }
    const ticket = ++checkTicket;
    const pendingTrust = current(owner) && value?.pendingTrust && item.trusted !== true;
    controller?.abort();controller = new AbortController();const signal = controller.signal;
    owner = item;checking = true;paint();
    try {
      const data = await services.api(`/api/session/workspace-status?id=${encodeURIComponent(item.id)}`,undefined,signal);
      if (ticket !== checkTicket || !current(item)) return null;
      if (!valid(data) || data.workspace !== item.workspace) throw Error("업무 폴더 확인 정보를 다시 불러와 주세요.");
      value = pendingTrust && data.status === "available" ? {...data,pendingTrust:true} : data;
      if (nodes.dialog.open && !data.canRecreate && nodes.recreate.checked) { clearReview();nodes.recreate.checked = false;nodes.connect.checked = true; }
      return data;
    } catch (error) {
      if (ticket === checkTicket && current(item)) {
        value = {workspace:item.workspace,status:"unavailable",canRecover:false,canRecreate:false,
          reason:error.message || "업무 폴더를 확인하지 못했어요. 다시 확인해 주세요."};
      }
      return null;
    } finally {
      if (ticket === checkTicket) { checking = false;controller = null;paint(); }
    }
  }

  function reset() {
    clearReview();
    checkTicket++;dialogTicket++;controller?.abort();controller = null;checking = false;owner = value = dialogOwner = pickerOwner = null;
    if (nodes?.dialog.open) nodes.dialog.close();
    paint();
  }

  async function open({fallback=false}={}) {
    const item = context();
    if (!item || working || services.isBlocked()) return;
    const data = await check();
    if (!data || !current(item)) return;
    if (data.status === "available") {
      if (fallback) services.originalFolder();
      return;
    }
    if (data.status !== "missing") { services.toast(data.reason || "폴더 접근 권한과 드라이브 연결을 확인해 주세요.");return; }
    clearReview();dialogOwner = item;dialogTicket++;pickerOwner = null;
    nodes.oldPath.textContent = item.workspace;
    nodes.path.value = "";nodes.connect.checked = true;nodes.recreate.checked = false;
    nodes.message.textContent = "";
    services.showDialog("workspace-recovery-dialog");paint();nodes.path.focus();
  }

  async function browse() {
    const item = dialogOwner,ticket = dialogTicket;
    if (!sameDialog(item,ticket) || working || nodes.browse.disabled) return;
    const picker = {};pickerOwner = picker;paint();
    try {
      // A missing folder is deliberately not offered as the picker start path.
      const result = await services.pick({kind:"folder"});
      if (!sameDialog(item,ticket) || working) return;
      if (typeof result?.paths?.[0] === "string") { clearReview();nodes.path.value = result.paths[0]; }
    } catch (error) {
      if (sameDialog(item,ticket)) nodes.message.textContent = error.message;
    } finally { if (pickerOwner === picker) pickerOwner = null;if (sameDialog(item,ticket)) paint(); }
  }

  async function recover(event) {
    event.preventDefault();
    const item = dialogOwner,ticket = dialogTicket;
    if (!sameDialog(item,ticket) || nodes.apply.disabled || working || services.isBlocked()) return;
    const action = nodes.recreate.checked ? "recreate" : "connect";
    if (!value?.canRecover || (action === "recreate" && !value.canRecreate)) return;
    const body = selection(item),key = selectionKey(body);
    if (!reviewedSelection()) {
      clearReview();const request = ++reviewTicket;
      reviewController = new AbortController();const signal = reviewController.signal;
      reviewing = true;nodes.message.textContent = "";paint();
      try {
        const data = await services.api("/api/session/workspace-recovery-check",body,signal);
        if (!sameDialog(item,ticket) || request !== reviewTicket || selectionKey(selection(item)) !== key) return;
        if (!data || data.action !== action || typeof data.workspace !== "string" || !data.workspace ||
            typeof data.canRecover !== "boolean" || typeof data.requiresConfirmation !== "boolean" ||
            typeof data.hasExistingFiles !== "boolean" || !Array.isArray(data.relatedSessions) ||
            data.relatedSessions.some(row=>!row || typeof row.title !== "string" || typeof row.busy !== "boolean") ||
            data.canRecover && (typeof data.confirmationToken !== "string" || !data.confirmationToken))
          throw Error("폴더 사용 상태를 확인하지 못했어요. 다시 확인해 주세요.");
        review = {key,data};
      } catch (error) {
        if (sameDialog(item,ticket) && request === reviewTicket) nodes.message.textContent = error.message || "폴더 사용 상태를 확인하지 못했어요.";
      } finally {
        if (request === reviewTicket) { reviewing = false;reviewController = null;paint(); }
      }
      return;
    }
    if (!review.data.canRecover) return;
    body.confirmationToken = review.data.confirmationToken;
    working = true;nodes.message.textContent = "";services.saveDraft();paint();
    try {
      const reply = await services.api("/api/session/workspace-recover",body);
      if (!reply?.ok || reply.session?.id !== item.id || typeof reply.session.workspace !== "string" || reply.session.trusted !== false)
        throw Error("변경된 업무 폴더를 확인하지 못했어요. 업무를 다시 선택해 주세요.");
      if (!sameDialog(item,ticket)) return;
      nodes.dialog.close();
      services.apply(reply.session);
      owner = context();value = {workspace:reply.session.workspace,status:"available",canRecover:false,canRecreate:false,pendingTrust:true};
      services.toast(reply.message || "업무 폴더를 다시 연결했어요. 폴더 신뢰를 확인한 뒤 요청을 직접 보내 주세요.");
    } catch (error) {
      if (sameDialog(item,ticket)) { clearReview();nodes.message.textContent = error.message || "업무 폴더를 연결하지 못했어요."; }
    } finally { working = false;paint(); }
  }

  function mount(options) {
    if (services) return;
    services = options;
    const node = id => document.getElementById("workspace-recovery-"+id);
    nodes = {notice:node("notice"),noticeText:node("text"),noticeAction:node("open"),dialog:node("dialog"),
      form:node("form"),oldPath:node("old-path"),connect:node("connect"),recreate:node("recreate"),
      newFields:node("new-fields"),path:node("path"),browse:node("browse"),reason:node("reason"),
      message:node("message"),apply:node("apply"),close:node("close"),cancel:node("cancel"),refresh:node("refresh"),
      review:node("review"),reviewTitle:node("review-title"),reviewPath:node("review-path"),reviewSummary:node("review-summary"),reviewOwners:node("review-owners")};
    nodes.noticeAction.onclick = () => {
      if (checking || working || services.isBlocked() || !current(owner)) return;
      if (value?.pendingTrust) { nodes.notice.hidden = true;services.confirmTrust(); }
      else if (value?.status === "missing") void open();
      else void check();
    };
    nodes.close.onclick = nodes.cancel.onclick = () => { if (!working) nodes.dialog.close(); };
    nodes.dialog.oncancel = event => { if (working) event.preventDefault(); };
    nodes.dialog.onclose = () => { clearReview();dialogOwner = null;dialogTicket++; };
    nodes.connect.onchange = nodes.recreate.onchange = () => { clearReview();nodes.message.textContent = "";paint(); };
    nodes.path.oninput = () => { clearReview();nodes.message.textContent = "";paint(); };
    nodes.refresh.onclick = () => { clearReview();nodes.message.textContent = "";void check(); };nodes.browse.onclick = () => void browse();nodes.form.onsubmit = recover;
  }

  return {mount,reset,selected:()=>void check(),open,changed:paint,
    needsRecovery:()=>current(owner)&&value?.status==="missing",
    awaitingTrust:()=>current(owner)&&value?.pendingTrust===true,
    failure:(error,id)=>{ if (error?.code === "workspace_missing" && context()?.id === id) void check(); }};
})();
