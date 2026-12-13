"""Exercise the shipped message targets with delayed navigation and save requests."""
from pathlib import Path
import subprocess
import unittest

from tests.test_workspace_frontend_state import HARNESS as BASE, NODE


WEB = Path(__file__).resolve().parents[1] / 'local_app/web'
HARNESS = BASE.replace('const scenario=process.argv[3];', r"""
vm.runInContext(fs.readFileSync(process.argv[4],'utf8'),context,{filename:'message-targets.js'});
const scenario=process.argv[3];
""")
SETUP = r"""
const notices=[];toast=text=>notices.push(text);
const entry={role:'assistant',text:'같은 답변',entryId:'one'};
const next={...entry,entryId:'two'};
active={id:'A',kind:'work',messages:[entry,next]};
const hit={id:active.id,entryId:entry.entryId,role:entry.role};
const first=renderMessage(entry), second=renderMessage(next);
const button=first.querySelector('.answer-bookmark');
const area=$('work-area');
const query=document.querySelector;
document.querySelector=selector=>selector==='dialog[open]'?null:query(selector);
let moves=0;
area.getBoundingClientRect=()=>({top:100});
area.scrollTo=({top})=>{moves++;area.scrollTop=top;};
first.getBoundingClientRect=()=>({top:140});
second.getBoundingClientRect=()=>({top:480});
"""


@unittest.skipUnless(NODE, 'Requires Node.js')
class MessageTargetsTests(unittest.TestCase):
    def run_case(self, body):
        result = subprocess.run([NODE, '-', str(WEB/'app.js'), SETUP+'(async()=>{'+body+'})()',
                                 str(WEB/'message-targets.js')], input=HARNESS, text=True,
                                encoding='utf-8', capture_output=True, timeout=10)
        self.assertEqual(0, result.returncode, result.stderr or result.stdout)

    def test_distinct_positions_and_no_actions_on_unfinished_streams(self):
        self.run_case(r"""
          const attempt=renderMessage({role:'user',text:'질문',entryId:'question'});
          assert.equal(attempt.querySelector('.answer-bookmark'),null);
          const data={messageId:'s',index:0,text:'조각'};
          applyDelta(data);
          const partial=streaming.get(streamKey(data));
          assert.equal(partial.querySelector('.answer-bookmark'),null);
          const final=renderMessage({...data,role:'assistant',entryId:'done'});
          assert.equal(partial,final);
          assert.ok(final.querySelector('.answer-bookmark'));
          assert.equal(await openMessageTarget({...hit,entryId:'two'}),true);
          assert.equal(document.activeElement,second);
          assert.equal(moves,1);
          assert.equal(await openMessageTarget({...hit,entryId:'expired'}),false);
          assert.equal(moves,1);
        """)

    def test_stale_selection_does_not_scroll_or_focus_another_conversation(self):
        self.run_case(r"""
          let callback;requestAnimationFrame=fn=>{callback=fn;};
          const opening=openMessageTarget(hit);
          selectionGeneration++;
          active={id:'B',messages:[]};
          callback();
          assert.equal(await opening,false);assert.equal(moves,0);
          assert.notEqual(document.activeElement,first);
          selectSession=async(id,{canActivate})=>canActivate({id,kind:'work',messages:[next]});
          assert.equal(await openMessageTarget(hit),false);
          assert.equal(active.id,'B');assert.equal(moves,0);
        """)

    def test_ignore_repeated_bookmark_and_ignore_late_response_in_other_task(self):
        self.run_case(r"""
          const calls=[];
          api=(path,data)=>new Promise(resolve=>calls.push({path,data,resolve}));
          const changing=setMessageBookmark(hit,true);
          assert.equal(button.getAttribute('aria-disabled'),'true');
          assert.equal(await setMessageBookmark(hit,true),false);
          assert.equal(calls.length,1);
          assert.equal(calls[0].path,'/api/bookmark');
          assert.deepEqual(calls[0].data,{id:'A',entryId:'one',bookmarked:true});
          active={id:'B',messages:[{...entry}]};
          calls[0].resolve(calls[0].data);
          assert.equal(await changing,true);
          assert.equal(active.messages[0].bookmarked,undefined);
        """)

    def test_error_and_wrong_response_leave_icon_unchanged_and_retryable(self):
        self.run_case(r"""
          api=async()=>{throw Error('저장 실패')};
          assert.equal(await setMessageBookmark(hit,true),false);
          assert.equal(button.getAttribute('aria-pressed'),'false');
          assert.equal(button.getAttribute('aria-disabled'),'false');
          api=async()=>({id:'B',entryId:'one',bookmarked:true});
          assert.equal(await setMessageBookmark(hit,true),false);
          assert.equal(button.getAttribute('aria-pressed'),'false');
          api=async(path,body)=>body;
          assert.equal(await setMessageBookmark(hit,true),true);
          assert.equal(button.getAttribute('aria-pressed'),'true');
          assert.equal(second.querySelector('.answer-bookmark').getAttribute('aria-pressed'),'false');
        """)
