/* Diagnostic edition only. No application requests or business data are collected. */
(() => {
  'use strict';
  if (window.AXClickDiagnostic) return;

  const LIMIT = 1200;
  const MAX_DURATION_MS = 5 * 60 * 1000;
  const MAX_PRESSES = 24;
  const RELEASE_CHECK_MS = 1000;
  const MAX_UNRELEASED_IDS = 256;
  const INPUT_KINDS = ['pointerdown', 'pointerup', 'pointercancel', 'mousedown', 'mouseup', 'click', 'gotpointercapture', 'lostpointercapture'];
  const MAX_EARLY_EVENTS = 256;
  const MAX_TIMING_ENTRIES = 160;
  const EVENT_TIMING_THRESHOLD_MS = 16;
  const NATIVE_VERDICTS = new Set(['waiting_for_web_activity', 'raw_web_observed', 'raw_web_not_observed', 'raw_unavailable', 'web_check_unavailable', 'stopped', 'raw_disabled_by_user', 'raw_area_not_sampled_lightweight']);
  const RAW_STATUSES = new Set(['not_started', 'active', 'stopped', 'disabled_by_user', 'unavailable_prior_cleanup', 'unavailable_no_window',
    'unavailable_registration_query', 'unavailable_existing_registration', 'unavailable_registration_failed', 'unavailable_api']);
  const SAFE_TAGS = new Set(['html', 'body', 'main', 'section', 'header', 'footer', 'aside',
    'nav', 'div', 'span', 'p', 'button', 'input', 'select', 'option', 'textarea', 'a',
    'label', 'summary', 'details', 'dialog', 'form', 'fieldset', 'legend', 'svg', 'use',
    'path', 'img', 'h1', 'h2', 'h3', 'strong', 'small', 'ul', 'li', 'table', 'td', 'th']);
  const SAFE_IDS = new Set([
    'folder-dialog', 'folder-form', 'folder-mode-new', 'folder-mode-existing',
    'folder-existing-fields', 'folder-new-fields', 'trust', 'confirm-folder',
    'browse-folder', 'choose-managed', 'import-open', 'new-work', 'new-session',
    'help', 'help-dialog', 'shortcuts-dialog', 'settings', 'settings-dialog',
    'action-dialog', 'action-confirm', 'action-cancel', 'tasks-dialog',
    'attention-dialog', 'workflow-dialog', 'send', 'stop', 'prompt',
    'click-diagnostic-panel', 'click-diagnostic-test', 'click-diagnostic-start',
    'click-diagnostic-stop', 'click-diagnostic-mark', 'click-diagnostic-observed'
  ]);
  const anonymous = new WeakMap();
  let nextElement = 0;
  let events = new Array(LIMIT);
  let writeIndex = 0;
  let eventCount = 0;
  let dropped = 0;
  let sequence = 0;
  let recording = false;
  let sessionId = '';
  let hasRecording = false;
  const retiredSessions = new Set();
  let startedAt = 0;
  let stoppedAt = 0;
  let testCount = 0;
  let visualObservation = 'unknown';
  let heartbeat = null;
  let longTasks = null;
  let previousHeartbeat = 0;
  let wheelAt = -Infinity;
  let pendingChecks = 0;
  const checks = new Set();
  let generation = 0;
  let panel;
  let status;
  let testButton;
  let nativeCoverage = null;
  let nativeCoverageAt = 0;
  let nativeInitialAgeMs = null;
  let releaseObserved = 0;
  let cancelledPresses = 0;
  let releaseNotObserved = 0;
  const unreleasedIds = new Set();
  let nativeStatusNode, webStatusNode, coverageStatusNode;
  let openDialogs = [];
  let counters = freshCounters();
  let stopping = false;
  let nextPress = 0;
  let nextInput = 0;
  let startedUtcMs = 0;
  let inputTraces = new WeakMap();
  let observationMode = 'detailed';
  let earlyObserver = freshEarlyObserver();
  let observerCosts = freshObserverCosts();
  let browserCounts = null;
  let browserCountsSource = null;
  let eventTimingObserver = null;
  let eventTiming = freshEventTiming();
  const presses = new Map();
  const phaseChecks = new Set();
  let observerSupport = {pointerEvents: typeof PointerEvent === 'function', longTasks: false, longTaskObserver: 'not_started'};

  function countsByKind() { return Object.fromEntries(INPUT_KINDS.map(kind => [kind, 0])); }
  function freshEarlyObserver() {
    return {counts: countsByKind(), trustedCounts: countsByKind(), untrustedCounts: countsByKind(),
      events: [], omitted: 0, errors: 0, registeredAt: null, lastEventMs: null};
  }
  function freshObserverCosts() {
    return {early: {callbacks: 0, totalMs: 0, maximumMs: 0, errors: 0},
      phases: {callbacks: 0, totalMs: 0, maximumMs: 0, errors: 0}};
  }
  function freshEventTiming() {
    return {status: 'not_started', durationThresholdMs: EVENT_TIMING_THRESHOLD_MS,
      maxEntries: MAX_TIMING_ENTRIES, entries: [], omitted: 0, ignoredOutsideSession: 0, errors: 0};
  }
  function addObserverCost(channel, began, failed) {
    const cost = observerCosts[channel], elapsed = Math.max(0, performance.now() - began);
    cost.callbacks++; cost.totalMs += elapsed; cost.maximumMs = Math.max(cost.maximumMs, elapsed);
    if (failed) cost.errors++;
  }
  // This listener is registered when the module executes, before buildPanel and
  // before the detailed observers. It never reads the target, layout or UI.
  function observeEarly(event) {
    if (!recording || performance.now() - startedAt >= MAX_DURATION_MS) return;
    const began = performance.now(); let failed = false;
    try {
      const kind = event.type;
      earlyObserver.counts[kind]++;
      earlyObserver[event.isTrusted ? 'trustedCounts' : 'untrustedCounts'][kind]++;
      const ms = round(began - startedAt);
      earlyObserver.lastEventMs = ms;
      if (earlyObserver.events.length < MAX_EARLY_EVENTS) earlyObserver.events.push({
        kind, ms, trusted: event.isTrusted === true,
        eventTimeStampMs: Number.isFinite(event.timeStamp) ? event.timeStamp : null,
        pointerId: integer(event.pointerId, -1, 2147483647),
        button: integer(event.button, -1, 31), buttons: integer(event.buttons, 0, 65535),
        x: Number.isFinite(event.clientX) ? round(event.clientX) : null,
        y: Number.isFinite(event.clientY) ? round(event.clientY) : null});
      else earlyObserver.omitted++;
    } catch (_) { failed = true; earlyObserver.errors++; }
    finally { addObserverCost('early', began, failed); }
  }
  const earlyRegisteredAt = performance.now();
  for (const kind of INPUT_KINDS) window.addEventListener(kind, observeEarly, {capture: true, passive: true});

  function readBrowserCounts() {
    try {
      const source = performance.eventCounts;
      if (!source || typeof source.get !== 'function') return {status: 'unsupported', values: {}, source: null};
      const values = {};
      for (const kind of INPUT_KINDS) {
        const value = source.get(kind);
        values[kind] = Number.isSafeInteger(value) && value >= 0 ? value : null;
      }
      return {status: 'available', values, source};
    } catch (_) { return {status: 'unavailable', values: {}, source: null}; }
  }
  function beginBrowserCounts() {
    const sample = readBrowserCounts(); browserCountsSource = sample.source;
    browserCounts = {sessionId, status: sample.status, baseline: sample.values, latest: sample.values,
      baselinePerformanceMs: performance.now(), sampledPerformanceMs: performance.now(),
      baselineUtcMs: Date.now(), sampledUtcMs: Date.now(), invalidKinds: [], sourceChanged: false,
      sampleErrors: sample.status === 'unavailable' ? 1 : 0};
  }
  function sampleBrowserCounts() {
    if (!browserCounts || !recording) return;
    if (browserCounts.sourceChanged) { browserCounts.status = 'source_changed'; return; }
    const sample = readBrowserCounts();
    browserCounts.sampledPerformanceMs = performance.now(); browserCounts.sampledUtcMs = Date.now();
    if (sample.status !== 'available') { browserCounts.status = sample.status; if (sample.status === 'unavailable') browserCounts.sampleErrors++; return; }
    if (!browserCountsSource || sample.source !== browserCountsSource) {
      browserCounts.sourceChanged = true; browserCounts.status = 'source_changed'; return;
    }
    for (const kind of INPUT_KINDS) {
      const baseline = browserCounts.baseline[kind], previous = browserCounts.latest[kind], current = sample.values[kind];
      if (baseline !== null && (current === null || current < baseline || previous !== null && current < previous)) {
        if (!browserCounts.invalidKinds.includes(kind)) browserCounts.invalidKinds.push(kind);
      }
    }
    browserCounts.latest = sample.values;
    browserCounts.status = browserCounts.invalidKinds.length ? 'counter_reset_or_unavailable' : 'available';
  }
  function browserCountsSnapshot() {
    if (!browserCounts) return {status: 'not_started', sessionId: null, deltas: {}, supportedKinds: []};
    const valid = browserCounts.status === 'available' || browserCounts.status === 'counter_reset_or_unavailable';
    const deltas = {}, supportedKinds = [];
    for (const kind of INPUT_KINDS) {
      const baseline = browserCounts.baseline[kind], current = browserCounts.latest[kind];
      if (Number.isSafeInteger(baseline)) supportedKinds.push(kind);
      deltas[kind] = valid && !browserCounts.sourceChanged && !browserCounts.invalidKinds.includes(kind) &&
        Number.isSafeInteger(baseline) && Number.isSafeInteger(current) ? current - baseline : null;
    }
    return {...browserCounts, baseline: {...browserCounts.baseline}, latest: {...browserCounts.latest},
      invalidKinds: browserCounts.invalidKinds.slice(), deltas, supportedKinds,
      frozenAtStop: !recording, boundaryStatus: 'dispatch_or_paint_updates_may_cross_sample_boundary',
      interpretation: '브라우저 자체 집계와 관찰 리스너는 별도 경로입니다. 신뢰된 이벤트만 비교하며 개별 물리 클릭으로 짝지을 수 없습니다. 집계 반영 지연 때문에 시작 직전 입력이 포함되거나 끝 직전 입력이 아직 반영되지 않을 수 있습니다. 중지 후 표본은 고정합니다.'};
  }
  function acceptTimingEntries(entries, activeGeneration) {
    if (activeGeneration !== generation || !recording) return;
    for (const entry of entries) {
      if (!INPUT_KINDS.includes(entry.name) || !Number.isFinite(entry.startTime) || entry.startTime < startedAt) {
        eventTiming.ignoredOutsideSession++; continue;
      }
      if (eventTiming.entries.length >= MAX_TIMING_ENTRIES) { eventTiming.omitted++; continue; }
      eventTiming.entries.push({name: entry.name, startTimeMs: entry.startTime,
        eventRelativeMs: round(entry.startTime - startedAt), durationMs: Number.isFinite(entry.duration) ? entry.duration : null,
        processingStartMs: Number.isFinite(entry.processingStart) ? entry.processingStart : null,
        processingEndMs: Number.isFinite(entry.processingEnd) ? entry.processingEnd : null,
        interactionId: Number.isSafeInteger(entry.interactionId) ? entry.interactionId : null});
    }
  }
  function startEventTiming() {
    eventTiming = freshEventTiming();
    if (typeof PerformanceObserver !== 'function' || !Array.isArray(PerformanceObserver.supportedEntryTypes) ||
        !PerformanceObserver.supportedEntryTypes.includes('event')) { eventTiming.status = 'unsupported'; return; }
    const activeGeneration = generation;
    try {
      eventTimingObserver = new PerformanceObserver(list => {
        try { acceptTimingEntries(list.getEntries(), activeGeneration); }
        catch (_) { if (activeGeneration === generation && recording) eventTiming.errors++; }
      });
      eventTimingObserver.observe({type: 'event', buffered: false, durationThreshold: EVENT_TIMING_THRESHOLD_MS});
      eventTiming.status = 'active';
    } catch (_) { eventTiming.status = 'unavailable'; eventTiming.errors++; eventTimingObserver = null; }
  }
  function channelEvidence() {
    const browser = browserCountsSnapshot(), phase = countsByKind();
    phase.pointerdown = counters.windowPointerDown; phase.pointerup = counters.windowPointerUp;
    phase.mousedown = counters.windowMouseDown; phase.mouseup = counters.windowMouseUp;
    // Other phase types use unique input traces, rather than document callbacks.
    for (const kind of ['click', 'pointercancel', 'gotpointercapture', 'lostpointercapture']) phase[kind] = phaseKindCounts[kind];
    const rows = {};
    for (const kind of INPUT_KINDS) {
      const early = earlyObserver.counts[kind], trusted = earlyObserver.trustedCounts[kind], native = browser.deltas[kind];
      rows[kind] = {early, trustedEarly: trusted, phaseTrace: phase[kind], browserDelta: native ?? null,
        observation: phase[kind] !== early ? 'listener_channels_differ' : native == null ? 'browser_count_unavailable' :
          native !== trusted ? 'browser_and_listener_counts_differ' : 'counts_equal_not_paired'};
    }
    return {sessionId, rows, interpretation: '관찰 경로 간 차이입니다. 브라우저 집계의 반영 시점, 전파 차단, 기록기 오류를 구분해야 하며 입력 유실이나 같은 물리 입력의 전달을 확정하지 않습니다.'};
  }
  let phaseKindCounts = countsByKind();

  function freshCounters() {
    return {pointerDown: 0, pointerUp: 0, clicks: 0, changes: 0, keyEvents: 0,
      wheelSamples: 0, marks: 0, testHandler: 0, testFrameCallbacks: 0,
      longTasks: 0, longestTaskMs: 0, heartbeatGaps: 0, longestHeartbeatGapMs: 0,
      stateChangedAfterClick: 0, targetsRemovedAfterClick: 0,
      windowPointerDown: 0, windowPointerUp: 0, windowMouseDown: 0, windowMouseUp: 0, pointerCancel: 0, mouseDown: 0, mouseUp: 0,
      presses: 0, releaseChecksWithoutTermination: 0, pressCapacityEvictions: 0,
      phaseChecksSkipped: 0, webTestHandler: 0, hostTestHandler: 0,
      webTestFrameCallbacks: 0, hostTestFrameCallbacks: 0};
  }

  function round(value) {
    return Math.round(Number(value) || 0);
  }

  function identify(node) {
    if (!(node instanceof Element)) return {tag: 'none'};
    if (!anonymous.has(node)) anonymous.set(node, ++nextElement);
    const tag = node.tagName.toLowerCase();
    const result = {tag: SAFE_TAGS.has(tag) ? tag : 'other', element: anonymous.get(node)};
    if (SAFE_IDS.has(node.id)) result.id = node.id;
    const control = node.closest('button,input,select,textarea,a,label,summary,[role="button"]');
    if (control && control !== node) {
      if (!anonymous.has(control)) anonymous.set(control, ++nextElement);
      result.controlElement = anonymous.get(control);
      const controlTag = control.tagName.toLowerCase();
      result.controlTag = SAFE_TAGS.has(controlTag) ? controlTag : 'other';
      if (SAFE_IDS.has(control.id)) result.controlId = control.id;
    }
    if (node instanceof HTMLInputElement && ['checkbox', 'radio'].includes(node.type)) {
      result.inputType = node.type;
      result.checked = node.checked;
    }
    if ('disabled' in node) result.disabled = Boolean(node.disabled);
    if (node.closest('#click-diagnostic-panel')) result.diagnostic = true;
    return result;
  }

  function checkControl(node) {
    if (!(node instanceof Element)) return null;
    const label = node.closest('label');
    if (label && label.control) return label.control;
    return node.closest('input,button,select,textarea,[role="button"]');
  }

  function viewport() {
    return {width: innerWidth, height: innerHeight, dpr: devicePixelRatio,
      scale: window.visualViewport ? window.visualViewport.scale : 1,
      visible: document.visibilityState, focused: document.hasFocus()};
  }

  function modalState() {
    return openDialogs.filter(dialog => dialog.open).map(identify).slice(-8);
  }

  function append(kind, data) {
    if (!recording) return;
    if (!stopping && performance.now() - startedAt > MAX_DURATION_MS && kind !== 'stop') {
      stop('time_limit');
      return;
    }
    const row = Object.assign({sequence: ++sequence, ms: round(performance.now() - startedAt), kind}, data || {});
    events[writeIndex] = row;
    writeIndex = (writeIndex + 1) % LIMIT;
    if (eventCount < LIMIT) eventCount++;
    else dropped++;
    return row;
  }

  function summary() {
    sampleBrowserCounts();
    const samplePerformanceMs = performance.now(), sampleUtcMs = Date.now();
    return {format: 4, diagnosticVersion: 'click-5', ready: ready(), sessionId, hasRecording, recording, testCount,
      observationMode,
      independentObserver: {sessionId, registeredPerformanceMs: earlyRegisteredAt, registrationStage: 'module_execution_before_detailed_listeners',
        counts: {...earlyObserver.counts}, trustedCounts: {...earlyObserver.trustedCounts}, untrustedCounts: {...earlyObserver.untrustedCounts},
        events: earlyObserver.events.slice(), omitted: earlyObserver.omitted, errors: earlyObserver.errors,
        lastEventMs: earlyObserver.lastEventMs, maxEvents: MAX_EARLY_EVENTS,
        limitation: '최소 관찰기는 대상이나 화면 배치를 읽지 않습니다. 이미 등록된 앞선 window 리스너가 즉시 전파를 막으면 이 관찰기도 실행되지 않을 수 있습니다.'},
      browserEventCounts: browserCountsSnapshot(), channelEvidence: channelEvidence(),
      eventTiming: {...eventTiming, entries: eventTiming.entries.slice(),
        interpretation: '브라우저가 지원하는 시간 표본이며 전체 입력 목록이 아닙니다. 임계값보다 짧거나 아직 화면 갱신과 보고가 끝나지 않은 이벤트는 없을 수 있습니다. 대상과 입력 내용은 수집하지 않습니다.'},
      observerCosts: {early: {...observerCosts.early}, phases: {...observerCosts.phases},
        scope: '리스너 진입부터 종료까지의 관찰 비용입니다. Windows 전달 지연이나 브라우저 이벤트 생성 전 대기는 포함하지 않습니다.'},
      eventCount, dropped, elapsedMs: hasRecording ? round((recording ? performance.now() : stoppedAt) - startedAt) : 0,
      visualObservation, viewport: viewport(), counters: Object.assign({}, counters),
      limits: {maxEvents: LIMIT, maxDurationMs: MAX_DURATION_MS, maxPendingChecks: 12,
        maxTrackedPresses: MAX_PRESSES, releaseObservationAfterMs: RELEASE_CHECK_MS, maxPhaseChecks: 24, maxUnreleasedPressIds: MAX_UNRELEASED_IDS},
      pressSummary: Object.assign(pressSummary(), {unreleasedPressIds: Array.from(unreleasedIds),
        unreleasedIdsOmitted: Math.max(0, releaseNotObserved - unreleasedIds.size),
        interpretation: '해제 미관찰은 고유 누름 수입니다. 반복 점검은 중복 집계하지 않으며 추적 중인 누름이 늦게 해제되면 제외합니다. 입력 유실 횟수가 아닙니다.'}),
      nativeCoverage: nativeCoverageSnapshot(), coverageVerdict: coverageVerdict(),
      observerSupport: Object.assign({}, observerSupport),
      clock: {startedPerformanceMs: hasRecording ? startedAt : null, startedUtcMs: hasRecording ? startedUtcMs : null,
        samplePerformanceMs, sampleUtcMs, timeOriginMs: Number.isFinite(performance.timeOrigin) ? performance.timeOrigin : null,
        callbackMs: 'performance.now minus startedPerformanceMs', eventTimeStamp: 'browser event timeStamp; separate from callback time'},
      inputTracking: {trackedPresses: presses.size, pendingPhaseChecks: phaseChecks.size,
        phaseInterpretation: '최초 관찰 전 중단된 이벤트는 기록할 수 없습니다. 단계별 미관찰은 해당 단계의 콜백이 실행되지 않았다는 뜻입니다. 마우스 연결과 라벨 활성화 연결은 후보입니다.',
        interpretation: '뗌 미관찰은 누른 상태 유지, 문서 밖 종료, 전파 중단 등을 구분하지 못합니다. 입력 유실 판정이 아닙니다. 라벨과 연결 입력의 click은 한 번 누름에서 둘 다 발생할 수 있습니다.'},
      evidence: {
        input: !hasRecording ? 'not_recorded' : nextInput ? 'page_received_some_input' : 'page_input_not_observed',
        testHandler: !hasRecording ? 'not_recorded' : counters.testHandler ? 'test_callback_ran' : 'test_callback_not_observed',
        frameCallback: !hasRecording ? 'not_recorded' : counters.testFrameCallbacks ? 'frame_callback_ran' : 'frame_callback_not_observed',
        physicalDisplay: hasRecording ? visualObservation : 'not_recorded',
        interpretation: '페이지 입력과 상태, 프레임 콜백 기록입니다. 프레임 콜백만으로 실제 화면 표시나 Windows 입력 유실을 확정할 수 없습니다.'
      }};
  }

  function snapshot() {
    if (recording && performance.now() - startedAt > MAX_DURATION_MS) stop('time_limit');
    const ordered = [];
    const first = eventCount === LIMIT ? writeIndex : 0;
    for (let i = 0; i < eventCount; i++) ordered.push(events[(first + i) % LIMIT]);
    return Object.assign(summary(), {events: ordered});
  }

  function updateStatus() {
    if (!status) return;
    status.textContent = recording ? '점검 중 · ' + (observationMode === 'lightweight' ? '간단 기록' : '상세 기록') + ' · 최대 5분' : (hasRecording ? '기록 완료 · 상단에서 결과 저장' : '앱 상단에서 점검을 시작하세요');
    updateCoverageStatus();
  }

  function pressSummary() {
    return {total: counters.presses, releaseObserved, cancelled: cancelledPresses,
      releaseNotObserved, pending: Math.max(0, counters.presses - releaseObserved - cancelledPresses - releaseNotObserved)};
  }

  function nativeCoverageSnapshot() {
    const ageMs = nativeCoverage && nativeInitialAgeMs !== null ? nativeInitialAgeMs + Math.max(0, round((recording ? performance.now() : stoppedAt) - nativeCoverageAt)) : null;
    return {received: Boolean(nativeCoverage), observerReady: Boolean(nativeCoverage && nativeCoverage.rawStatus === 'active'),
      webAreaObserved: Boolean(nativeCoverage && (nativeCoverage.rawWebDown > 0 || nativeCoverage.rawWebUp > 0)),
      fresh: ageMs !== null && ageMs <= 3500, ageMs,
      sample: nativeCoverage ? Object.assign({}, nativeCoverage) : null,
      interpretation: 'Windows와 웹은 별도로 관찰합니다. 횟수가 같아도 같은 물리 입력으로 짝지어진 증거는 아닙니다. Windows 관찰이 없거나 갱신이 늦어도 웹 기록은 유지합니다.'};
  }

  function coverageVerdict() {
    if (!hasRecording) return 'not_recorded';
    if (releaseNotObserved > 0) return 'comparison_needed';
    const native = nativeCoverageSnapshot();
    if (nativeCoverage && nativeCoverage.rawStatus === 'disabled_by_user') return 'web_only_selected';
    if (nativeCoverage && nativeCoverage.rawAreaSampled === false && native.observerReady) {
      return native.fresh && (nativeCoverage.rawTotalDown > 0 || nativeCoverage.rawTotalUp > 0) && nextInput ?
        'both_observed_without_area' : 'raw_area_not_sampled';
    }
    if (native.webAreaObserved && !nextInput) return 'comparison_needed';
    if (native.fresh && native.observerReady && native.webAreaObserved && nextInput) return 'both_observed';
    return 'insufficient_coverage';
  }

  // A one-second host check must not serialize the event ring or create work.
  function coverage() {
    if (recording && performance.now() - startedAt >= MAX_DURATION_MS) stop('time_limit');
    return {diagnosticVersion: 'click-5', ready: ready(), recording, hasRecording, sessionId, observationMode,
      pointerDown: counters.windowPointerDown, pointerUp: counters.windowPointerUp,
      mouseDown: counters.windowMouseDown, mouseUp: counters.windowMouseUp, clicks: counters.clicks,
      testHandlerCount: counters.testHandler, testFrameCount: counters.testFrameCallbacks,
      webTestHandler: counters.webTestHandler, hostTestHandler: counters.hostTestHandler,
      dropped, pressSummary: pressSummary(), verdict: coverageVerdict(), sampleUtcMs: Date.now()};
  }

  function setNativeCoverage(value) {
    if (!recording || !value || typeof value !== 'object' || value.sessionId !== sessionId) return false;
    const next = {sessionId, verdict: NATIVE_VERDICTS.has(value.verdict) ? value.verdict : 'web_check_unavailable',
      rawStatus: RAW_STATUSES.has(value.rawStatus) ? value.rawStatus : 'unknown'};
    for (const key of ['rawWebDown', 'rawWebUp', 'rawToolbarDown', 'rawToolbarUp', 'rawReceived', 'rawReadFailures', 'rawTotalDown', 'rawTotalUp']) {
      next[key] = integer(value[key], 0, 1000000000);
    }
    next.rawAreaSampled = typeof value.rawAreaSampled === 'boolean' ? value.rawAreaSampled : null;
    next.sampledAtUtcMs = integer(value.sampledAtUtcMs, 0, 1000000000000000);
    // Reject reordered updates. Do not turn a stale native status into a new session.
    if (nativeCoverage && next.sampledAtUtcMs !== null && nativeCoverage.sampledAtUtcMs !== null && next.sampledAtUtcMs < nativeCoverage.sampledAtUtcMs) return false;
    nativeCoverage = next;
    nativeCoverageAt = performance.now();
    const receiptUtc = Date.now();
    nativeInitialAgeMs = next.sampledAtUtcMs !== null && next.sampledAtUtcMs <= receiptUtc + 1000 ? Math.max(0, receiptUtc - next.sampledAtUtcMs) : null;
    updateCoverageStatus();
    return true;
  }

  function updateCoverageStatus() {
    if (!nativeStatusNode || !webStatusNode || !coverageStatusNode) return;
    const native = nativeCoverageSnapshot(), verdict = coverageVerdict();
    const disabled = nativeCoverage && nativeCoverage.rawStatus === 'disabled_by_user';
    const unclassified = nativeCoverage && nativeCoverage.rawAreaSampled === false && !disabled;
    const nativeText = !native.received ? '확인 전' : disabled ? '비교를 위해 끔' : !native.fresh ? '갱신 대기' :
      unclassified ? '영역 구분 생략' : native.webAreaObserved ? '관찰됨' : native.observerReady ? '아직 미관찰' : '관찰 준비 안 됨';
    const down = nativeCoverage && nativeCoverage[unclassified ? 'rawTotalDown' : 'rawWebDown'];
    const up = nativeCoverage && nativeCoverage[unclassified ? 'rawTotalUp' : 'rawWebUp'];
    const nativeCounts = native.received && !disabled ? ' (누름 ' + (down === null ? '—' : down) + ' / 뗌 ' + (up === null ? '—' : up) + ')' : '';
    const webText = !hasRecording ? '확인 전' : '누름 ' + counters.windowPointerDown + ' / 뗌 ' + counters.windowPointerUp;
    const verdictText = verdict === 'comparison_needed' ? '입력 비교 필요 — 기록은 계속 보관합니다' :
      verdict === 'web_only_selected' ? 'Windows 관찰을 끈 비교 — 웹 기록은 계속 보관합니다' :
      verdict === 'both_observed_without_area' || verdict === 'raw_area_not_sampled' ? '간단 기록 — Windows 입력 위치를 구분하지 않습니다' :
      verdict === 'both_observed' ? 'Windows와 웹에서 각각 관찰됨 — 같은 입력인지는 별도 비교' :
      verdict === 'not_recorded' ? '점검 시작 후 업무 버튼과 웹 테스트 버튼을 눌러주세요' : '관찰자료 부족 — 웹 기록은 계속 보관합니다';
    for (const [node, text] of [[nativeStatusNode, (disabled || unclassified ? 'Windows 입력: ' : 'Windows 웹영역: ') + nativeText + nativeCounts], [webStatusNode, '웹 입력: ' + webText], [coverageStatusNode, verdictText]]) {
      if (node.textContent !== text) node.textContent = text;
    }
    coverageStatusNode.dataset.state = verdict;
  }

  function noteMissingRelease(press) {
    if (press.missingCounted || press.terminalCounted) return;
    press.missingCounted = true; releaseNotObserved++;
    unreleasedIds.add(press.id);
    if (unreleasedIds.size > MAX_UNRELEASED_IDS) unreleasedIds.delete(unreleasedIds.values().next().value);
  }

  function noteTermination(press, cancelled) {
    if (press.terminalCounted) return;
    press.terminalCounted = true;
    if (press.missingCounted) { press.missingCounted = false; releaseNotObserved--; unreleasedIds.delete(press.id); }
    if (cancelled) cancelledPresses++; else releaseObserved++;
  }

  function ready() {
    return Boolean(panel && panel.isConnected && testButton && testButton.isConnected && panel.contains(testButton));
  }

  function captureActive() {
    if (!recording) return false;
    if (performance.now() - startedAt >= MAX_DURATION_MS) {
      stop('time_limit');
      return false;
    }
    return true;
  }

  function start(requestedSessionId, deadlineUtcMs, options) {
    if (requestedSessionId !== undefined && (typeof requestedSessionId !== 'string' || !/^[A-Za-z0-9_-]{1,128}$/.test(requestedSessionId))) {
      return Object.assign(summary(), {startError: 'invalid_session'});
    }
    if (deadlineUtcMs !== undefined && (typeof deadlineUtcMs !== 'number' || !Number.isFinite(deadlineUtcMs))) {
      return Object.assign(summary(), {startError: 'invalid_deadline'});
    }
    if (deadlineUtcMs !== undefined && Date.now() >= deadlineUtcMs) {
      return Object.assign(summary(), {startError: 'expired'});
    }
    if (options !== undefined && (!options || typeof options !== 'object' || Array.isArray(options) ||
        options.observationMode !== undefined && !['detailed', 'lightweight'].includes(options.observationMode))) {
      return Object.assign(summary(), {startError: 'invalid_options'});
    }
    if (!ready()) return Object.assign(summary(), {startError: 'not_ready'});
    // Native retries must not erase clicks or reopen a session already stopped.
    if (requestedSessionId !== undefined && requestedSessionId === sessionId && hasRecording) return summary();
    if (requestedSessionId !== undefined && retiredSessions.has(requestedSessionId)) return Object.assign(summary(), {startError: 'stale_session'});
    stop('restart');
    if (sessionId) {
      retiredSessions.add(sessionId);
      if (retiredSessions.size > 16) retiredSessions.delete(retiredSessions.values().next().value);
    }
    generation++;
    sessionId = requestedSessionId === undefined ? 'legacy-' + generation + '-' + Date.now().toString(36) : requestedSessionId;
    events = new Array(LIMIT);
    writeIndex = eventCount = dropped = sequence = 0;
    counters = freshCounters();
    observationMode = options && options.observationMode === 'lightweight' ? 'lightweight' : 'detailed';
    earlyObserver = freshEarlyObserver(); observerCosts = freshObserverCosts(); phaseKindCounts = countsByKind();
    releaseObserved = cancelledPresses = releaseNotObserved = 0;
    unreleasedIds.clear(); nativeCoverage = null; nativeCoverageAt = 0; nativeInitialAgeMs = null;
    nextPress = nextInput = 0;
    inputTraces = new WeakMap();
    testCount = 0;
    visualObservation = 'unknown';
    panel.querySelector('#click-diagnostic-observed').value = 'unknown';
    testButton.textContent = '웹 테스트 · 0';
    testButton.dataset.alternate = 'false';
    startedAt = previousHeartbeat = performance.now();
    startedUtcMs = Date.now();
    stoppedAt = 0;
    wheelAt = -Infinity;
    hasRecording = true;
    beginBrowserCounts();
    recording = true;
    startEventTiming();
    append('start', {viewport: viewport(), modals: modalState(), observationMode});
    const activeGeneration = generation;
    heartbeat = window.setInterval(() => {
      if (activeGeneration !== generation || !captureActive()) return;
      const now = performance.now();
      const gap = round(now - previousHeartbeat);
      previousHeartbeat = now;
      counters.longestHeartbeatGapMs = Math.max(counters.longestHeartbeatGapMs, gap);
      if (gap > 1600) counters.heartbeatGaps++;
      append('heartbeat', {gapMs: gap, visible: document.visibilityState, focused: document.hasFocus()});
      updateCoverageStatus();
    }, 1000);
    observerSupport = {pointerEvents: typeof PointerEvent === 'function',
      longTasks: typeof PerformanceObserver === 'function' && Array.isArray(PerformanceObserver.supportedEntryTypes) && PerformanceObserver.supportedEntryTypes.includes('longtask'),
      longTaskObserver: 'unsupported'};
    if (observerSupport.longTasks) {
      try {
      longTasks = new PerformanceObserver(list => {
        if (activeGeneration !== generation || !captureActive()) return;
        for (const entry of list.getEntries()) {
          counters.longTasks++;
          counters.longestTaskMs = Math.max(counters.longestTaskMs, round(entry.duration));
          append('longtask', {durationMs: round(entry.duration)});
        }
      });
      longTasks.observe({entryTypes: ['longtask']});
      observerSupport.longTaskObserver = 'active';
      } catch (_) { longTasks = null; observerSupport.longTaskObserver = 'unavailable'; }
    }
    updateStatus();
    return summary();
  }

  function stop(reason, requestedSessionId) {
    // A delayed cancellation for an older native attempt cannot stop a new one.
    if (requestedSessionId !== undefined && requestedSessionId !== sessionId) return summary();
    if (recording) {
      stopping = true;
      sampleBrowserCounts();
      if (eventTimingObserver) {
        try { acceptTimingEntries(eventTimingObserver.takeRecords(), generation); }
        catch (_) { eventTiming.errors++; }
      }
      for (const press of presses.values()) finishPress(press, 'capture_ended');
      presses.clear();
      for (const check of phaseChecks) clearTimeout(check);
      phaseChecks.clear();
      append('stop', {reason: ['time_limit', 'restart'].includes(reason) ? reason : 'user'});
      stoppedAt = performance.now();
      recording = false;
      stopping = false;
    }
    if (heartbeat !== null) clearInterval(heartbeat);
    heartbeat = null;
    if (longTasks) longTasks.disconnect();
    longTasks = null;
    if (eventTimingObserver) {
      try { eventTimingObserver.disconnect(); } catch (_) { eventTiming.errors++; }
    }
    eventTimingObserver = null;
    if (eventTiming.status === 'active') eventTiming.status = 'stopped';
    if (observerSupport.longTaskObserver === 'active') observerSupport.longTaskObserver = 'stopped';
    for (const check of checks) {
      cancelAnimationFrame(check.frame);
      clearTimeout(check.timer);
      clearTimeout(check.dispatchTimer);
    }
    checks.clear();
    pendingChecks = 0;
    updateStatus();
    return summary();
  }

  function mark() {
    if (captureActive()) counters.marks++;
    append('user_mark', {viewport: viewport(), modals: modalState()});
    if (status) status.textContent = recording ? '문제 시점을 표시했어요 · 테스트 버튼도 눌러보세요' : '점검 시작 후 문제 시점을 표시하세요';
    return summary();
  }

  function test(source) {
    if (!testButton || !captureActive()) {
      if (status && !hasRecording) status.textContent = '앱 상단에서 점검을 시작한 뒤 테스트 버튼을 눌러주세요';
      return summary();
    }
    const activeGeneration = generation;
    const began = performance.now();
    testCount++;
    const expectedCount = testCount;
    const testSource = source === 'web_button' ? 'web_button' : 'host_script';
    if (recording) counters.testHandler++;
    counters[testSource === 'web_button' ? 'webTestHandler' : 'hostTestHandler']++;
    testButton.textContent = '웹 테스트 · ' + testCount;
    testButton.dataset.alternate = String(testCount % 2 === 1);
    append('test_handler', {testCount, source: testSource});
    // A browser frame callback proves scheduling, not physical display/compositing.
    if (pendingChecks >= 12) return summary();
    const check = {frame: 0, timer: 0, dispatchTimer: 0};
    checks.add(check);
    pendingChecks++;
    const completeCheck = () => {
      if (!checks.delete(check)) return;
      pendingChecks--;
      clearTimeout(check.timer);
      cancelAnimationFrame(check.frame);
    };
    check.frame = requestAnimationFrame(() => {
      completeCheck();
      if (activeGeneration !== generation || !captureActive()) return;
      counters.testFrameCallbacks++;
      counters[testSource === 'web_button' ? 'webTestFrameCallbacks' : 'hostTestFrameCallbacks']++;
      append('test_frame_callback', {testCount: expectedCount, source: testSource, afterMs: round(performance.now() - began)});
    });
    check.timer = setTimeout(() => {
      completeCheck();
      if (activeGeneration === generation && captureActive()) append('test_frame_wait_limit', {afterMs: round(performance.now() - began)});
    }, 800);
    return summary();
  }

  function followClick(event, control, atSequence) {
    if (pendingChecks >= 12) {
      append('followup_skipped', {because: 'pending_limit', clickSequence: atSequence});
      return;
    }
    const clickGeneration = generation;
    const before = identify(control);
    const began = performance.now();
    const check = {frame: 0, timer: 0, dispatchTimer: 0};
    checks.add(check);
    pendingChecks++;
    const completeOnce = () => {
      if (!checks.delete(check)) return;
      pendingChecks--;
      cancelAnimationFrame(check.frame);
    };
    // A new task runs after propagation/default handling. Microtasks scheduled
    // inside a capture listener may run before later listeners in Chromium.
    check.dispatchTimer = setTimeout(() => {
      if (clickGeneration !== generation || !captureActive()) return;
      append('click_dispatch_end', {clickSequence: atSequence, prevented: event.defaultPrevented,
        control: identify(control), connected: Boolean(control && control.isConnected)});
    }, 0);
    check.frame = requestAnimationFrame(() => {
      if (clickGeneration === generation && captureActive()) {
        append('click_frame_callback', {clickSequence: atSequence, afterMs: round(performance.now() - began), control: identify(control), connected: Boolean(control && control.isConnected)});
      }
    });
    check.timer = setTimeout(() => {
      completeOnce();
      if (clickGeneration !== generation || !captureActive()) return;
      const after = identify(control);
      if (before.checked !== undefined && after.checked !== before.checked) counters.stateChangedAfterClick++;
      if (control && !control.isConnected) counters.targetsRemovedAfterClick++;
      const hit = document.elementFromPoint(event.clientX, event.clientY);
      append('click_settled', {clickSequence: atSequence, afterMs: round(performance.now() - began),
        control: after, connected: Boolean(control && control.isConnected),
        hit: identify(hit), modals: modalState()});
    }, 180);
  }

  function integer(value, minimum, maximum) {
    return Number.isInteger(value) && value >= minimum && value <= maximum ? value : null;
  }

  function geometry(node) {
    if (!(node instanceof Element) || !node.isConnected) return null;
    const box = node.getBoundingClientRect();
    const result = {};
    for (const key of ['x', 'y', 'width', 'height']) {
      const value = box[key];
      result[key] = Number.isFinite(value) && Math.abs(value) <= 1000000 ? round(value) : null;
    }
    return result;
  }

  function pressState(press) {
    if (observationMode === 'lightweight') return {omitted: 'lightweight_observation'};
    return {target: identify(press.target), control: identify(press.control),
      targetConnected: Boolean(press.target && press.target.isConnected),
      controlConnected: Boolean(press.control && press.control.isConnected),
      targetRect: geometry(press.target), controlRect: geometry(press.control),
      hit: identify(document.elementFromPoint(press.x, press.y))};
  }

  function finishPress(press, reason) {
    clearTimeout(press.timer);
    press.timer = 0;
    const termination = press.release === 'pointercancel' ? 'pointer_cancel_observed' :
      press.release === 'pointerup' ? 'pointer_release_observed' :
      press.kind === 'mouse' && press.mouseUp ? 'mouse_release_observed' : 'release_not_observed';
    if (termination === 'release_not_observed') { counters.releaseChecksWithoutTermination++; noteMissingRelease(press); }
    append('press_checkpoint', {pressId: press.id, pointerId: press.pointerId, reason,
      observation: termination, ageMs: round(performance.now() - press.began),
      pointerUpObserved: press.release === 'pointerup', pointerCancelObserved: press.release === 'pointercancel',
      mouseDownObserved: press.mouseDown, mouseUpObserved: press.mouseUp,
      clickCount: press.clicks, labelActivationCandidates: press.labelClicks,
      boundary: Object.assign({}, press.boundary), before: press.before, after: pressState(press)});
    if (observationMode !== 'lightweight') updateCoverageStatus();
  }

  function settlePress(press) {
    clearTimeout(press.timer);
    const expectedGeneration = generation;
    press.timer = setTimeout(() => {
      if (expectedGeneration !== generation || !captureActive()) return;
      finishPress(press, 'after_termination');
      if (presses.get(press.key) === press) presses.delete(press.key);
    }, 350);
  }

  function beginPress(event, target, control, key, kind) {
    const previous = presses.get(key);
    if (previous) { finishPress(previous, 'next_press'); presses.delete(key); }
    if (presses.size >= MAX_PRESSES) {
      const oldest = presses.values().next().value;
      finishPress(oldest, 'tracking_capacity'); presses.delete(oldest.key);
      counters.pressCapacityEvictions++;
    }
    const press = {id: ++nextPress, key, kind, pointerId: integer(event.pointerId, -1, 2147483647),
      pointerType: ['mouse', 'touch', 'pen'].includes(event.pointerType) ? event.pointerType : kind === 'mouse' ? 'mouse' : 'unknown',
      button: integer(event.button, -1, 31), target, control, began: performance.now(),
      x: round(event.clientX), y: round(event.clientY), release: null, mouseDown: kind === 'mouse', mouseUp: false,
      clicks: 0, labelClicks: 0, lastClick: 0, labelClicked: false, missingCounted: false, terminalCounted: false,
      timer: 0, boundary: {leftDocument:false, blurred:false, lostCapture:false}};
    press.before = pressState(press);
    presses.set(key, press); counters.presses++;
    const expectedGeneration = generation;
    press.timer = setTimeout(() => {
      if (expectedGeneration === generation && captureActive() && presses.get(key) === press) finishPress(press, 'observation_deadline');
      // A long hold remains tracked. A later release is still recorded normally.
    }, RELEASE_CHECK_MS);
    return press;
  }

  function compatibleMouse(event, down) {
    const candidates = Array.from(presses.values()).reverse();
    return candidates.find(press => press.pointerType === 'mouse' && press.button === event.button &&
      (!down || !press.release && !press.mouseDown && performance.now() - press.began < 200 &&
        Math.hypot(event.clientX - press.x, event.clientY - press.y) <= 8)) || null;
  }

  function trackInput(event, target, control) {
    const pointerId = integer(event.pointerId, -1, 2147483647);
    const key = pointerId === null ? null : 'pointer:' + pointerId;
    let press = key === null ? null : presses.get(key);
    let association = 'pointer_id';
    if (event.type === 'pointerdown') {
      counters.windowPointerDown++;
      if (key !== null) press = beginPress(event, target, control, key, 'pointer');
    } else if (event.type === 'mousedown') {
      counters.windowMouseDown++;
      press = compatibleMouse(event, true);
      if (!press) press = beginPress(event, target, control, 'mouse:' + event.button, 'mouse');
      press.mouseDown = true; association = 'compatible_mouse_candidate';
    } else if (event.type === 'mouseup') {
      counters.windowMouseUp++;
      press = compatibleMouse(event, false); association = 'compatible_mouse_candidate';
      if (press) { press.mouseUp = true; if (press.kind === 'mouse') noteTermination(press, false); settlePress(press); }
    } else if (event.type === 'pointerup' || event.type === 'pointercancel') {
      if (event.type === 'pointerup') counters.windowPointerUp++;
      if (press) { if (!press.release) press.release = event.type; noteTermination(press, event.type === 'pointercancel'); settlePress(press); }
    } else if (event.type === 'click') {
      // Label activation can emit a second click on the associated input without
      // another physical press, sometimes with pointerId=-1. Do not count it as
      // a new press or label it a duplicate hardware input.
      const labelPress = Array.from(presses.values()).reverse().find(item => item.labelClicked &&
        target === item.control && performance.now() - item.lastClick <= 80);
      if (labelPress) { press = labelPress; association = 'label_control_activation_candidate'; press.labelClicks++; }
      else if (!press) {
        press = Array.from(presses.values()).reverse().find(item => item.control === control && item.release &&
          performance.now() - item.began < 2000 && event.detail > 0) || null;
        association = 'released_control_candidate';
      }
      if (press) {
        press.clicks++; press.lastClick = performance.now();
        press.labelClicked = Boolean(target && target.closest('label') && target !== control);
      }
    } else if (event.type === 'lostpointercapture' && press) press.boundary.lostCapture = true;
    if (press && !['gotpointercapture', 'lostpointercapture'].includes(event.type)) {
      press.x = round(event.clientX); press.y = round(event.clientY);
    }
    return {pressId: press ? press.id : null, association: press ? association : 'unpaired'};
  }

  function eventTrace(event) {
    let trace = inputTraces.get(event);
    if (trace) return trace;
    const light = observationMode === 'lightweight';
    const target = !light && event.target instanceof Element ? event.target : null;
    const control = light ? null : checkControl(target), now = performance.now();
    const stamp = Number.isFinite(event.timeStamp) && event.timeStamp >= 0 ? event.timeStamp : null;
    const sameClock = stamp !== null && stamp <= now + 1 && now - stamp <= MAX_DURATION_MS;
    const linked = trackInput(event, target, control);
    const phases = {windowCapture:null, documentCapture:null, documentBubble:null, windowBubble:null};
    const row = append(event.type, {...linked, inputEventId: ++nextInput, phases,
      eventTimeStampMs: stamp, eventRelativeMs: sameClock ? round(stamp - startedAt) : null,
      callbackDelayMs: sameClock ? round(now - stamp) : null,
      eventClock: sameClock ? 'performance_time_origin' : 'unconfirmed',
      target: light ? null : identify(target), control: light ? null : identify(control),
      hit: light ? null : identify(document.elementFromPoint(event.clientX, event.clientY)),
      observationMode,
      x: round(event.clientX), y: round(event.clientY), button: integer(event.button, -1, 31),
      buttons: integer(event.buttons, 0, 65535), pointerId: integer(event.pointerId, -1, 2147483647),
      isPrimary: typeof event.isPrimary === 'boolean' ? event.isPrimary : null,
      pointerType: ['mouse', 'touch', 'pen'].includes(event.pointerType) ? event.pointerType : 'unknown',
      trusted: event.isTrusted, focused: light ? null : document.hasFocus(), preventedAtCapture: event.defaultPrevented,
      phaseObservation: 'pending', modals: light ? null : modalState()});
    phaseKindCounts[event.type]++;
    trace = {row, control, generation}; inputTraces.set(event, trace);
    if (!row) return trace;
    if (phaseChecks.size < 24) {
      const expectedGeneration = generation;
      const timer = setTimeout(() => {
        phaseChecks.delete(timer);
        if (expectedGeneration !== generation || !captureActive()) return;
        row.preventedAtDispatchEnd = event.defaultPrevented;
        row.phaseObservation = phases.windowBubble !== null ? 'window_bubble_observed' :
          phases.documentCapture === null ? 'document_capture_not_observed' :
          phases.documentBubble === null ? 'document_bubble_not_observed' : 'window_bubble_not_observed';
      }, 0);
      phaseChecks.add(timer);
    } else { counters.phaseChecksSkipped++; row.phaseObservation = 'settle_limit'; }
    return trace;
  }

  function inputPhase(event, phase) {
    if (!captureActive()) return;
    const trace = eventTrace(event);
    if (trace.generation !== generation || !trace.row) return;
    trace.row.phases[phase] = round(performance.now() - startedAt);
    if (phase !== 'documentCapture') return;
    const name = {pointerdown:'pointerDown', pointerup:'pointerUp', pointercancel:'pointerCancel',
      mousedown:'mouseDown', mouseup:'mouseUp', click:'clicks'}[event.type];
    if (name) counters[name]++;
    if (event.type === 'click' && observationMode !== 'lightweight') followClick(event, trace.control, trace.row.sequence);
  }

  function observePhase(event, phase) {
    if (!recording) return;
    const began = performance.now(); let failed = false;
    try { inputPhase(event, phase); }
    catch (_) {
      failed = true;
      // Do not repeat a failed trace's press mutation at every later phase.
      if (!inputTraces.has(event)) inputTraces.set(event, {row: null, generation});
    }
    finally { addObserverCost('phases', began, failed); }
  }

  function boundaryEvent(kind, event) {
    if (!captureActive()) return;
    if (kind === 'document_leave' && event.relatedTarget !== null) return;
    for (const press of presses.values()) {
      if (kind === 'document_leave') press.boundary.leftDocument = true;
      if (kind === 'window_blur') press.boundary.blurred = true;
    }
    append(kind, {pointerId: integer(event.pointerId, -1, 2147483647), buttons: integer(event.buttons, 0, 65535),
      focused: document.hasFocus(), pressIds: Array.from(presses.values(), press => press.id)});
  }

  function attachPanel() {
    openDialogs = openDialogs.filter(dialog => dialog.open && dialog.isConnected);
    const current = Array.from(document.querySelectorAll('dialog[open]'));
    for (const dialog of current) if (!openDialogs.includes(dialog)) openDialogs.push(dialog);
    const modal = openDialogs.filter(dialog => dialog.matches(':modal')).at(-1);
    const parent = modal || document.querySelector('main') || document.body;
    if (panel.parentElement !== parent) {
      if (modal) parent.append(panel);
      else parent.prepend(panel);
      panel.dataset.inDialog = String(Boolean(modal));
    }
  }

  function buildPanel() {
    panel = document.createElement('section');
    panel.id = 'click-diagnostic-panel';
    panel.setAttribute('aria-label', '클릭 점검');
    panel.innerHTML = '<div class="click-diagnostic-heading"><strong>클릭 점검</strong><span id="click-diagnostic-status" role="status"></span></div>' +
      '<div class="click-diagnostic-actions"><button id="click-diagnostic-test" type="button">웹 테스트 · 0</button>' +
      '<button id="click-diagnostic-mark" type="button">문제 시점 표시</button></div>' +
      '<label class="click-diagnostic-observation">웹 테스트 숫자 변화 <select id="click-diagnostic-observed"><option value="unknown">아직 확인 전</option><option value="visible">화면에서 보임</option><option value="not_visible">화면에서 안 보임</option></select></label>' +
      '<div class="click-diagnostic-coverage"><span class="click-diagnostic-native-coverage"></span><span class="click-diagnostic-web-coverage"></span><span class="click-diagnostic-coverage-summary"></span></div>';
    status = panel.querySelector('#click-diagnostic-status');
    testButton = panel.querySelector('#click-diagnostic-test');
    nativeStatusNode = panel.querySelector('.click-diagnostic-native-coverage');
    nativeStatusNode.title = 'Windows 관찰 당시 웹 영역으로 분류된 횟수입니다. 웹 문서에 전달됐다는 뜻은 아닙니다.';
    webStatusNode = panel.querySelector('.click-diagnostic-web-coverage');
    coverageStatusNode = panel.querySelector('.click-diagnostic-coverage-summary');
    testButton.addEventListener('click', () => test('web_button'));
    panel.querySelector('#click-diagnostic-mark').addEventListener('click', mark);
    panel.querySelector('#click-diagnostic-observed').addEventListener('change', event => {
      if (!captureActive()) return;
      const choice = event.target.value;
      visualObservation = ['visible', 'not_visible'].includes(choice) ? choice : 'unknown';
      append('visual_observation', {value: visualObservation});
    });
    document.body.append(panel);
    updateStatus();
    const observer = new MutationObserver(() => attachPanel());
    const watched = new WeakSet();
    const observeDialogs = () => {
      for (const dialog of document.querySelectorAll('dialog')) {
        if (watched.has(dialog)) continue;
        watched.add(dialog);
        observer.observe(dialog, {attributes: true, attributeFilter: ['open']});
      }
      attachPanel();
    };
    // Body child changes cover new top-level dialogs; streaming message mutations
    // inside the conversation never enter this observer.
    new MutationObserver(records => {
      if (records.some(row => [...row.addedNodes, ...row.removedNodes].some(node => node instanceof HTMLDialogElement))) observeDialogs();
    }).observe(document.body, {childList: true});
    observeDialogs();
    for (const kind of INPUT_KINDS) {
      window.addEventListener(kind, event => observePhase(event, 'windowCapture'), {capture:true, passive:true});
      document.addEventListener(kind, event => observePhase(event, 'documentCapture'), {capture:true, passive:true});
      document.addEventListener(kind, event => observePhase(event, 'documentBubble'), {passive:true});
      window.addEventListener(kind, event => observePhase(event, 'windowBubble'), {passive:true});
    }
    window.addEventListener('pointerout', event => boundaryEvent('document_leave', event), {capture:true, passive:true});
    window.addEventListener('mouseout', event => { if (!observerSupport.pointerEvents) boundaryEvent('document_leave', event); }, {capture:true, passive:true});
    document.addEventListener('change', event => {
      if (!captureActive()) return;
      counters.changes++;
      append('change', {target: identify(event.target)});
    }, {capture: true, passive: true});
    document.addEventListener('keydown', event => {
      if (!captureActive() || event.repeat) return;
      counters.keyEvents++;
      const keyClass = ['Tab', 'Enter', 'Escape', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'F8', 'F9'].includes(event.key) ? event.key : 'other';
      append('key', {keyClass, target: identify(event.target)});
    }, {capture: true, passive: true});
    document.addEventListener('wheel', () => {
      if (!captureActive() || performance.now() - wheelAt < 500) return;
      wheelAt = performance.now();
      counters.wheelSamples++;
      append('wheel_sample');
    }, {capture: true, passive: true});
    window.addEventListener('focus', () => append('window_focus', {focused: document.hasFocus()}), {passive:true});
    window.addEventListener('blur', event => boundaryEvent('window_blur', event), {passive:true});
    for (const kind of ['focusin', 'focusout']) document.addEventListener(kind, event => append(kind, {target: identify(event.target)}), {passive: true});
    document.addEventListener('visibilitychange', () => append('visibility', {visible: document.visibilityState}), {passive: true});
    window.addEventListener('resize', () => append('resize', {viewport: viewport()}), {passive: true});
  }

  window.AXClickDiagnostic = Object.freeze({start, stop, mark, test, snapshot, coverage, setNativeCoverage});
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', buildPanel, {once: true});
  else buildPanel();
})();
