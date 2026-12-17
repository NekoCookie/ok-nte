from types import SimpleNamespace
import unittest
from unittest import mock

from src.combat.BaseCombatTask import BaseCombatTask


class TestCombatExtensionHooks(unittest.TestCase):
    def test_dodge_status_row_is_inserted_immediately_after_log(self):
        task = object.__new__(BaseCombatTask)
        info_calls = mock.Mock()
        task.load_hotkey = mock.Mock()
        task._get_valid_team_snapshot = mock.Mock(return_value=(0, 0))
        task._get_fixed_slots = mock.Mock(return_value=[])
        task._expand_initial_snapshot_from_portraits = mock.Mock(return_value=0)
        task.log_info = info_calls.log_info
        task.info_set = info_calls.info_set
        task._lw_sound_dodge_status = "等待触发"
        task.chars = []
        task._is_weak_single_unknown_team = mock.Mock(return_value=False)
        task._is_weak_unknown_expansion = mock.Mock(return_value=False)
        task._commit_loaded_chars = mock.Mock(return_value=True)

        self.assertTrue(task.lw_load_chars())

        self.assertEqual(
            info_calls.mock_calls[:2],
            [
                mock.call.log_info("load_chars count 0 current_index 0"),
                mock.call.info_set("闪避情况", "等待触发"),
            ],
        )

    def _weak_expansion_task(self, in_combat):
        task = object.__new__(BaseCombatTask)
        task.load_hotkey = mock.Mock()
        task._get_valid_team_snapshot = mock.Mock(return_value=(0, 3))
        task._get_fixed_slots = mock.Mock(return_value=[])
        task._expand_initial_snapshot_from_portraits = mock.Mock(return_value=3)
        task.log_info = mock.Mock()
        task.info_set = mock.Mock()
        task._lw_sound_dodge_status = "等待触发"
        task.chars = [mock.Mock()]
        task._in_combat = in_combat
        task.LOAD_CHARS_WEAK_RETRY = 0
        task._do_load_char = mock.Mock(side_effect=lambda i, *a, **k: mock.Mock(element=None))
        task._is_weak_single_unknown_team = mock.Mock(return_value=False)
        task._is_weak_unknown_expansion = mock.Mock(return_value=True)
        task._commit_loaded_chars = mock.Mock(return_value=True)
        return task

    def test_weak_expansion_keeps_team_during_combat(self):
        task = self._weak_expansion_task(in_combat=True)

        self.assertFalse(task.lw_load_chars())

        task._commit_loaded_chars.assert_not_called()

    def test_weak_expansion_does_not_block_a_fresh_combat(self):
        # 2026-12-17: a 1-char team left over from an earlier fight refused a 3-char team
        # with two unrecognized members, so combat never started.
        task = self._weak_expansion_task(in_combat=False)

        self.assertTrue(task.lw_load_chars())

        task._commit_loaded_chars.assert_called_once()

    def _weak_single_task(self, in_combat, previous_size=1):
        task = self._weak_expansion_task(in_combat)
        task._get_valid_team_snapshot = mock.Mock(return_value=(0, 1))
        task._expand_initial_snapshot_from_portraits = mock.Mock(return_value=1)
        task._is_weak_single_unknown_team = mock.Mock(return_value=True)
        task._is_weak_unknown_expansion = mock.Mock(return_value=False)
        task.chars = [mock.Mock(name=f"previous{i}") for i in range(previous_size)]
        return task

    def test_weak_single_unknown_keeps_team_during_combat(self):
        task = self._weak_single_task(in_combat=True)

        self.assertFalse(task.lw_load_chars())

        task._commit_loaded_chars.assert_not_called()

    def test_weak_single_unknown_at_combat_start_plays_the_default_char(self):
        # 2026-12-17: a character with no config went unrecognized in a boss fight; combat
        # start returned False every 4s and no skill was cast. The previous fight's team was
        # someone else, so it must not be reused.
        for previous_size in (1, 3):
            with self.subTest(previous_size=previous_size):
                task = self._weak_single_task(in_combat=False, previous_size=previous_size)
                previous = list(task.chars)

                self.assertTrue(task.lw_load_chars())

                committed = task._commit_loaded_chars.call_args[0][0]
                self.assertEqual(len(committed), 1)
                self.assertNotIn(committed[0], previous)

    def test_lone_unknown_portrait_resnaps_briefly(self):
        task = self._weak_single_task(in_combat=False)

        task.lw_load_chars()

        resnap = task._get_valid_team_snapshot.call_args_list[1]
        self.assertEqual(resnap.kwargs["window"], BaseCombatTask.WEAK_SINGLE_RESNAP_WINDOW)
        self.assertLessEqual(BaseCombatTask.WEAK_SINGLE_RESNAP_WINDOW, 0.5)

    def test_snapshot_retry_stops_at_the_given_window(self):
        task = object.__new__(BaseCombatTask)
        task.in_team = mock.Mock(return_value=(True, 0, 1))
        task._normalize_team_snapshot = mock.Mock(return_value=(0, 1))
        task.click = mock.Mock()
        task.log_info = mock.Mock()
        clock = iter([0.0, 0.1, 0.2, 0.3, 0.4, 0.6, 0.7])
        with mock.patch("src.lw.combat_ext.time") as fake_time:
            fake_time.perf_counter.side_effect = lambda: next(clock)
            result = task._get_valid_team_snapshot(
                retry=True, reject_snapshot=lambda snap: snap[1] == 1, window=0.5
            )

        self.assertIsNone(result)
        self.assertEqual(task.in_team.call_count, 5)

    def test_current_ru_get_cd_delegates_the_snapshot_to_the_lw_policy(self):
        task = object.__new__(BaseCombatTask)
        task.refresh_cd = mock.Mock()
        task.get_current_char = mock.Mock(return_value=SimpleNamespace(index=1))
        task.cds = {1: {"time": 10.0, "skill": 4.0}}
        task.lw_get_cd = mock.Mock(return_value=3.5)

        self.assertEqual(BaseCombatTask.get_cd(task, "skill"), 3.5)

        task.lw_get_cd.assert_called_once_with("skill", 1, task.cds[1])

    def test_lw_preparation_clears_animation_before_resource_observation(self):
        task = object.__new__(BaseCombatTask)
        task.in_animation = True
        task.info_set = mock.Mock()
        task.lw_settle_combat_start_resources = mock.Mock()
        task._combat_session = SimpleNamespace(switch_enabled=False)

        self.assertFalse(task.lw_prepare_combat_start())

        self.assertFalse(task.in_animation)
        task.info_set.assert_called_once_with("闪避情况", "等待触发")
        task.lw_settle_combat_start_resources.assert_called_once_with()

    def test_loaded_character_info_uses_the_localized_template_name(self):
        task = object.__new__(BaseCombatTask)
        task._roster_monitor = mock.Mock(return_value=mock.Mock())
        task.clear_element_reactions = mock.Mock()
        task.combat_planner = mock.Mock()
        task.info_set = mock.Mock()
        task.info_add_to_list = mock.Mock()
        task.log_info = mock.Mock()
        task.lw_char_implementation_name = mock.Mock(return_value="安魂曲主C")
        task._apply_sound_config = mock.Mock()
        task._warm_up_background_mouse = mock.Mock()
        char = mock.Mock(
            index=0,
            char_name="安魂曲",
            impl_id="builtin:requiem",
            confidence=0.99,
            element="White",
        )

        self.assertTrue(task._commit_loaded_chars([char], current_index=0))

        task.lw_char_implementation_name.assert_called_once_with(char)
        task.info_add_to_list.assert_called_once_with("chars", "安魂曲: 安魂曲主C")

    def test_lw_template_name_uses_chinese_registry_metadata(self):
        task = object.__new__(BaseCombatTask)
        task.is_chinese = mock.Mock(return_value=True)
        char = mock.Mock(impl_id="builtin:requiem")

        self.assertEqual(task.lw_char_implementation_name(char), "安魂曲主C")

    def test_lw_template_name_keeps_custom_combo_names(self):
        task = object.__new__(BaseCombatTask)
        task.is_chinese = mock.Mock(return_value=True)
        char = mock.Mock(impl_id="combo_user_defined")

        with mock.patch("src.lw.combat_ext.CustomCharManager") as manager_class:
            manager_class.return_value.get_impl_name.return_value = "我的自定义模板"

            self.assertEqual(task.lw_char_implementation_name(char), "我的自定义模板")


if __name__ == "__main__":
    unittest.main()
