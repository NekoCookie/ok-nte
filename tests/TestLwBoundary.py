"""[lw] The LW/RU code boundary rules in AGENTS.md, checked on the current code."""

import unittest

from tools import lw_boundary as lb

_DIFF = """diff --git a/src/tasks/A.py b/src/tasks/A.py
--- a/src/tasks/A.py
+++ b/src/tasks/A.py
@@ -10,3 +10,3 @@ class A:
     def run(self):
-        return 1
+        return 2
     def stop(self):
@@ -20,3 +20,3 @@ class A:
     def go(self):
-        self.walk()
+        self.lw_walk()  # [lw]
     def back(self):
@@ -1,3 +1,3 @@
 import os
-from ok import Box, Logger
+from ok import Box
 import re
"""


class TestUnmarkedRuChanges(unittest.TestCase):
    def test_flags_only_the_unmarked_code_edit(self):
        old_source = "import os\nfrom ok import Box, Logger\nimport re\n"
        new_source = "import os\nfrom ok import Box\nimport re\n"
        hunks = lb.unmarked_hunks(_DIFF, lambda _p: old_source, lambda _p: new_source)
        self.assertEqual([h.header for h in hunks], ["@@ -10,3 +10,3 @@"])
        self.assertEqual(hunks[0].path, "src/tasks/A.py")

    def test_ru_commit_taken_before_the_next_merge_is_not_an_lw_edit(self):
        upstream = "import os\nfrom ok import Box, Logger\nimport re\n    def run(self):\n        return 2\n"
        hunks = lb.unmarked_hunks(_DIFF, read_upstream=lambda _p: upstream)
        self.assertNotIn("@@ -10,3 +10,3 @@", [h.header for h in hunks])

    def test_ru_refactor_taken_early_is_not_an_lw_edit_when_removed_lines_moved(self):
        diff = (
            "diff --git a/src/C.py b/src/C.py\n@@ -1,6 +1,5 @@\n"
            " def wait(cond):\n"
            "-    if fast:\n"
            "-        return go(cond)\n"
            "+    if slow:\n"
            "+        cond = wrap(cond)\n"
            "     return go(cond)\n"
            " \n"
        )
        upstream = "def wait(cond):\n    if slow:\n        cond = wrap(cond)\n    return go(cond)\n\n"
        self.assertEqual(lb.unmarked_hunks(diff, read_upstream=lambda _p: upstream), [])
        other = "def wait(cond):\n    if slow:\n        cond = wrap(cond)\n    log()\n    return go(cond)\n"
        self.assertEqual(len(lb.unmarked_hunks(diff, read_upstream=lambda _p: other)), 1)

    def test_ru_files_edited_by_lw_carry_marker(self):
        base = lb.ru_base()
        if base is None:
            self.skipTest(f"{lb.UPSTREAM_REF} is not available")
        hunks = lb.unmarked_ru_changes(base)
        self.assertEqual(
            hunks,
            [],
            "LW edits to RU files need a [lw] marker (or should match RU again):\n\n"
            + "\n\n".join(h.describe() for h in hunks),
        )

    def test_multiline_import_edit_is_import_only(self):
        diff = (
            "diff --git a/src/B.py b/src/B.py\n@@ -3,3 +3,2 @@ from ok import (\n"
            "     Box,\n-    Logger,\n )\n"
        )
        old_source = "import os\n\nfrom ok import (\n    Box,\n    Logger,\n)\n"
        new_source = "import os\n\nfrom ok import (\n    Box,\n)\n"
        self.assertEqual(lb.unmarked_hunks(diff), [lb.parse_hunks(diff)[0]])
        self.assertEqual(lb.unmarked_hunks(diff, lambda _p: old_source, lambda _p: new_source), [])


class _RuBase:
    def keep(self):
        return "ru"


class TestMixinShadowing(unittest.TestCase):
    def test_detects_a_mixin_method_shadowed_by_the_ru_class(self):
        mixin = type("FakeExtMixin", (), {"__module__": "src.lw.fake", "keep": lambda self: "lw"})
        ru = type(
            "FakeTask", (mixin, _RuBase), {"__module__": "src.tasks.fake", "keep": lambda self: 1}
        )
        clean = type("CleanTask", (mixin, _RuBase), {"__module__": "src.tasks.fake"})

        self.assertEqual(len(lb.shadowed_mixin_methods([ru])), 1)
        self.assertIn("FakeExtMixin.keep", lb.shadowed_mixin_methods([ru])[0])
        self.assertEqual(lb.shadowed_mixin_methods([clean]), [])

    def test_lw_mixin_methods_are_reachable_from_ru_classes(self):
        classes, failures = lb.import_ru_modules()
        self.assertEqual(failures, [], "RU modules failed to import")
        shadowed = lb.shadowed_mixin_methods(classes)
        self.assertEqual(
            shadowed,
            [],
            "An RU class defines a method that its LW mixin also defines; the LW one never "
            "runs. Use an [lw] hook in the RU method instead:\n" + "\n".join(shadowed),
        )


if __name__ == "__main__":
    unittest.main()
