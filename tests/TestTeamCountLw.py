import unittest
from types import SimpleNamespace as NS

from src.tasks.BaseNTETask import BaseNTETask


class TestTeamCountLw(unittest.TestCase):
    """The slot numbers say how many slots there are, however many of them were read."""

    def read(self, numbers, on_field):
        """``numbers`` read on screen (1-4); ``on_field`` is the slot the ring points at."""

        asked = []

        def current(char_count):
            asked.append(char_count)
            return on_field - 1 if on_field <= char_count else -1

        task = NS(
            is_in_team=lambda: True,
            scene=NS(get_is_in_team_record=lambda: (False, 0), set_logged_in=lambda: None),
            clock=NS(now=lambda: 0.0),
            _update_char_ui_offset=lambda: [n if n in numbers else None for n in (1, 2, 3, 4)],
            get_current_char_index=current,
            log_warning=lambda *_a: None,
        )
        return BaseNTETask.in_team(task)

    def test_a_missed_number_does_not_drop_the_last_slot(self):
        # Live 2027-01-01 05:46:39: slot 1 was on field, its number unread, slot 3 taken for the
        # one on field. Three numbers made a team of three, and Nitsa in slot 4 never played.
        self.assertEqual(self.read({2, 3, 4}, on_field=3), (True, 2, 4))
        # Saved shot of 2026-12-29 08:26:10: slot 2 unread, slot 1 on field.
        self.assertEqual(self.read({1, 3, 4}, on_field=1), (True, 0, 4))

    def test_the_unread_last_number_belongs_to_the_one_on_field(self):
        # Saved shot of 2026-12-28 06:12:46: slot 3 on field, read as a team of two led by slot 2.
        self.assertEqual(self.read({1, 2}, on_field=3), (True, 2, 3))

    def test_smaller_teams_stay_small(self):
        self.assertEqual(self.read({1}, on_field=1), (True, 0, 1))
        self.assertEqual(self.read({1, 2}, on_field=2), (True, 1, 2))
        self.assertEqual(self.read({1, 2, 3}, on_field=1), (True, 0, 3))

    def test_nothing_read_is_no_team(self):
        self.assertEqual(self.read(set(), on_field=1), (False, -1, 0))


if __name__ == "__main__":
    unittest.main()
