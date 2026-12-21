"use strict";

// One shared surface, one pending timer, and no listener per message or row.
globalThis.WorkspaceSessionTooltip = (() => {
  const metadata = new WeakMap();
  const tip = el("div", null, "workspace-session-tooltip");
  tip.id = "session-tooltip";
  tip.setAttribute("role", "tooltip");
  tip.hidden = true;
  document.body.append(tip);

  let owner = null, kind = null, timer = null, dismissed = null;
  let nativeOwner = null, nativeTitle = "";
  const field = (value, limit) => typeof value === "string" ? value.slice(0, limit) : "";
  const closeSelector = 'dialog button[aria-label$="닫기"]';
  const selector = closeSelector + ', ' + '#sessions .session-title-button[data-session-tooltip], #conversation .answer-bookmark, #conversation .answer-branch-action, [data-chart-hint], [title]:not(iframe,option)';
  const target = event => event.target?.closest?.(selector);

  function described(button, enabled) {
    if (!button) return;
    const ids = new Set((button.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean));
    enabled ? ids.add(tip.id) : ids.delete(tip.id);
    if (ids.size) button.setAttribute("aria-describedby", [...ids].join(" "));
    else button.removeAttribute("aria-describedby");
  }

  // Existing controls also read and update title. Only suppress the browser's
  // bubble while the pointer is over that control, even after Escape or click.
  const changes = typeof MutationObserver === "function" ? new MutationObserver(() => {
    const button = nativeOwner;
    if (!button) return;
    const previous = nativeTitle;
    nativeTitle = button.getAttribute("title") || "";
    if (!nativeTitle) {
      if (owner === button) hide();
      suppressNative(null);
      return;
    }
    button.setAttribute("title", ""); // Also block inheritance from a parent.
    changes.takeRecords();
    if (owner === button && !tip.hidden && previous !== nativeTitle) show(button, kind);
  }) : null;

  function suppressNative(button) {
    if (button === nativeOwner) return;
    if (nativeOwner) {
      const pending = changes?.takeRecords().length;
      changes?.disconnect();
      if (!pending && nativeTitle && nativeOwner.getAttribute("title") === "")
        nativeOwner.setAttribute("title", nativeTitle);
      nativeOwner = null;
    }
    nativeTitle = button?.getAttribute("title") || "";
    if (!nativeTitle) return;
    nativeOwner = button;
    button.setAttribute("title", "");
    changes?.observe(button, {attributes:true, attributeFilter:["title"]});
  }

  const visibility = typeof IntersectionObserver === "function" ? new IntersectionObserver(entries => {
    if (entries.some(entry => entry.target === owner && !entry.isIntersecting)) reset();
  }) : null;

  function hide() {
    if (timer !== null) clearTimeout(timer);
    timer = null;
    visibility?.disconnect();
    if (!tip.hidden) {
      described(owner, false);
      if (tip.hidePopover && tip.matches(":popover-open")) tip.hidePopover();
      tip.hidden = true;
      tip.replaceChildren();
      if (tip.parentElement && tip.parentElement !== document.body) document.body.append(tip);
    }
    owner = kind = null;
  }
  function reset() {
    dismissed = null;
    suppressNative(null);
    hide();
  }
  function decorate(button, item, {status="", dateLabel=""}={}) {
    const background = globalThis.WorkspaceBackgroundTasks;
    metadata.set(button, {
      title:field(item.title, 2000), icon:item.kind === "chat" ? "chat" : "folder",
      workspace:item.kind === "chat" ? "" : field(item.workspace, 4000),
      status:field(status, 300), dateLabel:field(dateLabel, 100),
      background:background?.summary(item) || "", description:background?.details(item) || ""
    });
    button.dataset.sessionTooltip = "true";
    button.removeAttribute("title");
    if (owner === button && !tip.hidden) show(button, kind);
  }
  function bookmarkHint(button) {
    if (button.getAttribute("aria-disabled") === "true") return null;
    if (button.getAttribute("aria-pressed") === "true")
      return {icon:"bookmark", title:"책갈피 해제", description:"책갈피 목록에서만 사라지고\n원래 답변은 그대로 남아요."};
    return {icon:"bookmark", title:"책갈피 추가", description:isGeneralChat()
      ? "저장한 답변은 ‘전체 보기’의\n‘책갈피’ 탭에서 다시 찾을 수 있어요."
      : "저장한 답변은 나중에 검색하거나\n다른 업무에서 참고 자료로 불러올 수 있어요."};
  }

  function controlHint(button) {
    const raw = button === nativeOwner ? nativeTitle : button.getAttribute("title");
    const text = (raw || "").trim();
    if (!text) return null;
    if (button.classList?.contains("background-overview-open") || button.classList?.contains("ax-aside-launch")) {
      const [title, description] = text.split("\n");
      return {icon:button.classList.contains("background-overview-open")?"layers":"quick-ask",title,description};
    }
    if (button.id === "mini-mode-toggle") {
      const [title, description] = text.split(" · ");
      return {icon:"simple-view", title, description};
    }
    if (button.id === "attach")
      return {icon:"attach", title:"자료 추가", description:"파일을 선택하거나 입력창에 이미지를 붙여넣으세요.", shortcut:"Ctrl+V"};
    if (button.id === "branch-open")
      return {icon:"branch", title:"업무 분기", description:text};
    const [title, ...lines] = text.split(/\r?\n/);
    return {title, description:lines.join("\n")};
  }

  function content(button, type) {
    if (type === "bookmark") return bookmarkHint(button);
    if (type === "branch") return button.getAttribute("aria-busy") === "true" ? null : {
      icon:"branch", title:"여기서 분기 (/branch)",
      description:"이 답변까지의 대화를 이어받아 같은 폴더에서\n새 업무를 시작해요. 이후 대화는 제외해요."
    };
    if (type === "control") return controlHint(button);
    if (type === "chart" || type === "close") return {title:button.getAttribute("aria-label")};
    const data = metadata.get(button);
    if (type === "background")
      return data?.background && {title:data.background, icon:"activity", description:data.description};
    return data;
  }

  function position(button) {
    const side = kind === "title" || kind === "background";
    const anchor = side ? button.closest(".session-row") || button : button;
    const rect = anchor.getBoundingClientRect(), bounds = tip.getBoundingClientRect(), margin = 12;
    let x = rect.left + (rect.width - bounds.width) / 2, y = rect.top - bounds.height - 8;
    if (side || button.getAttribute("aria-orientation") === "vertical") {
      x = rect.right + 10;
      if (x + bounds.width > innerWidth - margin) x = rect.left - bounds.width - 10;
      y = side ? rect.top : rect.top + (rect.height - bounds.height) / 2;
    } else if (y < margin) y = rect.bottom + 8;
    tip.style.left = Math.round(Math.max(margin, Math.min(x, innerWidth - bounds.width - margin))) + "px";
    tip.style.top = Math.round(Math.max(margin, Math.min(y, innerHeight - bounds.height - margin))) + "px";
  }

  function show(button, type) {
    const dialog = button.closest("dialog[open]");
    if (!button.isConnected || button === dismissed || document.hidden || appClosed ||
        (!dialog && document.querySelector("dialog[open]"))) return hide();
    const data = content(button, type);
    if (!data?.title) return hide();
    owner = button;
    kind = type;
    tip.dataset.kind = type;
    tip.dataset.compact = String(!data.icon && !data.description);
    const heading = el("div", data.title, "session-tooltip-heading");
    if (data.icon) heading.prepend(materialIcon(data.icon));
    if (data.shortcut) heading.append(el("kbd", data.shortcut, "session-tooltip-key"));
    tip.replaceChildren(heading);
    const sub = type === "title" ? data.workspace : data.description;
    if (sub) tip.append(el("div", sub, "session-tooltip-sub"));
    if (type === "title") {
      const state = [data.status, data.dateLabel].filter(Boolean).join(" · ");
      if (state) tip.append(el("div", state, "session-tooltip-meta"));
      if (data.background) tip.append(el("div", data.background, "session-tooltip-status"));
    }

    // Keep modal hints inside their accessible subtree, above the scroll clip.
    if (dialog && tip.parentElement !== dialog) dialog.append(tip);
    tip.hidden = false;
    if (dialog && tip.showPopover) {
      tip.setAttribute("popover", "manual");
      if (!tip.matches(":popover-open")) tip.showPopover();
    } else tip.removeAttribute("popover");
    described(button, true);
    position(button);
    visibility?.observe(button);
  }

  function request(button, event, delay) {
    let type = "control";
    if (metadata.has(button)) type = event.target.closest(".session-background-badge") ? "background" : "title";
    else if (button.classList.contains("answer-bookmark")) type = "bookmark";
    else if (button.classList.contains("answer-branch-action")) type = "branch";
    else if (button.dataset.chartHint !== undefined) type = "chart";
    else if (!button.getAttribute("title") && button.matches?.(closeSelector)) type = "close";
    if (button === dismissed || (owner === button && kind === type)) return;
    if (type === "control" && button !== nativeOwner && !button.getAttribute("title")) return;
    hide();
    owner = button;
    kind = type;
    timer = setTimeout(() => { timer = null; show(button, type); }, delay);
  }

  function hover(event) {
    if (event.pointerType === "touch" || event.buttons) {
      if (owner) hide();
      return;
    }
    const button = target(event);
    suppressNative(button);
    if (dismissed && dismissed !== button) dismissed = null;
    if (button) request(button, event, 350);
  }
  document.addEventListener("pointerover", hover, {capture:true, passive:true});
  document.addEventListener("pointerout", event => {
    const button = target(event);
    if (!button || button.contains(event.relatedTarget)) return;
    if (nativeOwner === button) suppressNative(null);
    if (dismissed === button) dismissed = null;
    if (owner === button) hide();
  }, {capture:true, passive:true});
  document.addEventListener("pointermove", event => {
    // Resume a hidden hint after scroll/resize without resetting a running timer.
    if (!owner || event.buttons) hover(event);
  }, {passive:true});
  document.addEventListener("pointerdown", () => { dismissed = owner; hide(); }, {capture:true, passive:true});
  document.addEventListener("focusin", event => {
    const button = target(event);
    if (button && button.matches?.(":focus-visible") !== false) request(button, event, 0);
  });
  document.addEventListener("focusout", event => {
    const button = target(event);
    if (button && dismissed === button && button !== nativeOwner) dismissed = null;
    if (button && owner === button) hide();
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && owner) { dismissed = owner; hide(); }
  }, true);
  document.addEventListener("scroll", () => {
    if (timer !== null && owner?.matches?.(":hover, :focus-visible")) return;
    hide();
  }, {capture:true, passive:true});
  document.addEventListener("close", event => {
    if (event.target.tagName === "DIALOG") reset();
  }, true);
  document.addEventListener("pointercancel", reset, {passive:true});
  document.addEventListener("visibilitychange", reset);
  globalThis.addEventListener("blur", reset);
  globalThis.addEventListener("resize", hide, {passive:true});
  globalThis.addEventListener("pagehide", reset);
  return {decorate, hide};
})();
