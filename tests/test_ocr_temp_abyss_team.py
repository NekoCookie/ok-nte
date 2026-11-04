"""[lw-temp] 全站深境选人临时功能: synthetic screens built from the avatar templates."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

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



PROMPT = "还有3个BUFF可选择为正位效果，是否继续挑战？"


class _FakeBuffGame:
    """Prompt -> stage (roster with order numbers) -> 挑战设计 (five cards)."""

    def __init__(self, effects, numbered=(0, 1, 2, 3), locked=()):
        self.templates = team.load_templates()
        self.config = {}
        self.screen = "prompt"
        self.numbered = list(numbered)  # slot indexes in number order
        self.effects = list(effects)
        self.card = 0
        self.chosen = set()
        self.locked = set(locked)  # cards without a 更换 button
        self.swaps = []
        self.log_info, self.log_error = MagicMock(), MagicMock()
        self.sleep = MagicMock()
        self.frame = None
        self.next_frame()

    def next_frame(self):
        frame = np.full((team.REF_HEIGHT, team.REF_WIDTH, 3), 30, np.uint8)
        if self.screen == "stage":
            for slot, (x, y) in enumerate(team.ALL_SLOTS):
                template = self.templates[slot]  # 伊洛伊 layout: template i at slot i
                ox, oy = team.TEMPLATE_CENTER
                h, w = template.shape[:2]
                frame[y - oy: y - oy + h, x - ox: x - ox + w] = template
                if slot in self.numbered:
                    bx, by = x + team.BADGE_OFFSET[0], y + team.BADGE_OFFSET[1]
                    cv2.circle(frame, (bx, by), 20, (150, 60, 240), -1)  # pink number
        self.frame = frame
        return frame

    def ocr(self, threshold):
        if self.screen == "prompt":
            return [Box(800, 700, 950, 50, name=PROMPT), Box(900, 930, 200, 40, name="取消"),
                    Box(1450, 930, 200, 40, name="确认")]
        if self.screen == "stage":
            return [Box(110, 230, 180, 40, name="参战人员"),
                    Box(2160, 1340, 150, 40, name="开始挑战")]
        boxes = [Box(150, 50, 200, 50, name="挑战设计"),
                 Box(1160, 1290, 190, 40, name=f"正向效果{len(self.chosen)}/3"),
                 Box(1360, 770, 390, 40, name=self.effects[self.card])]
        if self.card not in self.chosen and self.card not in self.locked:
            boxes.append(Box(1550, 1135, 80, 40, name="更换"))
        return boxes

    def operate_click(self, target, action_name=None):
        name = getattr(target, "name", None)
        x, y = target.x + target.width // 2, target.y + target.height // 2
        if self.screen == "prompt" and name == "取消":
            self.screen = "stage"
        elif self.screen == "stage":
            for slot, (sx, sy) in enumerate(team.ALL_SLOTS):
                if abs(sx - x) < 20 and abs(sy - y) < 20:
                    if slot in self.numbered:
                        self.numbered.remove(slot)
                    else:
                        self.numbered.append(slot)
            if abs(x - team.GOLD_CARD[0]) < 20 and abs(y - team.GOLD_CARD[1]) < 20:
                self.screen = "design"
        elif self.screen == "design":
            for index, (cx, cy) in enumerate(team.DESIGN_CARDS):
                if abs(cx - x) < 20 and abs(cy - y) < 20:
                    self.card = index
            if name == "更换":
                self.chosen.add(self.card)
                self.swaps.append(self.card)
            if abs(x - team.DESIGN_CLOSE[0]) < 20 and abs(y - team.DESIGN_CLOSE[1]) < 20:
                self.screen = "stage"
        return True


class TestTempAbyssBuff(unittest.TestCase):
    EFFECTS = [
        "全队的光属性伤害增加10%",
        "全队的咒属性伤害增加10%",
        "全队攻击力增加10%",
        "全队的灵属性伤害增加10%",
        "全队的暗属性伤害增加10%",
    ]

    def run_prompt(self, game):
        setup = team.TempAbyssBuffSetup(game)
        self.assertTrue(setup.maybe_run([PROMPT, "取消", "确认"]))
        return setup

    def test_prompt_cancels_reorders_blackbird_first_and_takes_curse_dark_and_plain_buffs(self):
        game = _FakeBuffGame(self.EFFECTS)
        setup = self.run_prompt(game)
        game.log_error.assert_not_called()
        # Template 5 (黑羽) sits in slot 4 of the 伊洛伊 layout; 早雾, 安魂曲, 残虹 in 1-3.
        self.assertEqual(game.numbered, [4, 1, 2, 3])
        self.assertEqual(game.swaps, [1, 2, 4])  # 光 and 灵 skipped
        self.assertEqual(game.screen, "stage")
        self.assertFalse(setup.let_next_prompt_through)

    def test_stops_at_the_limit_without_looking_at_later_cards(self):
        effects = ["全队攻击力增加10%"] * 5
        game = _FakeBuffGame(effects)
        self.run_prompt(game)
        self.assertEqual(game.swaps, [0, 1, 2])

    def test_short_of_the_limit_the_skipped_effects_fill_it_up(self):
        # User: every swap also drops a negative effect such as the boss's resistance.
        effects = ["全队的光属性伤害增加10%"] * 4 + ["全队的暗属性伤害增加10%"]
        game = _FakeBuffGame(effects)
        setup = self.run_prompt(game)
        self.assertEqual(game.swaps, [4, 0, 1])
        self.assertEqual(len(game.chosen), 3)
        self.assertFalse(setup.let_next_prompt_through)

    def test_still_short_the_next_prompt_goes_to_the_ocr_clicks(self):
        game = _FakeBuffGame(self.EFFECTS, locked={0, 1, 2, 3})  # one card can swap
        setup = self.run_prompt(game)
        self.assertEqual(game.swaps, [4])
        self.assertTrue(setup.let_next_prompt_through)
        self.assertFalse(setup.maybe_run([PROMPT, "取消", "确认"]))

    def test_the_buff_option_can_be_switched_off(self):
        game = _FakeBuffGame(self.EFFECTS)
        game.config[team.CONF_BUFF] = False
        self.assertFalse(team.TempAbyssBuffSetup(game).maybe_run([PROMPT, "取消"]))
        self.assertEqual(game.screen, "prompt")

    def test_element_rule(self):
        self.assertFalse(team.buff_wanted("全队的光属性伤害增加10%"))
        for text in ("全队的咒属性伤害增加10%", "全队的暗属性伤害增加10%",
                     "全队的全属性伤害增加5%", "全队攻击力增加10%", "环合效率提升"):
            with self.subTest(text=text):
                self.assertTrue(team.buff_wanted(text))
        self.assertEqual(team.positive_count(["正向效果 2 / 3"]), (2, 3))


class _FakeDeathGame:
    def __init__(self, menu_names=("继续", "重新挑战", "退出")):
        self.config = {}
        self.chars = [SimpleNamespace(char_name=f"c{i}", is_dead=False) for i in range(4)]
        self.menu_names = menu_names
        self.esc_pressed = False
        self.clicked = []
        self.log_info, self.log_error = MagicMock(), MagicMock()
        self.sleep = MagicMock()
        self.frame = np.zeros((team.REF_HEIGHT, team.REF_WIDTH, 3), np.uint8)

    def next_frame(self):
        return self.frame

    def send_key(self, key):
        self.esc_pressed = key == "esc"

    def ocr(self, threshold):
        if not self.esc_pressed:
            return []
        return [Box(1100, 600 + 60 * i, 200, 40, name=n) for i, n in enumerate(self.menu_names)]

    def operate_click(self, target, action_name=None):
        self.clicked.append(target.name)
        return True


class TestTempAbyssDeathRestart(unittest.TestCase):
    def test_a_dead_teammate_stops_the_fight_then_esc_and_restart(self):
        game = _FakeDeathGame()
        death = team.TempAbyssDeathRestart(game)
        self.assertIsNone(death.abort_reason())
        game.chars[2].is_dead = True
        self.assertIn("c2", death.abort_reason())
        death.after_combat()
        self.assertTrue(game.esc_pressed)
        self.assertEqual(game.clicked, ["重新挑战"])
        death.after_combat()  # done once per death
        self.assertEqual(game.clicked, ["重新挑战"])

    def test_a_fight_without_deaths_is_left_alone(self):
        game = _FakeDeathGame()
        death = team.TempAbyssDeathRestart(game)
        death.after_combat()
        self.assertFalse(game.esc_pressed)

    def test_the_option_can_be_switched_off(self):
        game = _FakeDeathGame()
        game.config[team.CONF_DEATH_RESTART] = False
        game.chars[0].is_dead = True
        self.assertIsNone(team.TempAbyssDeathRestart(game).abort_reason())

    def test_no_restart_button_after_esc_reports_and_stops_trying(self):
        game = _FakeDeathGame(menu_names=("继续",))
        death = team.TempAbyssDeathRestart(game)
        game.chars[1].is_dead = True
        death.abort_reason()
        with patch.object(team, "SCREEN_TIMEOUT", 0):
            death.after_combat()
        game.log_error.assert_called_once()
        self.assertIsNone(death.abort_reason())


if __name__ == "__main__":
    unittest.main()
