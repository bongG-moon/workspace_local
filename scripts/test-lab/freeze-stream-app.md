# Response selection fixture

This is an isolated, synthetic producer for the real LocalApp, event API, SSE page,
DesktopHost and original DesktopProgram.Main. It starts no Claude process and
never reads normal user profiles or projects. It does not inject mouse or keyboard
input. Use Computer Use or a person for the actual selection, dragging and clicks.

## Prepare and launch

Run from the repository root. Always choose a fresh output folder:

```powershell
& .\scripts\test-lab\freeze-stream-build.ps1 -OutputDirectory .\build\freeze-stream-manual-01
python -X utf8 -B scripts/test-lab/freeze-stream-app.py --output build/freeze-stream-manual-01
```

`--baseline` serves only `/rendering.js` from Git HEAD. Its reply passes through the
original request handling before its body is replaced by the fixture handler.
This leaves production sources untouched and records the actual served hash.
Omit `--baseline` to test the current working file. `--theme dark` starts a separate
dark-mode run; both themes preserve host input processing and external drops.

For a previous/latest A/B comparison, build and launch each isolated folder with
the same explicit product root. The selected installed product is only read:

```powershell
$product = 'C:\path\to\workspace-runtime\version-identity\Company-Workspace'
& .\scripts\test-lab\freeze-stream-build.ps1 -ProductRoot $product -OutputDirectory .\build\freeze-stream-ab-previous
python -X utf8 -B scripts/test-lab/freeze-stream-app.py --product-root $product --output build/freeze-stream-ab-previous
```

Repeat with the latest root and another fresh output directory. `--product-root`
defaults to this fixture's repository. It selects the entire `local_app` package
before any product import, including its web asset directory. Bytecode writes are
disabled. A previously loaded package from another root, a host built for another
root, or `--baseline` with an alternate root is rejected. No installed source,
profile, shortcut or release selection is changed.

The build uses the chosen production C# source, manifest and bundled desktop
WebView2 DLLs. For the default repository only, its existing `build/desktop-host`
SDK is supported. Missing alternate SDKs fail rather than silently substituting
the repository SDK. Font resources come from the chosen root's font files or,
when packaged without them, are extracted read-only from its bundled desktop
host into the isolated output folder. The copied SDK files are SHA-256 verified.

The wrapper compiles the unchanged production C# source with an observation-only
entry point. It invokes the original DesktopProgram.Main, then attaches passive
JavaScript diagnostics. It has no native input injection or input replay code.

`fixture-status.json` reports owned server PID, host PID, HWND, session IDs, actual
runtime, routing and isolated-profile verification. Select only that returned app
window. The title is `AX Workspace · 드래그 검증 (합성 응답)` when the passive observer
attaches, but later normal product updates can change the title.

## Start a cycle

Select `일반 대화 선택 검증 (합성)` in the general chat tab, or `드래그 검증 업무 (합성)`
in the work tab. Each has previous user/assistant messages, a code block, a link,
and synthetic tool history. Write `command.json` in that output directory:

```json
{"id":"cycle-1","action":"start","target":"chat","waitingSeconds":65,"streamSeconds":90}
```

Each new command requires a new `id`. Targets are `chat`, `chat_other`, `work`, `other`. A cycle
has a bounded waiting phase, actual product `assistant_delta` rendering, final
`assistant` replacement and `result` completion. During each phase select text
within one answer and across several messages; try dragging existing selections,
links and code, releasing outside, then normal clicks, typing and session switches.
Do not mistake selection-only movement for a native HTML drag.

The second general chat, `일반 대화 전환 확인 (합성)`, enables switching inside
the general chat sidebar. All four sessions have the same initial message content
in both A/B runs; generated session identifiers and timestamps naturally differ.
Use the same theme, target, waiting/stream duration and manual action sequence for
both versions. A marker records a case boundary without clicking or typing:

```json
{"id":"mark-1","action":"mark","caseId":"sidebar-switch-before"}
```

`marks` keeps the latest 200 case IDs, server timestamps, phases and chunk counts.
It labels observations only and does not simulate the user action.

Commands `cancel`, `show_exit`, and `close_fixture` stop the current synthetic
cycle, ask the actual tray exit flow, and close only this owned fixture respectively.
`close_fixture` is cleanup, not evidence that the product exit dialog worked.

## Evidence and limits

- `build-evidence.json`: chosen product root, product and observer source hashes,
  original host compilation identity, SDK hashes and resource origins. An installed
  root without Git metadata has a null commit; its recorded files identify it.
- `fixture-status.json`: current phase, emitted chunk count, session states, profile
  and routing facts; no URL authentication fragment is recorded. Report writes
  are serialized with unique temporary names and at most six reader-lock attempts.
  A locked report preserves the prior complete file and records diagnostic storage
  failures instead of closing the app; `observationStorage` reports those events.
  `productRoot`, `productModules` and `sources` identify the actual imported product
  paths and chosen source hashes; `marks` records case boundaries.
- `web-latest.json`: current passive snapshot; retry a read if it overlaps a write.
- `web-events.ndjson`: at most 2,400 half-second snapshots. Each event ring is bounded
  at 4,096 entries, with explicit dropped count.
- Events record pointer down/up, mouse down/up/click, HTML drag start/drop/end,
  after-dispatch cancellation, selection endpoints, target ancestry and heartbeat.
  They do not collect typed text, selected text or response content.
- Observer `auditVersion: 2` reads drag cancellation in a later task, after the
  entire native dispatch; version 1's microtask result is not proof of final
  cancellation. Version 2 attaches the conversation observer after DOM creation
  and rechecks its target on snapshots. `servedAssets` contains actual HTTP reply
  hashes and the baseline flag, separately from build-time file hashes.
- Runtime observation is not zero-cost. This fixture demonstrates a real product
  window with synthetic SSE events, not live Claude output or field Win10 behavior.
- Running state is explicit. Compare drag event timestamps with server chunk times
  or phase; never infer chunk overlap from a running badge alone.
- Do not operate a personal running app or copy fixture authentication state into
  product releases. The script bounds a launch to 30 minutes and uses owned cleanup.
