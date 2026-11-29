"""Only grids with a proven lower height bound may skip offscreen layout."""
import unittest

from tests import test_workspace_rich_content_frontend as rich


@unittest.skipUnless(rich.NODE, "Node.js is required for transcript grid regressions")
class WorkspaceTranscriptGridTests(unittest.TestCase):
    run_case = rich.WorkspaceRichContentFrontendTests.run_case

    def test_empty_whitespace_and_short_tables_keep_natural_layout(self):
        self.run_case(r"""
          for(const rows of [Array.from({length:40},()=>['']),Array.from({length:40},()=>['  ']),Array.from({length:11},()=>['value'])]){
            const root=new Element();R.table(root,{columns:['항목'],rows});
            assert.equal(cls(root,'rich-table-scroll')[0].attributes['data-bounded-grid'],undefined);
          }
          const root=new Element();R.table(root,{columns:[],rows:Array.from({length:40},()=>[])});
          assert.equal(cls(root,'rich-table-scroll')[0].attributes['data-bounded-grid'],undefined);
        """)

    def test_large_nonempty_table_preserves_all_rows_and_copy_data(self):
        self.run_case(r"""
          (async()=>{
          const rows=Array.from({length:12},(_,i)=>['항목 '+i,String(i)]);
          R.table(parent,{columns:['이름','값'],rows});
          const scroll=cls(parent,'rich-table-scroll')[0];
          assert.equal(scroll.attributes['data-bounded-grid'],'true');
          assert.equal(tag(scroll,'tr').length,13);
          await tag(parent,'button')[0].onclick();
          assert.equal(readClipboard(),'이름\t값\n'+rows.map(row=>row.join('\t')).join('\n'));
          })();
        """)
