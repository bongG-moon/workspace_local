"""End-to-end JS state checks with the app's synthetic DOM and no model."""
import subprocess
import unittest

from tests import test_workspace_request_timing_frontend as timing


HARNESS = timing.HARNESS.replace('const scenario=process.argv[3];', r'''
context.document.getElementById=id=>context.document.body.children.find(node=>node.id===id)||get(id);
vm.runInContext(fs.readFileSync(process.argv[5],'utf8'),context,{filename:'answer-branch.js'});
const scenario=process.argv[3];
''')
SETUP = timing.SETUP + r'''
  a.sessionId="native";
  const answer=(id,entryId)=>({...assistant(id),entryId});
  const actions=()=>$("conversation").querySelectorAll(".answer-branch-action");
  const openReview=async()=>{await Promise.resolve();await Promise.resolve();return document.body.querySelector("dialog");};
  const requests=[], notices=[];
  toast=message=>notices.push(message);
  const apiBefore=api;
  const setupRoutes=()=>{
    api=async(path,body)=>{
      if(!body)return apiBefore(path,body);
      requests.push({path,body});
      if(path.endsWith("-preview"))return {id:"A",entryId:"answer-1",workspace:a.workspace,
        confirmationToken:"token",sourceTitle:"보고서",summaryMethod:"answer-excerpt",summary:"<img> 선택한 답변"};
      return {session:{...b,workspace:a.workspace,handoff:{sourceTaskId:"A",sourceEntryId:"answer-1"}}};
    };
  };
'''


@unittest.skipUnless(timing.frontend.NODE, 'Node.js is required')
class AnswerBranchFrontendTests(unittest.TestCase):
    def run_case(self, scenario):
        web = timing.frontend.ROOT / 'local_app/web'
        result = subprocess.run(
            [timing.frontend.NODE, '-', str(web/'app.js'), '(async()=>{' + SETUP + scenario + '})()',
             str(web/'request-timing.js'), str(web/'answer-branch.js')],
            input=HARNESS, text=True, encoding='utf-8', capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_completed_foreground_answers_only_and_live_updates_do_not_duplicate(self):
        self.run_case(r'''
          a.messages=[user('one','first',timing('one',1000)),answer('one','first-block'),answer('one','answer-1'),
            {...answer('one','bg'),backgroundReply:true},user('two','second',timing('two',900,'error')),
            answer('two','answer-2'),user('three','pending')];
          await selectSession('A');
          assert.equal(actions().length,1);
          assert.ok(messagesFor('one')[2].contains(actions()[0]));
          renderMessage(answer('three','answer-3'));
          assert.equal(actions().length,1);
          WorkspaceRequestTiming.render(timing('three',1000));
          WorkspaceRequestTiming.sync();
          assert.equal(actions().length,2);
          assert.match(flatText(actions()[1]),/여기까지 새 업무로/);
          renderMessage(user('cmd','/context'));
          renderMessage(answer('cmd','report'));
          WorkspaceRequestTiming.render(timing('cmd',1000));
          assert.equal(actions().length,2);
          renderMessage(user('four','/clear'));
          assert.equal(actions().length,0);
          await selectSession('B');
          assert.equal(actions().length,0);
        ''')

    def test_review_exclusion_folder_warning_cancel_and_confirm(self):
        self.run_case(r'''
          a.messages=[user('one','first',timing('one',1000)),answer('one','answer-1'),user('later')];
          await selectSession('A');setupRoutes();
          const button=actions()[0], first=button.onclick();
          button.onclick();
          const dialog=await openReview();
          assert.equal(requests.length,1);
          assert.deepEqual(requests[0].body,{id:'A',entryId:'answer-1'});
          assert.match(flatText(dialog),/같은 폴더/);
          assert.match(flatText(dialog),/이후 대화/);
          assert.match(flatText(dialog),/선택한 답변/);
          assert.equal(dialog.querySelector("img"),null);
          dialog.querySelector(".quiet-button").onclick();await first;
          assert.equal(requests.length,1);assert.equal(active.id,"A");
          let opened;
          selectSession=async(id,{canActivate})=>{
            opened=id;
            const item={id,workspace:a.workspace,handoff:{sourceTaskId:"A",sourceEntryId:"answer-1"}};
            assert.ok(canActivate(item));assert.ok(!canActivate({...item,workspace:"C:/different"}));
          };
          const second=button.onclick();(await openReview()).querySelector(".send-button").onclick();await second;
          assert.equal(opened,"B");
          assert.deepEqual(requests[2],{path:"/api/session/answer-branch",body:{id:"A",entryId:"answer-1",confirmationToken:"token"}});
        ''')

    def test_switching_away_during_preview_cannot_select_a_new_task(self):
        self.run_case(r'''
          a.messages=[user('one','first',timing('one',1000)),answer('one','answer-1')];
          await selectSession('A');setupRoutes();
          const operation=actions()[0].onclick();
          selectionGeneration++;active=b;
          await operation;
          assert.equal(active.id,'B');
          assert.equal(requests.length,1);assert.equal(document.body.querySelector('dialog'),null);
        ''')
