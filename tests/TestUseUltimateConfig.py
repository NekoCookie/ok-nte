"""AutoCombatTask must set the combat-session ultimate policy from its configuration."""
import os
import sys
import unittest
from contextlib import contextmanager, nullcontext
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.lw.team_roster import TeamReloadRequested, TeamRosterChange
from src.combat.BaseCombatTask import SleepCheckSkip
from src.tasks.trigger.AutoCombatTask import AutoCombatTask


def make_run_task(use_ult_config):
    t = AutoCombatTask.__new__(AutoCombatTask)
    t.CONF_USE_ULT = "使用终结技"
    t.config = {"使用终结技": use_ult_config}
    t.scene = mock.MagicMock()
    t.scene.is_in_team.return_value = True
    t.is_in_team = mock.MagicMock()
    t.in_combat = mock.MagicMock(side_effect=[True, True, False])
    t._last_team_recheck = 0.0
    t.combat_session = None
    t.begin_combat_session = mock.MagicMock()
    t.team_reload_watch = mock.MagicMock(return_value=nullcontext())
    t._reload_if_team_size_changed = mock.MagicMock(return_value=True)
    t.get_current_char = mock.MagicMock(return_value=mock.MagicMock())
    t.combat_end = mock.MagicMock()
    t._executor = mock.MagicMock(onetime_tasks=[])
    t._turn_on_retarget = False
    t.sleep_check_skip = SleepCheckSkip()
    return t


class TestUseUltimateConfig(unittest.TestCase):
    def test_use_ultimate_disabled_by_config(self):
        t = make_run_task(False)
        t.run()
        self.assertFalse(t.combat_session.use_ultimate)
        t.begin_combat_session.assert_called_once_with()

    def test_waiting_onetime_task_makes_auto_combat_leave_the_loop(self):
        t = make_run_task(True)
        t.in_combat = mock.MagicMock(return_value=True)
        waiting = mock.MagicMock(enabled=True, running=False)
        waiting.name = "999"
        t._executor.onetime_tasks = [waiting]
        t.log_info = mock.MagicMock()
        t.run()
        t.get_current_char.return_value.perform.assert_not_called()
        t.combat_end.assert_called_once_with()

    def test_use_ultimate_enabled_by_config(self):
        t = make_run_task(True)
        t.run()
        self.assertTrue(t.combat_session.use_ultimate)

    def test_use_ultimate_defaults_true_when_missing(self):
        t = make_run_task(True)
        t.config = {}  # 配置缺失 → 默认 True
        t.combat_session.use_ultimate = False
        t.run()
        self.assertTrue(t.combat_session.use_ultimate)

    def test_confirmed_team_change_reloads_instead_of_ending_combat(self):
        t = make_run_task(True)
        t.LW_TEAM_RELOAD_DURING_COMBAT = True  # the abyss task's mid-combat team watch
        change = TeamRosterChange(kind="size", expected_count=4, observed_count=2)
        t._reload_if_team_size_changed.side_effect = TeamReloadRequested(change)
        t._reload_combat_team = mock.MagicMock(return_value=True)

        t.run()

        t._reload_combat_team.assert_called_once_with(change)
        t.combat_end.assert_called_once_with()

    def test_new_team_candidate_holds_the_old_characters_actions(self):
        # 2026-12-25: a candidate was seen, then Iroi's 8s perform() ran on Zankou.
        t = make_run_task(True)
        t.LW_TEAM_RELOAD_DURING_COMBAT = True
        t.in_combat = mock.MagicMock(side_effect=[True, True, True, True, False])
        t.click = mock.MagicMock()
        change = TeamRosterChange(kind="signature", expected_count=4, observed_count=4)
        monitor = t._roster_monitor()
        checks = iter(["candidate", "pending", "confirmed"])

        def check():
            status = next(checks)
            monitor._signature_candidate = None if status == "confirmed" else ("new", 0)
            if status == "confirmed":
                raise TeamReloadRequested(change)
            return True

        t._reload_if_team_size_changed = check
        t._reload_combat_team = mock.MagicMock(return_value=True)
        t.run()
        t.get_current_char.return_value.perform.assert_not_called()
        self.assertEqual(t.click.call_count, 2)
        t._reload_combat_team.assert_called_once_with(change)

    def test_unconfirmed_candidate_does_not_hold_forever(self):
        t = make_run_task(True)
        t.LW_TEAM_RELOAD_DURING_COMBAT = True
        t.TEAM_SIGNATURE_HOLD_TIMEOUT = 0
        t.click = mock.MagicMock()
        t._roster_monitor()._signature_candidate = ("flicker", 0)
        t.run()
        t.get_current_char.return_value.perform.assert_called()

    def test_roster_reload_monitor_starts_after_one_shot_combat_opening(self):
        t = make_run_task(True)
        t.LW_TEAM_RELOAD_DURING_COMBAT = True  # the abyss task's mid-combat team watch
        events = []
        t.begin_combat_session.side_effect = lambda: events.append("opening")

        @contextmanager
        def reload_watch():
            events.append("reload_watch")
            yield

        t.team_reload_watch = reload_watch

        t.run()

        self.assertEqual(events, ["opening", "reload_watch"])
        t.combat_end.assert_called_once_with()

    def test_only_the_abyss_task_watches_for_a_team_change_mid_combat(self):
        # User 2026-10-19: plain auto combat no longer reads the team bar for it.
        from src.tasks.AbyssTask import AbyssTask

        t = make_run_task(True)
        t.run()
        t.team_reload_watch.assert_not_called()
        t._reload_if_team_size_changed.assert_not_called()
        self.assertFalse(AutoCombatTask.LW_TEAM_RELOAD_DURING_COMBAT)
        self.assertTrue(AbyssTask.LW_TEAM_RELOAD_DURING_COMBAT)

    def test_team_reload_skips_one_shot_combat_opening(self):
        t = AutoCombatTask.__new__(AutoCombatTask)
        t.load_chars = mock.MagicMock(
            side_effect=lambda: getattr(t, "_lw_force_full_scan", False)
        )
        t.switch_to_combat_start_char = mock.MagicMock()
        t._in_combat = False

        self.assertTrue(t._reload_combat_team())

        self.assertTrue(t._in_combat)
        t.load_chars.assert_called_once_with()  # RU signature; the full scan is a flag
        t.switch_to_combat_start_char.assert_called_once_with()

    def test_combat_start_reaches_auto_combat_start_priority_override(self):
        # The real override must accept the call made by begin_combat_session.
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                t = AutoCombatTask.__new__(AutoCombatTask)
                t.config = {AutoCombatTask.CONF_COMBAT_START_PRIORITY: enabled}
                t.combat_session = None
                t.sleep_check_skip = SleepCheckSkip()
                t.lw_prepare_combat_start = mock.MagicMock(return_value=False)
                t.click = mock.MagicMock()
                current = mock.MagicMock()
                t.get_current_char = mock.MagicMock(return_value=current)
                t.combat_planner = mock.MagicMock()
                t.combat_planner.decide_combat_start_char.return_value.target = current

                session = t.begin_combat_session()

                self.assertIs(session.start_char, current)
                self.assertEqual(
                    t.combat_planner.decide_combat_start_char.called,
                    enabled,
                )

    def test_action_error_still_runs_combat_cleanup(self):
        t = make_run_task(True)
        current_char = mock.MagicMock()
        current_char.perform.side_effect = RuntimeError("action failed")
        t.get_current_char.return_value = current_char

        with self.assertRaisesRegex(RuntimeError, "action failed"):
            t.run()

        t.combat_end.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
