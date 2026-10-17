import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from src.combat.BaseCombatTask import BaseCombatTask
from src.lw import switch_diag
from src.utils.current_char_detector import CurrentCharDetection


def char(redrawn):
    return SimpleNamespace(lw_portrait_unreliable=lambda: redrawn)


def diag_task(enabled):
    task = BaseCombatTask.__new__(BaseCombatTask)
    task._requiem_config_value = lambda attr, default=None: enabled
    task.chars = [char(False), char(True), char(False), char(False)]
    task._detect_current_char_once = lambda frame=None, char_count=None: CurrentCharDetection(
        index=1, score=0.2, scores=[0.75] * 4, accepted=True, strong=True,
        reason="active_marker", active_scores=[0.0, 0.3, 0.01, 0.02],
    )
    task.scene = SimpleNamespace(health_snapshot=lambda: object())
    task.is_health_changed = lambda frame: False
    return task


class TestSwitchDiag(unittest.TestCase):
    def test_records_only_witch_form_switches_when_enabled(self):
        blackbird, zankou = char(True), char(False)
        self.assertIsNone(diag_task(False).lw_switch_diag_start(blackbird, zankou))
        self.assertIsNone(diag_task(True).lw_switch_diag_start(zankou, char(False)))
        self.assertIsNotNone(diag_task(True).lw_switch_diag_start(blackbird, zankou))
        self.assertIsNotNone(diag_task(True).lw_switch_diag_start(zankou, blackbird))

    def test_blackbird_outside_the_witch_form_is_also_recorded(self):
        # User 2026-10-18: the stalls after her Q2 had no shots.
        from src.lw.blackbird_sub_dps import BlackbirdSubDps

        blackbird = BlackbirdSubDps.__new__(BlackbirdSubDps)
        blackbird.in_ult, blackbird.witch_q1_casting = False, False
        self.assertIsNotNone(diag_task(True).lw_switch_diag_start(blackbird, char(False)))
        self.assertIsNotNone(diag_task(True).lw_switch_diag_start(char(False), blackbird))

    def test_wait_frames_every_interval_then_a_tail_after_detection(self):
        task = diag_task(True)
        frame = np.zeros((4, 4, 3), np.uint8)
        clock = [100.0]
        with mock.patch.object(switch_diag, "_submit") as submit, mock.patch.object(
            switch_diag.time, "time", lambda: clock[0]
        ):
            diag = task.lw_switch_diag_start(char(True), char(False))
            for step in (0.0, 0.05, 0.1, 0.2):
                clock[0] = 100.0 + step
                task.lw_switch_diag_wait(diag, frame)
            self.assertEqual(submit.call_count, 3)  # 0.05s is inside the 0.1s interval
            task.lw_switch_diag_detected(diag, frame, "active health change")
            with mock.patch.object(BaseCombatTask, "frame", new=frame):
                clock[0] = 100.4
                task.lw_switch_diag_tail()
                clock[0] = 101.0
                task.lw_switch_diag_tail()  # past the 0.6s tail
            self.assertEqual(submit.call_count, 5)
            self.assertIsNone(task._lw_switch_diag_tail_owner)
        names = [call.args[0] for call in submit.call_args_list]
        self.assertIn("detected_active_health_change", names[3])
        self.assertTrue(names[4].endswith("_after.jpg"))

    def test_witch_stint_frames_every_interval_up_to_the_limit(self):
        stint_char = SimpleNamespace(lw_stint_diag_describe=lambda: "skill icon white 0.000")
        self.assertIsNone(diag_task(False).lw_stint_diag_start(stint_char, "q1 stint"))
        frame = np.zeros((4, 4, 3), np.uint8)
        clock = [100.0]
        with mock.patch.object(switch_diag, "_submit") as submit, mock.patch.object(
            switch_diag.time, "time", lambda: clock[0]
        ):
            diag = diag_task(True).lw_stint_diag_start(stint_char, "witch stage 1")
            for step in (0.0, 0.05, 0.1, 6.5):
                clock[0] = 100.0 + step
                diag.capture(frame, "normal1")
        self.assertEqual(submit.call_count, 2)  # 0.05s inside the interval, 4.5s past the limit
        self.assertIn("witch_stage_1", submit.call_args_list[0].args[0])

    def test_leaving_with_the_a3_queued_keeps_a_longer_tail(self):
        from src.lw import blackbird_coaxis

        leaving = char(True)
        leaving.witch_axis_stage = blackbird_coaxis.STAGE_A3_QUEUED
        diag = diag_task(True).lw_switch_diag_start(leaving, char(False))
        self.assertEqual(diag.tail_seconds, switch_diag.A3_TAIL_SECONDS)
        diag = diag_task(True).lw_switch_diag_start(char(True), char(False))
        self.assertEqual(diag.tail_seconds, switch_diag.TAIL_SECONDS)

    def test_witch_form_switches_repeat_the_key_every_0_1s(self):
        task = diag_task(True)
        self.assertEqual(task.lw_switch_key_interval(char(True), char(False)), 0.1)
        self.assertEqual(task.lw_switch_key_interval(char(False), char(True)), 0.1)
        self.assertEqual(task.lw_switch_key_interval(char(False), char(False)), 0.15)


if __name__ == "__main__":
    unittest.main()
