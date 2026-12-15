import unittest

from src.globals import Globals
from src.lw.globals_ext import GlobalsExtMixin


class TestGlobalsExtension(unittest.TestCase):
    def test_main_window_hook_extends_the_ru_method_without_overriding_it(self):
        self.assertTrue(issubclass(Globals, GlobalsExtMixin))
        self.assertNotIn("on_show_main_window", GlobalsExtMixin.__dict__)
        self.assertIn("lw_on_show_main_window", GlobalsExtMixin.__dict__)


if __name__ == "__main__":
    unittest.main()
