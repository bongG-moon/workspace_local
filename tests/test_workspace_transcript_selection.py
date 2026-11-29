"""Selection/follow regressions for deferred offscreen transcript layout."""
import unittest

from tests import test_workspace_chat_scroll as scroll
from tests.test_workspace_frontend_state import NODE


@unittest.skipUnless(NODE, "Node.js is required for transcript selection regressions")
class WorkspaceTranscriptSelectionTests(unittest.TestCase):
    run_case = scroll.WorkspaceChatScrollTests.run_case

    def test_selected_transcript_pauses_follow_without_waiting_for_selection_event(self):
        self.run_case(r"""
          const text=el('span','selected response');$('conversation').append(text);
          layout(1450);
          globalThis.getSelection=()=>({isCollapsed:false,anchorNode:text,focusNode:text});
          flushFrames();
          assert.equal(area.scrollTop,800);
          assert.equal(WorkspaceStream.isFollowing(),false);
          assert.equal($('latest-response').hidden,false);
        """)

    def test_explicit_latest_clears_reading_selection_and_keeps_following(self):
        self.run_case(r"""
          const text=el('span','selected response');$('conversation').append(text);
          const selection={isCollapsed:false,anchorNode:text,focusNode:text,
            removeAllRanges(){this.isCollapsed=true;}};
          globalThis.getSelection=()=>selection;
          emit(document,'selectionchange');
          assert.equal(WorkspaceStream.isFollowing(),false);
          layout(1500);flushFrames();assert.equal(area.scrollTop,800);
          WorkspaceStream.jump();flushFrames();
          assert.equal(selection.isCollapsed,true);
          assert.equal(WorkspaceStream.isFollowing(),true);
          assert.equal(area.scrollTop,1300);
          layout(1700);flushFrames();assert.equal(area.scrollTop,1500);
        """)

    def test_composer_selection_does_not_pause_transcript_following(self):
        self.run_case(r"""
          globalThis.getSelection=()=>({isCollapsed:false,anchorNode:$('prompt'),focusNode:$('prompt')});
          emit(document,'selectionchange');layout(1500);flushFrames();
          assert.equal(WorkspaceStream.isFollowing(),true);
          assert.equal(area.scrollTop,1300);
        """)


if __name__ == '__main__':
    unittest.main()
