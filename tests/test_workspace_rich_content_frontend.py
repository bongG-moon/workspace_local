"""Behavioral checks for the dependency-free rich content DOM renderer."""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element {
  constructor(tag='div'){this.tagName=tag.toUpperCase();this.children=[];this.parentNode=null;this.attributes={};this.style={};this.className='';this._text='';this.hidden=false;}
  get isConnected(){return this.root===true||!!this.parentNode?.isConnected;}
  set textContent(value){this.children.forEach(c=>c.parentNode=null);this.children=[];this._text=String(value);}
  get textContent(){return this._text+this.children.map(c=>c.textContent||'').join('');}
  append(...nodes){for(let n of nodes){if(typeof n==='string')n={textContent:n};n.parentNode=this;this.children.push(n);}}
  replaceChildren(...nodes){this.children.forEach(n=>n.parentNode=null);this.children=[];this._text='';this.append(...nodes);}
  insertBefore(node,before){const at=this.children.indexOf(before);if(at<0)return this.append(node);node.parentNode=this;this.children.splice(at,0,node);}
  remove(){if(this.parentNode)this.parentNode.children=this.parentNode.children.filter(n=>n!==this);this.parentNode=null;}
  setAttribute(name,value){this.attributes[name]=String(value);}
  removeAttribute(name){delete this.attributes[name];if(name==='src')delete this.src;}
}
const all=(node,test)=>{const found=[];for(const child of node.children||[]){if(test(child))found.push(child);found.push(...all(child,test));}return found;};
const tag=(node,name)=>all(node,n=>n.tagName===name.toUpperCase());
const cls=(node,name)=>all(node,n=>String(n.className||'').split(' ').includes(name));
const observers=[];
class Observer{constructor(callback){this.callback=callback;this.nodes=[];observers.push(this);}observe(node){this.nodes.push(node);}unobserve(node){this.nodes=this.nodes.filter(n=>n!==node);}disconnect(){this.nodes=[];}trigger(visible=true){this.callback(this.nodes.map(target=>({target,isIntersecting:visible})));}}
const parent=new Element();parent.root=true;
let clipboard='',opens=[],apiCalls=[],replies=[];
const context={assert,console,URL,Set,Map,AbortController,encodeURIComponent,Element,all,tag,cls,parent,observers,active:{id:'A',workspace:'C:/work'},
document:{createElement:tag=>new Element(tag),createElementNS:(_namespace,tag)=>new Element(tag),createTextNode:text=>({textContent:String(text)})},
navigator:{clipboard:{writeText:async value=>{clipboard=value;}}},IntersectionObserver:Observer,
setTimeout:fn=>{return 1;},api:(path,body,signal)=>{apiCalls.push(path);return new Promise((resolve,reject)=>{replies.push({resolve,reject,signal});signal?.addEventListener("abort",()=>reject(Object.assign(new Error("aborted"),{name:"AbortError"})),{once:true});});},
preview:path=>opens.push(path),readClipboard:()=>clipboard,opens,apiCalls,replies,
flush:async()=>{for(let i=0;i<8;i++)await Promise.resolve();}};
vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context);
context.R=context.WorkspaceRichContent;
(async()=>{try{await vm.runInContext(process.argv[3],context);}catch(e){console.error(e.stack||e);process.exitCode=1;}})();
"""


@unittest.skipUnless(NODE, "Node.js is required for frontend behavior tests")
class WorkspaceRichContentFrontendTests(unittest.TestCase):
    def run_case(self, script):
        result = subprocess.run(
            [NODE, "-", str(ROOT / "local_app/web/rich-content.js"), script],
            input=HARNESS, text=True, encoding="utf-8", capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_markdown_and_code_never_interpret_untrusted_html(self):
        self.run_case(r"""(()=>{
          const source='<script>alert(1)</script>\n<img src=x onerror=evil()>\n**Bold** and `inline`\n```js\nconst text = "<img src=x>";\n```';
          assert.equal(R.render(parent,source),true);
          assert.equal(tag(parent,'script').length,0);assert.equal(tag(parent,'img').length,0);
          assert.equal(tag(parent,'strong')[0].textContent,'Bold');
          assert.equal(cls(parent,'rich-inline-code')[0].textContent,'inline');
          assert.equal(tag(parent,'pre')[0].textContent,'const text = "<img src=x>";');
          assert.ok(cls(parent,'rich-token-keyword').length>0);
          assert.ok(cls(parent,'rich-token-string').length>0);
        })()""")

    def test_code_copy_and_fold_preserve_literal_source_and_never_execute(self):
        self.run_case(r"""(async()=>{
          const source='print("한국어")\n# exact source\n';R.code(parent,source,'python');
          const buttons=tag(parent,'button');assert.equal(buttons.length,2);
          await buttons[0].onclick();assert.equal(readClipboard(),source);
          buttons[1].onclick();assert.equal(tag(parent,'pre')[0].hidden,true);
          assert.equal(buttons[1].attributes['aria-expanded'],'false');
          buttons[1].onclick();assert.equal(tag(parent,'pre')[0].hidden,false);
          assert.equal(apiCalls.length,0);assert.ok(!parent.textContent.includes('실행 완료'));
        })()""")

    def test_analysis_chart_shows_only_in_valid_closed_assistant_fence_and_preserves_numbers(self):
        self.run_case(r"""(()=>{
          const data={title:'설비별 변화',type:'bar',unit:'건',labels:['A','B'],series:[{name:'전주',values:[-14,7.7]},{name:'이번 주',values:[0,21]}],source:'점검.csv'};
          const fence=(d)=>'~~~ax-chart\n'+JSON.stringify(d)+'\n~~~', options={role:'assistant'};
          R.render(parent,'비교 결과\n'+fence(data),options);
          assert.equal(tag(parent,'figure').length,1);
          assert.equal(tag(parent,'rect').length,4);
          const checkHints=markTag=>{
            const marks=tag(parent,markTag).filter(n=>n.attributes['data-chart-hint']==='true');
            assert.equal(marks.map(n=>n.attributes['aria-label']).join('|'),'A · 전주 -14건|B · 전주 7.7건|A · 이번 주 0건|B · 이번 주 21건');
            assert.equal(tag(parent,'title').length,0);
          };
          checkHints('rect');
          const detail=tag(parent,'details')[0];
          assert.equal(tag(parent,'table').length,0);
          detail.open=true;detail.ontoggle();detail.ontoggle();
          assert.equal(tag(parent,'table').length,1);
          assert.equal(tag(parent,'td').map(n=>n.textContent).join('|'),'A|-14|0|B|7.7|21');
          for (const d of [{...data,series:[{name:'A',values:[1]}]}, {...data,labels:['A',5]}, {...data,type:'html'}]) {
            R.render(parent,fence(d),options);
            assert.equal(tag(parent,'figure').length,0);
            assert.equal(tag(parent,'pre')[0].textContent,JSON.stringify(d));
          }
          R.render(parent,fence(data).slice(0,-3),options);
          assert.equal(tag(parent,'figure').length,0);
          R.render(parent,fence(data),{role:'user'});
          assert.equal(tag(parent,'figure').length,0);
          R.render(parent,fence({...data,title:'<img onerror=alert()>',type:'line'}),options);
          assert.equal(tag(parent,'polyline').length,2);
          checkHints('g');
          assert.equal(tag(parent,'img').length,0);
          assert.ok(parent.textContent.includes('<img onerror=alert()>'));
          assert.equal(apiCalls.length,0);
        })()""")

    def test_stream_hides_chart_payload_but_keeps_preceding_and_following_prose_and_code_examples(self):
        self.run_case(r"""(()=>{
          let content='';
          const send=chunk=>{const offset=content.length;content+=chunk;return R.streamChart(parent,content,offset);};
          assert.equal(send('설명\n````text\n```ax-chart\nexample\n```\n````\n'),false);
          assert.equal(send('~~~ax-'),false);
          assert.equal(send('chart\n{"type":'),true);
          assert.ok(parent.textContent.includes('example'));
          assert.ok(parent.textContent.includes('그래프 준비 중'));
          assert.ok(!parent.textContent.includes('{"type"'));
          assert.equal(send('"bar",'),true);
          assert.ok(!parent.textContent.includes('"bar"'));
          assert.equal(send('\n~~~\n이후 설명'),true);
          assert.ok(parent.textContent.endsWith('이후 설명'));
          R.finishChartStream(parent,content,{});
          assert.ok(!parent.textContent.includes('그래프 준비 중'));
          assert.ok(parent.textContent.includes('{"type":"bar",'));
        })()""")

    def test_code_truncation_is_explicit_and_copy_uses_visible_scope(self):
        self.run_case(r"""(async()=>{
          R.code(parent,'a'.repeat(100010),'txt',{collapsed:true});
          assert.equal(tag(parent,'pre')[0].hidden,true);
          await tag(parent,'button')[0].onclick();assert.equal(readClipboard().length,100000);
          assert.match(parent.textContent,/표시된 부분/);
        })()""")

    def test_numbered_source_preserves_blank_lines_and_copies_original_without_numbers(self):
        self.run_case(r"""(async()=>{
          const text='# heading\r\n\r\n\tvalue\rfinal\n';
          const card=R.code(parent,text,'markdown',{lineNumbers:true});
          const gutter=cls(card,'source-line-numbers')[0];
          assert.equal(gutter.attributes['data-numbers'],'1\n2\n3\n4\n5');
          assert.equal(gutter.attributes['aria-hidden'],'true');
          assert.equal(gutter.textContent,'');
          assert.equal(tag(card,'code')[0].textContent,'# heading\n\n\tvalue\nfinal\n');
          assert.equal(cls(card,'source-markdown-heading')[0].textContent,'# heading\n');
          await tag(card,'button')[0].onclick();assert.equal(readClipboard(),text);
        })()""")

    def test_many_source_lines_render_one_page_with_absolute_line_numbers(self):
        self.run_case(r"""(async()=>{
          const text=Array.from({length:1200},(_,i)=>String(i+1)).join('\n');
          const card=R.code(parent,text,'python',{lineNumbers:true}), gutter=cls(card,'source-line-numbers')[0];
          const next=tag(card,'button').find(n=>n.title==='다음 500줄 보기');
          next.onclick();
          assert.equal(gutter.attributes['data-numbers'].split('\n')[0],'501');
          assert.equal(tag(card,'code')[0].textContent.split('\n').at(-1),'1000');
          await tag(card,'button')[0].onclick();assert.equal(readClipboard(),text);
        })()""")

    def test_many_tiny_fences_are_bounded_without_thousands_of_controls(self):
        self.run_case(r"""(()=>{
          const source=('```js\na\n```\n').repeat(1000);R.render(parent,source);
          assert.equal(cls(parent,'rich-code').length,1);assert.equal(tag(parent,'button').length,2);
          assert.equal(tag(parent,'pre')[0].textContent,source);assert.match(parent.textContent,/서식 없이/);
        })()""")

    def test_syntax_dom_budget_keeps_remaining_code_as_literal_text(self):
        self.run_case(r"""(()=>{
          const source='const a = 1;\n'.repeat(2500);R.code(parent,source,'javascript');
          assert.equal(tag(parent,'pre')[0].textContent,source);
          assert.ok(all(parent,()=>true).length<4100);
        })()""")

    def test_table_parses_escaped_and_inline_code_pipes(self):
        self.run_case(r"""(async()=>{
          R.render(parent,'| 이름 | 값 |\n| --- | --- |\n| A\\|B | `x|y` |');
          assert.equal(tag(parent,'th').length,2);assert.equal(tag(parent,'td').length,2);
          assert.equal(tag(parent,'td')[0].textContent,'A|B');assert.equal(tag(parent,'td')[1].textContent,'x|y');
          await tag(parent,'button')[0].onclick();assert.equal(readClipboard(),'이름\t값\nA|B\tx|y');
        })()""")

    def test_markdown_table_copy_matches_bold_headers_numbers_links_and_code(self):
        self.run_case(r"""(async()=>{
          R.render(parent,'| **항목** | **값** |\n| --- | --- |\n| **합계** | **468** |\n| [보고서](https://example.com/report) | `**468**` |\n| [파일](result.csv) | **`코드`** |');
          assert.equal(tag(parent,'strong')[2].textContent,'합계');
          assert.equal(tag(parent,'td')[1].textContent,'468');
          assert.equal(tag(parent,'td')[3].textContent,'**468**');
          await tag(parent,'button')[0].onclick();
          assert.equal(readClipboard(),'항목\t값\n합계\t468\n보고서\t**468**\n파일\t코드');
          assert.equal(apiCalls.length,0);assert.equal(opens.length,0);
        })()""")

    def test_markdown_copy_retains_literal_fallback_and_tsv_quoting(self):
        self.run_case(r"""(async()=>{
          R.table(parent,{columns:['**이름**','값'],rows:[['**합계**','a\tb\nc"d'],['<script>literal</script>','**unfinished']]},{markdown:true});
          await tag(parent,'button')[0].onclick();
          assert.equal(readClipboard(),'이름\t값\n합계\t"a\tb\nc""d"\n<script>literal</script>\t**unfinished');
          assert.equal(tag(parent,'script').length,0);
        })()""")

    def test_csv_literal_markdown_code_links_and_formulas_are_not_reinterpreted(self):
        self.run_case(r"""(async()=>{
          const values=['**468**','`x|y`','[보고서](https://example.com)','![image](chart.png)','=1+1'];
          R.table(parent,{columns:['**항목**','값'],rows:values.map(value=>[value,value])});
          await tag(parent,'button')[0].onclick();
          assert.equal(readClipboard(),['**항목**\t값',...values.map(value=>value+'\t'+value)].join('\n'));
          assert.equal(tag(parent,'strong').length,0);assert.equal(tag(parent,'a').length,0);
          assert.equal(observers.length,0);assert.equal(apiCalls.length,0);
        })()""")

    def test_markdown_image_cell_copy_uses_stable_label_without_extra_requests(self):
        self.run_case(r"""(async()=>{
          R.render(parent,'| 이미지 |\n| --- |\n| ![매출 차트](chart.png) |\n| ![외부 차트](https://example.com/chart.png) |');
          const copy=tag(parent,'button')[0],observerCount=observers.length;
          await copy.onclick();assert.equal(readClipboard(),'이미지\n매출 차트\n외부 차트');
          assert.equal(apiCalls.length,0);assert.equal(observers.length,observerCount);
          observers[0].trigger();assert.equal(apiCalls.length,1);
          replies[0].resolve({kind:'image',data:'data:image/png;base64,YQ=='});await flush();
          await copy.onclick();assert.equal(readClipboard(),'이미지\n매출 차트\n외부 차트');
          assert.equal(apiCalls.length,1);assert.equal(observers.length,observerCount);
        })()""")

    def test_markdown_copy_uses_only_bounded_displayed_cells(self):
        self.run_case(r"""(async()=>{
          const columns=Array.from({length:32},(_,i)=>'**col'+i+'**'),rows=Array.from({length:105},(_,r)=>columns.map((_,c)=>'**'+r+':'+c+'**'));
          R.table(parent,{columns,rows},{markdown:true});await tag(parent,'button')[0].onclick();
          const lines=readClipboard().split('\n');assert.equal(lines.length,101);
          assert.equal(lines[0].split('\t').length,30);assert.equal(lines[100].split('\t')[29],'99:29');
          assert.ok(!readClipboard().includes('**'));assert.match(parent.textContent,/복사는 표시된 범위/);
        })()""")

    def test_tables_bound_rows_columns_and_copy_only_visible_scope(self):
        self.run_case(r"""(async()=>{
          const columns=Array.from({length:35},(_,i)=>'col'+i),rows=Array.from({length:120},(_,r)=>columns.map((_,c)=>r+':'+c));
          R.table(parent,{columns,rows});assert.equal(tag(parent,'th').length,30);assert.equal(tag(parent,'td').length,3000);
          await tag(parent,'button')[0].onclick();const lines=readClipboard().split('\n');
          assert.equal(lines.length,101);assert.equal(lines[0].split('\t').length,30);assert.match(parent.textContent,/복사는 표시된 범위/);
        })()""")

    def test_table_data_is_plain_text_and_tsv_escapes_cell_separators(self):
        self.run_case(r"""(async()=>{
          R.table(parent,{columns:['name','value'],rows:[['<img src=x>','a\tb\nc"d']]});
          assert.equal(tag(parent,'img').length,0);await tag(parent,'button')[0].onclick();
          assert.equal(readClipboard(),'name\tvalue\n<img src=x>\t"a\tb\nc""d"');
        })()""")

    def test_images_wait_until_visible_and_remote_images_never_load(self):
        self.run_case(r"""(async()=>{
          R.render(parent,'![local](chart.png)\n![remote](https://example.com/a.png)\n![bad](javascript:alert(1))',{sessionId:'A',workspace:'C:/work'});
          assert.equal(apiCalls.length,0);assert.equal(tag(parent,'img').length,0);
          assert.equal(tag(parent,'a').length,1);assert.equal(tag(parent,'a')[0].rel,'noopener noreferrer');
          observers[0].trigger();assert.equal(apiCalls.length,1);assert.match(apiCalls[0],/path=C%3A%2Fwork%2Fchart.png/);
          replies[0].resolve({kind:'image',data:'data:image/png;base64,YQ=='});await flush();
          assert.equal(tag(parent,'img').length,1);assert.equal(tag(parent,'img')[0].alt,'local');
          observers[0].trigger(false);assert.equal(tag(parent,'img').length,0);
        })()""")

    def test_reconnected_history_never_rebinds_relative_links_even_at_same_path(self):
        self.run_case(r"""(async()=>{
          for(const workspace of ['C:/new','C:/work']){
            const options={sessionId:'A',workspace,workspaceDetached:true};
            R.render(parent,'[보고서](report.md) [상위 파일](../report.csv) ![그림](chart.png)',options);
            assert.equal(cls(parent,'rich-file-unavailable').length,3);
            assert.equal(tag(parent,'button').length,0);assert.equal(tag(parent,'img').length,0);
            assert.equal(observers.length,0);assert.equal(apiCalls.length,0);
            assert.match(parent.textContent,/이전 폴더 파일/);
            assert.ok(cls(parent,'rich-file-unavailable').every(n=>!n.onclick));
            // New messages use the new folder, including a recreated same-name folder.
            R.render(parent,'[보고서](report.md)',{sessionId:'A',workspace});
            assert.equal(cls(parent,'rich-file-unavailable').length,0);
            await cls(parent,'rich-file-link')[0].onclick();
            assert.equal(opens.at(-1),workspace+'/report.md');
          }
        })()""")

    def test_reconnected_history_keeps_web_and_absolute_file_destinations(self):
        self.run_case(r"""(async()=>{
          R.render(parent,'[웹](https://example.com/report) ![외부 그림](https://example.com/a.png) [원본](C:/old/report.md) [다른 원본](/old/report.csv)',
            {sessionId:'A',workspace:'C:/new',workspaceDetached:true});
          assert.equal(cls(parent,'rich-file-unavailable').length,0);
          assert.equal(tag(parent,'a').length,2);assert.equal(cls(parent,'rich-file-link').length,2);
          for(const link of cls(parent,'rich-file-link'))await link.onclick();
          assert.equal(opens.join('|'),'C:/old/report.md|/old/report.csv');
          assert.equal(apiCalls.length,0);
        })()""")

    def test_reconnected_history_file_chips_skip_relative_images_and_actions(self):
        self.run_case(r"""(async()=>{
          const actions=[];
          R.files(parent,['report.md',{path:'chart.png'},'C:/old/report.csv'],{
            sessionId:'A',workspace:'C:/new',workspaceDetached:true,
            fileAction:path=>{actions.push(path);return new Element('button');}
          });
          assert.equal(cls(parent,'rich-file-unavailable').length,2);
          assert.equal(cls(parent,'rich-image').length,0);assert.equal(observers.length,0);
          assert.deepEqual(actions,['C:/old/report.csv']);assert.equal(apiCalls.length,0);
          await cls(parent,'rich-file-chip')[0].onclick();assert.equal(opens.join('|'),'C:/old/report.csv');
        })()""")

    def test_images_bound_requests_and_mounted_data_and_reset_releases_sources(self):
        self.run_case(r"""(async()=>{
          R.files(parent,Array.from({length:8},(_,i)=>'chart'+i+'.png'),{sessionId:'A'});
          observers[0].trigger();assert.equal(apiCalls.length,2);
          for(let i=0;i<8;i++){replies[i].resolve({kind:'image',data:'data:image/png;base64,YQ=='});await flush();}
          assert.equal(apiCalls.length,8);assert.equal(tag(parent,'img').length,4);
          const retained=tag(parent,'img');R.reset();assert.equal(tag(parent,'img').length,0);assert.ok(retained.every(img=>!img.src));
        })()""")

    def test_detached_message_keeps_inline_image_observers_when_adding_attachments(self):
        self.run_case(r"""(async()=>{
          const article=new Element('article'),body=new Element('div');
          R.render(body,'![chart](chart.png)',{sessionId:'A'});article.append(body);
          R.files(article,['source.png'],{sessionId:'A'});parent.append(article);
          observers[0].trigger();assert.equal(apiCalls.length,2);
          for(const reply of replies)reply.resolve({kind:'image',data:'data:image/png;base64,YQ=='});await flush();
          assert.equal(tag(parent,'img').length,2);
        })()""")

    def test_delayed_image_from_old_session_does_not_mount_or_open(self):
        self.run_case(r"""(async()=>{
          R.files(parent,['chart.png'],{sessionId:'A'});observers[0].trigger();
          const old=cls(parent,'rich-image')[0];R.reset();active={id:'B',workspace:'C:/other'};
          replies[0].resolve({kind:'image',data:'data:image/png;base64,YQ=='});await flush();
          assert.equal(tag(parent,'img').length,0);await old.onclick();assert.equal(opens.length,0);
        })()""")

    def test_reset_aborts_obsolete_images_and_releases_slots_without_old_replies(self):
        self.run_case(r"""(async()=>{
          R.files(parent,['old1.png','old2.png','old3.png'],{sessionId:'A'});
          observers[0].trigger();assert.equal(apiCalls.length,2);
          R.reset();assert.ok(replies.slice(0,2).every(row=>row.signal.aborted));
          parent.replaceChildren();active={id:'B',workspace:'C:/new'};
          R.files(parent,['new1.png','new2.png','new3.png'],{sessionId:'B'});
          observers[1].trigger();await flush();
          assert.equal(apiCalls.length,4);assert.ok(apiCalls.slice(2).every(path=>path.includes('id=B')));
          replies[0].resolve({kind:'image',data:'data:image/png;base64,YQ=='});await flush();
          assert.equal(apiCalls.length,4,'settling an aborted request twice must not free an extra slot');
          replies[2].resolve({kind:'image',data:'data:image/png;base64,YQ=='});await flush();
          assert.equal(apiCalls.length,5);assert.equal(tag(parent,'img').length,1);
          R.reset();assert.ok(replies.slice(3).every(row=>row.signal.aborted));await flush();
        })()""")

    def test_failed_or_malformed_image_has_manual_open_and_no_unsafe_src(self):
        self.run_case(r"""(async()=>{
          R.files(parent,['missing.png','bad.png'],{sessionId:'A'});observers[0].trigger();
          replies[0].reject(new Error('not found'));replies[1].resolve({kind:'image',data:'data:image/svg+xml;base64,PHN2Zz4='});await flush();
          assert.equal(tag(parent,'img').length,0);assert.match(parent.textContent,/파일 열어 보기/);
          await cls(parent,'rich-image')[0].onclick();assert.equal(opens[0],'C:/work/missing.png');
        })()""")

    def test_local_images_reject_network_and_device_paths(self):
        self.run_case(r"""(()=>{
          R.files(parent,['\\\\server\\share\\x.png','//server/x.png','data:image/png;base64,YQ==','https://example.com/x.png','C:/work/ok.png'],{sessionId:'A'});
          observers[0].trigger();assert.equal(apiCalls.length,1);assert.match(apiCalls[0],/ok.png/);
        })()""")

    def test_oversized_decoded_image_drops_pixels_and_keeps_file_action(self):
        self.run_case(r"""(async()=>{
          R.files(parent,['huge.png'],{sessionId:'A'});observers[0].trigger();
          replies[0].resolve({kind:'image',data:'data:image/png;base64,YQ=='});await flush();
          const img=tag(parent,'img')[0];img.naturalWidth=5000;img.naturalHeight=5000;img.onload();
          assert.equal(tag(parent,'img').length,0);assert.match(parent.textContent,/파일 열어 보기/);
        })()""")


if __name__ == "__main__":
    unittest.main()
