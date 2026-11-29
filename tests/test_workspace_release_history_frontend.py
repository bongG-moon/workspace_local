"""Read-only history: lazy requests, stale replies, safe rendering and selection."""
import json
import subprocess
import unittest

from tests.test_workspace_frontend_state import HARNESS, NODE, ROOT


SNAPSHOT = {
    "status": "ready", "currentVersion": "0.23.0",
    "source": {"provider": "gitlab", "label": "사내 GitLab"},
    "entries": [
        {"version": "0.23.0", "title": "간편 화면", "notes": "화면을 편하게 사용해요.",
         "publishedAt": None, "origin": "published", "noteSource": "deployment", "url": ""},
        {"version": "0.22.0", "title": "이전 버전", "notes": "이전 변경 내용",
         "publishedAt": "2026-10-01T00:00:00Z", "origin": "published",
         "url": "https://gitlab.example/team/workspace/-/releases/v0.22.0"},
    ], "checkedAt": 1790899200, "error": None,
}


@unittest.skipUnless(NODE, "Node.js is required for release history UI checks")
class WorkspaceReleaseHistoryFrontendTests(unittest.TestCase):
    def run_case(self, scenario):
        harness = HARNESS.replace(
            "const nodes=new Map();",
            "Object.defineProperty(Element.prototype,'textContent',{get(){return (this._text||'')+this.children.map(n=>n.textContent||'').join('');},"
            "set(value){for(const n of this.children||[])if(n&&typeof n==='object')n.parent=null;this.children=[];this._text=String(value);}});"
            "const timers=new Map();let nextTimer=1;const nodes=new Map();",
        ).replace(
            "const context={assert,console,URLSearchParams,AbortController,Date,Map,Set,",
            "const context={assert,console,URL,URLSearchParams,AbortController,Date,Map,Set,timers,"
            "tick:async()=>{const item=timers.entries().next().value;assert.ok(item);timers.delete(item[0]);item[1]();for(let i=0;i<12;i++)await Promise.resolve();},",
        ).replace(
            "setInterval(){},setTimeout(){return 1;},clearTimeout(){},",
            "setInterval(){throw Error('No permanent polling');},setTimeout(fn){const id=nextTimer++;timers.set(id,fn);return id;},clearTimeout(id){timers.delete(id);},",
        ).replace("this.children=[];this.append(...nodes);", "this.children=[];this._text='';this.append(...nodes);")
        setup = """
          document.createElementNS=(_namespace,tag)=>document.createElement(tag);
          const $=id=>document.getElementById(id),calls=[];
          $('settings-dialog').tagName='DIALOG';$('settings-dialog').open=true;
          $('settings-dialog').append($('release-history-open'));
          let responder=async()=>fixture;
          WorkspaceReleaseHistory.attach({api:async(path,data,signal)=>{calls.push({path,data,signal});return responder(data,signal);},
            openDialog:id=>$(id).showModal()});
          const open=()=>{$('release-history-open').focus();return $('release-history-open').onclick();};
          const select=version=>{$('release-history-version').value=version;$('release-history-version').onchange();};
          const flush=async()=>{for(let i=0;i<12;i++)await Promise.resolve();};
          const descendants=node=>(node.children||[]).flatMap(child=>[child,...descendants(child)]);
          const tags=tag=>descendants($('release-history-notes')).filter(node=>node.tagName===tag.toUpperCase());
        """
        result = subprocess.run(
            [NODE, "-", str(ROOT / "local_app/web/release-history.js"),
             "const fixture=" + json.dumps(SNAPSHOT) + ";" + setup + scenario],
            input=harness, text=True, encoding="utf-8", capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_deployment_notes_appear_automatically_without_bundled_catalog(self):
        self.run_case("""(async()=>{
          const bundled={...fixture.entries[0],origin:'bundled',notes:'설치본 기본 설명'};
          fixture.bundledEntries=[bundled];fixture.entries.unshift(bundled);
          await open();
          assert.equal($('release-history-version').value,'0.23.0');
          assert.equal($('release-history-notes').textContent,'화면을 편하게 사용해요.');
          const count=calls.length;select('0.22.0');
          assert.equal($('release-history-notes').textContent,'이전 변경 내용');
          assert.equal(calls.length,count);assert.equal(count,2);
          assert.match($('release-history-help').textContent,/배포할 때 작성한 변경 내용/);
        })()""")

    def test_missing_deployment_history_never_substitutes_bundled_notes(self):
        self.run_case("""(async()=>{
          const bundled={...fixture.entries[0],origin:'bundled'};
          for(const entries of [[],[bundled]]){
            responder=async()=>({...fixture,entries,bundledEntries:[bundled]});await open();
            assert.equal($('release-history-content').hidden,true);
            assert.equal($('release-history-notes').textContent,'');
            assert.equal($('release-history-version').disabled,true);
            assert.match($('release-history-empty').textContent,/확인된 배포 내역이 없어요/);
            $('release-history-dismiss').onclick();
          }
        })()""")

    def test_attach_does_not_fetch_and_open_gets_cache_then_checks_once(self):
        self.run_case("""(async()=>{
          assert.equal(calls.length,0);assert.equal(timers.size,0);
          assert.equal($('release-history-open').hidden,false);
          await open();assert.equal(calls.length,2);
          assert.equal(calls[0].data,undefined);
          assert.equal(JSON.stringify(calls[1].data),JSON.stringify({action:'check',force:false}));
          assert.ok(calls.every(call=>call.path==='/api/app-update-history'));
          assert.equal(timers.size,0);assert.equal(document.activeElement,$('release-history-close'));
          await $('release-history-open').onclick();assert.equal(calls.length,2);
        })()""")

    def test_cached_notes_display_before_slow_check_and_current_version_selected(self):
        self.run_case("""(async()=>{
          let reply;responder=async data=>data?new Promise(resolve=>reply=resolve):fixture;
          const pending=open();await flush();
          assert.equal($('release-history-version').value,'0.23.0');
          assert.equal($('release-history-notes').textContent,fixture.entries[0].notes);
          assert.equal($('release-history-current').hidden,false);
          assert.match($('release-history-meta').textContent,/사내 배포 설명 · 배포 기록일 확인 필요/);
          reply(fixture);await pending;
        })()""")

    def test_previous_version_selection_is_read_only_and_uses_published_label(self):
        self.run_case("""(async()=>{
          await open();select('0.22.0');
          assert.equal($('release-history-current').hidden,true);
          assert.equal($('release-history-detail-title').textContent,'이전 버전');
          assert.match($('release-history-meta').textContent,/사내 배포 설명 · 배포 기록일/);
          assert.equal(calls.length,2);
        })()""")

    def test_internal_legacy_and_explicit_deployment_notes_are_preserved(self):
        self.run_case("""(async()=>{
          for(const extra of [{},{noteSource:'deployment'}]){
            responder=async()=>({...fixture,entries:[{...fixture.entries[1],...extra,notes:'사내 배포 담당자가 작성한 실제 설명'}]});
            await open();assert.equal($('release-history-notes').textContent,'사내 배포 담당자가 작성한 실제 설명');
            assert.match($('release-history-meta').textContent,/사내 배포 설명 · 배포 기록일/);
            assert.match($('release-history-version').children[0].textContent,/사내 배포 설명/);
            assert.match($('release-history-help').textContent,/배포할 때 작성한 변경 내용/);
            $('release-history-dismiss').onclick();
          }
        })()""")

    def test_package_record_overrides_bundled_notes_in_either_order(self):
        self.run_case("""(async()=>{
          const bundled={...fixture.entries[0],origin:'bundled',notes:'개발자 기본 변경 설명'};
          const published={...bundled,origin:'published',noteSource:'package',notes:'사용하면 안 되는 설명',publishedAt:'2026-10-01T00:00:00Z'};
          for(const entries of [[bundled,published],[published,bundled]]){
            responder=async()=>({...fixture,entries});await open();
            assert.equal($('release-history-version').children.length,1);
            assert.equal($('release-history-notes').textContent,'당시 배포 설명을 확인할 수 없습니다.');
            assert.equal($('release-history-notes').dataset.empty,'true');
            assert.match($('release-history-meta').textContent,/배포 파일 기록 · 패키지 등록일/);
            assert.doesNotMatch($('release-history-meta').textContent,/배포 기록일/);
            assert.match($('release-history-help').textContent,/당시 작성한 변경 설명은 남아 있지/);
            $('release-history-dismiss').onclick();
          }
        })()""")

    def test_native_release_body_is_plain_text_and_date_is_release_registration(self):
        self.run_case("""(async()=>{
          responder=async()=>({...fixture,entries:[{...fixture.entries[1],noteSource:'gitlab-release',notes:'사내 릴리스 설명 <img src=x onerror=alert(1)>'}]});
          await open();assert.match($('release-history-meta').textContent,/GitLab 릴리스 설명 · 릴리스 등록일/);
          assert.equal($('release-history-notes').textContent,'사내 릴리스 설명 <img src=x onerror=alert(1)>');
          assert.equal(tags('img').length,0);
          assert.equal($('release-history-notes').dataset.empty,'false');
        })()""")

    def test_refresh_updates_same_version_provenance_without_changing_selection(self):
        self.run_case("""(async()=>{
          responder=async()=>({...fixture,entries:[{...fixture.entries[1],noteSource:'package',notes:''}]});
          await open();assert.match($('release-history-version').children[0].textContent,/배포 파일 기록/);
          responder=async()=>({...fixture,entries:[{...fixture.entries[1],noteSource:'gitlab-release',notes:'서버에서 조회한 실제 변경 설명'}]});
          await $('release-history-refresh').onclick();
          assert.equal($('release-history-version').value,'0.22.0');
          assert.match($('release-history-version').children[0].textContent,/GitLab 릴리스 설명/);
          assert.equal($('release-history-notes').textContent,'서버에서 조회한 실제 변경 설명');
          assert.equal(calls.length,3);
        })()""")

    def test_unknown_provenance_is_rejected_and_missing_dates_do_not_claim_bundle(self):
        self.run_case("""(async()=>{
          for(const noteSource of ['wrong','',null,{}]){
            responder=async()=>({...fixture,entries:[{...fixture.entries[1],noteSource}]});
            await open();assert.equal($('release-history-version').children.length,0);$('release-history-dismiss').onclick();
          }
          for(const [noteSource,label] of [['package','패키지 등록일'],['gitlab-release','릴리스 등록일'],['deployment','배포 기록일']]){
            responder=async()=>({...fixture,entries:[{...fixture.entries[1],noteSource,publishedAt:null,notes:''}]});
            await open();assert.ok($('release-history-meta').textContent.includes(label+' 확인 필요'));
            assert.doesNotMatch($('release-history-meta').textContent,/앱에 포함된/);$('release-history-dismiss').onclick();
          }
        })()""")

    def test_github_remains_generic_and_bundled_provenance_is_not_displayed(self):
        self.run_case("""(async()=>{
          responder=async()=>({...fixture,source:{provider:'github'},entries:[{...fixture.entries[1],noteSource:'deployment'}]});
          await open();assert.match($('release-history-meta').textContent,/배포 이력/);
          assert.doesNotMatch($('release-history-meta').textContent,/사내|패키지|릴리스 등록일/);$('release-history-dismiss').onclick();
          responder=async()=>({...fixture,entries:[{...fixture.entries[0],origin:'bundled',noteSource:'package'}]});
          await open();assert.equal($('release-history-notes').textContent,'');
          assert.equal($('release-history-content').hidden,true);
        })()""")

    def test_only_loading_open_dialog_polls_local_gets_then_stops_ready(self):
        self.run_case("""(async()=>{
          let loading=true;responder=async()=>({...fixture,status:loading?'loading':'ready'});
          await open();assert.equal(timers.size,1);select('0.22.0');
          await tick();assert.equal(calls.length,3);assert.equal(calls[2].data,undefined);
          assert.equal($('release-history-version').value,'0.22.0');
          loading=false;await tick();assert.equal(timers.size,0);assert.equal(calls.length,4);
          assert.equal($('release-history-version').value,'0.22.0');
        })()""")

    def test_polling_is_bounded_and_explicit_retry_can_start_again(self):
        self.run_case("""(async()=>{
          responder=async()=>({...fixture,status:'loading'});await open();
          for(let i=0;i<30;i++)await tick();
          assert.equal(timers.size,0);assert.match($('release-history-status').textContent,/오래 걸리고/);
          assert.equal($('release-history-refresh').disabled,false);
          responder=async()=>fixture;await $('release-history-refresh').onclick();
          assert.equal(JSON.stringify(calls.at(-1).data),JSON.stringify({action:'check',force:true}));
        })()""")

    def test_close_stops_polling_and_restores_trigger_focus(self):
        self.run_case("""(async()=>{
          responder=async()=>({...fixture,status:'loading'});await open();assert.equal(timers.size,1);
          let prevented=false;$('release-history-dialog').oncancel({preventDefault(){prevented=true;}});
          assert.equal(prevented,true);assert.equal(timers.size,0);
          assert.equal(document.activeElement,$('release-history-open'));
          assert.equal($('release-history-open').getAttribute('aria-expanded'),'false');
        })()""")

    def test_closed_and_reopened_dialog_ignores_stale_reply_and_does_not_post(self):
        self.run_case("""(async()=>{
          let reply;responder=()=>new Promise(resolve=>reply=resolve);
          const old=open();const signal=calls[0].signal;
          $('release-history-dismiss').onclick();assert.equal(signal.aborted,true);
          responder=async()=>({...fixture,entries:[{...fixture.entries[0],title:'새 응답'}]});
          await open();reply(fixture);await old;
          assert.equal($('release-history-detail-title').textContent,'새 응답');
          assert.equal(calls.length,3);assert.equal(calls.filter(call=>call.data).length,1);
        })()""")

    def test_offline_keeps_cached_notes_and_retry_is_explicit(self):
        self.run_case("""(async()=>{
          responder=async data=>{if(data)throw Error('오프라인');return fixture;};await open();
          assert.equal($('release-history-notes').textContent,fixture.entries[0].notes);
          assert.match($('release-history-status').textContent,/오프라인.*저장된 변경 내역/);
          assert.equal(timers.size,0);assert.equal($('release-history-open').hidden,false);
          responder=async()=>fixture;await $('release-history-refresh').onclick();assert.equal(calls.length,3);
        })()""")

    def test_malformed_response_and_empty_list_are_recoverable(self):
        self.run_case("""(async()=>{
          responder=async()=>({status:'ready',entries:[]});await open();
          assert.equal($('release-history-content').hidden,true);assert.equal($('release-history-empty').hidden,false);
          assert.equal($('release-history-version').disabled,true);
          responder=async()=>({status:'surprise'});await $('release-history-refresh').onclick();
          assert.match($('release-history-status').textContent,/확인하지 못했어요/);assert.equal(timers.size,0);
        })()""")

    def test_html_payloads_remain_text_and_unsafe_links_are_hidden(self):
        self.run_case(r"""(async()=>{
          for(const url of ['javascript:alert(1)','data:text/html,x','http://gitlab.example/x',
            'https://user:secret@gitlab.example/x','https://gitlab.example/x?q=x','https://gitlab.example/x#x',
            'https://gitlab.example/\\\\x','https://gitlab.example/\n/x']){
            responder=async()=>({...fixture,source:{provider:'github'},currentVersion:'0.22.0',entries:[{...fixture.entries[1],url,
              title:'<svg onload=alert(1)>',notes:'<script>alert(1)</script>'}]});
            await open();assert.equal($('release-history-detail-title').textContent,'<svg onload=alert(1)>');
            for(const name of ['script','svg','img','iframe','a'])assert.equal(tags(name).length,0);
            assert.equal($('release-history-notes').textContent,'<script>alert(1)</script>');
            $('release-history-dismiss').onclick();
          }
        })()""")

    def test_notes_render_safe_markdown_without_task_context_or_image_reads(self):
        self.run_case(r"""(async()=>{
          fixture.entries[0].notes='# 변경 사항\n## 새 기능\n- **강조**와 *기울임*\n- `코드`\n3. 셋째 항목\n> 안내\n[안내서](https://docs.example/guide)\n![원격 그림](https://images.example/x.png)\n![로컬 그림](C:/work/image.png)\n<script>alert(1)</script>';
          await open();
          assert.equal(tags('h3')[0].textContent,'변경 사항');assert.equal(tags('h4')[0].textContent,'새 기능');
          assert.equal(tags('strong')[0].textContent,'강조');assert.equal(tags('em')[0].textContent,'기울임');
          assert.equal(tags('code')[0].textContent,'코드');assert.equal(tags('li').length,3);
          assert.equal(tags('ol')[0].getAttribute('start'),'3');assert.equal(tags('blockquote')[0].textContent,'안내');
          assert.equal(tags('a').length,1);const link=tags('a')[0];
          assert.equal(link.href,'https://docs.example/guide');assert.equal(link.target,'_blank');assert.equal(link.rel,'noopener noreferrer');
          for(const tag of ['script','img','iframe','svg','button'])assert.equal(tags(tag).length,0);
          assert.ok($('release-history-notes').textContent.includes('<script>alert(1)</script>'));
          assert.equal(calls.length,2);assert.ok(calls.every(call=>call.path==='/api/app-update-history'));
          assert.equal(timers.size,0);
        })()""")

    def test_notes_links_reject_scripts_files_relative_paths_and_credentials(self):
        self.run_case(r"""(async()=>{
          fixture.entries[0].notes=['javascript:alert%281%29','data:text/html,x','file:///C:/secret.txt','../file.md','/manual/guide','//example.com/x','C:/work/x','https://user:secret@example.com/x','https://example.com/\\x','https://example.com/a b'].map(url=>'[표시]('+url+')').join('\n');
          await open();assert.equal(tags('a').length,0);assert.equal(tags('button').length,0);assert.equal(calls.length,2);
        })()""")

    def test_comments_are_hidden_except_in_fenced_indented_and_inline_code(self):
        self.run_case(r"""(async()=>{
          fixture.entries[0].notes='앞<!-- 내부 주석 -->뒤\n<!-- 여러\n줄 주석 -->표시\n`<!-- 인라인 보존 -->`\n```html\n<!-- 코드 보존 -->\n<script>literal()</script>\n```\n~~~text\n<!-- 틸드 코드 -->\n~~~\n    <!-- 들여쓰기 코드 -->\n끝<!-- 끝나지 않은 주석';
          await open();const text=$('release-history-notes').textContent;
          assert.ok(text.includes('앞뒤'));assert.ok(text.includes('표시'));
          for(const marker of ['내부 주석','여러','줄 주석','끝나지 않은 주석'])assert.ok(!text.includes(marker));
          for(const marker of ['<!-- 인라인 보존 -->','<!-- 코드 보존 -->','<script>literal()</script>','<!-- 틸드 코드 -->','<!-- 들여쓰기 코드 -->'])assert.ok(text.includes(marker));
          assert.equal(tags('pre').length,3);assert.equal(tags('script').length,0);
        })()""")

    def test_pending_and_error_states_do_not_claim_an_empty_history(self):
        self.run_case("""(async()=>{
          let reply;responder=()=>new Promise(resolve=>reply=resolve);const first=open();
          assert.equal($('release-history-empty').hidden,true);
          assert.equal(document.querySelector('.release-history-picker').hidden,true);
          assert.equal($('release-history-content').hidden,true);
          assert.match($('release-history-status').textContent,/확인하고 있어요/);
          responder=async()=>({...fixture,entries:[]});reply({...fixture,entries:[]});await first;
          assert.equal($('release-history-empty').hidden,false);
          responder=async()=>{throw Error('조회 실패');};await $('release-history-refresh').onclick();
          assert.equal($('release-history-empty').hidden,true);
          assert.match($('release-history-status').textContent,/조회 실패/);
          assert.equal($('release-history-refresh').disabled,false);
          responder=async()=>fixture;await $('release-history-refresh').onclick();
          assert.equal($('release-history-content').hidden,false);
        })()""")

    def test_rechecking_unchanged_notes_preserves_nodes_scroll_and_cached_content(self):
        self.run_case("""(async()=>{
          fixture.entries[0].notes='# 변경 사항\\n- 항목';await open();
          const first=$('release-history-notes').firstChild;$('release-history-notes').scrollTop=64;
          let reply;responder=()=>new Promise(resolve=>reply=resolve);const retry=$('release-history-refresh').onclick();
          assert.equal($('release-history-content').hidden,false);assert.equal($('release-history-notes').firstChild,first);
          reply(fixture);await retry;assert.equal($('release-history-notes').firstChild,first);assert.equal($('release-history-notes').scrollTop,64);
          responder=async()=>({...fixture,status:'loading',entries:[]});await $('release-history-refresh').onclick();await tick();
          assert.equal($('release-history-content').hidden,false);assert.equal($('release-history-version').children.length,2);
          assert.equal($('release-history-notes').firstChild,first);assert.equal($('release-history-notes').scrollTop,64);
          select('0.22.0');assert.notEqual($('release-history-notes').firstChild,first);assert.equal($('release-history-notes').scrollTop,0);
          $('release-history-dismiss').onclick();assert.equal(timers.size,0);
        })()""")

    def test_pathological_markup_is_bounded_and_long_text_remains_capped(self):
        self.run_case(r"""(async()=>{
          for(const source of ['`'.repeat(32768),'['.repeat(32768),'**x** '.repeat(7000),'- a\n'.repeat(9000),'a'.repeat(70000)]){
            responder=async()=>({...fixture,entries:[{...fixture.entries[0],notes:source}]});await open();
            assert.ok(descendants($('release-history-notes')).length<4000);
            assert.ok($('release-history-notes').textContent.length<=32768);
            assert.equal(calls.filter(call=>call.path!=='/api/app-update-history').length,0);
            $('release-history-dismiss').onclick();
          }
        })()""")

    def test_entries_are_bounded_deduplicated_and_only_stable_versions(self):
        self.run_case("""(async()=>{
          responder=async()=>({...fixture,entries:Array.from({length:50},(_,i)=>({...fixture.entries[0],version:`1.0.${i}`}))});
          await open();assert.equal($('release-history-version').children.length,30);$('release-history-dismiss').onclick();
          responder=async()=>({...fixture,entries:['0.22.0','0.22.0','0.22.1-beta','v0.22.0','0.022.0'].map(version=>({...fixture.entries[0],version}))});
          await open();assert.equal($('release-history-version').children.length,1);
        })()""")

    def test_closed_owner_falls_back_to_settings_focus(self):
        self.run_case("""(async()=>{
          await open();$('settings-dialog').open=false;$('release-history-dismiss').onclick();
          assert.equal(document.activeElement,$('settings-open'));
        })()""")

    def test_stop_aborts_inflight_request_and_blocks_further_opens(self):
        self.run_case("""(async()=>{
          let reply;responder=()=>new Promise(resolve=>reply=resolve);const pending=open();
          WorkspaceReleaseHistory.stop();assert.equal(calls[0].signal.aborted,true);reply(fixture);await pending;
          $('release-history-dismiss').onclick();await open();assert.equal(calls.length,1);assert.equal(timers.size,0);
        })()""")

    def test_keyboard_tab_wraps_both_ends_of_visible_dialog_controls(self):
        self.run_case("""(async()=>{
          await open();const first=$('release-history-close'),last=$('release-history-dismiss');
          for(const node of [first,last])node.getClientRects=()=>[{}];
          $('release-history-dialog').querySelectorAll=()=>[first,last];
          let prevented=0;first.focus();$('release-history-dialog').onkeydown({key:'Tab',shiftKey:true,preventDefault(){prevented++;}});
          assert.equal(document.activeElement,last);
          $('release-history-dialog').onkeydown({key:'Tab',shiftKey:false,preventDefault(){prevented++;}});
          assert.equal(document.activeElement,first);assert.equal(prevented,2);
        })()""")

    def test_markup_keeps_history_available_and_install_flow_separate(self):
        html = (ROOT / "local_app/web/index.html").read_text(encoding="utf-8")
        script = (ROOT / "local_app/web/release-history.js").read_text(encoding="utf-8")
        css = (ROOT / "local_app/web/release-history.css").read_text(encoding="utf-8")
        self.assertRegex(html, r'<button id="release-history-open"[^>]*>업데이트 내역</button>')
        self.assertNotIn('hidden', html.split('<button id="release-history-open"')[1].split('>')[0])
        self.assertIn('aria-labelledby="release-history-title"', html)
        self.assertNotIn('id="release-history-link"', html)
        self.assertNotIn('id="release-history-catalog"', html)
        self.assertNotIn('release-history-link', script)
        self.assertNotIn('release-history-catalog', script)
        self.assertNotIn('innerHTML', script)
        self.assertNotIn('action:"install"', script)
        self.assertNotIn('setInterval', script)
        self.assertIn('white-space:pre-wrap', css)
        self.assertIn('WorkspaceReleaseHistory?.attach', (ROOT / "local_app/web/app.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
