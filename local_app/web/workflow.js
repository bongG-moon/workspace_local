"use strict";

globalThis.WorkspaceWorkflow = (() => {
  let snapshot = null, readGeneration = 0, controller = null, editor = null, trustReturn = null;
  let dispatchRead = null, dispatchReadAgain = false;
  let overview = null, overviewController = null, overviewGeneration = 0, overviewPage = 0, overviewFocus = null, overviewNavigating = false;
  let overviewFingerprint = "", queueFingerprint = "", scheduleFingerprint = "", queueDrag = null;
  // Register the actual handle and its current row/context, never CSS classes,
  // draggable attributes or a claimed MIME type from arbitrary page content.
  // Weak keys release old handles naturally when queue rows are replaced.
  const queueDragSources = new WeakMap();
  const overviewPageSize = 15;
  const overviewDateFormatter = new Intl.DateTimeFormat("ko-KR",{year:"numeric",month:"numeric",day:"numeric",hour:"numeric",minute:"2-digit"});
  const overviewDateLabel = value => value ? overviewDateFormatter.format(new Date(value*1000)) : "미정";
  const attempts = new Map(), mutations = new Map(), cancellations = new Map();
  const cancelling = (id, sid=active?.id) => cancellations.has(`${sid}:${id}`);
  const cancellingCurrent = () => [...cancellations.values()].some(context=>context.id===active?.id);
  const current = context => context?.id === active?.id && context.generation === selectionGeneration && !appClosed;
  const capture = () => ({id:active?.id,generation:selectionGeneration});
  const busy = () => busyStates.has(active?.state);
  const stopBlocked = () => !!globalThis.WorkspaceStop?.blocked();
  const queuePolicy = "대기 요청은 정상 완료 후 순서대로 자동 실행됩니다. 오류·중지·연결 종료 시에는 대기를 유지하고, 승인·질문은 응답을 기다립니다.";
  const pending = () => (snapshot?.queue || []).filter(item => ["queued","needs_review","dispatching"].includes(item.state));
  const locked = () => mutations.has(active?.id) || cancellingCurrent();
  const cancelBlocked = () => mutations.has(active?.id) || !!snapshot?.applyingId || !!globalThis.WorkspaceConnectionRestart?.isCurrent() || appClosed;
  function isDragSource(source) {
    const owner = source && queueDragSources.get(source);
    return !!owner && source.isConnected && owner.row.isConnected && !source.disabled && source.draggable === true &&
      current(owner.context) && !locked() && owner.row.contains(source) && $("inline-queue-list").contains(owner.row) &&
      pending().some(item => item.id === owner.requestId && item.state === "queued");
  }
  const pausedByUser = item => typeof item?.pausedByUser === "boolean" ? item.pausedByUser
    : item?.enabled === false && !(item.kind === "once" && item.nextRunAt == null && ["queued","submitted","done","missed","queue_full","needs_review","previous_pending"].includes(item.lastRun?.status || item.lastStatus));
  const dateLabel = value => value ? new Date(value*1000).toLocaleString("ko-KR") : "미정";
  const weekdayNames = ["월","화","수","목","금","토","일"];
  const intervalLabel = minutes => {
    const hours=Math.floor(minutes/60),extra=minutes%60;
    return `${hours?`${hours}시간`:""}${hours&&extra?" ":""}${extra?`${extra}분`:""}마다`;
  };
  const scheduleLabel = item => {
    if(item.kind==="once")return dateLabel(item.runAt);
    if(item.kind==="interval")return `${intervalLabel(item.intervalMinutes)} · ${item.startTime} ~ ${item.endTime}`;
    const repeat=item.kind==="weekly"?`매주 ${(item.weekdays||[]).map(day=>weekdayNames[day]).join("·")}요일`
      :item.kind==="weekdays"?"평일 (월~금)":item.kind==="monthly"?`매월 ${item.dayOfMonth||1}일`:"매일";
    return `${repeat} ${item.time||""}`;
  };
  const resultNames = {queued:"실행 대기",dispatching:"전송 중",submitted:"요청 전달",done:"요청 완료",needs_review:"전송 확인 필요",missed:"놓친 실행",previous_pending:"이전 요청 대기 중",queue_full:"대기 목록 가득 참",failed:"실패",cancelled:"취소",paused:"일시 정지",error:"확인 필요",stopped:"중지"};
  function apply(value, context) {
    if (!current(context)) return;
    const next = value.dispatch || value;
    if (!next || !Array.isArray(next.queue) || !Array.isArray(next.schedules)) return;
    if (snapshot?.sessionId === context.id && Number(next.revision) < Number(snapshot.revision)) return;
    snapshot = {...next,sessionId:context.id};render();
  }
  // Keep a press attached to its original button across streaming layout updates.
  // Activate on release (never on press), and consume the following native click.
  function bindQueuePointer(button) {
    if(button.dataset.queuePointerBound)return;
    button.dataset.queuePointerBound="true";
    let press=null,suppressClick=false;
    button.addEventListener?.("pointerdown",event=>{
      suppressClick=false;
      if(event.button!==0||event.isPrimary===false||button.disabled)return;
      const rect=button.getBoundingClientRect();
      press={id:event.pointerId,x:event.clientX,y:event.clientY,rect,context:capture(),version:button.dataset.requestVersion,moved:false};
      try {button.setPointerCapture(event.pointerId);} catch(_) {press=null;}
    });
    button.addEventListener?.("pointermove",event=>{
      if(press&&event.pointerId===press.id&&Math.hypot(event.clientX-press.x,event.clientY-press.y)>12)press.moved=true;
    });
    button.addEventListener?.("pointerup",event=>{
      const down=press;if(!down||event.pointerId!==down.id)return;press=null;suppressClick=true;
      try {button.releasePointerCapture(event.pointerId);} catch(_) {}
      const rect=down.rect,inside=event.clientX>=rect.left&&event.clientX<=rect.right&&event.clientY>=rect.top&&event.clientY<=rect.bottom;
      if(!down.moved&&inside&&current(down.context)&&button.isConnected&&down.version===button.dataset.requestVersion&&!button.disabled)button.onclick?.();
    });
    for(const type of ["pointercancel","lostpointercapture"])button.addEventListener?.(type,()=>{press=null;});
    button.addEventListener?.("click",event=>{
      if(event.detail>0&&suppressClick){suppressClick=false;event.preventDefault();event.stopImmediatePropagation();}
    },true);
  }
  function render() {
    const blocked = sending || !!choiceSubmission || modelChanging || permissionChanging || effortChanging || connectionPreparing || stopBlocked() || !!snapshot?.applyingId || !!globalThis.WorkspaceConnectionRestart?.isCurrent() || appClosed || locked() || !!globalThis.WorkspaceAttachments?.isUploading();
    const queue = pending(), schedules = snapshot?.schedules || [];
    $("followup-now").hidden = !active || !busy() || !!globalThis.WorkspaceModes?.isChat() || !$("prompt").value.trim() && !globalThis.WorkspaceRowDrafts?.hasSelection?.();
    $("followup-now").disabled = blocked || !active?.trusted || snapshot?.tableResumeRequired || snapshot?.steer?.supported !== true;
    $("followup-now").title = snapshot?.tableResumeRequired ? "수정한 인용을 확인한 뒤 ‘이어 실행’을 눌러 주세요." : snapshot?.steer?.supported === true
      ? (snapshot.steer.reason || "지금 반영은 현재 요청을 중지한 뒤 같은 대화에서 이어갑니다.")
      : snapshot?.steer?.reason || "현재 연결의 바로 반영 지원을 확인하고 있습니다. 끝나고 이어서 실행할 수 있습니다.";
    $("workflow-open").disabled = !active || appClosed;
    $("workflow-open").hidden = queue.length > 0;
    $("schedule-open").disabled = !active || blocked;
    $("workflow-open").textContent = `이어 할 일${queue.length ? ` ${queue.length}` : ""}${schedules.length ? ` · 예약 ${schedules.length}` : ""}`;
    $("workflow-context").textContent = active ? `${active.title} · ${basename(active.workspace)}` : "업무를 선택해 주세요.";
    $("workflow-policy").textContent = `${queuePolicy} ${snapshot?.policy?.message || "예약은 앱이 켜져 있을 때 실행됩니다. 앱 종료·절전으로 놓친 실행은 다시 확인한 뒤 이어갑니다."}`;
    const staleQuote = item => item.state === "needs_review" && item.reason === "table_source_changed";
    const hasStale = queue.some(staleQuote);
    const deliveryUnknown = queue.some(item=>item.state === "needs_review" && !staleQuote(item));
    const uncertain = hasStale || deliveryUnknown;
    const notice = deliveryUnknown ? "전송 여부 확인이 필요해 실행을 멈췄어요." : hasStale ? "인용한 표가 바뀌어 대기 요청을 멈췄어요."
      : snapshot?.paused ? "이어 할 일이 일시 정지됐어요. 확인 후 이어서 실행할 수 있어요." : "";
    $("inline-queue-notice").hidden = !notice || !queue.length;
    if($("inline-queue-notice-text").textContent!==notice)$("inline-queue-notice-text").textContent=notice;
    $("inline-queue-review").title = hasStale && !deliveryUnknown ? "최신 표에서 인용할 행 확인하기" : uncertain ? "전송 여부와 대화 결과를 확인하고 대기 요청 정리하기" : "대기 요청이 멈춘 이유 확인하고 이어 실행하기";
    $("workflow-paused").hidden = !snapshot?.paused && !uncertain;
    $("workflow-paused").textContent = deliveryUnknown ? "전송 여부가 불확실해요. 대화 결과를 확인하고 해당 요청을 대기에서 제거한 뒤 이어 실행하세요. 자동 재전송하지 않아요."
      : hasStale ? "‘인용 수정’에서 최신 행을 선택해 저장한 뒤 ‘이어 실행’을 눌러 주세요."
      : snapshot?.pauseReason || "오류·중지·연결 종료 또는 앱 재시작으로 대기 요청을 멈췄습니다. 내용을 확인하고 이어 실행해 주세요.";
    $("workflow-resume").hidden = !(snapshot?.paused || uncertain);
    $("workflow-resume").disabled = blocked || busy() || uncertain;
    if(snapshot?.warning)$("workflow-message").textContent=snapshot.warning;
    const context = capture(), detailsOpen = $("workflow-dialog").open;
    // Status/stream refreshes must not replace a pressed button before click.
    const nextQueueFingerprint = JSON.stringify([context, queue, detailsOpen, blocked, active?.trusted, busy(),
      active?.state, !!active?.choice, snapshot?.paused, snapshot?.pauseReason, snapshot?.tableResumeRequired, snapshot?.warning, snapshot?.applyingId, snapshot?.applyingPhase, snapshot?.steer?.supported, snapshot?.steer?.reason, queue.map(item=>cancelling(item.id))]);
    if (queueFingerprint !== nextQueueFingerprint) {
    queueFingerprint = nextQueueFingerprint;
    const detailList=$("queue-list"),detailRows=new Map([...detailList.children].map(row=>[row.dataset.requestId,row]));
    const detailIds=new Set(detailsOpen?queue.map(item=>item.id):[]);
    for(const row of detailRows.values())if(!detailIds.has(row.dataset.requestId))row.remove();
    $("queue-empty").hidden = queue.length > 0;
    const inline=$('inline-queue');
    inline.hidden=!active||appClosed||globalThis.WorkspaceModes?.isChat()||!queue.length;
    $('inline-queue-title').textContent=`이어 할 일 · ${queue.length}`;
    const inlineList=$('inline-queue-list'), existingRows=new Map([...inlineList.children].map(row=>[row.dataset.requestId,row]));
    const visibleIds=new Set(queue.slice(0,3).map(item=>item.id));
    for(const row of [...inlineList.children])if(!visibleIds.has(row.dataset.requestId))row.remove();
    $('inline-queue-more').hidden=queue.length<=3;
    $('inline-queue-more').textContent=`${Math.max(0,queue.length-3)}개 더 보기`;
    const reorderable=queue.filter(entry=>entry.state==="queued"), positions=new Map(reorderable.map((item,index)=>[item.id,index]));
    // The composer needs three rows. Build the complete queue only while its
    // management dialog is visible, rather than on every streaming status event.
    (detailsOpen ? queue : queue.slice(0,3)).forEach((item,index) => {
      const waitLabel = stopBlocked() ? "중지 확인 중" : snapshot?.paused ? "일시 정지" : snapshot?.warning || uncertain ? "실행 확인 필요"
        : ["approval","question"].includes(active?.state) || active?.choice ? "응답 대기" : busy() ? "정상 완료 후 자동 실행" : "자동 실행 대기";
      const applying = snapshot?.applyingId === item.id, position=positions.get(item.id)??-1;
      const awaitingActivity=applying&&snapshot?.applyingPhase==="waiting_activity";
      const nowLabel=awaitingActivity?"접수 확인 중…":applying?"전환 중…":busy()?"지금 반영":"지금 실행";
      const nowDisabled=blocked||item.state!=="queued"||!active?.trusted||uncertain||snapshot?.tableResumeRequired||(busy()&&snapshot?.steer?.supported!==true);
      const nowTitle=awaitingActivity?"Claude의 현재 요청 접수를 확인한 뒤 선택한 요청으로 이어갑니다."
        : applying?"선택한 요청으로 전환 중입니다. 완료될 때까지 기다려 주세요."
        : hasStale || snapshot?.tableResumeRequired?"표 인용을 확인하고 ‘이어 실행’을 눌러 주세요."
        : uncertain?"전송 여부 확인이 필요한 요청이 있습니다. ‘확인하기’에서 대화 결과를 확인해 주세요."
        : item.state==="dispatching"?"요청을 전송 중입니다. 접수가 끝날 때까지 기다려 주세요."
        : !active?.trusted?"업무 폴더 접근을 확인한 뒤 실행할 수 있습니다."
        : stopBlocked()?"현재 요청의 중지 여부를 확인 중입니다."
        : busy()&&snapshot?.steer?.supported!==true?snapshot?.steer?.reason||"현재 연결은 작업 도중 바로 반영을 지원하지 않습니다. 정상 완료 후 이어서 실행됩니다."
        : blocked?"진행 중인 요청 처리가 끝난 뒤 실행할 수 있습니다."
        : busy()?"현재 요청을 중지한 뒤 이 요청으로 같은 대화를 이어갑니다.":"이 요청을 대기 목록의 맨 앞으로 옮겨 실행합니다.";
      const version=JSON.stringify([item.state,item.editRevision||0,item.text,item.attachments||[]]);
      if(detailsOpen){
      const row=detailRows.get(item.id)||el("article",null,"workflow-row");
      if(!row.children.length){
        row.dataset.requestId=item.id;
        row.append(el("span",null,"workflow-state"),el("p",null,"workflow-request"),el("small",null,"workflow-files"),el("div",null,"workflow-row-actions"));
      }
      const [state,request,files,actions]=row.children;
      state.textContent=item.state==="dispatching"?"전송 중":staleQuote(item)?"표 인용 확인 필요":item.state==="needs_review"?"전송 확인 필요":`${index+1}번째 · ${waitLabel}`;
      request.textContent=item.text;files.hidden=!item.attachments?.length;
      files.textContent=files.hidden?"":`자료 ${item.attachments.length}개 · ${item.attachments.map(basename).join(", ")}`;
      let slot=0;
      function action(label,fn,disabled=false){
        const existing=actions.children[slot++],button=existing||el("button",null,"text-button");
        button.textContent=label;button.type="button";button.disabled=blocked||item.state==="dispatching"||disabled;
        button.dataset.requestVersion=version;
        button.onclick=()=>{if(current(context)&&$("workflow-dialog").open&&!button.disabled&&pending().some(entry=>entry.id===item.id))return fn();};
        if(!existing)actions.append(button);
        bindQueuePointer(button);return button;
      }
      const now = action(nowLabel,()=>applyQueuedNow(item,context),nowDisabled);
      now.dataset.requestVersion=version+nowLabel;
      now.className="quiet-button queue-apply-now";now.setAttribute("aria-busy",String(applying));
      now.title=nowTitle;now.setAttribute("aria-description",nowTitle);
      action("위로",()=>reorder(position,position-1),position<=0);action("아래로",()=>reorder(position,position+1),position<0||position===reorderable.length-1);
      action(staleQuote(item)?"인용 수정":"수정",()=>openEditor("queue",item),item.state!=="queued"&&!staleQuote(item));
      const cancel=action(cancelling(item.id)?"삭제 중…":item.state==="needs_review"?"대기에서 제거":"취소",()=>cancelRequest(item,context));
      cancel.disabled=cancelBlocked()||cancelling(item.id)||!["queued","needs_review"].includes(item.state);
      const next=detailList.children[index];if(!next)detailList.append(row);else if(next!==row)detailList.insertBefore(row,next);
      }
      if(index<3){
        const existing=existingRows.get(item.id),compact=existing||el('div',null,'inline-queue-row'),copy=existing?.children[0]||el('div',null,'inline-queue-copy');
        copy.replaceChildren();compact.classList.toggle('cancelling',cancelling(item.id));compact.setAttribute('aria-busy',String(cancelling(item.id)));
        compact.dataset.requestId=item.id;
        const title=el('span',item.text,'inline-queue-text');title.title=`${item.text}\n${waitLabel}${item.attachments?.length?` · 자료 ${item.attachments.length}개`:''}`;
        const mark=el('span',null,'inline-queue-mark');mark.setAttribute('aria-hidden','true');mark.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 4v12a3 3 0 0 0 3 3h12m-4-4 4 4-4 4M10 6h9M10 11h6"/></svg>';
        copy.append(mark,title);
        if(item.state==='needs_review')copy.append(el('span','확인 필요','inline-queue-state'));
        const apply=existing?.children[1]||el('button',null,'inline-queue-apply');apply.textContent=cancelling(item.id)?'삭제 중…':nowLabel;apply.type='button';apply.disabled=nowDisabled;apply.title=nowTitle;apply.setAttribute('aria-description',nowTitle);apply.setAttribute('aria-busy',String(applying));
        const turn=el('span',null,'inline-queue-turn');turn.setAttribute('aria-hidden','true');turn.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 5v5a3 3 0 0 0 3 3h12m-5-5 5 5-5 5"/></svg>';apply.append(turn);
        apply.dataset.requestVersion=version+nowLabel;
        apply.onclick=()=>{if(current(context)&&!apply.disabled&&pending().some(entry=>entry.id===item.id))return applyQueuedNow(item,context);};bindQueuePointer(apply);
        const remove=existing?.children[2]||el('button',null,'inline-queue-delete');if(!existing)remove.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 10v7m4-7v7"/></svg>';remove.type='button';remove.title='대기 요청 삭제';remove.setAttribute('aria-label',`대기 요청 삭제: ${item.text}`);
        remove.disabled=cancelBlocked()||cancelling(item.id)||!['queued','needs_review'].includes(item.state);
        if(item.state==='needs_review')remove.title='전송 여부를 확인한 요청을 대기에서 제거';
        remove.dataset.requestVersion=version;
        remove.onclick=()=>{if(current(context)&&!remove.disabled&&pending().some(entry=>entry.id===item.id))return cancelRequest(item,context);};bindQueuePointer(remove);
        const handle=existing?.children[3]||el('button','⠿','inline-queue-handle');handle.type='button';handle.title='드래그로 순서 변경 · Alt+↑/↓로 이동';handle.setAttribute('aria-label',`순서 변경: ${item.text}`);handle.disabled=blocked||item.state!=='queued';
        handle.onkeydown=event=>{if(!event.altKey||!['ArrowUp','ArrowDown'].includes(event.key)||!current(context)||handle.disabled||locked())return;event.preventDefault();return reorder(position,position+(event.key==='ArrowUp'?-1:1));};
        // Only the handle starts a native drag; button jitter must remain a click.
        compact.draggable=false;handle.draggable=!handle.disabled;
        queueDragSources.set(handle,{row:compact,context,requestId:item.id});
        compact.ondragstart=event=>{if(event.target!==handle||handle.disabled||!current(context)||locked()){event.preventDefault();return;}queueDrag={...context,requestId:item.id,order:JSON.stringify(pending().filter(row=>row.state==='queued').map(row=>row.id))};event.dataTransfer?.setData('text/plain',item.id);if(event.dataTransfer)event.dataTransfer.effectAllowed='move';compact.classList.add('dragging');};
        compact.ondragover=event=>{if(queueDrag&&current(queueDrag)&&!handle.disabled){event.preventDefault();compact.classList.add('drop-target');}};
        compact.ondragleave=()=>compact.classList.remove('drop-target');
        compact.ondragend=()=>{queueDrag=null;compact.classList.remove('dragging');for(const row of $('inline-queue-list').children)row.classList.remove('drop-target');};
        compact.ondrop=event=>{event.preventDefault();const drag=queueDrag;queueDrag=null;compact.classList.remove('drop-target');if(!drag||!current(drag)||!current(context)||locked()||blocked||drag.order!==JSON.stringify(pending().filter(row=>row.state==='queued').map(row=>row.id)))return;const items=pending().filter(r=>r.state==='queued');const from=items.findIndex(r=>r.id===drag.requestId),to=items.findIndex(r=>r.id===item.id);if(from<0||to<0||from===to)return;const [moved]=items.splice(from,1);items.splice(to,0,moved);return mutate({action:'reorder',order:items.map(r=>r.id)},context);};
        if(!existing)compact.append(copy,apply,remove,handle);const next=inlineList.children[index];if(!next)inlineList.append(compact);else if(next!==compact)inlineList.insertBefore(compact,next);
      }
    });
    }
    const nextScheduleFingerprint = detailsOpen ? JSON.stringify([context,schedules,blocked]) : "closed";
    if(scheduleFingerprint !== nextScheduleFingerprint){
    scheduleFingerprint=nextScheduleFingerprint;
    const scheduleList=$("schedule-list"),previous=new Map([...scheduleList.children].map(row=>[row.dataset.scheduleId,row]));
    $("schedule-empty").hidden = schedules.length > 0;
    const rows=(detailsOpen ? schedules : []).map(item => {
      const fingerprint=JSON.stringify([context,item,blocked]),existing=previous.get(item.id);
      if(existing?.scheduleFingerprint===fingerprint)return existing;
      // The clock and run status can change between mouse down and mouse up.
      // Preserve controls for the same definition only, never across a task switch or edit.
      const definition=JSON.stringify([context,item.text,item.attachments,item.kind,item.runAt,item.time,item.weekdays,item.dayOfMonth,item.intervalMinutes,item.startTime,item.endTime]);
      const row=existing?.scheduleDefinition===definition?existing:el("article",null,"workflow-row");
      const actions=row.querySelector(".workflow-row-actions")||el("div",null,"workflow-row-actions");
      row.dataset.scheduleId=item.id;row.scheduleFingerprint=fingerprint;row.scheduleDefinition=definition;
      const content=[el("strong",scheduleLabel(item)),el("span",item.enabled ? "예약 중" : pausedByUser(item) ? "일시 정지" : item.kind==="once"&&!item.nextRunAt ? resultNames[item.lastRun?.status]||"실행 없음" : "일시 정지","workflow-state"),el("p",item.text,"workflow-request")];
      content.push(el("small",item.nextRunAt?`다음 실행: ${dateLabel(item.nextRunAt)}`:"다음 실행 없음","workflow-files"));
      if (item.lastRun?.status && item.lastRun.status!=="paused") content.push(el("small",`최근 예약 처리: ${dateLabel(item.lastRun.dueAt || item.lastRun.at || item.lastRun.timestamp)} · ${item.lastRun.message || resultNames[item.lastRun.status] || item.lastRun.status || "결과 미확인"}`,"workflow-files"));
      if(item.lastControl)content.push(el("small",`마지막 설정 변경: ${dateLabel(item.lastControl.at)} · ${item.lastControl.action==="resumed"?"예약 재개":"일시 정지"}`,"workflow-files"));
      else if(item.lastRun?.status==="paused")content.push(el("small","이전 설정 변경: 일시 정지","workflow-files"));
      if (item.lastError) content.push(el("p",item.lastError,"workflow-warning"));
      const byLabel=new Map([...actions.children].map(button=>[button.textContent,button])),buttons=[];
      for (const [label,fn] of [["수정",()=>openEditor("schedule",item)],[item.enabled ? "일시 정지" : "예약 재개",()=>item.enabled?mutate({action:"schedule_pause",requestId:item.id},context):requestResume({action:"schedule_resume",requestId:item.id},context)],["삭제",()=>mutate({action:"schedule_cancel",requestId:item.id},context)]]) {
        const button=byLabel.get(label)||el("button",label,"text-button");button.type="button";button.disabled=blocked||(label==="예약 재개"&&!item.nextRunAt);
        button.onclick=()=>{if(current(context)&&$("workflow-dialog").open&&!button.disabled&&scheduleList.contains(button))return fn();};buttons.push(button);
      }
      reconcileRows(actions,buttons);reconcileRows(row,[...content,actions]);return row;
    });
    reconcileRows(scheduleList,rows);
    }
  }
  async function refresh() {
    if(queueDrag&&current(queueDrag))return;
    const overviewRead=refreshOverview();
    if (!active || appClosed || globalThis.WorkspaceModes?.isChat()) return overviewRead;
    // Aborting every status refresh only cancels the browser's wait: the server
    // may still be taking a snapshot. Keep one read in flight and combine later
    // invalidations into one trailing read so clicks can reach the same server.
    if(dispatchRead){dispatchReadAgain=true;await dispatchRead;await overviewRead;return;}
    const context=capture(),ticket=++readGeneration,request=new AbortController();controller=request;
    const read=(async()=>{
      do {
        dispatchReadAgain=false;
        try {const value=await api(`/api/dispatch?id=${encodeURIComponent(context.id)}`,undefined,request.signal);if(ticket===readGeneration&&!request.signal.aborted)apply(value,context);}
        catch(err){if(err.name!=="AbortError"&&current(context)&&$("workflow-dialog").open)$("workflow-message").textContent=err.message;}
      } while(dispatchReadAgain&&ticket===readGeneration&&!request.signal.aborted&&current(context)&&!queueDrag);
    })();
    dispatchRead=read;
    try {await read;}
    finally {if(dispatchRead===read){dispatchRead=null;controller=null;dispatchReadAgain=false;}await overviewRead;}
  }
  function renderOverview() {
    if(!$("schedule-overview-dialog")?.open)return;
    const counts=overview?.counts||{},query=$("schedule-overview-search").value.trim().toLocaleLowerCase(),filter=$("schedule-overview-filter").value||"all";
    $("schedule-overview-summary").textContent=`전체 ${counts.total||0} · 예약·실행 중 ${counts.active||0} · 일시 정지 ${counts.paused||0} · 확인 필요 ${counts.attention||0} · 완료 ${counts.completed||0}`;
    const items=(overview?.schedules||[]).filter(item=>(filter==="all"||item.category===filter)&&(!query||[item.title,item.workspaceLabel,item.requestSummary].join(" ").toLocaleLowerCase().includes(query)));
    const pages=Math.max(1,Math.ceil(items.length/overviewPageSize));overviewPage=Math.min(overviewPage,pages-1);
    const list=$("schedule-overview-list"),previous=new Map([...list.children].map(row=>[row.dataset.scheduleId,row]));
    $("schedule-overview-empty").hidden=items.length>0;
    $("schedule-overview-empty").textContent=overview?counts.total?"조건에 맞는 예약이 없어요.":"등록한 예약이 없어요. 업무를 선택하고 ‘실행 예약’으로 추가할 수 있습니다.":"예약을 불러오고 있어요.";
    const rows=items.slice(overviewPage*overviewPageSize,(overviewPage+1)*overviewPageSize).map(item=>{
      const existing=previous.get(item.id);
      const row=existing && existing.dataset.sessionId===item.sessionId ? existing : el("article",null,"schedule-overview-row");
      row.dataset.scheduleId=item.id;row.dataset.sessionId=item.sessionId;
      const button=row.querySelector("button")||el("button","예약 관리","secondary-button schedule-overview-manage");
      button.type="button";button.disabled=overviewNavigating||appClosed;
      const fingerprint=JSON.stringify(item);
      if(fingerprint===row.overviewFingerprint)return row;
      row.overviewFingerprint=fingerprint;
      const content=[],heading=el("div",null,"schedule-overview-row-heading"),status=el("span",item.statusLabel,"schedule-overview-state");
      status.dataset.category=item.category;
      heading.append(el("strong",item.title),status);content.push(heading);
      if(item.workspaceLabel)content.push(el("span",item.workspaceLabel,"schedule-overview-folder"));
      content.push(el("p",item.requestSummary,"schedule-overview-request"));
      const timing=el("div",null,"schedule-overview-timing");
      timing.append(el("span",item.kind==="once"?"한 번":scheduleLabel(item)),el("span",item.nextRunAt?`${item.pausedByUser?"예약 시각":"다음"} ${overviewDateLabel(item.nextRunAt)}`:"다음 실행 없음"));content.push(timing);
      if(item.waitReason)content.push(el("p",item.waitReason,"schedule-overview-reason"));
      if(item.lastRun?.status && item.lastRun.status!=="paused")content.push(el("small",`최근 예약 처리: ${overviewDateLabel(item.lastRun.dueAt)} · ${resultNames[item.lastRun.status]||"결과 확인 필요"}`,"schedule-overview-last"));
      if(item.lastControl)content.push(el("small",`설정 변경: ${overviewDateLabel(item.lastControl.at)} · ${item.lastControl.action==="resumed"?"예약 재개":"일시 정지"}`,"schedule-overview-last"));
      button.setAttribute("aria-label",`${item.title} 예약 관리`);
      button.onclick=()=>{if(!button.disabled&&list.contains(button))return manageOverviewSchedule(item);};
      reconcileRows(row,[...content,button]);return row;
    });
    reconcileRows(list,rows);
    $("schedule-overview-prev").disabled=overviewPage===0;$("schedule-overview-next").disabled=overviewPage>=pages-1;
    $("schedule-overview-page").textContent=`${overviewPage+1} / ${pages} · ${items.length}개`;
  }
  async function refreshOverview() {
    if(!$("schedule-overview-dialog")?.open||appClosed||overviewController)return;
    const ticket=overviewGeneration,request=new AbortController();overviewController=request;
    try {
      const value=await api("/api/schedules",undefined,request.signal);
      if(ticket!==overviewGeneration||request.signal.aborted||!$("schedule-overview-dialog").open||appClosed)return;
      if(!Array.isArray(value.schedules)||!value.counts)throw new Error("예약 목록을 확인하지 못했어요. 잠시 후 다시 열어 주세요.");
      // Keep only bounded summaries, never a second copy of requests or logs.
      const next={...value,schedules:value.schedules.slice(0,100)},fingerprint=JSON.stringify(next);
      $("schedule-overview-message").textContent=value.warning||"";
      if(fingerprint!==overviewFingerprint){overview=next;overviewFingerprint=fingerprint;renderOverview();}
    } catch(err) {
      if(err.name!=="AbortError"&&ticket===overviewGeneration&&$("schedule-overview-dialog").open) {
        $("schedule-overview-message").textContent=err.message;
        if(!overview)$("schedule-overview-empty").textContent="예약을 불러오지 못했어요. 연결을 확인하면 자동으로 다시 확인합니다.";
      }
    } finally {if(overviewController===request)overviewController=null;}
  }
  async function openOverview() {
    if(appClosed)return;
    if(!$("schedule-overview-dialog").open) {
      overviewFocus=document.activeElement;overviewGeneration++;overviewPage=0;overview=null;overviewFingerprint="";
      $("schedule-overview-filter").value="all";$("schedule-overview-search").value="";$("schedule-overview-message").textContent="";
      showDialog("schedule-overview-dialog");renderOverview();$("schedule-overview-search").focus();
    }
    await refreshOverview();
  }
  function releaseOverview() {
    if($("schedule-overview-dialog").open)return;
    overviewGeneration++;overviewController?.abort();overviewController=null;overview=null;overviewFingerprint="";overviewNavigating=false;
    $("schedule-overview-list").replaceChildren();
    const previous=overviewFocus;overviewFocus=null;
    if(previous?.isConnected&&!previous.disabled&&(!previous.closest?.("dialog")||previous.closest("dialog").open))previous.focus();
  }
  async function manageOverviewSchedule(item) {
    if(overviewNavigating||appClosed||!$("schedule-overview-dialog").open)return;
    const ticket=overviewGeneration;overviewNavigating=true;renderOverview();
    try {
      const selected=active?.id===item.sessionId||await selectSession(item.sessionId);
      if(!selected||ticket!==overviewGeneration||!$("schedule-overview-dialog").open||appClosed)return;
      overviewFocus=null;$("schedule-overview-dialog").close();$("workflow-message").textContent="";showDialog("workflow-dialog");render();await refresh();
      if(active?.id===item.sessionId&&$("workflow-dialog").open) {
        const row=[...$("schedule-list").children].find(node=>node.dataset.scheduleId===item.id);
        row?.scrollIntoView({block:"nearest"});row?.querySelector("button")?.focus();
      }
    } catch(err) {if(ticket===overviewGeneration&&$("schedule-overview-dialog").open)$("schedule-overview-message").textContent=err.message;}
    finally {overviewNavigating=false;if(ticket===overviewGeneration)renderOverview();}
  }
  function requestId(body) {
    const fingerprint=JSON.stringify(body);
    if (!attempts.has(fingerprint)) attempts.set(fingerprint,globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`);
    return {fingerprint,id:attempts.get(fingerprint)};
  }
  async function cancelRequest(item,context=capture()) {
    if(!current(context)||cancelBlocked()||cancelling(item.id,context.id)||!["queued","needs_review"].includes(item.state))return;
    const key=`${context.id}:${item.id}`;
    cancellations.set(key,context);render();setStatus(active?.state||"idle");
    try {const value=await api("/api/dispatch",{id:context.id,action:"cancel",requestId:item.id});apply(value,context);return value;}
    catch(err){if(current(context)){toast(`삭제하지 못했어요. ${err.message}`);$("workflow-message").textContent=err.message;}return null;}
    finally {cancellations.delete(key);if(current(context)){render();setStatus(active?.state||"idle");}}
  }
  async function mutate(body,context=capture()) {
    if (!context.id || mutations.has(context.id) || [...cancellations.values()].some(value=>value.id===context.id) || appClosed || (current(context)&&globalThis.WorkspaceConnectionRestart?.isCurrent())) return null;
    const creating=["enqueue","steer","apply_now","schedule"].includes(body.action),payload={id:context.id,...body},attempt=creating?requestId(payload):null;
    if(attempt)payload.clientRequestId=attempt.id;
    mutations.set(context.id,context);render();setStatus(active?.state||"idle");
    try {const value=await api("/api/dispatch",payload);if(attempt)attempts.delete(attempt.fingerprint);apply(value,context);return value;}
    catch(err){
      if(current(context)){
        const fromEditor = editor===context && $("request-editor-dialog").open;
        const repair = globalThis.WorkspaceRowDrafts;
        const handled = fromEditor ? repair?.showStale?.(err,context.id,$("request-editor-text"),()=>editor===context && $("request-editor-dialog").open) :
          ["enqueue","steer"].includes(body.action) && repair?.showStale?.(err,context.id);
        if(!handled){toast(err.message);$("workflow-message").textContent=err.message;if(fromEditor)$("request-editor-error").textContent=err.message;}
      }return null;
    }
    finally {if(mutations.get(context.id)===context)mutations.delete(context.id);render();setStatus(active?.state||"idle");}
  }
  async function requestResume(body={action:"resume"},context=capture()) {
    if(!context.id||!current(context)||locked()||stopBlocked()||!["resume","schedule_resume"].includes(body.action))return null;
    if(!active.trusted){
      trustReturn=null;chooseFolder(true);$("folder-form").dataset.afterTrust="workflow";
      trustReturn={...context,folderGeneration:folderChoiceGeneration,body:{...body}};
      return null;
    }
    return mutate(body,context);
  }
  async function resumeAfterTrust(confirmed) {
    const pending=trustReturn;
    if(!pending||!confirmed||pending.id!==confirmed.id||pending.generation!==confirmed.generation||pending.folderGeneration!==confirmed.folderGeneration)return null;
    trustReturn=null;
    if(!current(pending)||!active.trusted||folderChoiceGeneration!==pending.folderGeneration)return null;
    return mutate(pending.body,pending);
  }
  function sameDraft(context,text,files) {return current(context)&&composerText()===text&&JSON.stringify(attachments)===JSON.stringify(files);}
  function queuedNotice(action,value) {
    const returned=value.dispatch||value;
    const state=snapshot?.sessionId===active?.id&&Number(snapshot.revision)>Number(returned.revision)?snapshot:returned;
    if(state.queue?.some(item=>item.state==="needs_review"))return "요청을 대기에 추가했습니다. 전송 확인이 필요한 항목을 ‘이어 할 일’에서 먼저 확인해 주세요.";
    if(state.warning)return "요청을 대기에 추가했습니다. 실행 상태는 ‘이어 할 일’의 안내를 확인해 주세요.";
    if(stopBlocked())return "요청을 대기에 추가했습니다. 중지 상태가 확인되면 ‘이어 할 일’의 안내를 확인해 주세요.";
    if(state.applyingPhase==="waiting_activity")return "이어갈 요청을 보관했습니다. Claude의 현재 요청 접수를 확인한 뒤 전환합니다.";
    if(state.paused)return "요청을 대기에 추가했습니다. 일시 정지 상태이므로 확인 후 ‘이어 실행’을 눌러 주세요.";
    return action==="steer"?"현재 요청을 중지하고 이어갈 요청을 등록했습니다.":busy()?"현재 요청이 정상 완료되면 순서대로 자동 실행합니다.":"요청을 대기에 추가했습니다. 순서대로 자동 실행합니다.";
  }
  async function send(action) {
    if(globalThis.WorkspaceModes?.isChat())return;
    if (!active || locked() || sending || choiceSubmission || appClosed || stopBlocked() || globalThis.WorkspaceConnectionRestart?.isCurrent() || globalThis.WorkspaceAttachments?.isUploading()) return;
    if(!active.trusted)return chooseFolder(true);
    const text=composerText(),files=[...attachments];if(!text.trim())return $("prompt").focus();
    if(globalThis.WorkspaceBookmarkReferences?.canSend()===false)return;
    const draftText=composerText(true);
    if (/^\/effort(?:\s|$)/iu.test(text.trim())) return toast("현재 요청이 끝난 뒤 Effort를 변경해 주세요. 입력은 그대로 유지합니다.");
    if(globalThis.WorkspaceComposer?.beforeSubmit()===false)return;
    if(action==="steer"&&snapshot?.steer?.supported!==true)return toast("현재 연결에서 바로 반영을 지원하지 않습니다. 보내기를 누르면 대기 목록에 추가됩니다.");
    const context=capture(),result=await mutate({action,text:text.trim(),attachments:files},context);
    if (!result) return;
    if(sameDraft(context,text,files)){writeComposerText("");attachments=[];renderAttachments();saveDraft();globalThis.WorkspaceInputKeys?.reset();globalThis.WorkspaceShortcuts?.afterSend(context.id);}
    else if(!current(context)){const draft=drafts.get(context.id);if(draft?.text===draftText&&JSON.stringify(draft.attachments)===JSON.stringify(files)){drafts.delete(context.id);globalThis.WorkspaceShortcuts?.afterSend(context.id);}}
    if(current(context)){render();toast(queuedNotice(action,result));}
  }
  async function reorder(from,to) {const items=pending().filter(item=>item.state==="queued");if(from<0||to<0||to>=items.length)return;[items[from],items[to]]=[items[to],items[from]];return mutate({action:"reorder",order:items.map(item=>item.id)});}
  async function applyQueuedNow(item,context=capture()) {
    if(!current(context)||locked()||stopBlocked()||snapshot?.applyingId||item.state!=="queued"||!active?.trusted)return;
    if(busy()&&snapshot?.steer?.supported!==true)return;
    // Refer to saved content only. Never consume/replace the composer's draft or
    // clone an existing queue row, including a retry after a lost HTTP reply.
    const result=await mutate({action:"apply_now",requestId:item.id,editRevision:item.editRevision||0},context);
    if(!result){if(current(context))await refresh();return;}
    if(current(context))toast(result.alreadyApplied?"이미 접수한 요청입니다. 현재 대기·실행 상태를 확인해 주세요.":
      result.applyingPhase==="waiting_activity"?"선택한 요청을 보관했습니다. Claude의 현재 요청 접수를 확인한 뒤 전환합니다.":
      result.applyingId?"현재 요청을 중지한 뒤 선택한 대기 요청을 실행합니다.":"선택한 대기 요청을 먼저 실행합니다.");
  }
  function localDate(value) {const date=new Date(value*1000);date.setMinutes(date.getMinutes()-date.getTimezoneOffset());return date.toISOString().slice(0,16);}
  function timeMinutes(value) {
    if(!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value))return null;
    const [hours,minutes]=value.split(":").map(Number);return hours*60+minutes;
  }
  function scheduleTiming() {
    const kind=$("schedule-kind").value,rule={kind};
    if(kind==="once") {
      rule.runAt=new Date($("schedule-at").value).getTime()/1000;
      if(!Number.isFinite(rule.runAt)||rule.runAt<=Date.now()/1000)throw Error("앞으로 실행할 날짜와 시간을 선택해 주세요.");
    } else if(kind==="interval") {
      const h=$("schedule-interval-hours").value,m=$("schedule-interval-minutes").value;
      const hours=Number(h),minutes=Number(m),total=hours*60+minutes;
      if(h.trim()===""||m.trim()===""||!Number.isInteger(hours)||!Number.isInteger(minutes)||hours<0||hours>24||minutes<0||minutes>60||total<1||total>1440)throw Error("반복 간격은 합계 1분~24시간으로 입력해 주세요. 시간과 분은 정수여야 합니다.");
      rule.intervalMinutes=total;rule.startTime=$("schedule-start-time").value;rule.endTime=$("schedule-end-time").value;
      if(timeMinutes(rule.startTime)===null||timeMinutes(rule.endTime)===null)throw Error("시작 시간과 종료 시간을 선택해 주세요.");
      if(rule.startTime>=rule.endTime)throw Error("종료 시간은 시작 시간보다 늦어야 합니다.");
    } else {
      if(!["daily","weekdays","weekly","monthly"].includes(kind))throw Error("예약 방식을 선택해 주세요.");
      rule.time=$("schedule-time").value;if(timeMinutes(rule.time)===null)throw Error("실행 시간을 선택해 주세요.");
      if(kind==="weekly") {
        rule.weekdays=[...$("schedule-weekday-options").children].map(node=>node.children[0]).filter(input=>input.checked).map(input=>Number(input.value));
        if(!rule.weekdays.length)throw Error("실행할 요일을 선택해 주세요.");
      } else if(kind==="monthly") {
        rule.dayOfMonth=Number($("schedule-month-day").value);
        if(!Number.isInteger(rule.dayOfMonth)||rule.dayOfMonth<1||rule.dayOfMonth>31)throw Error("매월 실행할 날짜는 1~31일 중 선택해 주세요.");
      }
    }
    return rule;
  }
  function updateSchedulePreview() {
    try {
      const rule=scheduleTiming();let text=scheduleLabel(rule);
      if(rule.kind==="monthly")text+=" · 해당 날짜가 없는 달은 건너뜁니다";
      if(rule.kind==="interval") {
        const start=timeMinutes(rule.startTime),end=timeMinutes(rule.endTime),count=Math.ceil((end-start)/rule.intervalMinutes),samples=[];
        for(let i=0;i<Math.min(count,4);i++){const value=start+i*rule.intervalMinutes;samples.push(`${String(Math.floor(value/60)).padStart(2,"0")}:${String(value%60).padStart(2,"0")}`);}
        text+=` · ${samples.join(" → ")}${count>4?" …":""} · 하루 ${count}회 예약`;
      }
      $("schedule-preview").textContent=text;$("schedule-preview").dataset.invalid="false";
    } catch(error) {$("schedule-preview").textContent=error.message;$("schedule-preview").dataset.invalid="true";}
  }
  function editorMode() {
    const kind=$("schedule-kind").value;
    $("schedule-once-fields").hidden=kind!=="once";$("schedule-time-fields").hidden=kind==="once"||kind==="interval";
    $("schedule-weekdays").hidden=kind!=="weekly";$("schedule-month-fields").hidden=kind!=="monthly";$("schedule-interval-fields").hidden=kind!=="interval";
    updateSchedulePreview();
  }
  function openEditor(kind,item=null) {
    if(globalThis.WorkspaceModes?.isChat())return;
    if(!active||locked()||appClosed||globalThis.WorkspaceConnectionRestart?.isCurrent())return;
    if(!active.trusted){chooseFolder(true);$("folder-form").dataset.afterTrust="schedule";return;}
    editor={...capture(),kind,item,attachments:[...(item?.attachments||attachments)]};
    $("request-editor-title").textContent=kind==="queue"?"대기 요청 수정":item?"예약 수정":"실행 예약";
    $("request-editor-context").textContent=`${active.title} · ${basename(active.workspace)}`;
    const input = $("request-editor-text");
    globalThis.WorkspaceRowDrafts?.clearNotice?.(input);
    input.value=item?.text||composerText();
    $("request-editor-files").textContent=editor.attachments.length?`자료 ${editor.attachments.length}개: ${editor.attachments.map(basename).join(", ")}`:"첨부 자료 없음";
    $("schedule-fields").hidden=kind==="queue";
    $("schedule-kind").value=item?.kind||"once";$("schedule-at").value=localDate(item?.runAt||Date.now()/1000+3600);$("schedule-time").value=item?.time||"09:00";
    $("schedule-month-day").value=String(item?.dayOfMonth||1);
    $("schedule-interval-hours").value=String(Math.floor((item?.intervalMinutes||30)/60));$("schedule-interval-minutes").value=String((item?.intervalMinutes||30)%60);
    $("schedule-start-time").value=item?.startTime||"09:00";$("schedule-end-time").value=item?.endTime||"18:00";
    $("schedule-weekday-options").replaceChildren();
    weekdayNames.forEach((name,index)=>{const label=el("label"),input=el("input");input.type="checkbox";input.value=String(index);input.checked=(item?.weekdays||[0]).includes(index);label.append(input,el("span",name));$("schedule-weekday-options").append(label);});
    $("request-editor-error").textContent="";editorMode();showDialog("request-editor-dialog");$("request-editor-text").focus();
    if (item?.state === "needs_review" && item.reason === "table_source_changed") {
      const owner = editor, stillOpen = () => current(owner) && editor === owner && $("request-editor-dialog").open;
      api("/api/table-reference",{id:owner.id,action:"check",text:input.value}).catch(err => {
        if (stillOpen() && !globalThis.WorkspaceRowDrafts?.showStale?.(err,owner.id,input,stillOpen))
          $("request-editor-error").textContent = err.message;
      });
    }
  }
  async function saveEditor(event) {
    event.preventDefault();const context=editor;if(!context||!current(context)||mutations.has(context.id))return;
    const text=$("request-editor-text").value.trim();if(!text)return $("request-editor-text").focus();
    if(/^\/effort(?:\s|$)/iu.test(text)){$("request-editor-error").textContent="현재 요청이 끝난 뒤 Effort를 변경해 주세요. 입력은 그대로 유지합니다.";return;}
    if(globalThis.WorkspaceChatTools?.localCommand?.(text) || /^\/(?:skills?|plugin|mcp|model|permissions)(?:\s|$)/i.test(text)){
      $("request-editor-error").textContent="이 명령은 대기하거나 예약할 수 없어요. 업무 입력창에서 직접 확인해 주세요.";
      return;
    }
    let schedule;
    if(context.kind!=="queue") {
      try {schedule={...scheduleTiming(),enabled:!pausedByUser(context.item)};}
      catch(error){$("request-editor-error").textContent=error.message;return;}
    }
    $("request-editor-save").disabled=true;
    try {
      const result=await mutate({action:context.kind==="queue"?"update":context.item?"schedule_update":"schedule",...(context.item?{requestId:context.item.id}:{}),text,attachments:context.attachments,...(schedule?{schedule}:{})},context);
      if(result&&editor===context&&current(context)){$("request-editor-dialog").close();toast(context.kind==="queue"?"대기 요청을 수정했습니다.":"예약을 저장했습니다. 앱이 켜져 있어야 실행됩니다.");}
    } finally {$("request-editor-save").disabled=false;}
  }
  function contextChanged() {
    queueFingerprint="";queueDrag=null;readGeneration++;controller?.abort();controller=null;dispatchRead=null;dispatchReadAgain=false;snapshot=null;editor=null;trustReturn=null;
    if($("request-editor-dialog").open)$("request-editor-dialog").close();
    if($("workflow-dialog").open)$("workflow-dialog").close();
    render();
  }
  // Resolve local commands before any interruption or queue mutation.
  $("followup-now").onclick=()=>submit({steer:true});
  $("workflow-open").onclick=()=>{$("workflow-message").textContent="";showDialog("workflow-dialog");render();refresh();};
  $('inline-queue-manage').onclick=$('inline-queue-more').onclick=$('inline-queue-review').onclick=()=>{if(active&&!appClosed)return $('workflow-open').onclick();};
  $("workflow-close").onclick=() => $("workflow-dialog").close();
  $("workflow-dialog").addEventListener("close",render);
  $("workflow-resume").onclick=()=>requestResume();
  $("folder-dialog").addEventListener?.("cancel",()=>{trustReturn=null;});
  $("folder-form").addEventListener?.("submit",event=>{if(event.submitter?.value!=="ok")trustReturn=null;});
  $("schedule-open").onclick=$("schedule-add").onclick=()=>openEditor("schedule");
  $("request-editor-close").onclick=$("request-editor-cancel").onclick=()=>$("request-editor-dialog").close();
  $("request-editor-form").onsubmit=saveEditor;$("schedule-kind").onchange=editorMode;
  $("request-editor-text").addEventListener?.("input",event=>globalThis.WorkspaceRowDrafts?.syncNotice?.(event.target));
  for(const id of ["schedule-at","schedule-time","schedule-month-day","schedule-interval-hours","schedule-interval-minutes","schedule-start-time","schedule-end-time"])$(id).oninput=updateSchedulePreview;
  $("schedule-weekday-options").onchange=updateSchedulePreview;
  $("schedule-overview-open").onclick=openOverview;
  $("schedule-overview-close").onclick=()=>$("schedule-overview-dialog").close();
  $("schedule-overview-dialog").addEventListener("close",releaseOverview);
  $("schedule-overview-filter").onchange=$("schedule-overview-search").oninput=()=>{overviewPage=0;renderOverview();};
  $("schedule-overview-prev").onclick=()=>{overviewPage=Math.max(0,overviewPage-1);renderOverview();};
  $("schedule-overview-next").onclick=()=>{overviewPage++;renderOverview();};
  $("prompt").addEventListener("input",()=>{ $("followup-now").hidden = !active || !busy() || !!globalThis.WorkspaceModes?.isChat() || !$("prompt").value.trim() && !globalThis.WorkspaceRowDrafts?.hasSelection?.(); });
  setInterval(refresh,4000);
  render();
  return {render,refresh,send,mutate,openEditor,saveEditor,contextChanged,requestResume,resumeAfterTrust,openOverview,isSubmitting:locked,isDragSource};
})();
