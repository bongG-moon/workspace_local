"""Run the actual Workspace bridge and a trusted Claude CLI against a local reply fixture.

Use a disposable, network-restricted test environment. This checks CLI behavior,
not provider authentication, model quality or the desktop UI. No app profile,
user credentials, working files or external model endpoint are required.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from local_app.bridge import CHAT_RUNTIME_PROFILE, ClaudeSession, chat_runtime_capability, probe_cli, resolve_cli
from local_app.conversation_fork import fork_capability


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        size = int(self.headers.get("Content-Length", 0))
        if self.path.split("?")[0] != "/v1/messages" or not 0 < size < 4_000_000:
            self.send_error(404)
            return
        request = json.loads(self.rfile.read(size))
        marker = self.server.marker
        messages = request.get("messages", [])
        if marker not in json.dumps(messages):
            self.send_error(400)
            return
        if self.server.previous:
            self.server.history_seen = any(
                m.get("role") == "assistant" and self.server.previous in json.dumps(m.get("content"))
                for m in messages
            )
        if request.get("tools"):
            self.server.tools_seen = True
        message = dict(id="msg_" + uuid.uuid4().hex, type="message", role="assistant",
                       model=request["model"], content=[], stop_reason=None, stop_sequence=None,
                       usage={"input_tokens": 80, "output_tokens": 1})
        answer = "AX_OK_" + marker
        use_tool = self.server.check_denial and not self.server.requested
        stop = "tool_use" if use_tool else "end_turn"
        if use_tool:
            self.server.requested = True
            block = dict(type="tool_use", name="Write", id="toolu_" + marker, input={})
            content = {"file_path": str(self.server.target), "content": "fixture-only"}
            delta = dict(type="input_json_delta", partial_json=json.dumps(content))
            complete = dict(block, input=content)
        else:
            block = dict(type="text", text="")
            delta = dict(type="text_delta", text=answer)
            complete = dict(block, text=answer)
        if request.get("stream"):
            events = [
                dict(type="message_start", message=message),
                dict(type="content_block_start", index=0, content_block=block),
                dict(type="content_block_delta", index=0, delta=delta),
                dict(type="content_block_stop", index=0),
                dict(type="message_delta", delta=dict(stop_reason=stop, stop_sequence=None),
                     usage={"output_tokens": 12}),
                dict(type="message_stop"),
            ]
            body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
            mime = "text/event-stream"
        else:
            message.update(content=[complete], stop_reason=stop)
            body, mime = json.dumps(message), "application/json"
        payload = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def isolated_env(root, port):
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "COMSPEC", "WINDIR", "PATH", "PATHEXT", "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS", "PROGRAMFILES", "PROGRAMFILES(X86)", "SYSTEMDRIVE", "LANG",
    }}
    for key, folder in (("HOME", "home"), ("USERPROFILE", "home"), ("APPDATA", "roaming"),
                        ("LOCALAPPDATA", "local"), ("TEMP", "tmp"), ("TMP", "tmp"),
                        ("CLAUDE_CONFIG_DIR", "config"), ("XDG_CONFIG_HOME", "xdg")):
        (root / folder).mkdir(exist_ok=True)
        env[key] = str(root / folder)
    env.update(ANTHROPIC_BASE_URL=f"http://127.0.0.1:{port}", ANTHROPIC_API_KEY="fixture-only",
               DISABLE_AUTOUPDATER="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
               HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
               NO_PROXY="127.0.0.1,localhost")
    return env


def check(command, info, server, profile, resume=None, *, check_denial=False, fork=False):
    report = {"version": info["version"], "profile": profile, "resume": bool(resume),
              "fork": fork, "initialized": False, "ok": False}
    finished = threading.Event()
    server.previous = "AX_OK_" + server.marker if resume else ""
    server.history_seen = server.tools_seen = False
    server.check_denial, server.requested = check_denial, False
    server.target = Path.cwd() / "must-not-be-created.txt"
    server.marker = uuid.uuid4().hex

    def emit(kind, data):
        if kind == "request":
            bridge.respond(data["id"], False)
            report["denied"] = data.get("tool") == "Write"
        if kind == "result" and profile == "work":
            report["usageReported"] = bool(data.get("contextUsage"))
        if kind == "assistant" and data.get("text") == "AX_OK_" + server.marker:
            report["reply"] = True
        if kind == "error":
            report["error"] = data.get("code", "cli_error")
        if kind in ("result", "error"):
            report["result"] = kind == "result"
            finished.set()

    target = str(uuid.uuid4()) if fork else None
    bridge = ClaudeSession(command, info, Path.cwd(), emit, runtime_profile=profile,
                           resume=resume, require_resume_identity=bool(resume) and not fork,
                           fork_session=fork, new_session_id=target)
    start = time.monotonic()
    try:
        state = bridge.prepare()
        report.update(initialized=True, commands=len(state.get("slashCommands", [])),
                      partial=bridge.capabilities["partialMessages"])
        bridge.send("Local protocol check " + server.marker)
        if not finished.wait(40):
            report["error"] = "reply_timeout"
        report["ok"] = bool(report.get("reply") and report.get("result") and not report.get("error")
                            and bridge.session_id and (not resume or bridge.session_id == (target or resume)))
        if resume:
            report["history"] = server.history_seen
            report["ok"] &= report["history"]
        if check_denial:
            report["fileUnchanged"] = not server.target.exists()
            report["ok"] &= bool(report.get("denied") and report["fileUnchanged"])
        if profile == CHAT_RUNTIME_PROFILE:
            report["toolsDisabled"] = not server.tools_seen
            report["ok"] &= report["toolsDisabled"]
        return report, bridge.session_id
    except Exception as exc:
        report["error"] = getattr(exc, "code", type(exc).__name__)
        return report, None
    finally:
        bridge.close()
        report["elapsedMs"] = round((time.monotonic() - start) * 1000)
        if bridge.cleanup_error:
            report.update(ok=False, error="cleanup_failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path, help="Path to an official, trusted claude executable")
    parser.add_argument("--check-denial", action="store_true", help="Require a denied Write in the disposable workspace")
    parser.add_argument("--without-partials", action="store_true", help="Simulate a CLI without the optional streaming flag")
    args = parser.parse_args()
    executable = args.executable.resolve(strict=True)
    original = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="ax-cli-") as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        root = Path(tmp).resolve()
        work = root / "work"
        work.mkdir()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            os.chdir(work)
            with patch.dict(os.environ, isolated_env(root, server.server_port), clear=True):
                command = resolve_cli(str(executable))
                info = probe_cli(command)
                if args.without_partials:
                    info["help"] = info["help"].replace("--include-partial-messages", "")
                print(json.dumps({"version": info["version"], "model": "loopback-fixture"}), flush=True)
                first, session = check(command, info, server, "work", check_denial=args.check_denial)
                print(json.dumps(first), flush=True)
                ok = first["ok"]
                if ok:
                    resumed, _ = check(command, info, server, "work", session)
                    print(json.dumps(resumed), flush=True)
                    ok &= resumed["ok"]
                    if ok and fork_capability(info)["available"]:
                        forked, _ = check(command, info, server, "work", session, fork=True)
                        print(json.dumps(forked), flush=True)
                        ok &= forked["ok"]
                    elif ok:
                        print(json.dumps({"fork": True, "skipped": "missing_fork_flags"}))
                if chat_runtime_capability(info)["available"]:
                    chat, _ = check(command, info, server, CHAT_RUNTIME_PROFILE)
                    print(json.dumps(chat), flush=True)
                    ok &= chat["ok"]
                else:
                    print(json.dumps({"profile": CHAT_RUNTIME_PROFILE, "skipped": "missing_safety_contract"}))
                return 0 if ok else 1
        finally:
            os.chdir(original)
            server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
