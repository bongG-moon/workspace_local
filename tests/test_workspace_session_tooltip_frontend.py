"""Scoped tooltip lifecycle: resume hidden hover without eating input."""
from pathlib import Path
import subprocess
import unittest

from test_workspace_frontend_state import HARNESS, NODE

ROOT = Path(__file__).resolve().parents[1]
HARNESS_WITH_TOOLTIP = HARNESS.replace(
    "const scenario=process.argv[3];",
    """
const handlers={},windowHandlers={},pendingTimers=new Map();let timerSequence=0;
context.document.addEventListener=(name,fn)=>{handlers[name]=fn;};
context.addEventListener=(name,fn)=>{windowHandlers[name]=fn;};
context.setTimeout=fn=>{const id=++timerSequence;pendingTimers.set(id,fn);return id;};
context.clearTimeout=id=>pendingTimers.delete(id);
context.handlers=handlers;context.windowHandlers=windowHandlers;context.pendingTimers=pendingTimers;
context.flushTimers=()=>{const pending=[...pendingTimers.values()];pendingTimers.clear();pending.forEach(fn=>fn());};
context.innerWidth=1200;context.innerHeight=900;context.document.hidden=false;
const oldQuery=context.document.querySelector;
context.document.querySelector=selector=>selector==='dialog[open]'?null:oldQuery(selector);
Element.prototype.removeAttribute=function(name){delete this.attributes[name];};
Element.prototype.contains=function(node){for(let n=node;n;n=n.parent)if(n===this)return true;return false;};
Element.prototype.getBoundingClientRect=function(){return {left:20,right:240,top:50,bottom:80,width:220,height:30};};
Element.prototype.closest=function(selector){
  if(selector==='#sessions .session-title-button[data-session-tooltip]')return this.tooltipOwner||null;
  if(selector==='.session-background-badge')return this.isBadge?this:null;
  return null;
};
vm.runInContext(fs.readFileSync(process.argv[4],'utf8'),context,{filename:'session-tooltip.js'});
const scenario=process.argv[3];
""",
)
SETUP = """
  const button=el('button');button.tooltipOwner=button;
  WorkspaceSessionTooltip.decorate(button,{title:'긴 업무 제목',workspace:'C:/test'},{status:'완료'});
  const tip=document.body.children.find(node=>node.id==='session-tooltip');
  tip.style={};
  const move={target:button,pointerType:'mouse',buttons:0};
"""


@unittest.skipUnless(NODE, "Node.js is required")
class SessionTooltipFrontendTests(unittest.TestCase):
    def run_case(self, script):
        result = subprocess.run(
            [NODE, "-", str(ROOT / "local_app/web/app.js"), SETUP + script,
             str(ROOT / "local_app/web/session-tooltip.js")],
            input=HARNESS_WITH_TOOLTIP, text=True, encoding="utf-8",
            capture_output=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_scroll_and_resize_resume_without_restarting_hover_timer(self):
        self.run_case("""
          handlers.pointerover(move);flushTimers();assert.equal(tip.hidden,false);
          for(const hide of [handlers.scroll,windowHandlers.resize]){
            hide();assert.equal(tip.hidden,true);
            handlers.pointermove(move);const timer=[...pendingTimers.keys()][0];
            for(let i=0;i<20;i++)handlers.pointermove(move);
            assert.equal(pendingTimers.size,1);assert.equal([...pendingTimers.keys()][0],timer);
            flushTimers();assert.equal(tip.hidden,false);
          }
        """)

    def test_escape_dismissal_is_preserved_until_pointer_leaves(self):
        self.run_case("""
          handlers.pointerover(move);flushTimers();handlers.keydown({key:'Escape'});
          handlers.pointermove(move);assert.equal(tip.hidden,true);assert.equal(pendingTimers.size,0);
          handlers.pointerout({...move,relatedTarget:null});handlers.pointermove(move);
          assert.equal(pendingTimers.size,1);flushTimers();assert.equal(tip.hidden,false);
        """)

    def test_held_pointer_touch_and_click_do_not_resurrect_tooltip(self):
        self.run_case("""
          handlers.pointermove({...move,buttons:1});handlers.pointermove({...move,pointerType:'touch'});
          assert.equal(pendingTimers.size,0);assert.equal(tip.hidden,true);
          handlers.pointerover(move);handlers.pointerdown(move);handlers.pointermove(move);
          assert.equal(pendingTimers.size,0);assert.equal(tip.hidden,true);
        """)

    def test_keyboard_focus_and_existing_aria_description_are_preserved(self):
        self.run_case("""
          button.setAttribute('aria-describedby','existing-help');
          handlers.focusin({target:button});flushTimers();assert.equal(tip.hidden,false);
          assert.equal(button.getAttribute('aria-describedby'),'existing-help session-tooltip');
          handlers.focusout({target:button});assert.equal(tip.hidden,true);
          assert.equal(button.getAttribute('aria-describedby'),'existing-help');
        """)

    def test_mixed_background_status_tooltip_keeps_full_title_and_is_only_a_hint(self):
        self.run_case("""
          let reads=0;globalThis.WorkspaceBackgroundTasks={summary:()=> '백그라운드 작업 1개 실행 중 / 백그라운드 완료 2개 미확인 / 백그라운드 실패/중단 1개 미확인',
            details:()=> '백그라운드 실행 중: 자료 처리\\n백그라운드 완료: 문서 파싱\\n백그라운드 실패: 결과 저장'};
          globalThis.WorkspaceBackgroundReceipts={changed:()=>reads++};
          WorkspaceSessionTooltip.decorate(button,{title:'긴 업무 제목 전체 이름',workspace:'C:/test'},{status:'진행 중'});
          handlers.focusin({target:button});flushTimers();
          assert.equal(tip.children[0].textContent,'긴 업무 제목 전체 이름');
          assert.match(tip.children.at(-1).textContent,/완료 2개 미확인/);
          handlers.focusout({target:button});button.isBadge=true;handlers.pointerover(move);flushTimers();
          assert.match(tip.children[0].textContent,/실패\\/중단 1개 미확인/);
          assert.match(tip.children[1].textContent,/문서 파싱/);assert.equal(reads,0);
        """)


if __name__ == "__main__":
    unittest.main()
