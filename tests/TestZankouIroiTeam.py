"""[lw] Zankou, Daffodill, Sakiri and Iroi without Blackbird."""

import unittest
from types import SimpleNamespace
from unittest import mock

from src.char.BaseChar import BaseChar
from src.char.Support import Support
from src.combat.planner import FieldClaimLevel
from src.lw.blackbird_sub_dps import BlackbirdSubDps
from src.lw.coaxis import coordinated_axis_partners, coordinated_axis_team
from src.lw.combat_templates import SakiriBuffSupport
from src.lw.daffodill_sub_dps import DaffodillSubDps
from src.lw.iroi_support import IroiSupport
from src.lw.requiem_zankou_axis import run_zankou_opening_gold_skill
from src.lw.zankou_iroi_team import (
    iroi_claims,
    iroi_team,
    play_opening,
    zankou_claims,
    zankou_waits_for_flame,
)
from src.lw.zankou_main_dps import ZankouMainDps
from src.tasks.trigger.RequiemCombatConfigTask import RequiemCombatConfigTask as Conf

Element = BaseChar.ElementType
TEAM = (ZankouMainDps, SakiriBuffSupport, DaffodillSubDps, IroiSupport)
ELEMENTS = {
    ZankouMainDps: Element.RED,
    SakiriBuffSupport: Element.RED,
    DaffodillSubDps: Element.PURPLE,
    IroiSupport: Element.GREEN,
    BlackbirdSubDps: Element.BLUE,
}
IMPL_IDS = {
    ZankouMainDps: "builtin:zankou_main_dps",
    BlackbirdSubDps: "builtin:blackbird_sub_dps",
}


def _team(classes=TEAM, **config):
    """Zankou on field; every ring empty, no ultimate ready."""

    settings = SimpleNamespace(config={**Conf.DEFAULT_CONFIG, **config})
    clock = SimpleNamespace(now=100.0)
    task = SimpleNamespace(
        chars=[],
        combat_session=object(),
        get_task_by_class=lambda _cls: settings,
        time_elapsed_accounting_for_freeze=lambda start: clock.now - start,
        lw_game_seconds_since=lambda start: clock.now - start,
    )
    task.get_current_char = lambda raise_exception=False: next(
        (char for char in task.chars if char.is_current_char), None
    )
    team = SimpleNamespace(task=task, clock=clock, ready=[], full=[])
    for name, cls in zip(("zankou", "sakiri", "daffodill", "iroi"), classes):
        char = cls.__new__(cls)
        char.task, char.index, char.element = task, len(task.chars), ELEMENTS[cls]
        char.impl_id = IMPL_IDS.get(cls, "")
        char.is_current_char, char.is_dead, char.has_intro = False, False, False
        char.logger = mock.Mock()
        char.now = lambda: clock.now
        char.lw_skills_disabled_for_test = lambda *_: False
        char.is_cycle_full = lambda char=char: char in team.full
        char.ultimate_available = lambda *_a, char=char, **_k: char in team.ready
        task.chars.append(char)
        setattr(team, name, char)
    team.zankou.is_current_char = True
    team.zankou.lw_stored_flame = False
    if isinstance(team.iroi, IroiSupport):
        team.iroi._session = team.iroi._buff_at = team.iroi._shooting_at = None

    def on_field(char):
        for mate in task.chars:
            mate.is_current_char = mate is char

    team.on_field = on_field
    return team


class TestIroiTeam(unittest.TestCase):
    def setUp(self):
        self.team = _team()

    def test_only_these_four_with_zankou_and_iroi_alive(self):
        team = self.team
        self.assertIs(iroi_team(team.sakiri).zankou, team.zankou)
        self.assertIsNone(iroi_team(_team((*TEAM[:3], BlackbirdSubDps)).zankou))
        team.sakiri.is_dead = True
        self.assertIsNotNone(iroi_team(team.zankou))
        team.iroi.is_dead = True
        self.assertIsNone(iroi_team(team.zankou))

    def test_zankou_overlaps_with_every_living_mate(self):
        team = self.team
        self.assertEqual(
            coordinated_axis_partners(team.zankou), (team.sakiri, team.daffodill, team.iroi)
        )
        team.daffodill.is_dead = True
        self.assertEqual(coordinated_axis_partners(team.zankou), (team.sakiri, team.iroi))
        off = _team(**{Conf.CONF_COAXIS_ZANKOU_ENABLE: False})
        self.assertEqual(coordinated_axis_team(off.zankou), ())

    def test_a_full_ring_goes_into_iroi_before_the_ultimate(self):
        team = self.team
        self.assertFalse(zankou_waits_for_flame(team.zankou))
        self.assertEqual(iroi_claims(team.iroi), [])
        team.full.append(team.zankou)
        self.assertTrue(zankou_waits_for_flame(team.zankou))
        self.assertEqual([c.level for c in iroi_claims(team.iroi)], [FieldClaimLevel.STRICT])
        team.on_field(team.sakiri)
        self.assertEqual(iroi_claims(team.iroi), [])  # only his own ring stores it

        team.zankou.lw_on_element_reaction(team.iroi)
        self.assertTrue(team.zankou.lw_stored_flame)
        self.assertFalse(zankou_waits_for_flame(team.zankou))

    def test_iroi_stores_no_flame_in_the_blackbird_team(self):
        team = _team((ZankouMainDps, BlackbirdSubDps, DaffodillSubDps, IroiSupport))
        team.zankou.lw_on_element_reaction(team.iroi)
        self.assertFalse(team.zankou.lw_stored_flame)

    def test_his_ultimate_follows_sakiris(self):
        team = self.team
        self.assertEqual(zankou_claims(team.zankou), [])  # on field already
        team.on_field(team.iroi)
        self.assertEqual([c.level for c in zankou_claims(team.zankou)], [FieldClaimLevel.HIGH])
        team.zankou.lw_stored_flame = True
        team.ready.extend((team.zankou, team.sakiri))
        self.assertEqual([c.level for c in zankou_claims(team.zankou)], [FieldClaimLevel.HIGH])
        team.ready.remove(team.sakiri)
        self.assertEqual([c.level for c in zankou_claims(team.zankou)], [FieldClaimLevel.STRICT])

    def test_daffodills_ultimate_waits_for_his(self):
        team = self.team
        team.on_field(team.sakiri)
        team.daffodill.break_mark_useful = lambda: True
        team.daffodill.ultimate_breaks_boss = lambda: False
        team.daffodill.get_teammate_by_class = lambda _cls: (team.zankou, 0)
        team.ready.append(team.daffodill)
        team.zankou.last_switch_time, team.task.get_cd = 0.0, lambda *_: 9.0
        self.assertTrue(team.daffodill.lw_zankou_ultimate_claims())
        team.ready.append(team.zankou)
        self.assertEqual(team.daffodill.lw_zankou_ultimate_claims(), [])

    def test_his_ultimate_goes_first_when_it_is_ready_on_arrival(self):
        team = self.team
        team.on_field(team.sakiri)
        for left, left_field_ago, flame, his_first in (
            (0.2, 5.0, True, True),
            (0.2, 0.6, True, False),  # he cannot be switched to yet
            (1.0, 5.0, True, False),  # Daffodill's Q fills that time
            (-2.0, 5.0, True, False),  # cooled long ago and still not lit: no energy
            (0.2, 5.0, False, False),
        ):
            team.zankou.last_switch_time = team.clock.now - left_field_ago
            team.zankou.lw_stored_flame = flame
            team.task.get_cd = lambda _box, _index, left=left: left
            with self.subTest(left=left, left_field_ago=left_field_ago, flame=flame):
                self.assertEqual(team.daffodill._zankou_ultimate_next(), his_first)

    def test_sakiri_waits_for_the_switch_before_the_choice(self):
        """Live 2027-01-02 04:05:29: chosen 0.7s too early it was Iroi instead of him."""

        for classes, full, order in (
            (TEAM, False, ["wait", "choose"]),
            (TEAM, True, ["choose"]),  # the ring goes at once
            ((*TEAM[:3], BlackbirdSubDps), False, ["choose"]),
        ):
            team, done = _team(classes), []
            team.full.extend([team.sakiri] if full else [])
            team.sakiri.wait_switch_cd = lambda done=done: done.append("wait")
            team.task.switch_next_char = lambda *_a, done=done, **_k: done.append("choose")
            with self.subTest(classes=classes, full=full):
                team.sakiri.switch_next_char()
                self.assertEqual(done, order)

    def test_iroi_keeps_her_skill_while_her_shots_fly(self):
        iroi, clock = self.team.iroi, self.team.clock
        with (
            mock.patch.object(Support, "skill_available", return_value=True),
            mock.patch.object(Support, "click_ultimate", return_value=True),
        ):
            self.assertTrue(iroi.skill_available())
            for held in (False, True):
                iroi._mouse_pressed = False
                iroi._hold_for_shooting = lambda held=held: held
                iroi.click_ultimate()
                self.assertEqual(iroi.skill_available(), not held)
            clock.now += IroiSupport.SHOOTING_REST
            self.assertTrue(iroi.skill_available())


class TestIroiTeamOpening(unittest.TestCase):
    def setUp(self):
        team = self.team = _team()
        self.events = []
        note = self.events.append
        team.daffodill.perform_opening_turn = lambda: note("daffodill Q E R")
        team.iroi.perform_opening_skill = lambda: note("iroi E")
        team.sakiri.click_ultimate = lambda: note("sakiri Q")
        team.ready.append(team.sakiri)

    def _play(self, refused=None):
        def enter(char, ring=False):
            if char is refused:
                return False
            self.events.append(f"{type(char).__name__}{' ring' if ring else ''}")
            return True

        return play_opening(
            iroi_team(self.team.zankou),
            enter,
            lambda: self.events.append("heavy"),
            lambda: self.events.append("gold E"),
        )

    ORDER = [
        "heavy",
        "DaffodillSubDps ring",
        "daffodill Q E R",
        "ZankouMainDps",
        "gold E",
        "SakiriBuffSupport",
        "sakiri Q",
        "IroiSupport",
        "iroi E",
        "ZankouMainDps",
    ]

    def test_order(self):
        self.assertTrue(self._play())
        self.assertEqual(self.events, self.ORDER)

    def test_a_refused_switch_skips_that_part(self):
        self.assertFalse(self._play(refused=self.team.daffodill))
        self.assertEqual(self.events, ["heavy"])
        self.events.clear()
        self.assertTrue(self._play(refused=self.team.iroi))
        self.assertEqual(self.events, self.ORDER[:7] + self.ORDER[-1:])

    def _run(self):
        team, module = self.team, "src.lw.requiem_zankou_axis"
        switches = []

        def switch(decision, current_char, log_prefix, send_switch_attack=True):
            switches.append((type(decision.target).__name__, decision.has_intro))
            team.on_field(decision.target)

        team.full.append(team.zankou)
        team.task._switch_to_char = switch
        team.task.is_boss = lambda: True
        team.task.logger = mock.Mock()
        team.task.combat_planner = SimpleNamespace(
            decide_combat_start_char=lambda _char: SimpleNamespace(target=team.zankou)
        )

        def heavy(*_args):
            self.events.append("heavy")

        def gold(*_args, **_kwargs):
            self.events.append("gold E")
            team.full.clear()
            return True

        with (
            mock.patch(f"{module}._run_opening_heavy_axis", heavy),
            mock.patch(f"{module}._opening_heavy_then_gold_skill", gold),
        ):
            self.assertTrue(run_zankou_opening_gold_skill(team.task))
        return switches

    def test_the_combat_start_plays_it(self):
        self.assertEqual(
            self._run(),
            [
                ("DaffodillSubDps", True),
                ("ZankouMainDps", False),
                ("SakiriBuffSupport", False),
                ("IroiSupport", False),
                ("ZankouMainDps", False),
            ],
        )
        self.assertEqual(
            self.events, ["heavy", "daffodill Q E R", "gold E", "sakiri Q", "iroi E"]
        )
        self.assertTrue(self.team.zankou.is_current_char)


if __name__ == "__main__":
    unittest.main()
