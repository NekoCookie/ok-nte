import unittest
from unittest.mock import MagicMock, patch

from src.lw.cultivation_bag import BagReadError
from src.lw.cultivation_plan import TARGETS_BY_KEY, TRACKED_ITEMS
from src.tasks import CultivationTask as module
from src.tasks.CultivationTask import BOSS_TARGETS, CultivationTask
from src.tasks.daily.DailyRoutineTask import DAILY_ROUTINE_ENTRIES
from src.tasks.onetime.AnomalyHunter import AnomalyHunter
from src.tasks.onetime.AnomalyTask import AnomalyTask
from src.utils.game_templates import WORLDBOSS_ITEM

FULL = {item: 9999 for item in TRACKED_ITEMS} | {"Gold": 99_999_999}


class TestCultivationTask(unittest.TestCase):
    def task(self, stamina=306, budget=None):
        task = CultivationTask.__new__(CultivationTask)
        task.info = {}
        task.info_set = task.info.__setitem__
        for name in ("log_info", "log_warning", "lw_skip_today", "lw_stamina_short"):
            setattr(task, name, MagicMock())
        task.resolve_stamina_target = lambda: budget
        task.read_stamina = lambda: stamina
        task.farm = MagicMock(return_value=True)
        return task

    def run_with_bags(self, task, *bags):
        with patch.object(module, "BagReader") as reader:
            reader.return_value.read.side_effect = bags
            return task.do_run()

    def test_everything_ready_tells_the_user_and_skips(self):
        task = self.task()
        self.assertFalse(self.run_with_bags(task, FULL))
        task.farm.assert_not_called()
        task.log_info.assert_any_call(module.ALL_READY, notify=True)
        task.lw_skip_today.assert_called_once_with(module.ALL_READY)

    def test_switches_to_the_next_shortest_after_rereading_the_bag(self):
        first = FULL | {"Worldboss_material_05": 70, "WeaponBreakMaterial_03_lv3": 0,
                        "WeaponBreakMaterial_03_lv2": 18, "WeaponBreakMaterial_03_lv1": 14}  # fmt: skip
        second = first | {"WeaponBreakMaterial_03_lv3": 18}
        task = self.task(stamina=999)
        self.assertTrue(self.run_with_bags(task, first, second, FULL))
        farmed = [call.args[0].key for call in task.farm.call_args_list]
        self.assertEqual(farmed, ["arc_3", "boss_5"])
        task.lw_skip_today.assert_not_called()

    def test_stops_at_the_daily_stamina_target(self):
        task = self.task(budget=80)
        empty = dict.fromkeys(TRACKED_ITEMS, 0)
        self.assertTrue(self.run_with_bags(task, empty, empty))
        self.assertEqual(task.farm.call_args.args[1], 2)

    def test_unreadable_bag_never_starts_but_a_later_failure_uses_the_estimate(self):
        task = self.task()
        with self.assertRaises(BagReadError):
            self.run_with_bags(task, BagReadError("x"))
        task.farm.assert_not_called()

        short = FULL | {"Worldboss_material_05": 80}
        self.assertTrue(self.run_with_bags(task, short, BagReadError("x")))
        task.farm.assert_called_once()

    def test_borrowed_tasks_get_the_right_target_and_keep_their_settings(self):
        saved = object()
        seen = {}
        child = MagicMock(config=saved)
        child.run_selected_anomaly.side_effect = lambda: seen.update(child.config) or True
        child.do_run.side_effect = lambda: seen.update(child.config) or True
        task = self.task()
        task.farm = CultivationTask.farm.__get__(task)
        task.get_task_by_class = lambda _cls: child

        self.assertTrue(task.farm(TARGETS_BY_KEY["exp_2"], 3, 306))
        self.assertEqual(seen[AnomalyTask.CONF_EXP_TARGET], AnomalyTask.EXP_ARC)
        child.info_set.assert_any_call("双倍次数", 1)
        child.info_set.assert_any_call("单倍次数", 1)
        self.assertTrue(task.farm(TARGETS_BY_KEY["ability_4"], 1, 306))
        self.assertEqual(seen[AnomalyTask.CONF_ABILITY_ID], 4)
        self.assertTrue(task.farm(TARGETS_BY_KEY["boss_5"], 2, 306))
        self.assertEqual(seen[AnomalyHunter.CONF_HUNTER_TARGET], "Nest Guard Fragment")
        self.assertEqual(seen[AnomalyHunter.CONF_CLAIM_REWARD_COUNT], 2)
        self.assertIs(child.config, saved)

    def test_boss_names_exist_and_the_three_stamina_items_exclude_each_other(self):
        self.assertEqual(set(BOSS_TARGETS.values()), set(WORLDBOSS_ITEM.list_names()))
        group = {e.task_id for e in DAILY_ROUTINE_ENTRIES if e.exclusive_group == "daily_anomaly"}
        self.assertEqual(group, {"daily_anomaly", "daily_anomaly_hunter", "cultivation"})


if __name__ == "__main__":
    unittest.main()
