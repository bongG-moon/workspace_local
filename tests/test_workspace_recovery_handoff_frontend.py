"""Explicit retained-history recovery, with stale-response and consent guards."""
from pathlib import Path
import runpy
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')
HARNESS = runpy.run_path(str(ROOT / 'tests/test_workspace_recovery_frontend.py'))['HARNESS']
PREPARE = r'''
active={...active,workspace:'C:/new',trusted:true,hasHistory:true};
const available={workspace:'C:/new',status:'available',canRecover:false,canRecreate:false,canHandoff:true};
const note={workspace:'C:/new',sourceTitle:'이전 업무',summary:'진행한 일\n- 보관된 초안 확인',confirmationToken:'handoff-token'};
const child={id:'child',workspace:'C:/new',kind:'work',trusted:true,sessionId:null,messages:[],handoff:{sourceTaskId:'A',sourceTitle:'이전 업무',summary:note.summary}};
const commit=()=> $('handoff-form').onsubmit({preventDefault(){}});
handler=async(path,body)=>path.startsWith('/api/session/workspace-status')?available:
  path==='/api/session/recovery-handoff-preview'?note:{ok:true,session:child};
'''


@unittest.skipUnless(NODE, 'Node.js is required')
class RecoveryHandoffFrontendTests(unittest.TestCase):
    def run_case(self, script, prepare=True):
        result = subprocess.run([NODE, '-', str(ROOT / 'local_app/web/workspace-recovery.js'),
                                 (PREPARE if prepare else '') + script],
                                input=HARNESS, text=True, encoding='utf-8', capture_output=True, timeout=10)
        self.assertEqual(0, result.returncode, result.stderr or result.stdout)

    def test_recovered_folder_offers_retained_history_preview_without_starting_task(self):
        self.run_case(r'''
          ui.selected();await settle();assert.equal($('notice').hidden,false);
          assert.equal($('open').textContent,'기록으로 새 대화');
          assert.equal(ui.needsRecovery(),false);
          $('open').onclick();await settle();
          assert.equal($('handoff-dialog').open,true);
          assert.equal($('handoff-summary').textContent,note.summary);
          assert.equal($('handoff-apply').disabled,false);
          assert.equal(requests.filter(r=>r.path==='/api/session/recovery-handoff').length,0);
          assert.equal(requests.filter(r=>['/api/connect','/api/send'].includes(r.path)).length,0);
          assert.equal(active.id,'A');assert.equal(handed.length,0);
        ''')

    def test_summary_is_plain_text_and_confirmation_selects_new_task(self):
        self.run_case(r'''
          note.summary='<img src=x onerror=alert(1)>\n[old](private.txt)';
          await ui.openHandoff();assert.equal($('handoff-summary').textContent,note.summary);
          assert.equal($('handoff-summary').innerHTML,undefined);
          await commit();assert.equal(handed.length,1);assert.equal(active.id,'child');
          assert.equal($('handoff-dialog').open,false);
          assert.deepEqual(requests.find(r=>r.path==='/api/session/recovery-handoff').body,{id:'A',confirmationToken:'handoff-token'});
          assert.equal(requests.filter(r=>['/api/connect','/api/send'].includes(r.path)).length,0);
        ''')

    def test_excerpt_is_labeled_and_literal_until_user_confirms(self):
        self.run_case(r'''
          note.summaryMethod='app-excerpt';
          note.summary='앱 기록 발췌\n<img src=x onerror=alert(1)>\n[old](private.txt)';
          note.notice='<script>untrusted notice</script>';
          await ui.openHandoff();
          assert.equal($('handoff-summary').textContent,note.summary);
          assert.equal($('handoff-summary').innerHTML,undefined);
          assert.match($('handoff-status').textContent,/Claude 요약 대신.*발췌/);
          assert.equal($('handoff-status').textContent.includes(note.notice),false);
          assert.equal($('handoff-apply').disabled,false);assert.equal(handed.length,0);
          assert.equal(requests.filter(r=>r.path==='/api/session/recovery-handoff').length,0);
          await commit();assert.equal(handed.length,1);
          assert.equal(requests.filter(r=>['/api/connect','/api/send'].includes(r.path)).length,0);
        ''')

    def test_claude_and_legacy_summary_keep_normal_status(self):
        for method in ('undefined', "'claude'"):
            with self.subTest(method=method):
                self.run_case(r'''
                  note.summaryMethod='app-excerpt';await ui.openHandoff();
                  assert.match($('handoff-status').textContent,/발췌/);
                  note.summaryMethod=''' + method + r''';
                  $('handoff-retry').onclick();await settle();
                  assert.equal($('handoff-status').textContent,'');
                  assert.equal($('handoff-summary').textContent,note.summary);
                  assert.equal($('handoff-apply').disabled,false);
                ''')

    def test_invalid_summary_method_cannot_be_confirmed(self):
        for method in ("'future-method'", 'null', '1', '{}', "['claude']"):
            with self.subTest(method=method):
                self.run_case(r'''
                  note.summaryMethod=''' + method + r''';await ui.openHandoff();
                  assert.equal($('handoff-apply').disabled,true);await commit();
                  assert.equal($('handoff-summary').textContent,'');
                  assert.equal($('handoff-status').textContent,'');
                  assert.equal(handed.length,0);assert.match($('handoff-message').textContent,/다시 정리/);
                ''')

    def test_opted_in_folder_recovery_previews_only_after_trust_and_success(self):
        self.run_case(r'''
          active={...active,workspace:'C:/old',hasHistory:true,trusted:false};
          handler=async(path,body)=>path.startsWith('/api/session/workspace-status')?
            (active.workspace==='C:/old'?missing:available):
            path==='/api/session/workspace-recover'?{ok:true,session:{...active,workspace:body.workspace,trusted:true}}:note;
          await ui.open();assert.equal($('handoff-option').hidden,false);assert.equal($('handoff-choice').checked,true);
          $('path').value='C:/new';$('path').oninput();await submit();
          assert.equal(requests.filter(r=>r.path==='/api/session/recovery-handoff-preview').length,0);
          acceptTrust();await submit();assert.equal(applied.length,1);
          assert.equal($('dialog').open,false);assert.equal($('handoff-dialog').open,true);
          assert.equal(active.id,'A');assert.equal(active.trusted,true);
          assert.equal(requests.filter(r=>r.path==='/api/session/recovery-handoff').length,0);
        ''')

    def test_opt_out_keeps_native_recovery_path(self):
        self.run_case(r'''
          active={...active,workspace:'C:/old',hasHistory:true};
          handler=async(path,body)=>path.startsWith('/api/session/workspace-status')?missing:
            {ok:true,session:{...active,workspace:body.workspace,trusted:true}};
          await ui.open();$('handoff-choice').checked=false;
          $('path').value='C:/new';$('path').oninput();await confirm();
          assert.equal(applied.length,1);assert.equal(active.id,'A');
          assert.equal($('handoff-dialog').open,false);
          assert.equal(requests.filter(r=>r.path.includes('recovery-handoff')).length,0);
        ''')

    def test_retry_sends_fresh_request_and_confirmed_child_is_only_reopened(self):
        self.run_case(r'''
          note.summaryMethod='app-excerpt';
          await ui.openHandoff();const first=requests.at(-1).body;
          assert.equal($('handoff-title').textContent,'기록으로 새 대화');
          assert.match($('handoff-explainer').textContent,/새 대화를 준비/);
          assert.equal(first.refresh,undefined);assert.match(first.requestId,/^[a-f0-9]{32}$/);
          handler=async(path,body)=>path.endsWith('-preview')?
            {...note,summary:'정리 완료',confirmationToken:'fresh',summaryMethod:'claude'}:{ok:true,session:child};
          $('handoff-retry').onclick();$('handoff-retry').onclick();await settle();
          const retry=requests.at(-1).body;assert.equal(retry.refresh,true);
          assert.notEqual(first.requestId,retry.requestId);
          assert.equal(requests.filter(r=>r.path.endsWith('-preview')).length,2);
          assert.equal($('handoff-summary').textContent,'정리 완료');
          await commit();assert.equal(requests.at(-1).body.confirmationToken,'fresh');
          assert.equal(requests.filter(r=>r.path.endsWith('-cancel')).length,0);
        ''')
        self.run_case(r'''
          handler=async path=>path.includes('workspace-status')?available:
            path.endsWith('-preview')?{...note,reused:true}:{ok:true,reused:true,session:child};
          await ui.openHandoff();assert.equal($('handoff-retry').hidden,true);
          assert.equal($('handoff-title').textContent,'복구한 대화 이어가기');
          assert.match($('handoff-explainer').textContent,/기존 대화/);
          assert.doesNotMatch($('handoff-summary').attrs['aria-label'],/새 대화/);
          assert.equal($('handoff-apply').textContent,'기존 대화 열기');
          await commit();assert.match(messages.at(-1),/이전에 복구한 대화/);
        ''')

    def test_preview_failure_can_retry_after_folder_was_recovered(self):
        self.run_case(r'''
          handler=async path=>path.startsWith('/api/session/workspace-status')?available:Promise.reject(Error('요약을 정리하지 못했어요'));
          await ui.openHandoff();assert.equal($('handoff-dialog').open,true);
          assert.match($('handoff-message').textContent,/정리하지 못/);
          assert.equal($('handoff-apply').disabled,true);assert.equal($('handoff-retry').disabled,false);
          handler=async()=>note;$('handoff-retry').onclick();await settle();
          assert.equal($('handoff-message').textContent,'');assert.equal($('handoff-summary').textContent,note.summary);
          assert.equal($('handoff-apply').disabled,false);
        ''')

    def test_cancel_ignores_late_preview_and_never_commits(self):
        self.run_case(r'''
          let resolve,signal;
          handler=(path,body,s)=>path.startsWith('/api/session/workspace-status')?Promise.resolve(available):
            path.endsWith('-cancel')?Promise.resolve({ok:true}):new Promise(r=>{resolve=r;signal=s;});
          const pending=ui.openHandoff();await settle();
          $('handoff-cancel').onclick();assert.equal(signal.aborted,true);
          const preview=requests.find(r=>r.path.endsWith('-preview')).body;
          assert.match(preview.requestId,/^[a-f0-9]{32}$/);
          assert.deepEqual(requests.find(r=>r.path.endsWith('-cancel')).body,{id:'A',requestId:preview.requestId});
          resolve(note);await pending;assert.equal($('handoff-dialog').open,false);
          assert.equal($('handoff-summary').textContent,'');assert.equal(handed.length,0);
          assert.equal(requests.filter(r=>r.path==='/api/session/recovery-handoff').length,0);
        ''')

    def test_immediate_reopen_waits_for_its_cancel_and_ignores_old_close_event(self):
        self.run_case(r'''
          let release,late,previews=0;
          handler=async path=>{
            if (path.includes('workspace-status')) return available;
            if (path.endsWith('-cancel')) return new Promise(r=>release=r);
            if (previews++===0) return new Promise(r=>late=r);
            return {...note,summary:'새 정리'};
          };
          const first=ui.openHandoff();await settle();
          $('handoff-cancel').onclick();const second=ui.openHandoff();await settle();
          assert.equal(previews,1);
          release({cancelled:true});await second;
          assert.equal(previews,2);assert.equal($('handoff-dialog').open,true);
          $('handoff-dialog').onclose();late(note);await first;
          assert.equal($('handoff-summary').textContent,'새 정리');
          assert.equal($('handoff-apply').disabled,false);
          assert.equal(requests.filter(r=>r.path.endsWith('-cancel')).length,1);
        ''')

    def test_selection_change_ignores_late_preview(self):
        self.run_case(r'''
          let resolve;handler=path=>path.startsWith('/api/session/workspace-status')?Promise.resolve(available):
            path.endsWith('-cancel')?Promise.resolve({ok:true}):new Promise(r=>resolve=r);
          const pending=ui.openHandoff();await settle();
          active={id:'B',kind:'work',workspace:'C:/B',generation:2};ui.reset();resolve(note);await pending;
          assert.equal(active.id,'B');assert.equal($('handoff-dialog').open,false);
          assert.equal($('handoff-summary').textContent,'');assert.equal($('notice').hidden,true);
        ''')

    def test_commit_guard_prevents_double_submit_or_escape_dismissal(self):
        self.run_case(r'''
          await ui.openHandoff();let resolve;handler=()=>new Promise(r=>resolve=r);
          const pending=commit();await commit();
          assert.equal(requests.filter(r=>r.path==='/api/session/recovery-handoff').length,1);
          let prevented=0;$('handoff-dialog').oncancel({preventDefault(){prevented++;}});assert.equal(prevented,1);
          $('handoff-cancel').onclick();assert.equal($('handoff-dialog').open,true);
          resolve({ok:true,session:child});await pending;assert.equal(handed.length,1);
        ''')

    def test_late_commit_response_does_not_switch_new_selected_task(self):
        self.run_case(r'''
          await ui.openHandoff();let resolve;handler=()=>new Promise(r=>resolve=r);const pending=commit();
          active={id:'B',kind:'work',workspace:'C:/B',generation:2};ui.reset();
          resolve({ok:true,session:child});await pending;
          assert.equal(active.id,'B');assert.equal(handed.length,0);
          assert.equal($('notice').hidden,true);
        ''')

    def test_expired_confirmation_drops_preview_and_requires_refresh(self):
        self.run_case(r'''
          await ui.openHandoff();handler=async()=>{throw Error('대화가 변경됐어요. 다시 정리해 주세요.');};await commit();
          assert.equal(handed.length,0);assert.equal($('handoff-dialog').open,true);
          assert.equal($('handoff-summary').textContent,'');assert.equal($('handoff-apply').disabled,true);
          assert.equal($('handoff-retry').disabled,false);assert.match($('handoff-message').textContent,/다시 정리/);
        ''')

    def test_wrong_target_or_incomplete_preview_cannot_be_confirmed(self):
        for value in ("{...note,workspace:'C:/other'}", "{...note,confirmationToken:null}",
                      "{...note,summary:'x'.repeat(5001)}", "{...note,summary:''}"):
            with self.subTest(value=value):
                self.run_case(r'''
                  handler=async path=>path.startsWith('/api/session/workspace-status')?available:''' + value + r''';
                  await ui.openHandoff();assert.equal($('handoff-apply').disabled,true);await commit();
                  assert.equal(handed.length,0);assert.match($('handoff-message').textContent,/다시 정리/);
                ''')

    def test_commit_rejects_wrong_parent_or_workspace(self):
        for value in ("{...child,id:'A'}", "{...child,workspace:'C:/other'}",
                      "{...child,trusted:false}", "{...child,handoff:{sourceTaskId:'B'}}"):
            with self.subTest(value=value):
                self.run_case(r'''
                  await ui.openHandoff();handler=async()=>({ok:true,session:''' + value + r'''});await commit();
                  assert.equal(handed.length,0);assert.equal(active.id,'A');
                  assert.equal($('handoff-apply').disabled,true);
                ''')

    def test_untrusted_or_blocked_workspace_cannot_request_summary(self):
        for status in ("{...available,pendingTrust:true}",
                       "{...available,canHandoff:false,handoffReason:'다른 업무가 사용 중이에요'}"):
            with self.subTest(status=status):
                self.run_case(r'''
                  handler=async()=>(''' + status + r''');await ui.openHandoff();
                  assert.equal($('handoff-dialog').open,false);assert.equal(messages.length,1);
                  assert.equal(requests.filter(r=>r.path.includes('recovery-handoff')).length,0);
                ''')

    def test_missing_session_error_refreshes_current_task_only(self):
        self.run_case(r'''
          ui.failure({code:'resume_session_not_found'},'B');await settle();assert.equal(requests.length,0);
          ui.failure({code:'resume_session_not_found'},'A');await settle();assert.equal(requests.length,1);
          assert.equal($('open').textContent,'기록으로 새 대화');
        ''')

    def test_cleanup_wait_stays_visible_and_can_be_rechecked_without_polling(self):
        self.run_case(r'''
          handler=async()=>({...available,canHandoff:false,hasHandoffHistory:true,handoffReason:'이전 연결의 종료를 확인한 뒤 다시 시도해 주세요.'});
          ui.selected();await settle();assert.equal($('notice').hidden,false);
          assert.match($('text').textContent,/이전 연결/);assert.equal($('open').textContent,'다시 확인');
          assert.equal(requests.length,1);
          handler=async()=>available;$('open').onclick();await settle();
          assert.equal($('open').textContent,'기록으로 새 대화');assert.equal(requests.length,2);
          handler=async()=>({...available,canHandoff:false,hasHandoffHistory:false,handoffReason:'보관된 대화가 없어요.'});
          ui.selected();await settle();assert.equal($('notice').hidden,true);
        ''')

    def test_created_child_navigation_failure_is_reported_after_dialog_closes(self):
        self.run_case(r'''
          await ui.openHandoff();navigateHandoff=async()=>{throw Error('navigation unavailable');};await commit();
          assert.equal($('handoff-dialog').open,false);assert.equal(active.id,'A');
          assert.equal(requests.filter(r=>r.path==='/api/session/recovery-handoff').length,1);
          assert.equal(messages.length,1);assert.match(messages[0],/만들었지만 화면을 열지 못/);
          assert.equal(messages[0].includes('navigation unavailable'),false);
        ''')


if __name__ == '__main__':
    unittest.main()
