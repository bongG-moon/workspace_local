"use strict";

// Folder checks belong to the selected view and explicit user actions. Never
// scan the sidebar or poll the filesystem while another task is being read.
globalThis.WorkspaceRecovery = (() => {
  let services, nodes, owner = null, value = null, dialogOwner = null;
  let checkTicket = 0, dialogTicket = 0, checking = false, working = false, pickerOwner = null, controller = null;
  let review = null, reviewTicket = 0, reviewing = false, reviewController = null, trustedSelection = null;
  let handoffOwner = null, handoffTicket = 0, handoffPreviewing = false, handoffWorking = false;
  let pendingPreview = null, cancellingPreview = null, handoffNote = null;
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
  const hasTrust = () => !!dialogOwner && nodes.trust.checked &&
    trustedSelection === selectionKey(selection(dialogOwner));

  function clearTrust() {
    trustedSelection = null;
    if (nodes) nodes.trust.checked = false;
  }

  function clearReview() {
    reviewTicket++;reviewController?.abort();reviewController = null;reviewing = false;review = null;
  }

  function clearHandoff() {
    handoffTicket++;
    if (pendingPreview) {
      const {id, requestId, controller} = pendingPreview;
      pendingPreview = null;controller.abort();
      // Aborting fetch alone cannot stop an already-running summary process.
      const done = services.api("/api/session/recovery-handoff-cancel", {id, requestId}).catch(()=>{});
      cancellingPreview = {id, done};
      done.then(()=>{if (cancellingPreview?.done === done) cancellingPreview = null;});
    }
    handoffPreviewing = false;handoffOwner = handoffNote = null;
    if (nodes) {
      nodes.handoffSummary.textContent = nodes.handoffMessage.textContent = nodes.handoffStatus.textContent = "";
      nodes.handoffPath.textContent = nodes.handoffSource.textContent = "";
    }
  }

  const sameHandoff = (item, ticket) => current(item) && handoffOwner === item &&
    ticket === handoffTicket && nodes.handoffDialog.open;

  function paintHandoff() {
    if (!nodes.handoffDialog.open) return;
    const busy = handoffPreviewing || handoffWorking;
    nodes.handoffDialog.setAttribute("aria-busy", String(busy));
    nodes.handoffClose.disabled = nodes.handoffCancel.disabled = handoffWorking;
    const reused = handoffNote?.reused === true;
    nodes.handoffTitle.textContent = reused ? "복구한 대화 이어가기" : "기록으로 새 대화";
    nodes.handoffExplainer.textContent = reused ? "기존 대화를 그대로 열어요. 다음 요청은 직접 보내 주세요."
      : value?.missingResume ? "원래 업무는 그대로 두고 같은 폴더에 새 대화를 만들어요. 아래 내용을 확인한 뒤 시작해 주세요."
      : "기존 업무는 보관하고 새 대화를 준비해요. 다음 요청은 직접 보내 주세요.";
    nodes.handoffClose.setAttribute("aria-label", reused ? "복구한 대화 안내 닫기" : "새 대화 준비 닫기");
    nodes.handoffSummary.setAttribute("aria-label", reused ? "복구한 대화의 시작 내용" : "새 대화에 전달할 내용");
    nodes.handoffRetry.hidden = reused;
    nodes.handoffRetry.disabled = busy || reused || !current(handoffOwner) || services.isBlocked();
    nodes.handoffApply.disabled = busy || !handoffNote || !current(handoffOwner) || services.isBlocked();
    nodes.handoffApply.textContent = handoffWorking ? "대화 준비 중…" : reused ? "기존 대화 열기" : "확인하고 새 대화 시작";
    nodes.handoffSummary.hidden = !handoffNote;
    nodes.handoffStatus.textContent = handoffPreviewing ? "앱에 남은 대화 내용을 정리하고 있어요…"
      : reused ? "아래 내용으로 준비한 대화가 이미 있어요."
      : handoffNote?.summaryMethod === "app-excerpt" ? "Claude 요약 대신 앱에 남은 기록을 발췌했어요. 전달할 내용을 확인해 주세요." : "";
  }

  function paint() {
    if (!nodes) return;
    const handoffBlocked = value?.status === "available" && value.hasHandoffHistory === true &&
      typeof value.handoffReason === "string" && !!value.handoffReason;
    const visible = current(owner) && value && (value.status !== "available" || value.pendingTrust || value.canHandoff === true || handoffBlocked);
    nodes.notice.hidden = !visible;
    if (visible) {
      nodes.noticeText.textContent = value.pendingTrust ? "업무 폴더를 다시 연결했어요. 새 위치의 신뢰를 확인해 주세요."
        : value.status === "missing" ? "업무 폴더를 찾을 수 없어요. 대화 기록은 그대로 보관되어 있습니다."
        : value.missingResume && value.canHandoff ? "앱에 남은 대화를 요약해 같은 폴더에서 이어갈 수 있어요."
        : value.canHandoff === true ? "이전 대화를 불러오기 어렵다면, 앱에 남은 기록으로 새 대화를 시작할 수 있어요."
        : handoffBlocked ? value.handoffReason
        : value.reason || "업무 폴더에 접근할 수 없어요. 드라이브 연결과 접근 권한을 확인해 주세요.";
      nodes.noticeAction.textContent = value.pendingTrust ? "폴더 신뢰 확인" : value.status === "missing" ? "폴더 다시 연결" : value.canHandoff === true ? "기록으로 새 대화" : "다시 확인";
      nodes.noticeAction.setAttribute("aria-controls",value.status === "available" && !value.pendingTrust && value.canHandoff === true
        ? "workspace-recovery-handoff-dialog" : "workspace-recovery-dialog");
      nodes.noticeAction.disabled = checking || working || handoffPreviewing || handoffWorking || services.isBlocked();
    }
    paintHandoff();
    if (!nodes.dialog.open) return;
    if (nodes.trust.checked && !hasTrust()) clearTrust();
    const recreate = nodes.recreate.checked;
    nodes.newFields.hidden = recreate;
    nodes.path.required = !recreate;
    nodes.reason.textContent = value?.canRecover === false ? value.reason || "" : "";
    nodes.reason.hidden = !nodes.reason.textContent;
    nodes.recreate.disabled = working || !value?.canRecreate;
    nodes.connect.disabled = nodes.path.disabled = working;
    nodes.handoffChoice.disabled = working || dialogOwner?.hasHistory !== true;
    nodes.browse.disabled = working || !!pickerOwner;
    nodes.close.disabled = nodes.cancel.disabled = working;
    nodes.refresh.disabled = checking || working || reviewing;
    const inspected = reviewedSelection() ? review.data : null;
    // Inspection is read-only. Consent is required only for the final change.
    nodes.trust.required = inspected?.canRecover === true;
    nodes.trust.disabled = working || !!pickerOwner || !current(dialogOwner) || inspected?.canRecover === false;
    nodes.review.hidden = !inspected;
    if (inspected) {
      nodes.reviewTitle.textContent = inspected.canRecover ? "연결할 수 있어요" : "지금은 연결할 수 없어요";
      nodes.reviewPath.textContent = inspected.workspace;
      nodes.reviewSummary.textContent = !inspected.canRecover ? inspected.reason || "사용 상태를 다시 확인해 주세요."
        : recreate ? "원래 위치에 빈 폴더를 만듭니다."
        : inspected.hasExistingFiles ? "기존 파일은 그대로 사용해요." : "비어 있는 폴더입니다.";
      const peers = inspected.relatedSessions || [];
      nodes.reviewOwners.textContent = peers.slice(0,8).map(row=>{
        const relation = row.relation === "parent" ? "상위 폴더" : row.relation === "child" ? "하위 폴더" : "같은 폴더";
        return `${row.title || "다른 업무"} / ${relation}${row.reason ? " — " + row.reason : row.busy ? " — 사용 중" : " — 실행 중인 작업 없음"}`;
      }).join("\n") + (peers.length > 8 ? `\n그 외 ${peers.length-8}개 업무` : "");
      nodes.reviewOwners.hidden = !peers.length;
    }
    nodes.apply.disabled = checking || working || reviewing || !!pickerOwner || !current(dialogOwner) || services.isBlocked() ||
      !value?.canRecover || (recreate ? !value.canRecreate : !nodes.path.value.trim()) || inspected?.canRecover === false ||
      !!inspected && !hasTrust();
    nodes.apply.textContent = working ? "폴더 연결 중…" : reviewing ? "사용 상태 확인 중…" : inspected
      ? recreate ? "확인하고 빈 폴더 만들기" : "확인하고 연결" : "폴더 사용 상태 확인";
    nodes.dialog.setAttribute("aria-busy", String(working || checking || reviewing));
  }

  async function check(retry = true) {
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
      // A reader can report failure just before the HTTP sender releases the task.
      // Retry once in that short transition, never poll other tasks or the filesystem.
      if (retry && data.pendingCleanup && data.missingResume && !data.canHandoff) {
        setTimeout(() => {
          if (ticket === checkTicket && current(item)) void check(false);
        }, 450);
      }
      if (nodes.dialog.open && !data.canRecreate && nodes.recreate.checked) { clearReview();clearTrust();nodes.recreate.checked = false;nodes.connect.checked = true; }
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
    clearReview();clearTrust();
    clearHandoff();
    checkTicket++;dialogTicket++;controller?.abort();controller = null;checking = false;owner = value = dialogOwner = pickerOwner = null;
    if (nodes?.dialog.open) nodes.dialog.close();
    if (nodes?.handoffDialog.open) nodes.handoffDialog.close();
    paint();
  }

  async function open({fallback=false}={}) {
    const item = context();
    if (!item || working || handoffWorking || services.isBlocked()) return;
    const data = await check();
    if (!data || !current(item)) return;
    if (data.status === "available") {
      if (fallback) services.originalFolder();
      return;
    }
    if (data.status !== "missing") { services.toast(data.reason || "폴더 접근 권한과 드라이브 연결을 확인해 주세요.");return; }
    clearReview();clearTrust();dialogOwner = item;dialogTicket++;pickerOwner = null;
    nodes.oldPath.textContent = item.workspace;
    nodes.path.value = "";nodes.connect.checked = true;nodes.recreate.checked = false;
    nodes.handoffChoice.checked = item.hasHistory === true;
    nodes.handoffOption.hidden = item.hasHistory !== true;
    nodes.message.textContent = "";
    services.showDialog("workspace-recovery-dialog");paint();nodes.path.focus();
  }

  async function previewHandoff(refresh = false) {
    const item = handoffOwner;
    if (!item || !current(item) || !nodes.handoffDialog.open || handoffPreviewing || handoffWorking || services.isBlocked()) return;
    const ticket = ++handoffTicket;
    const requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)), n=>n.toString(16).padStart(2,"0")).join("");
    const controller = new AbortController();
    pendingPreview = {id:item.id, requestId, controller};
    handoffPreviewing = true;handoffNote = null;
    nodes.handoffSummary.textContent = nodes.handoffMessage.textContent = "";paint();
    try {
      const data = await services.api("/api/session/recovery-handoff-preview",
        {id:item.id, requestId, ...(refresh ? {refresh:true} : {})}, controller.signal);
      if (!sameHandoff(item,ticket)) return;
      if (!data || data.workspace !== item.workspace || typeof data.summary !== "string" ||
          !data.summary.trim() || data.summary.length > 5000 || typeof data.sourceTitle !== "string" ||
          !data.sourceTitle.trim() || data.sourceTitle.length > 200 ||
          (data.summaryMethod !== undefined && !["claude","app-excerpt"].includes(data.summaryMethod)) ||
          typeof data.confirmationToken !== "string" || !data.confirmationToken || data.confirmationToken.length > 2048)
        throw Error("이어갈 내용을 확인하지 못했어요. 다시 정리해 주세요.");
      handoffNote = data;
      nodes.handoffSource.textContent = data.sourceTitle;
      nodes.handoffSummary.textContent = data.summary;
    } catch (error) {
      if (sameHandoff(item,ticket)) nodes.handoffMessage.textContent = error.message || "인계 내용을 정리하지 못했어요. 다시 시도해 주세요.";
    } finally {
      if (sameHandoff(item,ticket)) {
        handoffPreviewing = false;pendingPreview = null;paint();
        if (handoffNote) nodes.handoffApply.focus();
      }
    }
  }

  async function openHandoff() {
    const item = context();
    if (!item || working || handoffWorking || handoffPreviewing || services.isBlocked()) return;
    if (cancellingPreview?.id === item.id) {
      await cancellingPreview.done;
      if (!current(item) || working || handoffWorking || handoffPreviewing || services.isBlocked()) return;
    }
    const data = await check();
    if (!data || !current(item)) return;
    if (data.status !== "available" || data.pendingTrust || data.canHandoff !== true) {
      services.toast(data.handoffReason || "폴더 연결과 신뢰를 확인한 뒤 다시 시도해 주세요.");return;
    }
    clearHandoff();handoffOwner = item;
    nodes.handoffPath.textContent = item.workspace;
    nodes.handoffSource.textContent = item.title || "이전 업무";
    services.saveDraft();services.showDialog("workspace-recovery-handoff-dialog");paint();
    await previewHandoff();
  }

  async function confirmHandoff(event) {
    event.preventDefault();
    const item = handoffOwner,ticket = handoffTicket,note = handoffNote;
    if (!sameHandoff(item,ticket) || !note || nodes.handoffApply.disabled || handoffPreviewing || handoffWorking || services.isBlocked()) return;
    handoffWorking = true;nodes.handoffMessage.textContent = "";services.saveDraft();paint();
    let confirmed = false, reused = false;
    try {
      const reply = await services.api("/api/session/recovery-handoff",{id:item.id,confirmationToken:note.confirmationToken});
      if (!reply?.ok || typeof reply.session?.id !== "string" || !reply.session.id || reply.session.id === item.id ||
          reply.session.workspace !== item.workspace || reply.session.trusted !== true || reply.session.handoff?.sourceTaskId !== item.id)
        throw Error("새 대화를 확인하지 못했어요. 다시 정리한 뒤 시도해 주세요.");
      if (!sameHandoff(item,ticket)) return;
      confirmed = true;reused = reply.reused === true;
      nodes.handoffDialog.close();
      await services.applyHandoff(reply.session);
      services.toast(reused ? "이전에 복구한 대화를 열었어요." : "이전 업무는 보관했어요. 새 대화에서 이어서 할 내용을 보내 주세요.");
    } catch (error) {
      if (confirmed) {
        services.toast(reused ? "이전에 복구한 대화를 열지 못했어요. 업무 목록에서 다시 선택해 주세요."
          : "새 대화는 만들었지만 화면을 열지 못했어요. 업무 목록에서 다시 선택해 주세요.");
      } else if (sameHandoff(item,ticket)) {
        handoffNote = null;nodes.handoffSummary.textContent = "";
        nodes.handoffMessage.textContent = error.message || "새 대화를 만들지 못했어요. 다시 정리한 뒤 시도해 주세요.";
      }
    } finally { handoffWorking = false;paint(); }
  }

  async function browse() {
    const item = dialogOwner,ticket = dialogTicket;
    if (!sameDialog(item,ticket) || working || nodes.browse.disabled) return;
    const picker = {};pickerOwner = picker;paint();
    try {
      // A missing folder is deliberately not offered as the picker start path.
      const result = await services.pick({kind:"folder"});
      if (!sameDialog(item,ticket) || working) return;
      if (typeof result?.paths?.[0] === "string") { clearReview();clearTrust();nodes.path.value = result.paths[0]; }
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
    if (!review.data.canRecover || !hasTrust()) { paint();return; }
    const targetWorkspace = review.data.workspace;
    body.trusted = true;
    body.confirmationToken = review.data.confirmationToken;
    const wantHandoff = item.hasHistory === true && nodes.handoffChoice.checked;
    let handoffContext = null;
    working = true;nodes.message.textContent = "";services.saveDraft();paint();
    try {
      const reply = await services.api("/api/session/workspace-recover",body);
      if (!reply?.ok || reply.session?.id !== item.id || reply.session.workspace !== targetWorkspace || reply.session.trusted !== true)
        throw Error("변경된 업무 폴더를 확인하지 못했어요. 업무를 다시 선택해 주세요.");
      if (!sameDialog(item,ticket)) return;
      nodes.dialog.close();
      services.apply(reply.session);
      owner = context();value = {workspace:reply.session.workspace,status:"available",canRecover:false,canRecreate:false,pendingTrust:false};
      if (wantHandoff) handoffContext = context();
      else services.toast(reply.message || "업무 폴더 연결과 신뢰 확인을 마쳤어요. 작성한 요청을 직접 보내 주세요.");
    } catch (error) {
      if (sameDialog(item,ticket)) { clearReview();clearTrust();nodes.message.textContent = error.message || "업무 폴더를 연결하지 못했어요."; }
    } finally { working = false;paint(); }
    if (current(handoffContext)) await openHandoff();
  }

  function mount(options) {
    if (services) return;
    services = options;
    const node = id => document.getElementById("workspace-recovery-"+id);
    nodes = {notice:node("notice"),noticeText:node("text"),noticeAction:node("open"),dialog:node("dialog"),
      form:node("form"),oldPath:node("old-path"),connect:node("connect"),recreate:node("recreate"),
      newFields:node("new-fields"),path:node("path"),browse:node("browse"),reason:node("reason"),trust:node("trust"),
      message:node("message"),apply:node("apply"),close:node("close"),cancel:node("cancel"),refresh:node("refresh"),
      review:node("review"),reviewTitle:node("review-title"),reviewPath:node("review-path"),reviewSummary:node("review-summary"),reviewOwners:node("review-owners")};
    Object.assign(nodes,{handoffOption:node("handoff-option"),handoffChoice:node("handoff-choice"),
      handoffDialog:node("handoff-dialog"),handoffForm:node("handoff-form"),handoffSource:node("handoff-source"),handoffPath:node("handoff-path"),
      handoffTitle:node("handoff-title"),handoffExplainer:node("handoff-explainer"),
      handoffSummary:node("handoff-summary"),handoffStatus:node("handoff-status"),handoffMessage:node("handoff-message"),
      handoffClose:node("handoff-close"),handoffCancel:node("handoff-cancel"),handoffRetry:node("handoff-retry"),handoffApply:node("handoff-apply")});
    nodes.noticeAction.onclick = () => {
      if (checking || working || services.isBlocked() || !current(owner)) return;
      if (value?.pendingTrust) { nodes.notice.hidden = true;services.confirmTrust(); }
      else if (value?.status === "missing") void open();
      else if (value?.canHandoff === true) void openHandoff();
      else void check();
    };
    nodes.close.onclick = nodes.cancel.onclick = () => { if (!working) nodes.dialog.close(); };
    nodes.dialog.oncancel = event => { if (working) event.preventDefault(); };
    nodes.dialog.onclose = () => { clearReview();clearTrust();dialogOwner = null;dialogTicket++; };
    nodes.connect.onchange = nodes.recreate.onchange = () => { clearReview();clearTrust();nodes.message.textContent = "";paint(); };
    nodes.path.oninput = () => { clearReview();clearTrust();nodes.message.textContent = "";paint(); };
    nodes.trust.onchange = () => {
      trustedSelection = nodes.trust.checked && current(dialogOwner) ? selectionKey(selection(dialogOwner)) : null;
      paint();
    };
    nodes.refresh.onclick = () => { clearReview();clearTrust();nodes.message.textContent = "";void check(); };nodes.browse.onclick = () => void browse();nodes.form.onsubmit = recover;
    nodes.handoffClose.onclick = nodes.handoffCancel.onclick = () => { if (!handoffWorking) nodes.handoffDialog.close(); };
    nodes.handoffDialog.oncancel = event => { if (handoffWorking) event.preventDefault(); };
    nodes.handoffDialog.onclose = () => {
      // Native dialog close events are queued. Ignore an earlier close after a reopen.
      if (!nodes.handoffDialog.open) { clearHandoff();paint(); }
    };
    nodes.handoffRetry.onclick = () => void previewHandoff(true);
    nodes.handoffForm.onsubmit = confirmHandoff;
  }

  return {mount,reset,selected:()=>void check(),open,openHandoff,changed:paint,
    connectionChanged:id=>{
      if (current(owner) && owner.id === id && (value?.missingResume || checking)) void check();
    },
    needsRecovery:()=>current(owner)&&value?.status==="missing",
    awaitingTrust:()=>current(owner)&&value?.pendingTrust===true,
    failure:(error,id)=>{ if (["workspace_missing","resume_session_not_found","cli_recovery_failed"].includes(error?.code) && context()?.id === id) void check(); }};
})();
