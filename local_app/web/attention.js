"use strict";

// One global read loop observes all tasks. It never changes their execution state.
globalThis.WorkspaceAttention = (() => {
  let running = false, generation = 0, timer = null, controller = null, binding = false, lastBind = 0;
  let items = [], total = 0, native = {}, windowTitle = "", seen = new Set(), enabled = false, readInFlight = null;
  let renderedKey = "", settingsKey = "";
  const notifications = new Map(), preferenceKey = "workspaceBrowserNotifications";
  const visible = () => document.visibilityState === "visible" && document.hasFocus?.() === true;
  const waitingLabel = kind => ({approval:"승인 대기",question:"답변 대기",choice:"선택 대기"}[kind] || "응답 대기");
  function storeSeen() { try { sessionStorage.setItem("workspaceAttentionSeen:" + windowTitle, JSON.stringify([...seen].slice(-300))); } catch (_) {} }
  function setWindowTitle(value) {
    if (typeof value !== "string" || !value || value === windowTitle) return;
    windowTitle = value; document.title = value; seen = new Set();
    try { const saved = JSON.parse(sessionStorage.getItem("workspaceAttentionSeen:" + value) || "[]"); if (Array.isArray(saved)) seen = new Set(saved.filter(id => typeof id === "string").slice(-300)); } catch (_) {}
  }
  function notificationSettings() {
    if(!$("notifications-toggle"))return;
    if (boot.window?.mode === "desktop") {
      $("notifications-toggle").hidden = true;
      $("notifications-message").textContent = "PC 알림은 아래 ‘데스크톱 알림’ 설정에서 관리할 수 있어요. 브라우저 알림 권한은 필요하지 않습니다.";
      $("native-attention-message").textContent = native.bound ? "앱 창의 작업 표시줄 강조가 연결됐어요. 다른 앱의 포커스는 바꾸지 않습니다." : "PC 알림과 앱의 알림함에서 완료·응답 대기를 확인할 수 있어요.";
      return;
    }
    const supported = typeof globalThis.Notification === "function", permission = supported ? Notification.permission : "unsupported";
    const key=JSON.stringify([supported,permission,enabled,native.bound]);
    if(key===settingsKey)return;settingsKey=key;
    $("notifications-toggle").disabled = !supported;
    $("notifications-toggle").textContent = enabled ? "브라우저 알림 끄기" : "브라우저 알림 켜기";
    $("notifications-message").textContent = !supported ? "이 환경은 브라우저 알림을 지원하지 않아요. 앱의 대기 배지로 확인할 수 있어요."
      : permission === "denied" ? "브라우저에서 알림을 차단했어요. 대기 배지는 계속 표시합니다."
      : enabled && permission === "granted" ? "새 승인·질문 대기를 업무 이름과 짧은 요청 요약으로 알려드려요."
      : "원할 때 켜 주세요. 업무 이름과 요청 요약을 표시하며 파일 내용이나 실행 명령은 넣지 않습니다.";
    $("native-attention-message").textContent = native.bound ? "이 앱 창의 작업 표시줄 강조가 연결됐어요. 다른 앱의 포커스는 바꾸지 않습니다."
      : "작업 표시줄 강조를 연결하지 못한 환경에서도 앱의 대기 배지와 선택한 브라우저 알림을 사용할 수 있어요.";
  }
  async function openTask(sessionId, pendingId) {
    if (pendingId && !items.some(item => item.id === pendingId)) return toast("이미 처리된 요청이에요.");
    try { if (await selectSession(sessionId)) { $("attention-dialog").close(); if($("desktop-dialog")?.open)globalThis.WorkspaceDesktop?.close(false); } } catch (err) { toast(err.message); }
  }
  function render() {
    const key=JSON.stringify([items,total]),changed=key!==renderedKey;renderedKey=key;
    $("attention-count").textContent = String(total); $("attention-open").hidden = total === 0;
    $("attention-open").setAttribute("aria-label", `응답이 필요한 요청 ${total}개`);
    // The legacy fallback renders only while open; the unified inbox owns normal UI.
    if($("attention-dialog").open){
      const list = $("attention-items"); list.replaceChildren(); $("attention-empty").hidden = total > 0;
      for (const item of items) {
        const button = el("button", null, "attention-item"); button.type = "button";
        button.append(el("strong", item.title || "업무"));
        if(item.summary)button.append(el("span",item.summary,"inbox-request-summary"));
        button.append(el("span", waitingLabel(item.kind)));
        button.onclick = () => openTask(item.sessionId, item.id); list.append(button);
      }
    }
    notificationSettings(); if(changed)renderSessions();
  }
  function apply(snapshot, activeAtStart) {
    if(snapshot.extensionImport)void globalThis.WorkspaceOpenExtension?.(snapshot.extensionImport);
    const stale=new Map();
    if(Array.isArray(snapshot.sessions)){
      const states=new Map(snapshot.sessions.filter(row=>row&&typeof row.id==="string").map(row=>[row.id,row]));let changed=false;
      // The event stream can advance before this response arrives, even if
      // the user has since switched tasks. Never advance the stream cursor
      // from an attention poll: its rows do not contain transcript events.
      for(const local of [...sessions,activeAtStart,active]){
        const next=states.get(local?.id);
        if(Number.isSafeInteger(next?.seq)&&Number.isSafeInteger(local.seq)&&next.seq<local.seq&&
           local.seq>=(stale.get(local.id)?.seq??0))stale.set(local.id,local);
      }
      for(const row of sessions){
        const next=states.get(row.id);
        if(!next)continue;
        if(!stale.has(row.id)&&typeof next.state==="string"&&row.state!==next.state){row.state=next.state;changed=true;}
        if(typeof next.lastActivityAt==="number"&&Number.isFinite(next.lastActivityAt)&&next.lastActivityAt>0&&
          (!Number.isFinite(row.lastActivityAt)||next.lastActivityAt>row.lastActivityAt)){row.lastActivityAt=next.lastActivityAt;changed=true;}
        if(applySessionTitle(next,row))changed=true;
        if(globalThis.WorkspaceBackgroundTasks?.applySession(next,{render:false}))changed=true;
        if(globalThis.WorkspaceResultReceipts?.apply(row.id,next.resultReceipt,{render:false,row}))changed=true;
      }
      if(changed)renderSessions();
    }
    setWindowTitle(snapshot.windowTitle);
    native = snapshot.native && typeof snapshot.native === "object" ? snapshot.native : {};
    const unique = new Set();
    let incoming=Array.isArray(snapshot.items)?snapshot.items:[];
    if(stale.size){
      // Keep already confirmed waits that still have a matching local state.
      // A stale poll must neither resurrect closed requests nor announce them.
      const retained=items.filter(item=>{
        const local=stale.get(item.sessionId);
        return local&&(item.kind==="choice"?!!local.choice:["approval","question"].includes(local.state));
      });
      incoming=incoming.filter(item=>!stale.has(item?.sessionId)).concat(retained);
    }
    items = incoming.filter(item => {
      if (!item || typeof item.id !== "string" || typeof item.sessionId !== "string" || unique.has(item.id)) return false;
      unique.add(item.id); return true;
    });
    total = !stale.size && Number.isInteger(snapshot.total) && snapshot.total >= items.length ? snapshot.total : items.length;
    globalThis.WorkspaceDesktop?.apply(snapshot.desktop,{...snapshot,items,total});
    if(!globalThis.WorkspaceUpgrade?.isLocked())globalThis.WorkspaceDesktop?.follow(snapshot.navigation);
    for (const [id, notice] of notifications) if (!unique.has(id)) { notice.close(); notifications.delete(id); }
    let seenChanged=false;
    for (const item of items) {
      if (seen.has(item.id)) continue;
      seen.add(item.id);seenChanged=true;
      if ((snapshot.desktop?.nativeAvailable && snapshot.desktop?.preferences?.enabled && snapshot.desktop?.preferences?.attention) || !enabled || typeof globalThis.Notification !== "function" || Notification.permission !== "granted" || (visible() && active?.id === item.sessionId)) continue;
      try {
        const body=`${item.title || "업무"} · ${waitingLabel(item.kind)}${item.summary?`\n${item.summary}`:""}`;
        const notice = new Notification("AX Workspace · 응답이 필요해요", {body, tag:item.id});
        notifications.set(item.id, notice);
        notice.onclick = () => { if (items.some(row => row.id === item.id)) { globalThis.focus?.(); openTask(item.sessionId, item.id); } notice.close(); };
      } catch (_) { /* The badge remains available when browser delivery fails. */ }
    }
    if (seen.size > 300) { seen = new Set([...seen].slice(-300));seenChanged=true; }
    if(seenChanged)storeSeen(); render();
    void globalThis.WorkspaceUpgrade?.observe(snapshot.upgrade,snapshot);
  }
  async function bindIfFocused() {
    if (!running || appClosed || !windowTitle || !native.supported || native.bound || !visible() || binding || Date.now() - lastBind < 10000) return;
    binding = true; lastBind = Date.now(); const ticket = generation;
    try { const response = await api("/api/attention/bind", {}); if (running && ticket === generation) { native = response.native || response; notificationSettings(); } }
    catch (_) { /* A foreground race must not disable the read-only badge. */ }
    finally { binding = false; }
  }
  async function refresh() {
    if (!running || appClosed || readInFlight) return;
    clearTimeout(timer); const ticket = generation, request = {}; readInFlight = request; controller = new AbortController();
    try {
      const activeAtStart=active;
      const snapshot = await api("/api/attention", undefined, controller.signal);
      if (!running || ticket !== generation || appClosed) return;
      apply(snapshot,activeAtStart); await bindIfFocused(); await globalThis.WorkspaceDesktop?.presence();
    } catch (err) {
      if (err.name !== "AbortError" && running && ticket === generation) { settingsKey=""; if($("native-attention-message"))$("native-attention-message").textContent = "대기 알림 연결을 다시 확인하고 있어요. 업무 요청을 다시 보내지는 않습니다."; }
    } finally { if (readInFlight === request) readInFlight = null; if (running && ticket === generation && !appClosed) timer = setTimeout(refresh, 2000); }
  }
  function stop() {
    running = false; generation++; clearTimeout(timer); controller?.abort(); readInFlight = null;
    for (const notice of notifications.values()) notice.close(); notifications.clear();
  }
  function start() {
    if (running || appClosed) return;
    running = true; generation++;
    try { enabled = sessionStorage.getItem(preferenceKey) === "yes"; } catch (_) {}
    if (boot.window?.mode === "desktop") enabled = false;
    notificationSettings(); refresh();
  }
  $("attention-open").onclick = () => { if(globalThis.WorkspaceDesktop?.open)return WorkspaceDesktop.open("attention"); showDialog("attention-dialog");render(); };
  $("attention-close").onclick = () => $("attention-dialog").close();
  if($("notifications-toggle"))$("notifications-toggle").onclick = async () => {
    if (typeof globalThis.Notification !== "function") return;
    if (enabled) { enabled = false; for (const notice of notifications.values()) notice.close(); notifications.clear(); }
    else {
      try { const permission = Notification.permission === "default" ? await Notification.requestPermission() : Notification.permission; enabled = permission === "granted"; }
      catch (_) { enabled = false; }
    }
    try { sessionStorage.setItem(preferenceKey, enabled ? "yes" : "no"); } catch (_) {}
    notificationSettings();
  };
  globalThis.addEventListener?.("focus", bindIfFocused);
  document.addEventListener("visibilitychange", () => { if (visible()) bindIfFocused(); });
  globalThis.addEventListener?.("pagehide", stop);
  if (boot.sessions) start();
  return {start, stop, refresh, countFor:id => items.filter(item => item.sessionId === id).length};
})();
