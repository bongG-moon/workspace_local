"""Explicit consent and stale-selection guards for external result file actions."""
from pathlib import Path
import subprocess
import unittest

from tests.test_workspace_frontend_state import HARNESS, NODE


ROOT = Path(__file__).resolve().parents[1]
SETUP = r"""
active={id:'A',title:'업무 A',workspace:'C:/fixture/A',state:'done',trusted:true};
sessions=[{...active}];
const externalPath='D:/skill output/<보고서>.txt';
const confirmationError=()=>Object.assign(Error('파일 확인이 필요합니다.'),{
  code:'external_result_confirmation_required',
  resultFile:{token:'one-file-token',path:externalPath,name:'<보고서>.txt'}});
const settle=async()=>{for(let i=0;i<12;i++)await Promise.resolve();};
"""


@unittest.skipUnless(NODE, "Node.js is required for external result file UI checks")
class WorkspaceExternalResultFrontendTests(unittest.TestCase):
    def run_case(self, script):
        result = subprocess.run(
            [NODE, '-', str(ROOT / 'local_app/web/app.js'), SETUP + script],
            input=HARNESS, text=True, encoding='utf-8', capture_output=True, timeout=10,
        )
        self.assertEqual(0, result.returncode, result.stderr or result.stdout)

    def test_api_preserves_proposal_but_background_reads_do_not_prompt(self):
        self.run_case(r"""(async()=>{
          const calls=[];
          fetch=async(path,options)=>{calls.push({path,options});return {
            ok:false,status:403,json:async()=>({error:'파일 확인이 필요합니다.',
              code:'external_result_confirmation_required',resultFile:confirmationError().resultFile})};};
          confirmAction=()=>{throw Error('Background API reads must not request consent');};
          await assert.rejects(api('/api/preview?id=A&path=external'),error=>{
            assert.equal(error.code,'external_result_confirmation_required');
            assert.equal(error.resultFile.token,'one-file-token');
            assert.equal(error.resultFile.path,externalPath);return true;
          });
          assert.equal(calls.length,1);assert.equal(calls[0].options.method,undefined);
        })()""")

    def test_preview_waits_for_explicit_consent_then_grant_before_one_retry(self):
        self.run_case(r"""(async()=>{
          const calls=[];let granted=false,releaseGrant;
          api=async(path,body)=>{
            calls.push({path,body});
            if(path==='/api/result-file-access'){
              await new Promise(resolve=>releaseGrant=resolve);granted=true;return {ok:true};
            }
            if(!granted)throw confirmationError();
            return {kind:'text',name:'<보고서>.txt',text:'result contents'};
          };
          const opening=preview(externalPath);await settle();
          assert.equal(calls.length,1);assert.equal($('action-dialog').open,true);
          assert.equal($('action-title').textContent,'작업 폴더 밖의 결과 파일');
          assert.equal($('action-confirm').textContent,'이 파일 열기');
          assert.ok($('action-message').textContent.includes(externalPath));
          assert.equal($('action-message').children.length,0);
          assert.equal(previewData,null);
          $('action-confirm').onclick();await settle();
          assert.equal(calls.length,2);assert.equal(calls[1].path,'/api/result-file-access');
          assert.deepEqual(calls[1].body,{id:'A',token:'one-file-token'});
          assert.equal(previewData,null);
          releaseGrant();await opening;
          assert.equal(calls.length,3);assert.equal(calls[2].path,calls[0].path);
          assert.equal(previewData.text,'result contents');
        })()""")

    def test_cancel_closes_pending_preview_without_grant_or_second_read(self):
        self.run_case(r"""(async()=>{
          const calls=[];api=async(path,body)=>{calls.push({path,body});throw confirmationError();};
          const opening=preview(externalPath);await settle();
          assert.equal($('action-dialog').open,true);$('action-cancel').onclick();await opening;
          assert.equal(calls.length,1);assert.equal(previewData,null);assert.equal(previewContext,null);
          assert.equal($('preview-dialog').open||false,false);
        })()""")

    def test_open_action_preserves_captured_task_path_action_and_only_retries_once(self):
        self.run_case(r"""(async()=>{
          const calls=[];let grants=0,prompts=0;
          confirmAction=async()=>{prompts++;return true;};
          api=async(path,body)=>{
            calls.push({path,body});
            if(path==='/api/result-file-access'){grants++;return {ok:true};}
            if(!grants)throw confirmationError();return {ok:true};
          };
          await openFileAction('reveal',{sessionId:'A',generation:selectionGeneration,path:externalPath});
          assert.equal(prompts,1);assert.equal(grants,1);assert.equal(calls.length,3);
          assert.deepEqual(calls[0],calls[2]);assert.deepEqual(calls[2].body,{id:'A',path:externalPath,action:'reveal'});
        })()""")

    def test_cancelled_open_action_never_grants_or_repeats_native_open(self):
        self.run_case(r"""(async()=>{
          const calls=[];confirmAction=async()=>false;
          api=async(path,body)=>{calls.push({path,body});throw confirmationError();};
          await openFileAction('open',{sessionId:'A',path:externalPath});
          assert.equal(calls.length,1);assert.equal(calls[0].path,'/api/open');
        })()""")

    def test_stale_confirmation_cannot_grant_after_task_preview_or_app_changes(self):
        for change in [
            "active={...active,id:'B'};",
            "selectionGeneration++;",
            "pendingSelection={id:'B'};",
            "closePreview();",
            "appClosed=true;",
        ]:
            with self.subTest(change=change):
                self.run_case(r"""(async()=>{
                  const calls=[];let answer;
                  confirmAction=()=>new Promise(resolve=>answer=resolve);
                  api=async(path,body)=>{calls.push({path,body});throw confirmationError();};
                  const opening=preview(externalPath);await settle();assert.equal(typeof answer,'function');
                """ + change + r"""
                  answer(true);await opening;assert.equal(calls.length,1);
                  assert.equal(previewData,null);
                })()""")

    def test_late_challenge_does_not_show_confirmation_for_stale_preview(self):
        self.run_case(r"""(async()=>{
          let rejectRead;api=()=>new Promise((resolve,reject)=>rejectRead=reject);
          confirmAction=()=>{throw Error('Stale challenge must not prompt');};
          const opening=preview(externalPath);closePreview();
          rejectRead(confirmationError());await opening;assert.equal(previewContext,null);
        })()""")

    def test_switch_while_grant_pending_prevents_retry_for_old_task(self):
        self.run_case(r"""(async()=>{
          const calls=[];let releaseGrant;confirmAction=async()=>true;
          api=async(path,body)=>{
            calls.push({path,body});if(path==='/api/result-file-access')return new Promise(resolve=>releaseGrant=resolve);
            throw confirmationError();
          };
          const opening=openFileAction('open',{sessionId:'A',path:externalPath});await settle();
          assert.equal(calls.length,2);assert.equal(typeof releaseGrant,'function');
          active={...active,id:'B'};selectionGeneration++;releaseGrant({ok:true});await opening;
          assert.equal(calls.length,2);
        })()""")

    def test_second_challenge_does_not_create_a_confirmation_loop(self):
        self.run_case(r"""(async()=>{
          const calls=[];let prompts=0;
          confirmAction=async()=>{prompts++;return true;};
          api=async(path,body)=>{calls.push({path,body});if(path==='/api/result-file-access')return {ok:true};throw confirmationError();};
          await preview(externalPath);
          assert.equal(prompts,1);assert.equal(calls.length,3);assert.equal(previewData.kind,'unavailable');
        })()""")

    def test_failed_grant_does_not_retry_original_request(self):
        self.run_case(r"""(async()=>{
          const calls=[];confirmAction=async()=>true;
          api=async(path,body)=>{calls.push({path,body});if(path==='/api/result-file-access')throw Error('파일이 변경됐습니다.');throw confirmationError();};
          await openFileAction('open',{sessionId:'A',path:externalPath});
          assert.equal(calls.length,2);assert.equal($('toast').textContent,'파일이 변경됐습니다.');
        })()""")

    def test_unrelated_preview_error_keeps_unavailable_card_without_prompt_or_retry(self):
        self.run_case(r"""(async()=>{
          const calls=[];confirmAction=()=>{throw Error('Unrelated failures must not request access');};
          api=async(path,body)=>{calls.push({path,body});throw Error('파일이 없습니다.');};
          await preview(externalPath);assert.equal(calls.length,1);assert.equal(previewData.kind,'unavailable');
          assert.equal($('preview-dialog').open,true);assert.ok($('preview-content').querySelector('.preview-unavailable'));
        })()""")

    def test_repeated_open_click_cannot_share_or_duplicate_consent(self):
        self.run_case(r"""(async()=>{
          const calls=[];let granted=false;
          api=async(path,body)=>{
            calls.push({path,body});if(path==='/api/result-file-access'){granted=true;return {ok:true};}
            if(!granted)throw confirmationError();return {ok:true};
          };
          const context={sessionId:'A',path:externalPath};
          const first=openFileAction('open',context);await settle();assert.equal($('action-dialog').open,true);
          await openFileAction('open',context);
          assert.equal(calls.length,2);assert.equal($('action-dialog').open,true);
          $('action-confirm').onclick();await first;
          assert.equal(calls.filter(row=>row.path==='/api/result-file-access').length,1);
          assert.equal(calls.filter(row=>row.path==='/api/open').length,3);
        })()""")


if __name__ == '__main__':
    unittest.main()
