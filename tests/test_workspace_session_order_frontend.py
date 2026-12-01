"""Exercise actual drag, keyboard and pin handlers without Claude or a browser."""
from pathlib import Path
import subprocess
import unittest

from tests.test_workspace_frontend_state import HARNESS as BASE_HARNESS, NODE

ROOT = Path(__file__).resolve().parents[1]
HARNESS = BASE_HARNESS.replace("vm.createContext(context);", r"""
const documentListeners=new Map();
context.document.addEventListener=(name,callback)=>{
  if(!documentListeners.has(name))documentListeners.set(name,[]);
  documentListeners.get(name).push(callback);
};
context.fireDocument=(name,event)=>{for(const fn of documentListeners.get(name)||[])fn(event);};
const windowListeners=new Map();
context.addEventListener=(name,callback)=>{
  if(!windowListeners.has(name))windowListeners.set(name,new Set());
  windowListeners.get(name).add(callback);
};
context.removeEventListener=(name,callback)=>windowListeners.get(name)?.delete(callback);
context.fireWindow=(name,event={})=>{for(const fn of [...windowListeners.get(name)||[]])fn(event);};
context.windowListenerCount=()=>[...windowListeners.values()].reduce((sum,rows)=>sum+rows.size,0);
context.documentListenerCount=()=>[...documentListeners.values()].reduce((sum,rows)=>sum+rows.length,0);
context.collectHeap=()=>{assert.equal(typeof global.gc,'function');global.gc();return process.memoryUsage().heapUsed;};
vm.createContext(context);""")
SETUP = r"""
sessions=['A','B','C'].map((id,index)=>({id,title:'업무 '+id,workspace:'C:/'+id,pinned:false,created:index+1,updated:index+1,state:'idle'}));
boot={};active=null;let notices=[];toast=message=>notices.push(message);
const ids=()=>orderedSessions().map(row=>row.id).join(',');
const row=(id,container='sessions')=>[...$(container).children].find(row=>row.dataset.sessionId===id);
const handle=id=>row(id).querySelector('.session-drag');
const pin=id=>row(id).querySelector('.session-pin');
const proto=Object.getPrototypeOf($('sessions'));Object.defineProperty(proto,'parentElement',{get(){return this.parent;},configurable:true});
proto.contains=function(other){for(let node=other;node;node=node.parentElement)if(node===this)return true;return false;};
proto.closest=function(selector){for(let node=this;node;node=node.parentElement)if(selector.split(',').some(part=>part[0]==='#'?node===$(part.slice(1)):part[0]==='.'?node.classList.contains(part.slice(1)):node.tagName===part.toUpperCase()))return node;return null;};
proto.setPointerCapture=function(id){this.capture=id;};proto.hasPointerCapture=function(id){return this.capture===id;};proto.releasePointerCapture=function(id){if(this.capture===id)this.capture=null;};
proto.getBoundingClientRect=function(){if(this.bounds)return this.bounds;if(this.classList.contains('session-row')){const top=this.parent.children.indexOf(this)*100-this.parent.scrollTop;return {left:0,top,right:300,bottom:top+100,width:300,height:100};}return {left:0,top:0,right:300,bottom:300,width:300,height:300};};
globalThis.getComputedStyle=node=>node.testStyle||{};globalThis.innerWidth=1000;globalThis.innerHeight=800;
let hitContainer='sessions',blockedHit=false,frames=[],cancelledFrames=[];
document.elementFromPoint=(x,y)=>{if(blockedHit)return document.body;const box=$(hitContainer);return [...box.children].find(node=>{const bounds=node.getBoundingClientRect();return x>=bounds.left&&x<=bounds.right&&y>=bounds.top&&y<bounds.bottom;})?.querySelector(hitContainer==='home-recents'?'.recent-card':'.session')||box;};
globalThis.requestAnimationFrame=callback=>{frames.push(callback);return frames.length;};globalThis.cancelAnimationFrame=id=>cancelledFrames.push(id);
const event=(x=10,y=10,extra={})=>({pointerId:7,button:0,buttons:1,isPrimary:true,clientX:x,clientY:y,preventDefault(){this.prevented=true;},...extra});
const dispatch=(name,node,e)=>{
  e.type=name;e.target??=node;if(name==='pointerup')e.buttons=0;
  const stop=e.stopImmediatePropagation;e.stopImmediatePropagation=function(){this.stopped=true;stop?.call(this);};
  fireDocument(name,e);if(!e.stopped)return node['on'+name]?.(e);
};
renderSessions();
"""


@unittest.skipUnless(NODE, 'Node.js is required for task order UI checks')
class SessionOrderFrontendTests(unittest.TestCase):
    def run_case(self, code, *, memory=False):
        result = subprocess.run([NODE, *(['--expose-gc'] if memory else []), '-', str(ROOT / 'local_app/web/app.js'), SETUP + code],
                                input=HARNESS, text=True, encoding='utf-8', capture_output=True, timeout=30 if memory else 10)
        self.assertEqual(0, result.returncode, result.stderr or result.stdout)
        if memory:
            print(result.stdout.strip())

    def test_polling_preserves_pressed_actions_and_uses_latest_pin_state(self):
        self.run_case(r"""(async()=>{
          const current=row('A'),originalPin=pin('A'),remove=current.querySelector('.session-remove');
          originalPin.focus();sessions[1].state='running';renderSessions();
          assert.equal(pin('A'),originalPin);assert.equal(row('A').querySelector('.session-remove'),remove);
          sessions=sessions.map(item=>item.id==='A'?{...item,pinned:true,title:'새 이름'}:item);
          renderSessions();assert.equal(pin('A'),originalPin);
          assert.equal(originalPin.attributes['aria-label'],'새 이름 고정 해제');
          const calls=[];updateSession=async(id,change)=>calls.push([id,change.pinned]);
          await originalPin.onclick();assert.deepEqual(calls,[['A',false]]);
          assert.equal(document.activeElement,originalPin);
        })()""")

    def test_manual_order_ignores_metadata_poll_updates_and_keeps_pin_group(self):
        self.run_case(r"""(()=>{
          assert.equal(ids(),'C,B,A');boot.sessionOrder={manual:true,ids:['A','C','B']};
          sessions[1].updated=1000;sessions=sessions.map(row=>({...row}));renderSessions();assert.equal(ids(),'A,C,B');
          sessions.push({id:'D',title:'D',created:4,updated:4,pinned:false});assert.equal(ids(),'D,A,C,B');
          sessions[1].pinned=true;renderSessions();assert.equal(ids(),'B,D,A,C');
          assert.equal(pin('B').attributes['aria-pressed'],'true');assert.ok(pin('B').querySelector('.session-pin-icon'));
          assert.match(handle('A').attributes['aria-label'],/Alt/);
        })()""")

    def test_title_press_preserves_hit_text_and_list_structure_until_native_click(self):
        self.run_case(r"""(async()=>{
          const title=row('A').querySelector('.session'),text=title.querySelector('.session-title'),original=row('A');
          const selected=[],timers=[];selectSession=async id=>{selected.push(id);return true;};
          globalThis.setTimeout=fn=>{timers.push(fn);return timers.length;};
          dispatch('pointerdown',title,event(80,250,{target:text,timeStamp:10}));
          sessions[0]={...sessions[0],title:'Updated title',updated:100,pinned:true,state:'done'};
          sessions.push({id:'D',title:'New background task',updated:200,created:4,state:'running'});
          sessions=sessions.filter(item=>item.id!=='B');renderSessions();
          assert.equal(row('A'),original);assert.equal(title.querySelector('.session-title'),text);
          assert.equal($('sessions').children.map(node=>node.dataset.sessionId).join(','),'C,B,A');
          assert.equal(pin('A').getAttribute('aria-pressed'),'true');
          assert.equal(sessionPointerDrag,null);assert.equal(sessionDragId,null);assert.equal(timers.length,0);
          dispatch('pointerup',title,event(80,250,{target:text,timeStamp:30}));
          assert.equal(row('A'),original);assert.equal(title.querySelector('.session-title'),text);assert.equal(timers.length,1);
          await dispatch('click',title,event(80,250,{target:text,timeStamp:30,detail:1}));
          assert.deepEqual(selected,['A']);timers.shift()();
          assert.equal($('sessions').children.map(node=>node.dataset.sessionId).join(','),'A,D,C');
          assert.equal(row('A').querySelector('.session-title').textContent,'Updated title');assert.equal(sessionListRenderTimer,null);
        })()""")

    def test_removed_title_or_closed_app_cancels_frozen_press_without_replaying_it(self):
        self.run_case(r"""(async()=>{
          const selected=[];selectSession=async id=>{selected.push(id);return true;};
          const removed=row('A').querySelector('.session');
          dispatch('pointerdown',removed,event(80,250,{target:removed,timeStamp:10}));const previous=pressedListButton;
          sessions=sessions.filter(item=>item.id!=='A');renderSessions();
          assert.equal(previous.cancelled,true);assert.equal(previous.list,null);assert.equal(row('A'),undefined);
          await dispatch('click',removed,event(80,250,{target:removed,timeStamp:20,detail:1}));assert.deepEqual(selected,[]);
          const title=row('B').querySelector('.session');
          dispatch('pointerdown',title,event(80,150,{target:title,timeStamp:30}));const closed=pressedListButton;
          appClosed=true;renderSessions();assert.equal(closed.cancelled,true);assert.equal(closed.list,null);assert.equal(pin('B').disabled,true);
          await dispatch('click',title,event(80,150,{target:title,timeStamp:40,detail:1}));assert.deepEqual(selected,[]);
          appClosed=false;renderSessions();dispatch('pointerdown',title,event(80,150,{target:title,timeStamp:50}));
          const current=pressedListButton;cancelSessionListPress(previous);cancelSessionListPress(closed);assert.equal(current.cancelled,false);
          dispatch('pointerup',title,event(80,150,{target:title,timeStamp:60}));
          await dispatch('click',title,event(80,150,{target:title,timeStamp:60,detail:1}));assert.deepEqual(selected,['B']);
        })()""")

    def test_pressed_recent_stays_in_place_until_release_but_removal_is_immediate(self):
        self.run_case(r"""(()=>{
          sessions=Array.from({length:7},(_,i)=>({id:String(i),title:'업무 '+i,created:100-i}));
          renderSessions();const list=$('home-recents'),ids=()=>list.children.map(row=>row.dataset.sessionId).join(',');
          const target=row('5','home-recents').children[1],timer=[];
          globalThis.setTimeout=fn=>{timer.push(fn);return timer.length;};
          const press=pressedListButton={button:target,list,mode:'work'};
          sessions[6].lastActivityAt=300;renderSessions();
          assert.equal(ids(),'0,1,2,3,4,5');assert.equal(row('5','home-recents').children[1],target);
          sessions[0].lastActivityAt=400;renderSessions();
          assert.equal(timer.length,0);releaseSessionListPress(press);assert.equal(timer.length,1);
          timer.shift()();assert.equal(ids(),'0,6,1,2,3,4');
          const removed=row('1','home-recents');
          pressedListButton={button:removed.children[1],list,mode:'work'};
          sessions=sessions.filter(item=>item.id!=='1');renderSessions();
          assert.equal(removed.isConnected,false);assert.equal(ids(),'0,6,2,3,4,5');
          currentMode='chat';renderSessions();assert.equal(list.children.some(n=>n.dataset.sessionId),false);
        })()""")

    def test_batched_time_labels_match_korean_dates_and_keep_invalid_timestamps_safe(self):
        self.run_case(r"""(()=>{
          const formats={},now=new Date(),past=new Date(2020,0,3,16);
          const clockText=now.toLocaleTimeString('ko-KR',{hour:'2-digit',minute:'2-digit'});
          assert.equal(when(+now/1000,formats),clockText);
          const dateText=past.toLocaleDateString('ko-KR',{month:'short',day:'numeric'});
          assert.equal(when(+past/1000,formats),dateText);
          const dateFormatter=formats.date;
          assert.equal(when(+past/1000,formats),dateText);assert.equal(formats.date,dateFormatter);
          assert.equal(when(0,formats),'');assert.equal(when('malformed',formats),new Date(NaN).toString());
        })()""")

    def test_recent_title_stays_eligible_when_other_card_disappears_and_new_activity_arrives(self):
        self.run_case(r"""(async()=>{
          sessions=Array.from({length:8},(_,i)=>({id:String(i),title:'업무 '+i,created:100-i}));
          renderSessions();hitContainer='home-recents';
          const list=$('home-recents'),title=row('5','home-recents').querySelector('.recent-card'),text=title.querySelector('.session-title');
          const selected=[],timers=[];selectSession=async id=>{selected.push(id);return true;};
          globalThis.setTimeout=fn=>{timers.push(fn);return timers.length;};
          dispatch('pointerdown',title,event(80,550,{target:text,timeStamp:10}));const press=pressedListButton;
          sessions=sessions.filter(item=>item.id!=='0');sessions.find(item=>item.id==='6').lastActivityAt=300;sessions.find(item=>item.id==='7').lastActivityAt=400;
          renderSessions();assert.equal(press.cancelled,false);assert.equal(press.list,list);
          assert.equal(row('5','home-recents').querySelector('.recent-card'),title);assert.equal(title.querySelector('.session-title'),text);
          assert.equal(list.children.map(node=>node.dataset.sessionId).join(','),'0,1,2,3,4,5');
          dispatch('pointerup',title,event(80,550,{target:text,timeStamp:30}));
          await dispatch('click',title,event(80,550,{target:text,timeStamp:30,detail:1}));assert.deepEqual(selected,['5']);
          assert.equal(timers.length,1);timers.shift()();assert.equal(list.children.map(node=>node.dataset.sessionId).join(','),'7,6,1,2,3,4');
        })()""")

    def test_title_keeps_ordinary_click_without_explicit_capture_or_focus(self):
        self.run_case(r"""(async()=>{
          const title=row('A').querySelector('.session'),text=title.querySelector('.session-title'),selected=[];
          title.setPointerCapture=()=>{throw Error('A title must not capture the pointer');};
          title.focus=()=>{throw Error('A title must use browser default focus');};
          selectSession=async id=>{selected.push(id);return true;};
          dispatch('pointerdown',title,event(80,250,{target:text,pointerType:'mouse'}));
          assert.equal(pressedListButton.list,$('sessions'));assert.equal(sessionPointerDrag,null);assert.equal(sessionDragId,null);
          // A child-to-button boundary before pointerup must not cancel this click.
          fireDocument('pointerover',event(80,250,{target:title,relatedTarget:text,buttons:0}));
          assert.equal(pressedListButton.cancelled,false);
          dispatch('pointerup',title,event(80,250,{target:title,buttons:0}));
          await dispatch('click',title,event(80,250,{target:title,detail:1}));
          assert.deepEqual(selected,['A']);
          dispatch('pointerdown',title,event(80,250,{target:title}));
          fireDocument('pointerover',event(80,250,{target:document.body,buttons:0}));
          assert.equal(pressedListButton.cancelled,true);
        })()""")

    def test_missing_release_is_cancelled_before_the_next_title_press(self):
        self.run_case(r"""(async()=>{
          const title=row('A').querySelector('.session'),original=row('A'),selected=[];
          selectSession=async id=>{selected.push(id);return true;};
          const down=timeStamp=>event(80,250,{target:title,pointerType:'mouse',timeStamp});
          dispatch('pointerdown',title,down(10));const previous=pressedListButton;
          dispatch('pointerdown',title,down(20));const press=pressedListButton;
          assert.notEqual(press,previous);assert.equal(previous.cancelled,true);assert.equal(previous.list,null);
          assert.equal(row('A'),original);assert.equal(selected.length,0);assert.equal(sessionPointerDrag,null);
          cancelSessionListPress(previous);assert.equal(press.cancelled,false);
          const late=event(80,250,{target:title,pointerType:'mouse',timeStamp:15,buttons:0});
          dispatch('pointerup',title,late);dispatch('pointercancel',title,late);
          assert.equal(pressedListButton,press);assert.equal(press.cancelled,false);assert.equal(press.released,false);
          dispatch('lostpointercapture',title,event(80,250,{target:title,timeStamp:21}));
          assert.equal(press.cancelled,false); // This mouse title never acquired capture.
          let stopped=false;
          fireDocument('click',event(80,250,{target:title,detail:1,timeStamp:15,stopImmediatePropagation(){stopped=true;}}));
          assert.equal(stopped,true);assert.equal(pressedListButton,press);
          dispatch('pointerup',title,event(80,250,{target:title,timeStamp:25,buttons:0}));
          await dispatch('click',title,event(80,250,{target:title,detail:1,timeStamp:25}));
          assert.deepEqual(selected,['A']);assert.equal(pressedListButton,null);assert.ok(!title.hasPointerCapture(7));
        })()""")

    def test_retired_capture_and_touch_capture_loss_are_scoped_to_the_current_press(self):
        self.run_case(r"""(async()=>{
          const first=row('A').querySelector('.session'),next=row('B').querySelector('.session'),selected=[];
          selectSession=async id=>{selected.push(id);return true;};
          dispatch('pointerdown',first,event(80,250,{target:first,timeStamp:10,pointerType:'touch'}));
          dispatch('gotpointercapture',first,event(80,250,{target:first,timeStamp:11}));
          dispatch('pointerdown',next,event(80,150,{target:next,timeStamp:20}));const press=pressedListButton;
          dispatch('lostpointercapture',first,event(80,250,{target:first,timeStamp:21}));
          assert.equal(pressedListButton,press);assert.equal(press.cancelled,false);
          dispatch('pointerup',next,event(80,150,{target:next,timeStamp:25}));
          await dispatch('click',next,event(80,150,{target:next,detail:1,timeStamp:25}));
          assert.deepEqual(selected,['B']);assert.equal(sessionPointerDrag,null);
          // Implicit touch capture lost before release cancels only this gesture.
          dispatch('pointerdown',next,event(80,150,{target:next,timeStamp:30,pointerType:'touch'}));
          dispatch('gotpointercapture',next,event(80,150,{target:next,timeStamp:31}));
          dispatch('lostpointercapture',next,event(80,150,{target:next,timeStamp:32}));
          await dispatch('click',next,event(80,150,{target:next,detail:1,timeStamp:33}));assert.deepEqual(selected,['B']);
          await dispatch('click',next,{target:next,detail:0});assert.deepEqual(selected,['B','B']);
          // Normal implicit capture release follows pointerup and preserves click.
          dispatch('pointerdown',next,event(80,150,{target:next,timeStamp:40,pointerType:'touch'}));
          dispatch('gotpointercapture',next,event(80,150,{target:next,timeStamp:41}));
          dispatch('pointerup',next,event(80,150,{target:next,timeStamp:45}));
          dispatch('lostpointercapture',next,event(80,150,{target:next,timeStamp:46}));
          await dispatch('click',next,event(80,150,{target:next,detail:1,timeStamp:47}));assert.deepEqual(selected,['B','B','B']);
        })()""")

    def test_new_control_press_cancels_stale_drag_without_replacing_or_focusing_it(self):
        self.run_case(r"""(()=>{
          const source=handle('A'),title=row('B').querySelector('.session'),original=row('B');
          const timers=[];globalThis.setTimeout=fn=>{timers.push(fn);return timers.length;};
          api=()=>{throw Error('An interrupted drag must not save order');};
          source.onpointerdown(event(10,250,{target:source,timeStamp:10}));
          source.onpointermove(event(30,15,{target:source,timeStamp:11}));
          assert.equal(sessionPointerDrag.active,true);const frame=sessionPointerDrag.frame;
          const modal=$('folder-dialog'),control=el('button');modal.append(control);modal.open=true;control.focus();
          fireDocument('pointerdown',event(20,20,{target:control,timeStamp:20}));
          assert.equal(sessionPointerDrag,null);assert.equal(sessionDragId,null);assert.equal(source.capture,null);
          assert.equal(document.activeElement,control);assert.equal(row('B'),original);assert.equal(timers.length,1);
          assert.ok(cancelledFrames.includes(frame));assert.equal(original.classList.contains('drop-before'),false);
          // The new control's action is still owned by its ordinary click.
          assert.equal(pressedListButton,null);assert.equal(modal.open,true);
          timers.shift()();assert.equal(sessionListRenderTimer,null);assert.equal(document.activeElement,control);
          // A touch title can follow the missing mouse release without capturing touch scrolling.
          dispatch('pointerdown',title,event(80,150,{target:title,timeStamp:30}));
          fireDocument('pointerdown',event(80,150,{target:title,timeStamp:40,pointerType:'touch'}));
          dispatch('pointerdown',title,event(80,150,{target:title,timeStamp:40,pointerType:'touch'}));
          assert.equal(sessionPointerDrag,null);assert.ok(!title.hasPointerCapture(7));assert.equal(sessionPointerDrag,null);
        })()""")

    def test_repeated_missing_release_recovery_keeps_resources_bounded(self):
        self.run_case(r"""(async()=>{
          const windows=windowListenerCount(),documents=documentListenerCount(),timers=new Map(),pendingFrames=new Map();
          let nextResource=0,tick=0,activations=0,maxTimers=0,maxFrames=0;
          globalThis.setTimeout=fn=>{const id=++nextResource;timers.set(id,fn);maxTimers=Math.max(maxTimers,timers.size);return id;};
          globalThis.clearTimeout=id=>timers.delete(id);
          globalThis.requestAnimationFrame=fn=>{const id=++nextResource;pendingFrames.set(id,fn);maxFrames=Math.max(maxFrames,pendingFrames.size);return id;};
          globalThis.cancelAnimationFrame=id=>pendingFrames.delete(id);
          const flush=()=>{while(timers.size){const rows=[...timers];timers.clear();for(const [,fn] of rows)fn();}};
          selectSession=()=>{activations++;return true;};api=()=>{throw Error('Recovery must never reorder');};
          const stableTitle=row('A').querySelector('.session'),closest=stableTitle.closest.bind(stableTitle);
          stableTitle.closest=selector=>selector.includes('#sessions')?$('sessions'):closest(selector);
          const cycle=async()=>{
            const title=row('A').querySelector('.session'),source=handle('A');
            assert.equal(title,stableTitle);
            source.onpointerdown(event(10,250,{target:source,timeStamp:++tick}));
            source.onpointermove(event(30,15,{target:source,timeStamp:++tick}));
            const down=event(80,250,{target:title,timeStamp:++tick});dispatch('pointerdown',title,down);
            assert.equal(windowListenerCount(),windows);assert.equal(documentListenerCount(),documents);
            const up=event(80,250,{target:title,timeStamp:++tick,buttons:0});dispatch('pointerup',title,up);
            const click=event(80,250,{target:title,timeStamp:tick,detail:1,stopImmediatePropagation(){throw Error('normal click blocked');}});
            await dispatch('click',title,click);flush();
            assert.equal(sessionPointerDrag,null);assert.equal(sessionDragId,null);assert.equal(pressedListButton,null);
            assert.equal(source.capture,null);assert.ok(!title.hasPointerCapture(7));assert.equal(sessionListRenderTimer,null);
            assert.equal(windowListenerCount(),windows);assert.equal(documentListenerCount(),documents);assert.equal(pendingFrames.size,0);
          };
          for(let i=0;i<500;i++)await cycle();const before=collectHeap(),retained=[];
          for(let batch=0;batch<3;batch++){for(let i=0;i<4000;i++)await cycle();retained.push(collectHeap());}
          const after=retained[2];
          assert.equal(activations,12500);assert.ok(maxTimers<=1);assert.ok(maxFrames<=1);assert.equal(timers.size,0);
          // This bounds retained JS state in the controlled harness, not desktop process memory.
          assert.ok(after-before<4*1024*1024,`retained heap grew ${after-before} bytes`);
          assert.ok(after-retained[0]<1024*1024,`retained heap kept growing: ${retained.join(',')}`);
          console.log(JSON.stringify({cycles:12500,retainedHeapDeltaBytes:after-before,laterHeapDeltaBytes:after-retained[0],heapSamplesBytes:retained,maxTimers,maxFrames,windowListeners:windows,documentListeners:documents}));
        })()""", memory=True)

    def test_drag_preserves_source_during_poll_and_uses_before_after_without_selecting_task(self):
        self.run_case(r"""(async()=>{
          let calls=[];api=async(path,body)=>{calls.push({path,body});return {sessionOrder:boot.sessionOrder};};
          selectSession=()=>{throw Error('Drag selected a task');};$('prompt').value='keep draft';attachments=['keep.csv'];
          const original=row('A'),source=handle('A');source.onpointerdown(event(10,250));sessions[1].state='running';renderSessions();assert.equal(row('A'),original);
          const target=row('C'),over=event(30,15);source.onpointermove(over);
          assert.ok(over.prevented);assert.ok(target.classList.contains('drop-before'));assert.ok(original.classList.contains('dragging'));await source.onpointerup(event(30,15));
          assert.equal(ids(),'A,C,B');assert.equal(calls[0].path,'/api/session/reorder');assert.equal(calls[0].body.position,'before');
          const next=handle('A');dispatch('pointerdown',next,event(10,50));dispatch('pointermove',next,event(30,280));await dispatch('pointerup',next,event(30,280));
          assert.equal(ids(),'C,B,A');assert.equal(calls[1].body.position,'after');
          assert.equal($('prompt').value,'keep draft');assert.equal(attachments[0],'keep.csv');
        })()""")

    def test_title_short_click_and_small_pointer_motion_still_open_task_once(self):
        self.run_case(r"""(async()=>{
          const selected=[];selectSession=async id=>{selected.push(id);return true;};
          api=()=>{throw Error('A short click must not save task order');};
          for(const [dx,dy] of [[0,0],[3,2],[6,0],[12,8],[24,12]]){
            const original=row('A'),title=original.querySelector('.session');
            dispatch('pointerdown',title,event(80,250,{target:title}));
            dispatch('pointermove',title,event(80+dx,250+dy,{target:title}));
            assert.equal(sessionPointerDrag,null);
            await dispatch('pointerup',title,event(80+dx,250+dy,{target:title}));
            // Native click follows pointerup on this same connected button.
            assert.equal(row('A'),original);assert.equal(sessionPointerDrag,null);
            await dispatch('click',title,event(80+dx,250+dy,{detail:1,target:title}));
          }
          assert.deepEqual(selected,['A','A','A','A','A']);assert.equal(ids(),'C,B,A');
        })()""")

    def test_grip_reorders_without_opening_and_title_click_still_works(self):
        self.run_case(r"""(async()=>{
          const selected=[],calls=[];selectSession=async id=>{selected.push(id);return true;};
          api=async(path,body)=>{calls.push({path,body});return {sessionOrder:boot.sessionOrder};};
          $('prompt').value='keep title-drag draft';attachments=['keep.zip'];
          const original=row('A'),title=original.querySelector('.session-drag');
          dispatch('pointerdown',title,event(80,250,{target:title}));
          dispatch('pointermove',title,event(80,15,{target:title}));
          sessions[0].state='running';renderSessions();assert.equal(row('A'),original);
          assert.equal(sessionPointerDrag.active,true);assert.ok(row('C').classList.contains('drop-before'));
          await dispatch('pointerup',title,event(80,15,{target:title}));
          assert.deepEqual(selected,[]);assert.equal(ids(),'A,C,B');assert.equal(calls.length,1);
          assert.deepEqual(calls[0],{path:'/api/session/reorder',body:{id:'A',targetId:'C',position:'before'}});
          const next=row('A').querySelector('.session');
          dispatch('pointerdown',next,event(80,50,{target:next}));await dispatch('pointerup',next,event(80,50,{target:next}));
          await dispatch('click',next,event(80,50,{detail:1,target:next}));
          assert.deepEqual(selected,['A']);assert.equal($('prompt').value,'keep title-drag draft');assert.equal(attachments[0],'keep.zip');
        })()""")

    def test_work_home_opens_without_reorder_while_all_tasks_keeps_its_grip(self):
        self.run_case(r"""(async()=>{
          const selected=[],calls=[];selectSession=async id=>{selected.push(id);return true;};
          api=async(path,body)=>{calls.push({path,body});return {sessionOrder:boot.sessionOrder};};
          const home=row('A','home-recents'),homeHandle=home.querySelector('.session-drag');
          assert.equal(homeHandle.hidden,true);assert.equal(homeHandle.disabled,true);
          assert.equal(homeHandle.onpointerdown,undefined);assert.equal(homeHandle.onkeydown,undefined);
          const homeTitle=home.querySelector('.recent-card');
          assert.equal(homeTitle.onpointerdown,undefined);assert.equal(homeTitle.onkeydown,undefined);
          assert.equal(home.querySelector('.recent-kicker'),null);
          await homeTitle.onclick({detail:1,target:homeTitle});assert.equal(selected.pop(),'A');
          assert.equal(calls.length,0);assert.equal(ids(),'C,B,A');
          showDialog('tasks-dialog');
          renderSessions();hitContainer='all-sessions';
          const title=row('A','all-sessions').querySelector('.session-drag');
          dispatch('pointerdown',title,event(80,250,{target:title}));dispatch('pointermove',title,event(80,15,{target:title}));
          await dispatch('pointerup',title,event(80,15,{target:title}));
          assert.equal(ids(),'A,C,B');assert.equal(selected.length,0);
          const click=row('B','all-sessions').querySelector('.session');
          dispatch('pointerdown',click,event(80,250,{target:click}));await dispatch('pointerup',click,event(80,250,{target:click}));
          await dispatch('click',click,event(80,250,{detail:1,target:click}));assert.equal(selected.pop(),'B');
          assert.equal(calls.length,1);assert.equal(calls[0].path,'/api/session/reorder');
        })()""")

    def test_work_home_shows_six_recent_activities_without_pin_manual_or_chat_bias(self):
        self.run_case(r"""(()=>{
          $('new-chat').append(el('span','새 업무'));
          sessions='ABCDEFGH'.split('').map((id,index)=>({id,title:'업무 '+id,workspace:'C:/'+id,
            kind:'work',state:'idle',created:1,updated:100-index,lastActivityAt:index===0?1:9-index,pinned:index===0}));
          sessions.push({id:'chat',title:'일반 대화',kind:'chat',created:1000,updated:1000,lastActivityAt:1000});
          boot.sessionOrder={manual:true,ids:'ABCDEFGH'.split('')};renderSessions();
          const displayed=id=>$(id).children.filter(row=>row.dataset.sessionId).map(row=>row.dataset.sessionId).join(',');
          assert.equal(displayed('sessions'),'A,B,C,D,E,F,G,H');
          assert.equal(displayed('home-recents'),'B,C,D,E,F,G');
          assert.equal(document.querySelector('.recent-heading h3').textContent,'최근 진행 업무');
          assert.equal(row('B','home-recents').querySelector('.recent-meta').textContent,'B · '+when(8));
          hiddenSessionIds.add('B');renderSessions();assert.equal(displayed('home-recents'),'C,D,E,F,G,H');
          $('session-search').value='업무 C';renderSessions();assert.equal(displayed('home-recents'),'C');
        })()""")

    def test_pin_and_rename_refresh_keep_home_activity_order_and_actions(self):
        self.run_case(r"""(async()=>{
          sessions=sessions.map(item=>({...item,lastActivityAt:item.updated}));renderSessions();
          const homeIds=()=>$('home-recents').children.map(row=>row.dataset.sessionId).join(',');
          api=async(path,body)=>({session:{...sessions.find(row=>row.id===body.id),...body,updated:1000,lastActivityAt:1}});
          await pin('A').onclick();assert.equal(ids(),'A,C,B');assert.equal(homeIds(),'C,B,A');
          await updateSession('A',{title:'이름 변경됨'});assert.equal(homeIds(),'C,B,A');
          assert.equal(row('A','home-recents').querySelector('.session-title').textContent,'이름 변경됨');
          assert.equal(row('A','home-recents').querySelector('.recent-meta').textContent,'A · '+when(1));
          assert.equal(row('A','home-recents').querySelector('.session-pin').attributes['aria-pressed'],'true');
          assert.ok(row('A','home-recents').querySelector('.session-rename'));
          assert.ok(row('A','home-recents').querySelector('.session-remove'));
        })()""")

    def test_legacy_activity_fallback_and_general_chat_home_keep_existing_behavior(self):
        self.run_case(r"""(()=>{
          $('new-chat').append(el('span','새 업무'));
          sessions=[{id:'A',title:'A',workspace:'C:/A',created:1,updated:3,state:'idle'},
            {id:'B',title:'B',workspace:'C:/B',created:2,updated:2,lastActivityAt:NaN,state:'idle'},
            {id:'C',title:'C',workspace:'C:/C',created:4,lastActivityAt:-1,state:'idle'}];renderSessions();
          assert.equal($('home-recents').children.map(row=>row.dataset.sessionId).join(','),'C,A,B');
          sessions.push(...['X','Y','Z','V','W'].map((id,index)=>({id,title:'대화 '+id,kind:'chat',created:10+index,updated:10+index,lastActivityAt:100-index,pinned:id==='X',state:'idle'})));
          currentMode='chat';boot.sessionOrder={manual:true,ids:['X','Y','Z','V','W']};renderSessions();
          assert.equal($('home-recents').children.map(row=>row.dataset.sessionId).join(','),'X,Y,Z,V');
          const chat=row('X','home-recents');assert.equal(chat.querySelector('.session-drag').hidden,false);
          assert.equal(typeof chat.querySelector('.session-drag').onpointerdown,'function');
          assert.ok(chat.querySelector('.recent-kicker'));
          assert.equal(document.querySelector('.recent-heading h3').textContent,'최근 대화');
        })()""")

    def test_title_cancel_blur_and_escape_cannot_open_or_reorder(self):
        self.run_case(r"""(async()=>{
          const selected=[];selectSession=async id=>{selected.push(id);return true;};
          api=()=>{throw Error('Cancelled title press must not save');};
          for(const ending of ['pointercancel','blur','Escape']){
            const title=row('A').querySelector('.session');
            dispatch('pointerdown',title,event(80,250,{target:title}));
            if(ending==='Escape')dispatch('keydown',title,{key:'Escape',preventDefault(){}});
            else if(ending==='blur')fireWindow('blur');
            else dispatch(ending,title,event(80,250,{target:title}));
            assert.equal(sessionPointerDrag,null);assert.ok(!title.hasPointerCapture(7));
            await dispatch('click',title,event(80,250,{detail:1,target:title}));
            assert.deepEqual(selected,[]);assert.equal(ids(),'C,B,A');
          }
        })()""")

    def test_previous_drag_threshold_and_keyboard_both_open_task(self):
        self.run_case(r"""(async()=>{
          const selected=[];selectSession=async id=>{selected.push(id);return true;};
          api=()=>{throw Error('Same-row drag must not save');};
          const title=row('A').querySelector('.session');
          dispatch('pointerdown',title,event(80,250,{target:title}));dispatch('pointermove',title,event(86,250,{target:title}));
          assert.equal(sessionPointerDrag,null);await dispatch('pointerup',title,event(86,250,{target:title}));
          await dispatch('click',title,event(86,250,{detail:1,target:title}));assert.deepEqual(selected,['A']);
          const keyboard=row('A').querySelector('.session');let prevented=false;
          keyboard.onkeydown?.({key:'Enter',preventDefault(){prevented=true;}});
          assert.equal(prevented,false);await dispatch('click',keyboard,{detail:0,preventDefault(){},target:keyboard});
          assert.deepEqual(selected,['A','A']);
          await row('B').querySelector('.session').onclick(event(80,150,{detail:1}));
          assert.deepEqual(selected,['A','A','B']);
        })()""")

    def test_title_release_on_another_row_does_not_open_or_reorder(self):
        self.run_case(r"""(async()=>{
          const selected=[];selectSession=async id=>{selected.push(id);return true;};
          api=()=>{throw Error('Title movement must not save order');};
          const title=row('A').querySelector('.session');
          dispatch('pointerdown',title,event(80,250,{target:title}));dispatch('pointermove',title,event(80,15,{target:title}));
          sessions[1].state='running';renderSessions();assert.equal(row('A').querySelector('.session'),title);
          await dispatch('pointerup',title,event(80,15,{target:title}));await dispatch('click',title,event(80,15,{detail:1,target:title}));
          assert.deepEqual(selected,[]);assert.equal(sessionPointerDrag,null);assert.equal(ids(),'C,B,A');
          dispatch('pointerdown',title,event(80,250,{target:title}));await dispatch('pointerup',title,event(85,250,{target:title}));
          await dispatch('click',title,event(85,250,{detail:1,target:title}));assert.deepEqual(selected,['A']);
        })()""")

    def test_title_drag_handlers_do_not_turn_pin_or_remove_into_drag_handles(self):
        self.run_case(r"""(async()=>{
          const mutations=[];selectSession=()=>{throw Error('Action buttons must not open task');};
          updateSession=async(id,patch)=>mutations.push({id,patch});
          hideSession=async id=>mutations.push({id,hide:true});
          const pinButton=pin('A'),remove=row('A').querySelector('.session-remove');
          pinButton.onpointerdown?.(event(10,250,{target:pinButton}));assert.equal(sessionPointerDrag,null);
          await pinButton.onclick();remove.onpointerdown?.(event(10,250,{target:remove}));assert.equal(sessionPointerDrag,null);
          await remove.onclick();assert.deepEqual(mutations,[{id:'A',patch:{pinned:true}},{id:'A',hide:true}]);
          assert.equal(ids(),'C,B,A');
        })()""")

    def test_cancel_before_title_drag_threshold_does_not_open_task(self):
        self.run_case(r"""(async()=>{
          const selected=[];selectSession=async id=>{selected.push(id);return true;};
          api=()=>{throw Error('Cancelled click must not reorder');};
          const title=row('A').querySelector('.session');
          dispatch('pointerdown',title,event(80,250,{target:title}));dispatch('pointermove',title,event(82,251,{target:title}));
          dispatch('pointercancel',title,event(82,251,{target:title}));
          await dispatch('click',title,event(82,251,{detail:1,target:title}));
          assert.deepEqual(selected,[]);assert.equal(sessionPointerDrag,null);assert.ok(!title.hasPointerCapture(7));
          dispatch('pointerdown',title,event(80,250,{target:title}));await dispatch('pointerup',title,event(80,250,{target:title}));
          await dispatch('click',title,event(80,250,{detail:1,target:title}));assert.deepEqual(selected,['A']);
        })()""")

    def test_touch_title_keeps_native_scrolling_and_unrelated_pointers_cannot_drag(self):
        self.run_case(r"""(async()=>{
          const selected=[];selectSession=async id=>{selected.push(id);return true;};
          api=()=>{throw Error('Touch scroll or secondary pointer must not reorder');};
          const title=row('A').querySelector('.session');
          for(const extra of [{pointerType:'touch'},{isPrimary:false},{button:2}]){
            const start=event(80,250,{target:title,...extra});dispatch('pointerdown',title,start);
            dispatch('pointermove',title,event(80,15,{target:title,...extra}));
            assert.equal(sessionPointerDrag,null);assert.equal(start.prevented,undefined);assert.ok(!title.hasPointerCapture(7));
          }
          dispatch('pointerdown',title,event(80,250,{target:title}));const press=pressedListButton;
          dispatch('pointermove',title,event(80,15,{target:title,pointerId:8}));
          dispatch('pointerup',title,event(80,15,{target:title,pointerId:8}));assert.equal(pressedListButton,press);assert.equal(press.released,false);
          dispatch('pointerup',title,event(80,250,{target:title}));
          await dispatch('click',title,event(80,250,{detail:1,target:title}));
          assert.deepEqual(selected,['A']);assert.equal(ids(),'C,B,A');
        })()""")

    def test_cross_pin_drag_and_plain_arrow_keys_do_not_change_order(self):
        self.run_case(r"""(()=>{
          sessions[0].pinned=true;renderSessions();api=()=>{throw Error('No mutation expected');};
          const source=handle('A');source.onpointerdown(event(10,50));source.onpointermove(event(30,250));assert.equal(sessionPointerDrag.target,null);source.onpointerup(event(30,250));
          const arrow={key:'ArrowDown',preventDefault(){throw Error('Plain arrow consumed');}};handle('B').onkeydown(arrow);
          assert.equal(ids(),'A,C,B');
        })()""")

    def test_alt_arrow_saves_moves_focus_and_excludes_other_group(self):
        self.run_case(r"""(async()=>{
          let body;api=async(path,data)=>{body=data;return {sessionOrder:boot.sessionOrder};};
          const key={key:'ArrowUp',altKey:true,preventDefault(){this.prevented=true;}};await handle('A').onkeydown(key);
          assert.ok(key.prevented);assert.equal(body.id,'A');assert.equal(body.targetId,'B');assert.equal(body.position,'before');
          assert.equal(ids(),'C,A,B');assert.equal(document.activeElement,handle('A'));
          sessions[2].pinned=true;renderSessions();body=null;await handle('A').onkeydown(key);assert.equal(body,null);
        })()""")

    def test_reorder_failure_rolls_back_and_blocks_pin_or_second_move_until_response(self):
        self.run_case(r"""(async()=>{
          let reject,calls=0;api=()=>{calls++;return new Promise((_,failure)=>reject=failure);};
          const pending=moveSession('A','C','before');assert.equal(ids(),'A,C,B');
          assert.equal(await moveSession('B','C','before'),false);
          await assert.rejects(()=>updateSession('B',{pinned:true}),/순서/);assert.equal(calls,1);
          reject(Error('disk unavailable'));assert.equal(await pending,false);assert.equal(ids(),'C,B,A');assert.equal(sessionOrderSaving,false);
          assert.equal(pin('A').attributes['aria-pressed'],'false');assert.equal(notices.at(-1),'disk unavailable');
        })()""")

    def test_delayed_keyboard_reorder_preserves_new_input_focus(self):
        self.run_case(r"""(async()=>{
          let reply;api=()=>new Promise(resolve=>reply=resolve);handle('A').focus();
          const pending=handle('A').onkeydown({key:'ArrowUp',altKey:true,preventDefault(){}});
          $('prompt').focus();$('prompt').value='이동을 기다리며 작성';reply({sessionOrder:boot.sessionOrder});
          assert.equal(await pending,true);assert.equal(document.activeElement,$('prompt'));
          assert.equal($('prompt').value,'이동을 기다리며 작성');assert.equal(ids(),'C,A,B');
        })()""")

    def test_delayed_reorder_failure_does_not_take_focus_from_open_dialog(self):
        self.run_case(r"""(async()=>{
          let reject;api=()=>new Promise((_,fail)=>reject=fail);handle('A').focus();
          const pending=moveSession('A','C','before');showDialog('folder-dialog');$('task-name').focus();
          reject(Error('다시 시도해 주세요'));assert.equal(await pending,false);
          assert.equal(document.activeElement,$('task-name'));assert.equal($('folder-dialog').open,true);
          assert.equal(ids(),'C,B,A');
        })()""")

    def test_pin_button_updates_only_target_and_failed_pin_keeps_original_ui(self):
        self.run_case(r"""(async()=>{
          active={id:'C',title:'업무 C',state:'idle',workspace:'C:/C',messages:[{text:'keep conversation'}]};$('prompt').value='keep draft';
          api=async(path,body)=>{assert.equal(path,'/api/session/update');assert.equal(body.id,'A');return {...sessions[0],pinned:body.pinned,updated:10};};
          await pin('A').onclick();assert.equal(pin('A').attributes['aria-pressed'],'true');assert.equal(ids(),'A,C,B');
          api=async()=>{throw Error('pin failure');};await pin('A').onclick();assert.equal(pin('A').attributes['aria-pressed'],'true');
          assert.equal(active.id,'C');assert.equal(active.messages[0].text,'keep conversation');assert.equal($('prompt').value,'keep draft');
          assert.equal(sessionOrderSaving,false);
        })()""")

    def test_poll_keeps_sidebar_keyboard_focus_and_home_has_no_reorder_shortcut(self):
        self.run_case(r"""(async()=>{
          sessions.push({id:'D',title:'D',created:4,updated:4,pinned:false},{id:'E',title:'E',created:5,updated:5,pinned:false});renderSessions();
          handle('C').focus();sessions[2].state='running';renderSessions();assert.equal(document.activeElement,handle('C'));
          api=()=>{throw Error('No hidden-row move expected');};
          const last=row('B','home-recents').querySelector('.session-drag');
          assert.equal(last.hidden,true);assert.equal(last.disabled,true);assert.equal(last.onkeydown,undefined);
          assert.equal(row('B','home-recents').querySelector('.recent-card').onkeydown,undefined);assert.equal(ids(),'E,D,C,B,A');
        })()""")

    def test_pending_pin_blocks_reorder_until_its_actual_reply(self):
        self.run_case(r"""(async()=>{
          let reply,calls=0;api=()=>{calls++;return new Promise(resolve=>reply=resolve);};
          const pending=updateSession('A',{pinned:true});assert.equal(await moveSession('B','C','before'),false);
          assert.equal(calls,1);assert.equal(pin('A').attributes['aria-pressed'],'false');
          reply({...sessions[0],pinned:true,updated:10});await pending;assert.equal(ids(),'A,C,B');assert.equal(sessionOrderSaving,false);
        })()""")

    def test_delayed_pin_does_not_take_focus_from_a_new_input(self):
        self.run_case(r"""(async()=>{
          let reply;api=()=>new Promise(resolve=>reply=resolve);pin('A').focus();
          const pending=pin('A').onclick();$('prompt').focus();$('prompt').value='새 질문 작성 중';
          reply({...sessions[0],pinned:true,updated:10});await pending;
          assert.equal(document.activeElement,$('prompt'));assert.equal($('prompt').value,'새 질문 작성 중');
          assert.equal(pin('A').attributes['aria-pressed'],'true');
        })()""")

    def test_pointer_threshold_cancel_capture_loss_and_escape_never_save(self):
        self.run_case(r"""(()=>{
          api=()=>{throw Error('Cancelled pointer interaction must not save');};
          let source=handle('A');source.onpointerdown(event(10,250));source.onpointermove(event(13,252));assert.equal(sessionPointerDrag.active,false);source.onpointerup(event(13,252));assert.equal(sessionPointerDrag,null);
          for(const end of ['onpointercancel','onlostpointercapture']){source=handle('A');source.onpointerdown(event(10,250));source.onpointermove(event(30,15));source[end](event());assert.equal(sessionDragId,null);assert.equal(sessionPointerDrag,null);assert.equal(ids(),'C,B,A');}
          source=handle('A');source.onpointerdown(event(10,250));source.onpointermove(event(30,15));source.onkeydown({key:'Escape',preventDefault(){}});assert.equal(sessionPointerDrag,null);
          assert.ok(cancelledFrames.length);assert.equal(source.capture,null);
        })()""")

    def test_pointer_drop_outside_clip_or_under_overlay_is_cancelled(self):
        self.run_case(r"""(()=>{
          api=()=>{throw Error('Clipped/covered row must not save');};
          const parent=el('div');parent.testStyle={overflowY:'auto'};parent.bounds={left:0,top:80,right:300,bottom:300,width:300,height:220};parent.append($('sessions'));
          let source=handle('A');source.onpointerdown(event(10,250));source.onpointermove(event(30,15));assert.equal(sessionPointerDrag.target,null);source.onpointerup(event(30,15));
          source=handle('A');source.onpointerdown(event(10,250));blockedHit=true;source.onpointermove(event(30,150));assert.equal(sessionPointerDrag.target,null);source.onpointerup(event(30,150));assert.equal(ids(),'C,B,A');
        })()""")

    def test_touch_pointer_autoscroll_and_cleanup_do_not_affect_pin_or_task_click(self):
        self.run_case(r"""(()=>{
          let selected=0;selectSession=async()=>{selected++;};api=()=>{throw Error('Cancel must not save');};
          $('sessions').testStyle={overflowY:'auto'};$('sessions').scrollHeight=600;$('sessions').clientHeight=300;
          const source=handle('A');source.onpointerdown(event(10,250,{pointerType:'touch'}));source.onpointermove(event(30,292,{pointerType:'touch'}));
          assert.ok(frames.length);blockedHit=true;frames.shift()();assert.equal($('sessions').scrollTop,0);
          blockedHit=false;source.onpointermove(event(30,292,{pointerType:'touch'}));frames.shift()();assert.ok($('sessions').scrollTop>0);assert.equal(selected,0);
          source.onpointercancel(event());const stopped=$('sessions').scrollTop;for(const tick of frames)tick();assert.equal($('sessions').scrollTop,stopped);assert.equal(sessionPointerDrag,null);
          assert.equal(pin('A').attributes['aria-pressed'],'false');assert.equal(source.capture,null);
        })()""")


if __name__ == '__main__':
    unittest.main()
