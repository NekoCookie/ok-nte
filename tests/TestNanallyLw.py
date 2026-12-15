import unittest
from unittest import mock

from src.char.Nanally import Nanally


class TestNanallyLw(unittest.TestCase):
    def _char(self):
        char = object.__new__(Nanally)
        char.click_skill = mock.Mock(return_value=True)
        char.click_ultimate = mock.Mock(return_value=False)
        return char

    def test_entry_uses_lw_landed_hook_after_the_ultimate(self):
        char = self._char()
        char.ultimate_available = mock.Mock(return_value=True)
        char.lw_ultimate_action_landed = mock.Mock(return_value=True)
        char.perform_in_ult = mock.Mock()

        char.perform_entry()

        char.click_skill.assert_called_once_with()
        char.lw_ultimate_action_landed.assert_called_once_with(False, True)
        char.perform_in_ult.assert_called_once_with()

    def test_entry_skips_the_field_loop_when_the_ultimate_did_not_land(self):
        char = self._char()
        char.ultimate_available = mock.Mock(return_value=False)
        char.lw_ultimate_action_landed = mock.Mock(return_value=False)
        char.perform_in_ult = mock.Mock()

        char.perform_entry()

        char.perform_in_ult.assert_not_called()

    def test_ultimate_field_loop_uses_lw_continue_hook(self):
        char = self._char()
        char.lw_should_continue_ultimate_field = mock.Mock(return_value=False)

        with mock.patch("src.utils.clock.now", side_effect=[0.0, 0.1]):
            self.assertFalse(char.perform_in_ult())

        char.lw_should_continue_ultimate_field.assert_called_once_with(0.1)
        char.click_skill.assert_not_called()

    def test_landed_hook_accepts_a_visible_cooldown_transition(self):
        char = self._char()
        char.ultimate_available = mock.Mock(return_value=False)

        self.assertTrue(char.lw_ultimate_action_landed(False, True))
        self.assertFalse(char.lw_ultimate_action_landed(False, False))
        self.assertTrue(char.lw_ultimate_action_landed(True, False))


if __name__ == "__main__":
    unittest.main()
