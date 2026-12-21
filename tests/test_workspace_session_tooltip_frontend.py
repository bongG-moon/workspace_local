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
  if(selector.includes('#sessions .session-title-button[data-session-tooltip]'))
    return this.tooltipOwner||(this.getAttribute('title')!==null?this:null);
  if(selector==='dialog[open]')return this.dialog||null;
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

    def test_dialog_close_button_uses_its_existing_accessible_label(self):
        self.run_case("""
          const close=el('button');close.tooltipOwner=close;
          close.matches=sel=>sel.includes('dialog button');
          close.setAttribute('aria-label','보관한 업무 닫기');
          handlers.pointerover({...move,target:close});flushTimers();
          assert.equal(tip.dataset.kind,'close');
          assert.equal(tip.children[0].textContent,'보관한 업무 닫기');
          assert.equal(close.getAttribute('title'),null);
          handlers.pointerout({target:close,relatedTarget:null});assert.equal(tip.hidden,true);
          assert.equal(close.getAttribute('aria-label'),'보관한 업무 닫기');
        """)

    def test_control_replaces_native_hint_and_restores_title_after_dismissal(self):
        self.run_case("""
          const control=el('button');control.setAttribute('title','밝은 모드로 전환');
          control.setAttribute('aria-describedby','help');
          const over={...move,target:control};
          handlers.pointerover(over);
          assert.equal(control.getAttribute('title'),'');assert.equal(tip.hidden,true);
          flushTimers();assert.equal(tip.dataset.compact,'true');
          assert.equal(tip.children[0].textContent,'밝은 모드로 전환');
          assert.equal(control.getAttribute('aria-describedby'),'help session-tooltip');
          handlers.keydown({key:'Escape'});handlers.pointermove(over);flushTimers();
          assert.equal(tip.hidden,true);assert.equal(control.getAttribute('title'),'');
          assert.equal(control.getAttribute('aria-describedby'),'help');
          handlers.pointerout({...over,relatedTarget:null});
          assert.equal(control.getAttribute('title'),'밝은 모드로 전환');
          handlers.focusin(over);flushTimers();assert.equal(tip.hidden,false);
          handlers.focusout(over);assert.equal(tip.hidden,true);
        """)

    def test_new_title_wins_and_dialog_hint_uses_the_modal_layer(self):
        self.run_case("""
          const dialog=el('dialog'), control=el('button');control.dialog=dialog;
          control.setAttribute('title','간편 화면 켜기 · 채팅과 업무 목록만 표시');
          control.id='mini-mode-toggle';
          const event={...move,target:control};
          let open=false;
          tip.showPopover=()=>{open=true;};tip.hidePopover=()=>{open=false;};
          tip.matches=selector=>selector===':popover-open'&&open;
          handlers.pointerover(event);flushTimers();assert.equal(open,true);
          assert.ok(dialog.contains(tip));assert.equal(tip.dataset.compact,'false');
          assert.equal(tip.children[0].textContent,'간편 화면 켜기');
          assert.equal(tip.children[1].textContent,'채팅과 업무 목록만 표시');
          handlers.pointerdown(event);assert.equal(open,false);
          control.setAttribute('title','간편 화면 끄기 · 전체 도구 표시');
          handlers.close({target:dialog});
          assert.equal(control.getAttribute('title'),'간편 화면 끄기 · 전체 도구 표시');
        """)

    def test_chart_text_and_multiline_titles_are_inert_and_hover_is_cancelable(self):
        self.run_case("""
          const mark=el('rect');mark.tooltipOwner=mark;mark.dataset.chartHint='true';
          mark.setAttribute('aria-label','자료 A · 수량 -1.5건');
          handlers.pointerover({...move,target:mark});flushTimers();
          assert.equal(tip.dataset.kind,'chart');
          assert.equal(tip.children[0].textContent,mark.getAttribute('aria-label'));
          handlers.pointerout({target:mark,relatedTarget:null});
          const file=el('button');file.setAttribute('title','<b>제목</b>\\n폴더 경로');
          const event={...move,target:file};
          handlers.pointerover(event);handlers.pointerout({...event,relatedTarget:null});
          flushTimers();assert.equal(tip.hidden,true);
          handlers.pointerover(event);flushTimers();
          assert.equal(tip.children[0].textContent,'<b>제목</b>');
          assert.equal(tip.children[1].textContent,'폴더 경로');
          windowHandlers.blur();assert.equal(tip.hidden,true);
          assert.equal(file.getAttribute('title'),'<b>제목</b>\\n폴더 경로');
        """)

    def test_answer_hint_distinguishes_work_chat_and_removal(self):
        self.run_case("""
          const mark=el('button',null,'answer-bookmark');mark.tooltipOwner=mark;
          const hover={...move,target:mark};
          mark.setAttribute('aria-pressed','false');
          mark.matches=()=>true;
          handlers.pointerover(hover);assert.equal(tip.hidden,true);
          handlers.scroll();flushTimers();
          assert.equal(tip.dataset.kind,'bookmark');
          assert.equal(tip.children[0].textContent,'책갈피 추가');
          assert.match(tip.children[1].textContent,/검색/);
          assert.match(tip.children[1].textContent,/다른 업무/);
          assert.equal(mark.getAttribute('aria-describedby'),'session-tooltip');
          handlers.pointerout({...hover,relatedTarget:null});
          assert.equal(mark.getAttribute('aria-describedby'),null);
          currentMode='chat';handlers.focusin(hover);flushTimers();
          assert.match(tip.children[1].textContent,/전체 보기/);
          assert.doesNotMatch(tip.children[1].textContent,/다른 업무/);
          handlers.focusout(hover);mark.setAttribute('aria-pressed','true');
          handlers.pointerover(hover);flushTimers();
          assert.equal(tip.children[0].textContent,'책갈피 해제');
          assert.match(tip.children[1].textContent,/원래 답변/);
          handlers.scroll();mark.setAttribute('aria-disabled','true');
          handlers.pointermove(hover);flushTimers();assert.equal(tip.hidden,true);
          handlers.pointerover(move);flushTimers();assert.equal(tip.dataset.kind,'title');
        """)

    def test_answer_branch_hint_shares_bookmark_surface_and_preserves_focus(self):
        self.run_case("""
          const branch=el('button',null,'answer-branch-action');branch.tooltipOwner=branch;
          const hover={...move,target:branch};
          handlers.pointerover({...hover,buttons:1});flushTimers();assert.equal(tip.hidden,true);
          handlers.pointerover(hover);assert.equal(tip.hidden,true);flushTimers();
          assert.equal(tip.dataset.kind,'branch');
          assert.equal(tip.children[0].textContent,'여기서 분기 (/branch)');
          assert.match(tip.children[1].textContent,/이 답변까지.*이어받아/);
          assert.match(tip.children[1].textContent,/같은 폴더/);
          assert.match(tip.children[1].textContent,/이후 대화는 제외/);
          assert.equal(branch.getAttribute('aria-describedby'),'session-tooltip');
          handlers.keydown({key:'Escape'});assert.equal(tip.hidden,true);
          assert.equal(branch.getAttribute('aria-describedby'),null);
          handlers.pointerout({...hover,relatedTarget:null});
          handlers.focusin(hover);flushTimers();assert.equal(tip.hidden,false);
          handlers.focusout(hover);assert.equal(tip.hidden,true);
          branch.setAttribute('aria-busy','true');
          handlers.pointerover(hover);flushTimers();assert.equal(tip.hidden,true);
        """)

    def test_bookmark_hint_respects_drag_escape_and_screen_edges(self):
        self.run_case("""
          const mark=el('button',null,'answer-bookmark');mark.tooltipOwner=mark;
          mark.getBoundingClientRect=()=>({top:10,bottom:36,left:12,right:38,width:26});
          const hover={...move,target:mark};
          handlers.pointerover({...hover,buttons:1});flushTimers();assert.equal(tip.hidden,true);
          handlers.pointerover(hover);flushTimers();
          assert.equal(tip.style.left,'12px');assert.equal(tip.style.top,'44px');
          handlers.keydown({key:'Escape'});handlers.pointermove(hover);flushTimers();
          assert.equal(tip.hidden,true);
          handlers.pointerout({...hover,relatedTarget:null});
          mark.getBoundingClientRect=()=>({top:700,bottom:726,left:1140,right:1166,width:26});
          handlers.focusin(hover);flushTimers();
          assert.equal(tip.style.left,'968px');assert.equal(tip.style.top,'662px');
        """)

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
