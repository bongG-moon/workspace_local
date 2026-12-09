"""Exact visible background endings are read independently of foreground turns."""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')
HARNESS = r'''
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const frames=new Map(),timers=new Map(),windows=new Map(),documents=new Map();
const clock={now:10000,id:0},view={focused:true,secondary:false,modal:false,locked:false,occluded:false};
class FakeDate extends Date {static now(){return clock.now;}}
class Element {
 constructor(kind=''){this.kind=kind;this.hidden=false;this.isConnected=true;this.children=[];this.dataset={};this.handlers=new Map();this.rect={top:20,bottom:80,left:0,right:400,width:400,height:60};this.classList={contains:value=>value===kind};}
 addEventListener(name,fn){this.handlers.set(name,fn);}
 getBoundingClientRect(){return {...this.rect};}
 contains(node){return node===this||this.children.some(child=>child.contains(node));}
 querySelector(selector){return this.children.find(child=>child.kind===selector)||null;}
}
const nodes=new Map(),get=id=>{if(!nodes.has(id))nodes.set(id,new Element(id));return nodes.get(id);};
get('work-area').rect={top:0,bottom:400,left:0,right:400,width:400,height:400};
const context={assert,console,Date:FakeDate,clock,view,requests:[],nodes,frames,timers,
 $:get,sessions:[],active:null,pendingSelection:null,selectionGeneration:1,appClosed:false,innerHeight:600,innerWidth:500,
 secondaryViewOpen:()=>view.secondary,WorkspaceUpgrade:{isLocked:()=>view.locked},
 requestAnimationFrame:fn=>{const id=++clock.id;frames.set(id,fn);return id;},cancelAnimationFrame:id=>frames.delete(id),
 setTimeout:(fn,delay)=>{const id=++clock.id;timers.set(id,{fn,at:clock.now+delay});return id;},clearTimeout:id=>timers.delete(id),
 addEventListener:(name,fn)=>windows.set(name,fn),
 document:{visibilityState:'visible',hasFocus:()=>view.focused,querySelector:()=>view.modal?{}:null,
  addEventListener:(name,fn)=>documents.set(name,fn),elementFromPoint:(x,y)=>view.occluded?{}:get('conversation').children.map(card=>card.children[0]).find(node=>node.isConnected&&y>=node.rect.top&&y<=node.rect.bottom)},
};
context.api=async(path,body)=>{context.requests.push({path,body});const task=context.sessions.find(row=>row.id===body.id);return {id:body.id,backgroundTasks:task.backgroundTasks.map(row=>({...row,completionReceipt:{...row.completionReceipt,seen:body.receiptIds.includes(row.completionReceipt.id)||row.completionReceipt.seen}}))};};
context.WorkspaceBackgroundTasks={records:item=>item?.backgroundTasks||[],acknowledge:(id,ids,reply)=>{const row=context.sessions.find(item=>item.id===id);for(const record of row.backgroundTasks)if(ids.includes(record.completionReceipt.id))record.completionReceipt.seen=true;}};
context.flush=()=>{for(let n=0;frames.size;n++){assert.ok(n<30,'bounded frames');const batch=[...frames.values()];frames.clear();for(const fn of batch)fn();}};
context.advance=ms=>{context.flush();clock.now+=ms;for(const [id,timer]of [...timers])if(timer.at<=clock.now){timers.delete(id);timer.fn();}context.flush();};
context.settle=()=>new Promise(resolve=>setImmediate(resolve));
context.fire=name=>windows.get(name)?.();
context.card=(record,top=20)=>{const card=new Element('background-task-card'),summary=new Element('summary');summary.rect={top,bottom:top+60,left:0,right:400,width:400,height:60};card.dataset={backgroundReceiptId:record.completionReceipt.id,backgroundReceiptSeen:String(record.completionReceipt.seen),state:record.state};card.children=[summary];get('conversation').children.push(card);return card;};
vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context);
Promise.resolve(vm.runInContext('(async()=>{'+process.argv[3]+'})()',context)).catch(error=>{console.error(error.stack||error);process.exitCode=1;});
'''
SETUP = r'''
const receipt=(n,state='completed')=>({id:'task-'+n,state,runId:'old-run',completionReceipt:{id:String(n).repeat(64),seen:false}});
const one=receipt(1),two=receipt(2,'error');
active={id:'A',state:'running',lastRunId:'new-run',backgroundTasks:[one,two]};sessions=[active];
const reads=WorkspaceBackgroundReceipts;
'''


@unittest.skipUnless(NODE, 'Node.js is required')
class BackgroundReadFrontendTests(unittest.TestCase):
    def run_case(self, script):
        result = subprocess.run([NODE, '-', str(ROOT/'local_app/web/background-receipts.js'), SETUP+script],
                                input=HARNESS, text=True, encoding='utf-8', capture_output=True, timeout=10)
        self.assertEqual(0, result.returncode, result.stderr or result.stdout)

    def test_visible_summary_reads_only_exact_receipt_after_dwell(self):
        self.run_case(r'''
          card(one);card(two,600);reads.changed();advance(299);assert.equal(requests.length,0);
          advance(1);await settle();flush();assert.equal(requests.length,1);
          assert.equal(requests[0].path,'/api/session/background-read');
          assert.deepEqual(requests[0].body,{id:'A',receiptIds:[one.completionReceipt.id]});
          assert.equal(one.completionReceipt.seen,true);assert.equal(two.completionReceipt.seen,false);
          assert.equal(active.state,'running');assert.equal(active.lastRunId,'new-run');
          reads.changed();advance(600);assert.equal(requests.length,1);
        ''')

    def test_hidden_modal_pending_and_unfocused_context_never_reads(self):
        self.run_case(r'''
          card(one);
          const cases=[
            [()=>document.visibilityState='hidden',()=>document.visibilityState='visible'],
            [()=>view.focused=false,()=>view.focused=true],[()=>view.modal=true,()=>view.modal=false],
            [()=>view.secondary=true,()=>view.secondary=false],[()=>view.locked=true,()=>view.locked=false],
            [()=>$('task-view').hidden=true,()=>$('task-view').hidden=false],
            [()=>$('conversation').hidden=true,()=>$('conversation').hidden=false],
            [()=>pendingSelection={id:'B'},()=>pendingSelection=null],[()=>appClosed=true,()=>appClosed=false]
          ];
          for(const [hide,restore]of cases){hide();reads.changed();advance(300);await settle();assert.equal(requests.length,0);restore();reads.reset();}
          reads.changed();advance(300);await settle();assert.equal(requests.length,1);
        ''')

    def test_metadata_without_matching_rendered_summary_is_not_read(self):
        self.run_case(r'''
          reads.changed();advance(500);assert.equal(requests.length,0);
          const node=card(one);node.dataset.state='running';reads.changed();advance(500);assert.equal(requests.length,0);
          node.dataset.state='completed';node.dataset.backgroundReceiptId='9'.repeat(64);reads.changed();advance(500);assert.equal(requests.length,0);
          node.dataset.backgroundReceiptId=one.completionReceipt.id;reads.changed();advance(300);await settle();assert.equal(requests.length,1);
        ''')

    def test_offscreen_or_covered_summary_waits_until_visible(self):
        self.run_case(r'''
          const node=card(two,600);reads.changed();advance(300);assert.equal(requests.length,0);
          node.children[0].rect.top=20;node.children[0].rect.bottom=80;view.occluded=true;reads.changed();advance(300);assert.equal(requests.length,0);
          view.occluded=false;reads.changed();advance(300);await settle();assert.equal(two.completionReceipt.seen,true);
        ''')

    def test_blur_and_new_selection_restart_visibility_dwell(self):
        self.run_case(r'''
          card(one);reads.changed();advance(200);view.focused=false;fire('blur');advance(200);assert.equal(requests.length,0);
          view.focused=true;fire('focus');advance(200);selectionGeneration++;advance(100);assert.equal(requests.length,0);
          advance(299);assert.equal(requests.length,0);advance(1);await settle();assert.equal(requests.length,1);
        ''')

    def test_receipt_replacement_during_dwell_does_not_read_new_arrival(self):
        self.run_case(r'''
          const node=card(one);reads.changed();advance(200);
          active.backgroundTasks=[two];reads.changed();advance(100);assert.equal(requests.length,0);
          node.dataset.backgroundReceiptId=two.completionReceipt.id;node.dataset.state='error';reads.changed();advance(299);assert.equal(requests.length,0);
          advance(1);await settle();assert.equal(requests.length,1);assert.deepEqual(requests[0].body.receiptIds,[two.completionReceipt.id]);
        ''')

    def test_pending_ack_deduplicates_checks_and_cannot_read_another_task(self):
        self.run_case(r'''
          let resolve;api=(path,body)=>{requests.push({path,body});return new Promise(done=>resolve=done);};
          card(one);reads.changed();advance(300);assert.equal(requests.length,1);
          for(let i=0;i<30;i++){reads.changed();advance(300);}assert.equal(requests.length,1);
          active={id:'B',state:'done',backgroundTasks:[receipt(3)]};sessions.push(active);selectionGeneration++;reads.reset();
          resolve({id:'A',backgroundTasks:[{...one,completionReceipt:{...one.completionReceipt,seen:true}}]});await settle();flush();
          assert.equal(one.completionReceipt.seen,true);assert.equal(active.backgroundTasks[0].completionReceipt.seen,false);
        ''')

    def test_failed_read_keeps_unread_with_event_driven_backoff(self):
        self.run_case(r'''
          const original=api;api=async(path,body)=>{requests.push({path,body});throw Error('save failed');};
          card(one);reads.changed();advance(300);await settle();flush();assert.equal(requests.length,1);assert.equal(one.completionReceipt.seen,false);
          assert.equal(timers.size,0);api=original;advance(6000);assert.equal(requests.length,1);
          reads.changed();advance(300);await settle();assert.equal(requests.length,2);assert.equal(one.completionReceipt.seen,true);
        ''')

    def test_wrong_task_or_unsaved_reply_never_clears_marker(self):
        self.run_case(r'''
          api=async(path,body)=>{requests.push({path,body});return {id:'B',backgroundTasks:[one]};};
          card(one);reads.changed();advance(300);await settle();flush();assert.equal(one.completionReceipt.seen,false);
          clock.now+=6000;api=async()=>({id:'A',backgroundTasks:[one]});reads.changed();advance(300);await settle();assert.equal(one.completionReceipt.seen,false);
        ''')

    def test_multiple_visible_receipts_are_batched_without_per_task_timers(self):
        self.run_case(r'''
          card(one);card(two,120);for(let i=0;i<100;i++)reads.changed();assert.equal(frames.size,1);
          flush();assert.equal(timers.size,1);advance(300);await settle();
          assert.equal(requests.length,1);assert.deepEqual(requests[0].body.receiptIds,[one.completionReceipt.id,two.completionReceipt.id]);
          flush();assert.equal(timers.size,0);reads.reset();assert.equal(frames.size,0);
        ''')


if __name__ == '__main__':
    unittest.main()
