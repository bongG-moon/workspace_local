"""Startup release offers respect workflow focus and explicit installation."""
import json
from html.parser import HTMLParser
import re
import subprocess
import unittest

from tests.test_workspace_frontend_state import HARNESS, NODE, ROOT


CURRENT = {
    "currentVersion": "0.22.0", "status": "current", "autoCheck": True,
    "lastChecked": 1790899200, "release": None, "progress": None,
    "error": None, "canInstall": True,
}
AVAILABLE = {
    **CURRENT, "status": "available",
    "release": {"version": "0.22.1", "title": "더 편해진 업무 공간",
                "notes": "새 기능\n- 작성한 요청을 보관합니다.",
                "publishedAt": "2026-10-03T00:00:00Z", "url": "https://untrusted.example/"},
}


@unittest.skipUnless(NODE, "Node.js is required for app update UI checks")
class WorkspaceAppUpdatesFrontendTests(unittest.TestCase):
    def run_case(self, javascript, initial=CURRENT, warning=None, before_start=""):
        harness = HARNESS.replace(
            "const nodes=new Map();",
            "Element.prototype.removeAttribute=function(name){delete this.attributes[name];};\n"
            "const updateTimers=new Map(),updateEvents=new Map(),updateWindowEvents=new Map(),startupRequests=[];let nextUpdateTimer=1;\nconst nodes=new Map();",
        ).replace(
            "const get=id=>{if(!nodes.has(id))",
            "const get=id=>{if(id==='app-update-release-link')return null;if(!nodes.has(id))",
        ).replace(
            "setInterval(){},setTimeout(){return 1;},clearTimeout(){},",
            "setInterval(){},setTimeout(fn,delay){const id=nextUpdateTimer++;updateTimers.set(id,{fn,delay});return id;},"
            "clearTimeout(id){updateTimers.delete(id);},",
        ).replace(
            "const context={assert,console,URLSearchParams,AbortController,Date,Map,Set,",
            "const context={assert,console,URLSearchParams,AbortController,Date,Map,Set,TextEncoder,updateTimers,startupRequests,"
            "addEventListener:(name,fn)=>updateWindowEvents.set(name,fn),"
            "removeEventListener:(name,fn)=>{if(updateWindowEvents.get(name)===fn)updateWindowEvents.delete(name);},"
            "fireUpdateWindow:name=>updateWindowEvents.get(name)?.(),fireUpdateEvent:name=>updateEvents.get(name)?.(),"
            "runUpdateTimer:async()=>{const next=updateTimers.entries().next().value;"
            "assert.ok(next,'expected a status read timer');updateTimers.delete(next[0]);next[1].fn();"
            "for(let i=0;i<12;i++)await Promise.resolve();},",
        ).replace(
            "fetch:async()=>({ok:true,json:async()=>({sessions:[],demo:false})}),",
            "fetch:async(path,options)=>{if(path==='/api/app-update')startupRequests.push(options?.body?JSON.parse(options.body):null);"
            "return {ok:true,json:async()=>path==='/api/app-update'?" + json.dumps(initial)
            + ":({sessions:[],demo:false,appUpdate:" + json.dumps(initial) + ",appUpdateWarning:" + json.dumps(warning) + "})};},",
        ).replace(
            "querySelector:selector=>get(selector),querySelectorAll:()=>[],addEventListener(){}},",
            "querySelector:selector=>selector.startsWith('dialog[open]')?[...nodes.entries()].find(([id,node])=>node.open&&(!selector.includes(':not')||id!=='app-update-dialog'))?.[1]||null:get(selector),querySelectorAll:selector=>selector==='dialog[open]'?[...nodes.values()].filter(node=>node.open):[],"
            "addEventListener:(name,fn)=>updateEvents.set(name,fn),"
            "removeEventListener:(name,fn)=>{if(updateEvents.get(name)===fn)updateEvents.delete(name);}},",
        ).replace(
            "vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context,{filename:'app.js'});",
            "vm.runInContext(fs.readFileSync(process.argv[4],'utf8'),context,{filename:'app-updates.js'});\n"
            "vm.runInContext(fs.readFileSync(process.argv[5],'utf8'),context,{filename:'upgrade-handoff.js'});\n"
            "context.WorkspaceStartupHealth={attach(){},snapshot:()=>({missing:[]}),bootstrapReady:async()=>{"
            "context.updaterReadyAtBootstrap=['app-update-check','app-update-sidebar-badge','app-update-notes-open','app-update-install']"
            ".every(id=>typeof get(id).onclick==='function');},bootstrapFailed(){}};\n"
            "vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context,{filename:'app.js'});\n"
            + "vm.runInContext(" + json.dumps(before_start) + ",context,{filename:'before-start.js'});",
        )
        javascript = "const available=" + json.dumps(AVAILABLE) + ";const current=" + json.dumps(CURRENT) + ";" + javascript
        result = subprocess.run(
            [NODE, "-", str(ROOT / "local_app/web/app.js"), javascript,
             str(ROOT / "local_app/web/app-updates.js"), str(ROOT / "local_app/web/upgrade-handoff.js")],
            input=harness, text=True, encoding="utf-8", capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_updater_handlers_are_bound_before_bootstrap_readiness_check(self):
        self.run_case("assert.equal(updaterReadyAtBootstrap,true);")

    def test_loaded_build_identity_is_visible_and_malformed_value_is_hidden(self):
        self.run_case("assert.equal($('app-update-build').textContent,'빌드 0123456789ab');assert.equal($('app-update-build').hidden,false);",
                      {**CURRENT, 'buildIdentity': '0123456789abcdef' * 4})
        self.run_case("assert.equal($('app-update-build').textContent,'');assert.equal($('app-update-build').hidden,true);",
                      {**CURRENT, 'buildIdentity': '<untrusted>'})

    def test_available_startup_opens_notes_with_explicit_install_and_later_buttons(self):
        self.run_case(r"""
          assert.equal($('app-update-sidebar-badge').hidden,false);
          assert.equal($('app-update-settings-badge').hidden,false);
          assert.equal($('app-update-current').textContent,'0.22.0');
          assert.equal($('app-update-latest').textContent,'0.22.1');
          assert.equal($('settings-open').attributes['aria-label'],'설정');
          assert.equal($('app-update-sidebar-badge').attributes['aria-label'],'새 버전 0.22.1 업데이트');
          assert.equal($('app-update-dialog').open,true);
          assert.equal($('app-update-notes').textContent,available.release.notes);
          assert.equal($('app-update-install').textContent,'업데이트하고 다시 시작');
          assert.equal($('app-update-dismiss').textContent,'다음에 하기');
          assert.equal(document.activeElement,$('app-update-dismiss'));
          assert.equal(JSON.stringify(startupRequests),JSON.stringify([{action:'startup'}]));
          assert.notEqual($('settings-dialog').open,true);assert.equal(updateTimers.size,1);
        """, AVAILABLE)

    def test_bounded_startup_reads_local_status_and_notice_arrives_with_settings_closed(self):
        self.run_case(r"""(async()=>{
          const calls=[];api=async(path,data)=>{calls.push({path,data});return available;};
          await runUpdateTimer();assert.equal(calls.length,1);
          assert.equal(calls[0].path,'/api/app-update');assert.equal(calls[0].data,undefined);
          assert.equal($('app-update-sidebar-badge').hidden,false);
          assert.equal($('app-update-dialog').open,true);assert.equal(updateTimers.size,1);
        })()""", {**CURRENT, "status": "checking"})

    def test_current_disabled_errors_and_noninstallable_versions_do_not_auto_offer(self):
        cases = [CURRENT, {**AVAILABLE, 'autoCheck': False},
                 {**AVAILABLE, 'status': 'disabled'}, {**AVAILABLE, 'status': 'error', 'error': '연결 실패'},
                 *[{**AVAILABLE, 'release': {**AVAILABLE['release'], 'version': version}}
                   for version in ('0.22.0', '0.21.9', 'v0.22.1', '0.23.0-beta')]]
        for initial in cases:
            with self.subTest(status=initial['status'], auto=initial['autoCheck'], release=initial.get('release')):
                self.run_case(r"""
                  assert.notEqual($('app-update-dialog').open,true);
                  assert.ok(startupRequests.every(row=>row?.action==='startup'));
                  assert.equal(startupRequests.length,$('app-update-auto').checked?1:0);
                """, initial)

    def test_dismissed_offer_does_not_reopen_on_polls_focus_or_visibility(self):
        self.run_case(r"""(async()=>{
          $('app-update-dismiss').onclick();assert.equal($('app-update-dialog').open,false);
          const calls=[];api=async(path,data)=>{calls.push(data);return available;};
          WorkspaceAppUpdates.observe(available);WorkspaceAppUpdates.contextChanged();
          fireUpdateWindow('focus');await runUpdateTimer();
          document.hidden=true;fireUpdateEvent('visibilitychange');
          document.hidden=false;fireUpdateEvent('visibilitychange');await runUpdateTimer();
          assert.equal($('app-update-dialog').open,false);assert.equal(updateTimers.size,0);
          assert.deepEqual(calls,[undefined,undefined]);
          assert.equal(startupRequests.length,1);
          $('app-update-notes-open').onclick();assert.equal($('app-update-dialog').open,true);
          assert.equal($('app-update-dialog').dataset.offer,'manual');
        })()""", AVAILABLE)

    def test_sidebar_update_button_stays_after_later_and_only_opens_changelog(self):
        self.run_case(r"""(async()=>{
          const button=$('app-update-sidebar-badge');
          $('app-update-dismiss').onclick();WorkspaceAppUpdates.observe(available);
          assert.equal(button.hidden,false);assert.equal(button.disabled,false);
          assert.equal($('app-update-sidebar-label').textContent,'신규 버전 업데이트');
          assert.equal(button.attributes.title,'새 버전 0.22.1 업데이트');
          assert.equal(button.attributes['aria-expanded'],'false');assert.equal(updateTimers.size,0);
          const calls=[];api=async(path,data)=>{calls.push(data);return available;};
          button.focus();button.onclick();
          assert.equal($('app-update-dialog').open,true);assert.equal($('app-update-dialog').dataset.offer,'manual');
          assert.equal(button.attributes['aria-expanded'],'true');
          assert.equal(document.activeElement,$('app-update-close'));
          assert.equal($('app-update-notes').textContent,available.release.notes);
          assert.notEqual($('settings-dialog').open,true);assert.equal(calls.length,0);
          await runUpdateTimer();assert.deepEqual(calls,[undefined]);
          $('app-update-close').onclick();assert.equal(document.activeElement,button);
          assert.equal(button.hidden,false);assert.equal(button.attributes['aria-expanded'],'false');
          assert.equal(updateTimers.size,0);assert.equal(startupRequests.length,1);
        })()""", AVAILABLE)

    def test_sidebar_button_hides_for_current_and_invalid_versions_without_requests(self):
        self.run_case(r"""
          let calls=0;api=async()=>{calls++;throw Error('No request expected');};
          const button=$('app-update-sidebar-badge');
          for(const state of [current,{...available,release:{...available.release,version:'<svg onload=install()>'}}]){
            WorkspaceAppUpdates.observe(state);button.onclick();
            assert.equal(button.hidden,true);assert.equal(button.disabled,true);
            assert.equal(button.attributes.title,'새 버전 업데이트');
            assert.notEqual($('app-update-dialog').open,true);
          }
          assert.equal(calls,0);assert.equal(updateTimers.size,0);
        """)

    def test_sidebar_notes_remain_accessible_with_auto_check_off_and_unsupported_install(self):
        self.run_case(r"""
          assert.equal(startupRequests.length,0);assert.notEqual($('app-update-dialog').open,true);
          const button=$('app-update-sidebar-badge');button.focus();button.onclick();
          assert.equal($('app-update-dialog').open,true);assert.equal(button.disabled,false);
          assert.equal($('app-update-install').disabled,true);
          $('app-update-dialog').oncancel({preventDefault(){}});
          assert.equal(document.activeElement,button);assert.equal(button.hidden,false);
          assert.equal(updateTimers.size,0);assert.equal(startupRequests.length,0);
        """, {**AVAILABLE, 'autoCheck': False, 'canInstall': False})

    def test_sidebar_focus_falls_back_to_settings_if_release_disappears(self):
        self.run_case(r"""
          $('app-update-dismiss').onclick();
          const button=$('app-update-sidebar-badge');button.focus();button.onclick();
          WorkspaceAppUpdates.observe(current);assert.equal(button.hidden,true);
          $('app-update-close').onclick();assert.equal(document.activeElement,$('settings-open'));
          assert.equal(button.attributes['aria-expanded'],'false');assert.equal(updateTimers.size,0);
        """, AVAILABLE)

    def test_stopped_sidebar_click_does_not_reopen_or_schedule_reads(self):
        self.run_case(r"""
          $('app-update-dismiss').onclick();WorkspaceAppUpdates.stop();
          $('app-update-sidebar-badge').onclick();
          assert.equal($('app-update-dialog').open,false);assert.equal(updateTimers.size,0);
          assert.equal(startupRequests.length,1);
        """, AVAILABLE)

    def test_native_reopen_sequence_rearms_but_stale_and_same_sequence_do_not(self):
        self.run_case(r"""
          $('app-update-dismiss').onclick();
          WorkspaceAppUpdates.observe({...available,startupSequence:4});
          assert.equal($('app-update-dialog').open,false);
          WorkspaceAppUpdates.observe({...available,startupSequence:5});
          assert.equal($('app-update-dialog').open,true);
          $('app-update-dismiss').onclick();
          WorkspaceAppUpdates.observe({...available,startupSequence:4});
          WorkspaceAppUpdates.observe({...available,startupSequence:5});
          assert.equal($('app-update-dialog').open,false);
          WorkspaceAppUpdates.observe({...available,startupSequence:6,autoCheck:false});
          assert.equal($('app-update-dialog').open,false);
        """, {**AVAILABLE, 'startupSequence': 4})

    def test_already_visible_offer_satisfies_reopen_without_losing_return_focus(self):
        self.run_case(r"""
          assert.equal($('app-update-dialog').open,true);
          WorkspaceAppUpdates.observe({...available,startupSequence:5});
          $('app-update-dismiss').onclick();
          assert.equal(document.activeElement,$('settings-open'));
          WorkspaceAppUpdates.observe({...available,startupSequence:5});
          assert.equal($('app-update-dialog').open,false);
        """, {**AVAILABLE, 'startupSequence': 4})

    def test_hidden_window_defers_offer_until_visible_without_installing(self):
        self.run_case(r"""
          assert.notEqual($('app-update-dialog').open,true);assert.equal(updateTimers.size,0);
          document.hidden=false;fireUpdateEvent('visibilitychange');
          assert.equal($('app-update-dialog').open,true);
          assert.equal(JSON.stringify(startupRequests),JSON.stringify([{action:'startup'}]));
        """, AVAILABLE, before_start="document.hidden=true;")

    def test_other_modal_defers_offer_until_close_without_extra_network_request(self):
        self.run_case(r"""(async()=>{
          assert.notEqual($('app-update-dialog').open,true);assert.equal(updateTimers.size,0);
          api=async()=>{throw Error('Opening the deferred offer must not request network');};
          $('action-dialog').close();fireUpdateEvent('close');await runUpdateTimer();
          assert.equal($('app-update-dialog').open,true);
          assert.equal(document.activeElement,$('app-update-dismiss'));
        })()""", AVAILABLE, before_start="showDialog('action-dialog');")

    def test_editing_focus_defers_offer_and_preserves_text(self):
        self.run_case(r"""(async()=>{
          assert.notEqual($('app-update-dialog').open,true);
          $('settings-open').focus();fireUpdateEvent('focusin');await runUpdateTimer();
          assert.equal($('app-update-dialog').open,true);assert.equal($('prompt').value,'작성 중인 초안');
          $('app-update-dismiss').onclick();assert.equal(document.activeElement,$('settings-open'));
        })()""", AVAILABLE, before_start="$('prompt').tagName='TEXTAREA';$('prompt').value='작성 중인 초안';$('prompt').focus();")

    def test_app_workflow_hook_defers_offer_until_work_has_finished(self):
        self.run_case(r"""(async()=>{
          assert.notEqual($('app-update-dialog').open,true);assert.equal(updateTimers.size,0);
          sending=false;active={id:'A',state:'running'};WorkspaceAppUpdates.contextChanged();await runUpdateTimer();
          assert.notEqual($('app-update-dialog').open,true);assert.equal(updateTimers.size,0);
          active.state='done';WorkspaceAppUpdates.contextChanged();await runUpdateTimer();
          assert.equal($('app-update-dialog').open,true);
        })()""", AVAILABLE, before_start="sending=true;")

    def test_escape_dismisses_and_restores_focus_without_install_or_reoffer(self):
        self.run_case(r"""
          let prevented=false;$('app-update-dialog').oncancel({preventDefault(){prevented=true;}});
          assert.equal(prevented,true);assert.equal($('app-update-dialog').open,false);
          assert.equal(document.activeElement,$('new-task'));
          WorkspaceAppUpdates.observe(available);assert.equal($('app-update-dialog').open,false);
          assert.equal(JSON.stringify(startupRequests),JSON.stringify([{action:'startup'}]));
        """, AVAILABLE, before_start="$('new-task').focus();")

    def test_stop_clears_pending_offer_and_unregisters_wake_handlers(self):
        self.run_case(r"""
          WorkspaceAppUpdates.contextChanged();assert.equal(updateTimers.size,1);
          WorkspaceAppUpdates.stop();assert.equal(updateTimers.size,0);
          document.hidden=false;fireUpdateEvent('visibilitychange');fireUpdateEvent('focusin');
          fireUpdateEvent('close');fireUpdateWindow('focus');WorkspaceAppUpdates.observe(available);
          assert.equal(updateTimers.size,0);assert.notEqual($('app-update-dialog').open,true);
          assert.equal(startupRequests.length,1);
        """, AVAILABLE, before_start="document.hidden=true;")

    def test_fresh_page_session_offers_again_and_startup_xss_notes_remain_text(self):
        malicious = {**AVAILABLE, 'release': {**AVAILABLE['release'],
                     'title': '<svg onload=alert(1)>제목', 'notes': '<img src=x onerror=alert(1)>\n<script>install()</script>'}}
        for _ in range(2):
            self.run_case(r"""
              assert.equal($('app-update-dialog').open,true);
              assert.equal($('app-update-title').textContent,'<svg onload=alert(1)>제목');
              assert.equal($('app-update-title').children.length,0);
              assert.equal($('app-update-notes').children.length,0);
              assert.match($('app-update-notes').textContent,/<script>install\(\)<\/script>/);
              $('app-update-dismiss').onclick();assert.equal($('app-update-dialog').open,false);
            """, malicious)

    def test_startup_reads_stop_even_if_background_check_keeps_running(self):
        self.run_case(r"""(async()=>{
          const calls=[];api=async(path,data)=>{calls.push({path,data});return {...current,status:'checking'};};
          for(let i=0;i<5;i++)await runUpdateTimer();
          assert.equal(calls.length,5);assert.equal(updateTimers.size,0);
          assert.ok(calls.every(row=>row.data===undefined));
        })()""", {**CURRENT, "status": "checking"})

    def test_settings_poll_only_while_open_and_use_reads_not_forced_checks(self):
        self.run_case(r"""(async()=>{
          const calls=[];api=async(path,data)=>{calls.push({path,data});return current;};
          openSettings();await runUpdateTimer();assert.equal(calls.length,1);
          assert.equal(calls[0].data,undefined);assert.equal(updateTimers.size,1);
          $('settings-close').onclick();assert.equal(updateTimers.size,0);
          assert.equal($('app-update-current').textContent,'0.22.0');
          assert.equal($('app-update-latest').textContent,'0.22.0');
          assert.match($('app-update-checked').textContent,/2026/);
        })()""")

    def test_returning_to_app_refreshes_badge_once_without_permanent_background_polling(self):
        self.run_case(r"""(async()=>{
          const calls=[];api=async(path,data)=>{calls.push(data);return available;};
          assert.equal(updateTimers.size,0);fireUpdateWindow('focus');await runUpdateTimer();
          assert.equal(calls.length,1);assert.equal(calls[0],undefined);
          assert.equal($('app-update-sidebar-badge').hidden,false);assert.equal($('app-update-dialog').open,true);
          $('app-update-dismiss').onclick();assert.equal(updateTimers.size,0);
          document.hidden=true;fireUpdateEvent('visibilitychange');assert.equal(updateTimers.size,0);
          document.hidden=false;fireUpdateEvent('visibilitychange');await runUpdateTimer();
          assert.equal(calls.length,2);assert.equal(updateTimers.size,0);
        })()""")

    def test_bootstrap_warning_is_plain_text_and_survives_later_status_reads(self):
        self.run_case(r"""(async()=>{
          assert.equal($('app-update-warning').hidden,false);
          assert.equal($('app-update-warning').textContent,'<b>설치 위치 기록을 저장하지 못했어요.</b>');
          api=async()=>available;await $('app-update-check').onclick();
          assert.equal($('app-update-warning').hidden,false);
          assert.equal($('app-update-warning').children.length,0);
          assert.equal($('app-update-sidebar-badge').hidden,false);assert.equal(appClosed,false);
        })()""", warning="<b>설치 위치 기록을 저장하지 못했어요.</b>")

    def test_manual_check_and_auto_check_preference_do_not_install(self):
        self.run_case(r"""(async()=>{
          const calls=[];api=async(path,data)=>{calls.push({path,data});return {...current,
            autoCheck:data.action==='configure'?data.autoCheck:false,status:data.action==='check'?'available':'disabled',
            release:data.action==='check'?available.release:null};};
          assert.equal($('app-update-auto').checked,true);
          $('app-update-auto').checked=false;await $('app-update-auto').onchange();
          assert.equal($('app-update-auto').checked,false);assert.equal(updateTimers.size,0);
          await $('app-update-check').onclick();
          assert.equal(JSON.stringify(calls.map(row=>row.data)),JSON.stringify([
            {action:'configure',autoCheck:false},{action:'check'}]));
          assert.equal($('app-update-sidebar-badge').hidden,false);
          assert.notEqual($('app-update-dialog').open,true);
        })()""")

    def test_release_notes_are_plain_text_without_an_external_release_link(self):
        self.run_case(r"""
          const unsafe='<script>globalThis.compromised=true</script>\n[악성 링크](javascript:alert(1))';
          WorkspaceAppUpdates.observe({...available,release:{...available.release,title:'<img src=x onerror=alert(1)>',notes:unsafe}});
          const origin=$('app-update-notes-open');origin.focus();origin.onclick();
          assert.equal($('app-update-dialog').open,true);assert.equal(document.activeElement,$('app-update-close'));
          assert.equal($('app-update-notes').textContent,unsafe);assert.equal($('app-update-notes').children.length,0);
          assert.equal($('app-update-title').textContent,'<img src=x onerror=alert(1)>');
          assert.equal(document.getElementById('app-update-release-link'),null);
          assert.equal(globalThis.compromised,undefined);
          let prevented=false;$('app-update-dialog').oncancel({preventDefault(){prevented=true;}});
          assert.equal(prevented,true);assert.equal($('app-update-dialog').open,false);assert.equal(document.activeElement,origin);
        """)

    def test_invalid_prerelease_equal_or_older_version_cannot_be_installed(self):
        self.run_case(r"""(async()=>{
          let calls=0;api=async()=>{calls++;return available;};
          for(const version of ['0.22.1-beta','0.22.1/../../elsewhere','0.22.0','0.9.9','v0.22.1']){
            WorkspaceAppUpdates.observe({...available,release:{...available.release,version}});
            assert.equal($('app-update-sidebar-badge').hidden,true);
            assert.equal($('app-update-install').disabled,true);await $('app-update-install').onclick();
          }
          assert.equal(calls,0);
        })()""")

    def test_all_sources_keep_update_actions_without_an_external_release_link(self):
        self.run_case(r"""
          for(const provider of ['github','gitlab','other']){
            WorkspaceAppUpdates.observe({...available,source:{provider,label:'사내 배포 서버'},
              release:{...available.release,url:'https://private.example/releases?token=SECRET'}});
            assert.equal($('app-update-source').textContent,'사내 배포 서버');
            assert.equal(document.getElementById('app-update-release-link'),null);
            assert.equal($('app-update-notes').textContent,available.release.notes);
            assert.equal($('app-update-sidebar-badge').hidden,false);
            assert.equal($('app-update-install').disabled,false);
          }
        """)

    def test_install_is_explicit_locked_and_progress_does_not_interrupt_drafts(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='작성 중인 업무';attachments=['keep.csv'];
          openSettings();$('app-update-notes-open').onclick();
          const calls=[];let reply;api=(path,data)=>{calls.push({path,data});return new Promise(resolve=>reply=resolve);};
          const pending=$('app-update-install').onclick();
          assert.equal($('app-update-install').disabled,true);assert.equal($('app-update-check').disabled,true);
          await $('app-update-install').onclick();assert.equal(calls.length,1);
          assert.equal(JSON.stringify(calls[0].data),JSON.stringify({action:'install',version:'0.22.1'}));
          reply({...available,status:'downloading',progress:43});await pending;
          assert.equal($('app-update-dialog-progress-wrap').hidden,false);
          assert.equal($('app-update-dialog-progress').value,43);
          assert.equal($('app-update-progress-label').textContent,'다운로드 43%');
          $('app-update-dismiss').onclick();$('settings-close').onclick();assert.equal(updateTimers.size,1);
          assert.equal($('prompt').value,'작성 중인 업무');assert.deepEqual(attachments,['keep.csv']);
          WorkspaceAppUpdates.observe({...available,status:'launching',progress:100});
          assert.equal($('app-update-dialog').open,false);assert.equal($('settings-dialog').open,false);
        })()""", AVAILABLE)

    def test_explicit_launch_keeps_progress_and_passive_launch_never_yields_dialog(self):
        self.run_case(r"""(async()=>{
          openSettings();$('app-update-notes-open').onclick();
          WorkspaceAppUpdates.observe({...available,status:'launching'});
          assert.equal($('settings-dialog').open,true);assert.equal($('app-update-dialog').open,true);
          assert.equal(WorkspaceAppUpdates.canYieldForHandoff(),false);
          WorkspaceAppUpdates.observe(available);api=async()=>({...available,status:'launching'});
          await $('app-update-install').onclick();
          assert.equal($('settings-dialog').open,false);assert.equal($('app-update-dialog').open,true);
          assert.equal($('app-update-dialog').dataset.progress,'true');
          assert.equal($('app-update-sidebar-label').textContent,'업데이트 진행 중');
          assert.equal($('app-update-dismiss').textContent,'작업으로 돌아가기');
          assert.equal(WorkspaceAppUpdates.canYieldForHandoff(),true);assert.equal(appClosed,false);
        })()""", AVAILABLE)

    def test_confirmed_download_failure_allows_only_explicit_retry(self):
        self.run_case(r"""(async()=>{
          toast=()=>{};
          const calls=[];api=async(path,data)=>{calls.push(data);return {...available,status:'error',error:'다운로드 연결을 확인해 주세요.'};};
          await $('app-update-install').onclick();
          assert.equal(calls.length,1);assert.equal($('app-update-install').disabled,false);
          assert.equal($('app-update-retry').hidden,false);assert.match($('app-update-status').textContent,/다운로드 연결/);
          assert.equal($('app-update-title').textContent,'업데이트 실패');
          assert.equal($('app-update-sidebar-label').textContent,'업데이트 실패');
          assert.equal($('app-update-dialog').dataset.progress,'false');assert.equal($('app-update-stages').hidden,true);
          assert.equal(updateTimers.size,1);await $('app-update-install').onclick();assert.equal(calls.length,2);
        })()""", AVAILABLE)

    def test_failed_handoff_immediately_stops_progress_before_late_status_reply(self):
        self.run_case(r"""(async()=>{
          const notices=[];toast=message=>notices.push(message);
          api=async()=>({...available,status:'launching',progress:100,attemptId:'e'.repeat(32)});await $('app-update-install').onclick();
          $('app-update-dismiss').onclick();assert.equal($('app-update-activity').hidden,false);
          let reply;const calls=[];api=(path,data)=>{calls.push(data);return new Promise(resolve=>reply=resolve);};
          WorkspaceAppUpdates.settingsOpened();await runUpdateTimer();
          const id='e'.repeat(32),failed={requestId:id,targetVersion:'0.22.1',stage:'failed',revision:3,error:'이전 초안을 보관하지 못했어요.'};
          await WorkspaceUpgrade.observe(failed,{});
          assert.equal($('app-update-title').textContent,'업데이트 실패');assert.equal($('app-update-stages').hidden,true);
          assert.equal($('app-update-activity').hidden,true);assert.equal($('app-update-dialog').dataset.progress,'false');
          assert.equal($('app-update-install').disabled,true);assert.equal($('app-update-install').textContent,'업데이트 다시 시도');
          reply({...available,status:'launching',progress:100,attemptId:id});for(let i=0;i<12;i++)await Promise.resolve();
          assert.equal($('app-update-title').textContent,'업데이트 실패');assert.equal($('app-update-activity').hidden,true);
          assert.equal($('app-update-dialog-retry').disabled,false);assert.equal($('app-update-check').disabled,false);
          assert.equal(notices.length,1);
          api=async(path,data)=>{calls.push(data);return {...available,status:'error',error:'전환을 마치지 못했습니다.'};};
          await $('app-update-dialog-retry').onclick();assert.equal(calls.at(-1),undefined);
          assert.equal($('app-update-install').disabled,false);assert.equal(notices.length,1);
          api=async(path,data)=>{calls.push(data);return {...available,status:'downloading',progress:1};};
          await $('app-update-install').onclick();assert.equal(calls.at(-1).action,'install');
          WorkspaceAppUpdates.handoffChanged(failed,false);
          assert.equal($('app-update-title').textContent,'업데이트하고 있어요');
          assert.equal($('app-update-dialog').dataset.progress,'true');
        })()""", AVAILABLE)

    def test_confirmed_failure_is_not_replaced_by_stale_launching_snapshot(self):
        self.run_case(r"""(async()=>{
          api=async()=>({...available,status:'launching'});await $('app-update-install').onclick();
          WorkspaceAppUpdates.observe({...available,status:'error',error:'시작 실패'});
          WorkspaceAppUpdates.observe({...available,status:'launching'});
          assert.equal($('app-update-title').textContent,'업데이트 실패');assert.match($('app-update-status').textContent,/시작 실패/);
          assert.equal($('app-update-stages').hidden,true);assert.equal($('app-update-activity').hidden,true);
          assert.equal($('app-update-check').disabled,false);assert.equal($('app-update-install').disabled,true);
        })()""", AVAILABLE)

    def test_terminal_failure_cannot_install_until_backend_allows_cleanup_retry(self):
        self.run_case(r"""(async()=>{
          api=async()=>({...available,status:'launching',attemptId:'e'.repeat(32)});await $('app-update-install').onclick();
          WorkspaceAppUpdates.handoffChanged({requestId:'e'.repeat(32),targetVersion:'0.22.1',stage:'failed'},false);
          WorkspaceAppUpdates.observe({...available,status:'error',canInstall:false,attemptId:'e'.repeat(32),error:'기존 전환 취소 후 다시 확인해 주세요.'});
          assert.equal($('app-update-status').textContent,'기존 전환 취소 후 다시 확인해 주세요.');
          const calls=[];api=async(path,data)=>{calls.push(data);return {...available,status:'error',canInstall:false};};
          await $('app-update-install').onclick();assert.equal(calls.length,0);assert.equal($('app-update-install').disabled,true);
          assert.equal($('app-update-title').textContent,'업데이트 실패');assert.equal($('app-update-activity').hidden,true);
          assert.equal($('app-update-check').disabled,false);
        })()""", AVAILABLE)

    def test_unknown_previous_terminal_cannot_poison_new_retry_or_inflight_install(self):
        self.run_case(r"""(async()=>{
          const oldId='a'.repeat(32),newId='b'.repeat(32);
          api=async()=>({...available,status:'launching'});await $('app-update-install').onclick();
          WorkspaceAppUpdates.observe({...available,status:'error',error:'previous attempt failed'});
          let reply;api=()=>new Promise(resolve=>reply=resolve);
          const installing=$('app-update-install').onclick();
          const oldFailure={requestId:oldId,targetVersion:'0.22.1',stage:'failed',error:'late previous failure'};
          WorkspaceAppUpdates.handoffChanged(oldFailure,false);
          assert.equal($('app-update-title').textContent,'업데이트하고 있어요');
          reply({...available,status:'launching',attemptId:newId});await installing;
          WorkspaceAppUpdates.handoffChanged({...oldFailure,stage:'waiting'},false);
          WorkspaceAppUpdates.handoffChanged(oldFailure,false);
          assert.equal($('app-update-title').textContent,'업데이트하고 있어요');
          assert.equal($('app-update-dialog').dataset.progress,'true');
          WorkspaceAppUpdates.handoffChanged({...oldFailure,requestId:newId,error:'current attempt failed'},false);
          assert.equal($('app-update-title').textContent,'업데이트 실패');
          assert.equal($('app-update-status').textContent,'current attempt failed');
          // Reset the old known identity before a new install's POST returns.
          WorkspaceAppUpdates.observe({...available,status:'error',attemptId:newId,error:'current attempt failed'});
          api=()=>new Promise(resolve=>reply=resolve);
          const retrying=$('app-update-install').onclick();
          WorkspaceAppUpdates.handoffChanged({...oldFailure,requestId:newId},false);
          assert.equal($('app-update-title').textContent,'업데이트하고 있어요');
          reply({...available,status:'downloading',attemptId:null});await retrying;
          WorkspaceAppUpdates.handoffChanged({...oldFailure,requestId:'c'.repeat(32)},false);
          assert.equal($('app-update-title').textContent,'업데이트하고 있어요');
        })()""", AVAILABLE)

    def test_unknown_terminal_waits_for_authoritative_failure_without_identity_guess(self):
        self.run_case(r"""(async()=>{
          api=async()=>({...available,status:'launching',attemptId:'malformed'});await $('app-update-install').onclick();
          WorkspaceAppUpdates.handoffChanged({requestId:'f'.repeat(32),targetVersion:'0.22.1',stage:'failed'},false);
          assert.equal($('app-update-title').textContent,'업데이트하고 있어요');
          WorkspaceAppUpdates.observe({...available,status:'error',error:'실행기가 실패했습니다.'});
          assert.equal($('app-update-title').textContent,'업데이트 실패');
          assert.equal($('app-update-status').textContent,'실행기가 실패했습니다.');
          assert.equal($('app-update-dialog').dataset.progress,'false');
        })()""", AVAILABLE)

    def test_cancelled_update_has_no_failure_notification_and_can_be_explicitly_restarted(self):
        self.run_case(r"""(async()=>{
          const notices=[];toast=message=>notices.push(message);
          api=async()=>({...available,status:'launching',attemptId:'f'.repeat(32)});await $('app-update-install').onclick();$('app-update-dismiss').onclick();
          WorkspaceAppUpdates.handoffChanged({requestId:'f'.repeat(32),targetVersion:'0.22.1',stage:'cancelled'},false);
          assert.equal($('app-update-title').textContent,'업데이트 취소됨');assert.equal($('app-update-activity').hidden,true);
          assert.equal($('app-update-sidebar-label').textContent,'업데이트 취소됨');
          assert.equal($('app-update-dialog-retry').hidden,true);assert.equal($('app-update-install').disabled,true);
          WorkspaceAppUpdates.observe({...available,status:'cancelled',error:'버전 전환을 취소했습니다.'});
          assert.equal($('app-update-install').disabled,false);assert.equal(notices.length,0);
          const calls=[];api=async(path,data)=>{calls.push(data);return {...available,status:'downloading'};};
          await $('app-update-install').onclick();assert.equal(calls.length,1);assert.equal(calls[0].action,'install');
        })()""", AVAILABLE)

    def test_status_read_failure_is_unknown_not_failed_and_retry_reads_only(self):
        self.run_case(r"""(async()=>{
          api=async()=>({...available,status:'launching'});await $('app-update-install').onclick();$('app-update-dismiss').onclick();
          const calls=[];api=async(path,data)=>{calls.push(data);throw Error('상태 연결 끊김');};
          await runUpdateTimer();assert.equal($('app-update-title').textContent,'업데이트 상태 확인 필요');
          assert.equal($('app-update-sidebar-label').textContent,'업데이트 상태 확인 필요');
          assert.equal($('app-update-activity').hidden,true);assert.equal($('app-update-stages').hidden,true);
          assert.equal($('app-update-install').disabled,true);assert.equal($('app-update-dialog-retry').disabled,false);
          api=async(path,data)=>{calls.push(data);return {...available,status:'launching'};};
          await $('app-update-dialog-retry').onclick();assert.deepEqual(calls,[undefined,undefined]);
          assert.equal($('app-update-title').textContent,'업데이트하고 있어요');assert.equal($('app-update-activity').hidden,false);
        })()""", AVAILABLE)

    def test_progress_transfers_to_capture_in_same_turn_and_preserves_drafts(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='보관할 초안';attachments=['keep.csv'];
          openSettings();$('app-update-notes-open').onclick();api=async()=>({...available,status:'ready',progress:100});
          await $('app-update-install').onclick();
          assert.equal($('settings-dialog').open,false);assert.equal($('app-update-dialog').open,true);
          const id='a'.repeat(32),calls=[];
          api=async(path,data)=>{calls.push({path,data});assert.equal($('app-update-dialog').open,false);
            assert.equal($('upgrade-dialog').open,true);
            return {ok:true,upgrade:{requestId:id,targetVersion:'0.22.1',stage:'captured',revision:2}};};
          await WorkspaceUpgrade.observe({requestId:id,targetVersion:'0.22.1',stage:'capture',revision:1},{});
          assert.equal(calls.length,1);assert.equal(calls[0].data.action,'capture');
          assert.equal(WorkspaceUpgrade.isLocked(),true);assert.equal($('app-update-activity').hidden,true);
          assert.match($('upgrade-detail').textContent,/보관했어요/);
          assert.equal($('prompt').value,'보관할 초안');assert.deepEqual(attachments,['keep.csv']);
          await WorkspaceUpgrade.observe({requestId:id,targetVersion:'0.22.1',stage:'committing',revision:3},{});
          assert.equal($('upgrade-title').textContent,'새 버전으로 다시 시작합니다');
          assert.equal($('upgrade-cancel').disabled,true);
        })()""", AVAILABLE)

    def test_return_to_work_retains_status_without_cancelling_update(self):
        self.run_case(r"""(async()=>{
          api=async()=>({...available,status:'ready',progress:100});await $('app-update-install').onclick();
          const id='a'.repeat(32);WorkspaceAppUpdates.observe({...available,status:'launching',progress:100});
          await WorkspaceUpgrade.observe({requestId:id,targetVersion:'0.22.1',stage:'waiting',revision:1},{});
          assert.equal($('app-update-dialog').open,true);assert.match($('app-update-dialog-status').textContent,/진행 중인 업무/);
          assert.equal($('app-update-dialog-progress-wrap').hidden,true);
          const calls=[];api=async(path,data)=>{calls.push(data);return {...available,status:'launching'};};
          $('app-update-dismiss').onclick();
          assert.equal($('app-update-activity').hidden,false);assert.match($('app-update-activity-detail').textContent,/완료 후 다시 시작/);
          assert.equal(WorkspaceUpgrade.isLocked(),false);assert.equal(calls.length,0);
          $('app-update-activity-open').onclick();assert.equal($('app-update-dialog').open,true);
          assert.equal($('app-update-activity').hidden,true);assert.equal(calls.length,0);
        })()""", AVAILABLE)

    def test_cancel_after_progress_transfer_restores_accessible_sidebar_opener(self):
        self.run_case(r"""(async()=>{
          $('app-update-dismiss').onclick();$('app-update-sidebar-badge').focus();$('app-update-sidebar-badge').onclick();
          api=async()=>({...available,status:'ready',attemptId:'d'.repeat(32)});await $('app-update-install').onclick();
          const id='d'.repeat(32);
          api=async(path,data)=>({ok:true,upgrade:{requestId:id,targetVersion:'0.22.1',
            stage:data.action==='capture'?'captured':'cancelled',revision:data.action==='capture'?2:3}});
          await WorkspaceUpgrade.observe({requestId:id,targetVersion:'0.22.1',stage:'capture',revision:1},{});
          assert.equal($('upgrade-dialog').open,true);await WorkspaceUpgrade.cancel();
          assert.equal($('upgrade-dialog').open,false);assert.equal(document.activeElement,$('app-update-sidebar-badge'));
          assert.equal($('app-update-title').textContent,'업데이트 취소됨');
          assert.equal($('app-update-activity').hidden,true);assert.equal($('app-update-stages').hidden,true);
          assert.equal($('app-update-dialog').dataset.progress,'false');
        })()""", AVAILABLE)

    def test_updater_owned_dialog_does_not_bypass_another_human_dialog(self):
        self.run_case(r"""(async()=>{
          api=async()=>({...available,status:'ready'});await $('app-update-install').onclick();
          showDialog('action-dialog');let calls=0;api=async()=>{calls++;};
          await WorkspaceUpgrade.observe({requestId:'b'.repeat(32),targetVersion:'0.22.1',stage:'capture',revision:1},{});
          assert.equal(calls,0);assert.equal(WorkspaceUpgrade.isLocked(),false);
          assert.equal($('action-dialog').open,true);assert.equal($('app-update-dialog').open,true);
        })()""", AVAILABLE)

    def test_new_settings_opened_during_waiting_is_not_closed_by_later_polls(self):
        self.run_case(r"""(async()=>{
          openSettings();$('app-update-notes-open').onclick();api=async()=>({...available,status:'ready'});
          await $('app-update-install').onclick();$('app-update-dismiss').onclick();openSettings();
          WorkspaceAppUpdates.observe({...available,status:'launching'});
          assert.equal($('settings-dialog').open,true);assert.equal($('app-update-dialog').open,false);
        })()""", AVAILABLE)

    def test_update_completed_only_after_restore_ack_and_known_version_transition(self):
        self.run_case(r"""(async()=>{
          const notices=[];toast=message=>notices.push(message);
          const restore={requestId:'c'.repeat(32),sourceVersion:'0.22.0',targetVersion:'0.22.1',snapshot:{sessionId:null,drafts:[]}};
          let ack;api=()=>new Promise(resolve=>ack=resolve);
          const restoring=WorkspaceUpgrade.bootstrap({upgradeRestore:restore});
          for(let i=0;i<12;i++)await Promise.resolve();assert.equal(notices.length,0);
          ack({ok:true});await restoring;
          assert.equal(notices.length,1);assert.match(notices[0],/0.22.1 업데이트를 마쳤어요/);
          assert.equal(WorkspaceAppUpdates.completed({...restore,sourceVersion:undefined}),false);
          assert.equal(WorkspaceAppUpdates.completed({...restore,sourceVersion:'0.22.1'}),false);
          assert.equal(WorkspaceAppUpdates.completed({...restore,executionMode:'administrator'}),false);
          assert.equal(notices.length,1);
        })()""")

    def test_uncertain_install_reply_requires_status_read_before_an_explicit_retry(self):
        self.run_case(r"""(async()=>{
          toast=()=>{};
          const calls=[];api=async(path,data)=>{calls.push(data);throw Error('lost connection');};
          await $('app-update-install').onclick();await $('app-update-install').onclick();
          assert.equal(calls.length,1);assert.equal($('app-update-install').disabled,true);
          api=async(path,data)=>{calls.push(data);return available;};await $('app-update-check').onclick();
          assert.equal(calls[1],undefined);assert.equal($('app-update-install').disabled,false);
          assert.equal(calls.length,2);assert.equal(updateTimers.size,1);
        })()""", AVAILABLE)

    def test_async_install_failure_notifies_once_after_dialog_close_and_retry_can_notify_again(self):
        self.run_case(r"""(async()=>{
          const notices=[];toast=message=>notices.push(message);
          openSettings();$('app-update-notes-open').onclick();api=async()=>({...available,status:'ready'});
          await $('app-update-install').onclick();assert.equal($('settings-dialog').open,false);$('app-update-dismiss').onclick();
          const failure={...available,status:'error',error:'새 버전 전환을 취소했습니다.'};
          api=async()=>failure;await runUpdateTimer();
          assert.equal(notices.length,1);assert.match(notices[0],/설정의 ‘앱 업데이트’/);
          assert.match(notices[0],/다시 시도/);assert.equal($('app-update-install').disabled,false);
          WorkspaceAppUpdates.observe(failure);assert.equal(notices.length,1);assert.equal(updateTimers.size,0);
          openSettings();$('app-update-notes-open').onclick();api=async()=>({...available,status:'launching'});
          await $('app-update-install').onclick();$('app-update-dismiss').onclick();api=async()=>failure;await runUpdateTimer();
          assert.equal(notices.length,2);assert.notEqual($('app-update-dialog').open,true);
          assert.equal(updateTimers.size,0);
        })()""", AVAILABLE)

    def test_background_check_failure_and_visible_install_failure_do_not_toast(self):
        self.run_case(r"""(async()=>{
          const notices=[];toast=message=>notices.push(message);
          const failure={...available,status:'error',error:'연결을 확인해 주세요.'};
          WorkspaceAppUpdates.observe(failure);assert.equal(notices.length,0);
          api=async()=>failure;await $('app-update-check').onclick();assert.equal(notices.length,0);
          openSettings();$('app-update-notes-open').onclick();
          await $('app-update-install').onclick();assert.equal(notices.length,0);
          assert.equal($('app-update-dialog').open,true);assert.equal($('app-update-dialog-retry').hidden,false);
          assert.match($('app-update-dialog-status').textContent,/연결을 확인/);
        })()""")

    def test_uncertain_install_notice_does_not_repeat_when_read_confirms_failure(self):
        self.run_case(r"""(async()=>{
          const notices=[];toast=message=>notices.push(message);
          openSettings();$('app-update-notes-open').onclick();let reject;
          api=()=>new Promise((resolve,fail)=>reject=fail);
          const pending=$('app-update-install').onclick();$('app-update-dismiss').onclick();$('settings-close').onclick();
          reject(Error('connection lost'));await pending;
          assert.equal(notices.length,1);assert.match(notices[0],/지금 확인/);
          api=async()=>({...available,status:'error',error:'새 버전을 실행하지 못했습니다.'});
          await runUpdateTimer();assert.equal(notices.length,1);assert.equal(updateTimers.size,0);
          assert.equal($('app-update-install').disabled,false);
        })()""", AVAILABLE)

    def test_read_failure_and_configure_failure_preserve_known_version_and_preference(self):
        self.run_case(r"""(async()=>{
          api=async()=>{throw Error('연결 실패');};$('app-update-auto').checked=false;
          await $('app-update-auto').onchange();assert.equal($('app-update-auto').checked,true);
          assert.equal($('app-update-current').textContent,'0.22.0');assert.equal($('app-update-retry').hidden,false);
          api=async(path,data)=>{assert.equal(data,undefined);return current;};await $('app-update-retry').onclick();
          assert.equal($('app-update-retry').hidden,true);assert.equal($('app-update-status').textContent,'최신 버전을 사용하고 있어요.');
          WorkspaceAppUpdates.stop();assert.equal(updateTimers.size,0);
        })()""")

    def test_shipped_markup_has_accessible_update_dialog_without_external_release_link(self):
        page = (ROOT / "local_app/web/index.html").read_text(encoding="utf-8")
        script = (ROOT / "local_app/web/app-updates.js").read_text(encoding="utf-8")
        css = (ROOT / "local_app/web/app-updates.css").read_text(encoding="utf-8")
        self.assertLess(page.index('/app-updates.js'), page.index('/app.js'))
        self.assertIn('/app-updates.css', page)
        self.assertIn('aria-labelledby="app-update-title"', page)
        self.assertNotIn('app-update-release-link', page)
        self.assertNotIn('app-update-release-link', script)
        self.assertNotIn('github.com/bongG-moon/workspace_local/releases/tag/', script)
        self.assertIn('진행 중인 업무가 있으면 완료를 기다리거나, ‘작업 중지 후 업데이트’를 선택할 수 있습니다. 작성 중인 내용과 첨부 자료는 보관합니다.', page)
        self.assertIn('white-space:pre-wrap', css)
        self.assertNotIn('innerHTML', script)
        self.assertNotIn('setInterval(', script)

    def test_shipped_sidebar_indicator_is_an_independent_button_before_settings(self):
        page = (ROOT / "local_app/web/index.html").read_text(encoding="utf-8")
        button = re.search(r'<button\b[^>]*\bid="app-update-sidebar-badge"[^>]*>(.*?)</button>', page, re.S)
        self.assertIsNotNone(button)
        self.assertIn('type="button"', button.group())
        self.assertIn('aria-haspopup="dialog"', button.group())
        self.assertIn('aria-controls="app-update-dialog"', button.group())
        self.assertIn('aria-label="새 버전 업데이트"', button.group())
        self.assertIn(' hidden', button.group())
        self.assertIn('<svg', button.group(1))
        self.assertIn('id="app-update-sidebar-label"', button.group(1))
        self.assertIn('신규 버전 업데이트', button.group(1))
        self.assertNotIn('tabindex="-1"', button.group())
        settings = re.search(r'<button\b[^>]*\bid="settings-open"[^>]*>.*?</button>', page, re.S)
        self.assertIsNotNone(settings)
        self.assertNotIn('app-update-sidebar-badge', settings.group())
        self.assertLess(button.start(), settings.start())
        self.assertLess(button.end(), page.index('id="llm-usage"'))
        # The update row precedes the usage card and collapses out of layout
        # when hidden, so the flexible task list retains the available height.
        class Structure(HTMLParser):
            def __init__(self):
                super().__init__()
                self.stack = []
                self.update_parent = None

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if attrs.get('id') == 'app-update-sidebar-badge':
                    self.update_parent = self.stack[-1] if self.stack else None
                if tag not in {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
                               'link', 'meta', 'param', 'source', 'track', 'wbr', 'use', 'path',
                               'stop', 'circle', 'rect'}:
                    self.stack.append((tag, attrs))

            def handle_endtag(self, tag):
                for index in range(len(self.stack) - 1, -1, -1):
                    if self.stack[index][0] == tag:
                        del self.stack[index:]
                        break

        structure = Structure()
        structure.feed(page)
        self.assertIsNotNone(structure.update_parent)
        self.assertEqual(structure.update_parent[0], 'div')
        self.assertIn('sidebar-footer', structure.update_parent[1].get('class', '').split())
        self.assertIn('id="app-update-settings-badge"', page)


if __name__ == "__main__":
    unittest.main()
