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

    def test_leftover_stamina_goes_to_the_next_material_after_rereading(self):
        first = FULL | {"Worldboss_material_05": 70, "WeaponBreakMaterial_03_lv3": 17,
                        "WeaponBreakMaterial_03_lv2": 18, "WeaponBreakMaterial_03_lv1": 14}  # fmt: skip
        second = first | {"Worldboss_material_05": 88}
        task = self.task(stamina=306)
        self.assertTrue(self.run_with_bags(task, first, second, FULL))
        farmed = [(call.args[0].key, call.args[1]) for call in task.farm.call_args_list]
        self.assertEqual(farmed, [("boss_5", 2), ("arc_3", 1)])
        task.lw_skip_today.assert_not_called()

    def test_boss_drop_below_average_keeps_farming_the_same_boss(self):
        arc = {"WeaponBreakMaterial_03_lv3": 10, "WeaponBreakMaterial_03_lv2": 18,
               "WeaponBreakMaterial_03_lv1": 14}  # fmt: skip
        task = self.task(stamina=306)
        bags = [FULL | {"Worldboss_material_05": 70}, FULL | arc | {"Worldboss_material_05": 85}, FULL]
        self.assertTrue(self.run_with_bags(task, *bags))
        self.assertEqual([c.args[0].key for c in task.farm.call_args_list], ["boss_5", "boss_5"])

    def test_one_material_uses_up_the_stamina_and_the_bag_is_read_once(self):
        for stamina, budget, units in ((306, None, 7), (306, 80, 2)):
            task = self.task(stamina, budget)
            self.assertTrue(self.run_with_bags(task, dict.fromkeys(TRACKED_ITEMS, 0) | {
                item: 9999 for item in TRACKED_ITEMS if item.startswith("Worldboss")
            }))  # fmt: skip
            task.farm.assert_called_once()
            self.assertEqual(task.farm.call_args.args[1], units)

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
