"""[lw-temp] 全站深境选人临时功能: synthetic screens built from the avatar templates."""

import unittest
from unittest.mock import MagicMock

import cv2
import numpy as np
from ok import Box

from src.lw import ocr_temp_abyss_team as team

# Shuffled list slots: the game's order differs from the pick order.
LIST_SLOTS = [(1054 + 187 * (i % 8), 444 + 226 * (i // 8)) for i in range(team.TEMPLATE_COUNT)]
PLACEMENT = [5, 7, 6, 0, 1, 3, 2, 4, 8, 9, 10, 11]  # template i sits at LIST_SLOTS[PLACEMENT[i]]


class _FakeGame:
    def __init__(self):
        self.templates = team.load_templates()
        self.config = {}
        self.screen = "main"
        self.selected = set()  # template indexes
        self.picked = []
        self.ordered = []
        self.frame = None
        self.log_info, self.log_error = MagicMock(), MagicMock()
        self.sleep = MagicMock()
        self.next_frame()

    def next_frame(self):
        frame = np.full((team.REF_HEIGHT, team.REF_WIDTH, 3), 30, np.uint8)
        cx, cy = team.LEFT_ROW_ONE[0]
        r = team.SLOT_SAMPLE_RADIUS + 5
        # An empty slot is pure gray, a filled one shows a colourful avatar.
        frame[cy - r: cy + r, cx - r: cx + r] = (40, 120, 200) if self.selected else 90
        if self.screen == "picker":
            for i, template in enumerate(self.templates):
                x, y = LIST_SLOTS[PLACEMENT[i]]
                ox, oy = team.TEMPLATE_CENTER
                h, w = template.shape[:2]
                frame[y - oy: y - oy + h, x - ox: x - ox + w] = template
                if i in self.selected:
                    bx, by = x + team.CHECK_OFFSET[0], y + team.CHECK_OFFSET[1]
                    cv2.circle(frame, (bx, by), 20, (90, 200, 40), -1)  # green check badge
        self.frame = frame
        return frame

    def ocr(self, threshold):
        names = ["参战人员", "关闭" if self.screen == "picker" else "设置", "开始挑战"]
        return [Box(600, 230 + 40 * i, 80, 30, name=name) for i, name in enumerate(names)]

    def operate_click(self, target, action_name=None):
        name = getattr(target, "name", None)
        if name == "设置":
            self.screen = "picker"
        elif name == "关闭":
            self.screen = "main"
        elif self.screen == "picker":
            x, y = target.x + target.width // 2, target.y + target.height // 2
            hit = [i for i in range(len(self.templates))
                   if abs(LIST_SLOTS[PLACEMENT[i]][0] - x) < 20
                   and abs(LIST_SLOTS[PLACEMENT[i]][1] - y) < 20]
            for i in hit:
                self.selected ^= {i}
                self.picked.append(i)
        else:
            self.ordered.append((target.x + 5, target.y + 5))
        return True


class TestTempAbyssTeam(unittest.TestCase):
    def test_empty_roster_picks_twelve_in_order_then_orders_the_first_row(self):
        game = _FakeGame()
        setup = team.TempAbyssTeamSetup(game)
        self.assertTrue(setup.maybe_run(["全站深境", "参战人员", "设置", "开始挑战"]))
        self.assertEqual(game.picked, list(range(team.TEMPLATE_COUNT)))
        self.assertEqual(game.screen, "main")
        self.assertEqual(game.ordered, list(team.LEFT_ROW_ONE))
        game.log_error.assert_not_called()
        # The roster is filled now: the next scan is left to the OCR clicks.
        self.assertFalse(setup.maybe_run(["参战人员", "设置", "开始挑战"]))

    def test_the_blackbird_team_swaps_blackbird_and_iroi(self):
        game = _FakeGame()
        game.config[team.CONF_TEAM] = "队伍黑羽"
        team.TempAbyssTeamSetup(game).maybe_run(["参战人员", "设置"])
        self.assertEqual(game.picked, [4, 1, 2, 3, 0, 5, 6, 7, 8, 9, 10, 11])

    def test_the_off_option_leaves_the_screen_to_the_ocr_clicks(self):
        game = _FakeGame()
        game.config[team.CONF_TEAM] = team.TEAM_OFF
        self.assertFalse(team.TempAbyssTeamSetup(game).maybe_run(["参战人员", "设置"]))
        self.assertEqual(game.picked, [])

    def test_the_option_is_a_drop_down_defaulting_to_the_iroi_team(self):
        task = MagicMock(default_config={}, config_description={}, config_type={})
        team.configure(task)
        self.assertEqual(task.default_config[team.CONF_TEAM], "队伍伊洛伊")
        self.assertEqual(
            task.config_type[team.CONF_TEAM]["options"], ["队伍伊洛伊", "队伍黑羽", "关闭"]
        )

    def test_already_selected_avatars_are_not_clicked_off(self):
        game = _FakeGame()
        setup = team.TempAbyssTeamSetup(game)
        original = game.operate_click

        def click(target, action_name=None):
            result = original(target, action_name)
            if getattr(target, "name", None) == "设置":
                game.selected = {0, 3}  # chosen earlier, kept by the picker
            return result

        game.operate_click = click
        setup.maybe_run(["参战人员", "设置"])
        self.assertEqual(game.picked, [i for i in range(team.TEMPLATE_COUNT) if i not in (0, 3)])

    def test_other_screens_and_a_filled_roster_are_left_alone(self):
        game = _FakeGame()
        setup = team.TempAbyssTeamSetup(game)
        self.assertFalse(setup.maybe_run(["开始挑战", "下一关"]))
        game.selected = {0}
        game.next_frame()
        self.assertFalse(setup.maybe_run(["参战人员", "设置"]))
        self.assertEqual(game.picked, [])

    def test_a_missing_character_stops_the_feature_for_this_run(self):
        game = _FakeGame()
        game.templates[4] = np.zeros_like(game.templates[4])  # not in the list
        setup = team.TempAbyssTeamSetup(game)
        self.assertTrue(setup.maybe_run(["参战人员", "设置"]))
        game.log_error.assert_called_once()
        self.assertTrue(setup.disabled)
        self.assertFalse(setup.maybe_run(["参战人员", "设置"]))


if __name__ == "__main__":
    unittest.main()
