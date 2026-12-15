import unittest
from copy import deepcopy
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

from ok import TaskDisabledException, WaitFailedException
from ok.util.config import Config

from src.lw.anomaly_cycle import CONF_CYCLE_PROGRESS
from src.tasks.onetime.AnomalyTask import AnomalyTask
from src.tasks.daily.DailyRoutineTask import DailyRoutineTask


class TestAnomalySingleCycle(unittest.TestCase):
    def make_task(self, stamina=200, ids=(1, 2, 3)):
        task = object.__new__(AnomalyTask)
        task.config = {
            task.CONF_CYCLEB_TASK_MODE: task.CYCLE_CUSTOM_ONCE,
            task.CONF_CUSTOM_CYCLE: [
                task.CYCLE_CUSTOM_OPTION_FMT.format(task=task.TASK_ABILITY, id=task_id)
                for task_id in ids
            ],
            task.CONF_TASK_TYPE: task.TASK_EXP_COIN,
            task.CONF_EXP_TARGET: task.EXP_CHAR,
            task.CONF_STAMINA_TARGET: 40,
        }
        task.info = {}
        task.info_set = lambda key, value: task.info.__setitem__(key, value)
        task.info_get = task.info.get
        task.pos = MagicMock()
        for name in (
            "log_info", "log_warning", "ensure_main", "open_f1_domain",
            "sleep", "operate_click", "click_traval_button", "wait_in_team",
            "enter_anomaly_from_interac", "exit_anomaly", "sync_config",
            "lw_click_settlement_button", "lw_click_f1_travel",
        ):
            setattr(task, name, Mock())
        task.find_exit = Mock(return_value=True)
        task.box_of_screen = Mock()
        task.find_confirms = Mock(return_value=[SimpleNamespace(y=0)])
        task.config_type = {}
        task.default_config = {}
        task.config_description = {}

        def wait_until(action, raise_if_not_found=False, **_kwargs):
            result = action()
            if not result and raise_if_not_found:
                raise WaitFailedException()
            return result

        task.wait_until = Mock(side_effect=wait_until)
        # RU reads today's used stamina; these tests give the remaining target directly.
        task.resolve_stamina_target = Mock(
            side_effect=lambda: task.config.get(task.CONF_STAMINA_TARGET)
        )
        task.remaining_stamina = stamina
        task.get_stamina = Mock(side_effect=lambda: task.remaining_stamina)
        task.claims = []

        def claim(double):
            task.claims.append(
                (task.config[task.CONF_TASK_TYPE], task.get_sub_idx() + 1, double)
            )
            task.remaining_stamina -= task.TASK_COST * (2 if double else 1)
            return True

        task.do_combat_and_claim = Mock(side_effect=claim)
        return task

    def test_sequence_repeats_until_stamina_is_insufficient_and_only_claims_single(self):
        task = self.make_task(stamina=220)
        original_config = task.config
        saved = deepcopy(original_config)

        self.assertTrue(task.do_run())

        self.assertEqual(task.claims, [(task.TASK_ABILITY, i, False) for i in (1, 2, 3, 1, 2)])
        self.assertEqual(task.remaining_stamina, 20)
        self.assertIs(task.config, original_config)
        saved[CONF_CYCLE_PROGRESS] = {
            "last": saved[task.CONF_CUSTOM_CYCLE][1],
            "next": saved[task.CONF_CUSTOM_CYCLE][2],
        }
        self.assertEqual(task.config, saved)
        task.shift_id()
        self.assertEqual(task.config, saved)
        task.sync_config.assert_not_called()

    def test_target_stamina_is_ignored_even_when_missing_zero_or_large(self):
        for target in (None, 0, 180, 999):
            with self.subTest(target=target):
                task = self.make_task(stamina=80)
                if target is None:
                    del task.config[task.CONF_STAMINA_TARGET]
                else:
                    task.config[task.CONF_STAMINA_TARGET] = target
                self.assertTrue(task.do_run())
                self.assertEqual(task.claims, [(task.TASK_ABILITY, i, False) for i in (1, 2)])

    def test_mixed_task_types_use_their_selected_ids_and_wrap(self):
        task = self.make_task(stamina=160)
        task.config[task.CONF_CUSTOM_CYCLE] = [
            task.EXP_ARC,
            task.CYCLE_CUSTOM_OPTION_FMT.format(task=task.TASK_ARC, id=5),
            task.CYCLE_CUSTOM_OPTION_FMT.format(task=task.TASK_CONSOLE, id=6),
        ]

        self.assertTrue(task.do_run())
        self.assertEqual(task.claims, [
            (task.TASK_EXP_COIN, 2, False), (task.TASK_ARC, 5, False),
            (task.TASK_CONSOLE, 6, False), (task.TASK_EXP_COIN, 2, False),
        ])

    def test_one_item_repeats_and_initial_exhaustion_is_normal_completion(self):
        for stamina, count in ((80, 2), (20, 0)):
            with self.subTest(stamina=stamina):
                task = self.make_task(stamina=stamina, ids=(3,))
                self.assertTrue(task.do_run())
                self.assertEqual(task.claims, [(task.TASK_ABILITY, 3, False)] * count)

    def test_empty_or_invalid_sequence_never_starts_game_interaction(self):
        for options in ([], ["invalid"], [AnomalyTask.EXP_CHAR, "invalid"]):
            with self.subTest(options=options):
                task = self.make_task()
                task.config[task.CONF_CUSTOM_CYCLE] = options
                self.assertFalse(task.do_run())
                task.ensure_main.assert_not_called()

    def test_failed_claim_retries_current_target_before_advancing(self):
        task = self.make_task(stamina=80)
        claim = task.do_combat_and_claim.side_effect
        failed = False

        def fail_once(double):
            nonlocal failed
            if not failed:
                failed = True
                return False
            return claim(double)

        task.do_combat_and_claim.side_effect = fail_once
        self.assertTrue(task.do_run())
        self.assertEqual(task.claims, [(task.TASK_ABILITY, i, False) for i in (1, 2)])
        task.enter_anomaly_from_interac.assert_any_call(0, retry=True)

    def test_failure_and_manual_stop_restore_config_and_do_not_advance(self):
        for result in (False, RuntimeError("claim failed"), TaskDisabledException()):
            with self.subTest(result=result):
                task = self.make_task()
                original_config = task.config
                if isinstance(result, Exception):
                    task.find_confirms.side_effect = result
                    with self.assertRaises(type(result)):
                        task.do_run()
                else:
                    task.find_confirms.return_value = []
                    self.assertFalse(task.do_run())
                self.assertIs(task.config, original_config)
                self.assertEqual(task.claims, [])

    def test_existing_custom_cycle_keeps_total_budget_and_double_rewards(self):
        task = self.make_task(stamina=200)
        task.config[task.CONF_CYCLEB_TASK_MODE] = task.CYCLE_CUSTOM
        task.config[task.CONF_STAMINA_TARGET] = 120
        self.assertTrue(task.do_run())
        self.assertEqual(task.claims, [
            (task.TASK_EXP_COIN, 1, True), (task.TASK_EXP_COIN, 1, False),
        ])
        self.assertEqual(task.remaining_stamina, 80)

    def test_daily_config_store_does_not_save_temporary_sequence_targets(self):
        task = self.make_task(stamina=80)
        routine = object.__new__(DailyRoutineTask)
        routine.routine_task_configs = {"daily_anomaly": deepcopy(task.config)}
        task.config = routine.daily_task_config("daily_anomaly", task)
        stored = deepcopy(routine.routine_task_configs)
        self.assertTrue(task.do_run())
        options = task.config[task.CONF_CUSTOM_CYCLE]
        stored["daily_anomaly"][CONF_CYCLE_PROGRESS] = {"last": options[1], "next": options[2]}
        self.assertEqual(routine.routine_task_configs, stored)

    def test_progress_survives_config_reload_and_new_task_instances(self):
        with TemporaryDirectory() as folder:
            first = self.make_task(stamina=120, ids=(1, 2, 3, 4, 5))
            routine = object.__new__(DailyRoutineTask)
            defaults = {"daily_anomaly": deepcopy(first.config)}
            routine.routine_task_configs = Config("AnomalyCycleTest", defaults, folder=folder)
            first.config = routine.daily_task_config("daily_anomaly", first)
            self.assertTrue(first.do_run())

            # Recreate the store and both tasks as after application/computer restart.
            resumed = self.make_task(stamina=80, ids=(1, 2, 3, 4, 5))
            new_routine = object.__new__(DailyRoutineTask)
            new_routine.routine_task_configs = Config("AnomalyCycleTest", defaults, folder=folder)
            resumed.config = new_routine.daily_task_config("daily_anomaly", resumed)
            self.assertTrue(resumed.do_run())
            self.assertEqual(resumed.claims, [(resumed.TASK_ABILITY, i, False) for i in (4, 5)])

    def test_edits_use_new_successor_then_saved_next_then_first_item(self):
        for ids, last, next_id, expected in (
            ((1, 5, 2, 3, 4), 1, 2, 5),  # Insert a new item after the last reward.
            ((1, 2, 3, 5, 4), 3, 4, 5),  # Reorder the successor.
            ((1, 2, 4, 5), 3, 4, 4),  # Remove the last reward's item.
            ((1, 2, 3, 5), 3, 4, 5),  # Remove the saved successor.
            ((1, 2, 5), 3, 4, 1),  # Remove both recorded items.
            ((3,), 3, 3, 3),  # Keep just the previously completed item.
        ):
            with self.subTest(ids=ids, last=last):
                task = self.make_task(stamina=40, ids=ids)
                task.config[CONF_CYCLE_PROGRESS] = {
                    "last": task.get_cycle_option(task.TASK_ABILITY, last),
                    "next": task.get_cycle_option(task.TASK_ABILITY, next_id),
                }
                self.assertTrue(task.do_run())
                self.assertEqual(task.claims, [(task.TASK_ABILITY, expected, False)])

    def test_success_is_saved_before_exit_even_when_manually_stopped(self):
        task = self.make_task(stamina=80)
        original_config = task.config

        def stop_after_claim(seconds):
            if seconds == 2:
                raise TaskDisabledException()

        task.sleep.side_effect = stop_after_claim
        with self.assertRaises(TaskDisabledException):
            task.do_run()
        self.assertIs(task.config, original_config)
        options = original_config[task.CONF_CUSTOM_CYCLE]
        self.assertEqual(original_config[CONF_CYCLE_PROGRESS],
                         {"last": options[0], "next": options[1]})
        task.sleep.side_effect = None
        self.assertTrue(task.do_run())
        self.assertEqual(task.claims, [(task.TASK_ABILITY, i, False) for i in (1, 2)])

    def test_exhaustion_and_failure_do_not_advance_saved_progress(self):
        for stamina in (20, 80):
            task = self.make_task(stamina=stamina)
            options = task.config[task.CONF_CUSTOM_CYCLE]
            progress = {"last": options[0], "next": options[1]}
            task.config[CONF_CYCLE_PROGRESS] = deepcopy(progress)
            if stamina == 80:
                task.find_confirms.return_value = []
            self.assertEqual(task.do_run(), stamina == 20)
            self.assertEqual(task.config[CONF_CYCLE_PROGRESS], progress)

    def test_mode_is_daily_only_and_hides_unused_target_settings(self):
        schema = SimpleNamespace(default_config={}, config_type={}, config_description={})
        AnomalyTask.setup_config(schema, daily=True)
        mode = schema.config_type[AnomalyTask.CONF_CYCLEB_TASK_MODE]
        self.assertIn(AnomalyTask.CYCLE_CUSTOM_ONCE, mode["options"])
        self.assertEqual(mode["sub_configs"][AnomalyTask.CYCLE_CUSTOM_ONCE],
                         AnomalyTask.CONF_CUSTOM_CYCLE)
        for old_mode in (AnomalyTask.CYCLE_NONE, AnomalyTask.CYCLE_SUB_TASK,
                         AnomalyTask.CYCLE_CUSTOM):
            self.assertIn(AnomalyTask.CONF_STAMINA_TARGET, mode["sub_configs"][old_mode])
        schema.add_claim_reward_count_config = Mock()
        AnomalyTask.setup_config(schema, daily=False)
        self.assertNotIn(AnomalyTask.CYCLE_CUSTOM_ONCE,
                         schema.config_type[AnomalyTask.CONF_CYCLEB_TASK_MODE]["options"])
