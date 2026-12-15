"""[lw] Test helper: bind a combat context to a character outside a planner cycle.

RU characters read ``self.combat_context``, which the planner binds for each cycle; legacy
``combat_plan(self, context)`` methods receive that bound context, not an argument. Tests
that drive one character's plan directly bind their fake context the same way.
"""

from types import SimpleNamespace


class _AnyCyclePlanner:
    @staticmethod
    def _validate_context(_context):
        return None

    @staticmethod
    def _session_for(_owner):
        return None


def bind_context(char, context=None):
    """Bind ``context`` (a fresh fake when None) as ``char.combat_context`` and return it."""
    if context is None:
        context = SimpleNamespace()
    if getattr(context, "_planner", None) is None:
        try:
            context._planner = _AnyCyclePlanner
        except AttributeError:
            pass
    char._combat_context = context
    return context


def bind_plan(char, context=None):
    """Build ``char``'s plan with ``context`` bound like an active planner cycle.

    A character a real ``CombatPlanner.reset`` already bound keeps that context.
    """
    current = getattr(char, "_combat_context", None)
    bound_by_planner = current is not None and getattr(current, "_planner", None) not in (
        None,
        _AnyCyclePlanner,
    )
    if context is not None:
        bind_context(char, context)
    elif not bound_by_planner:
        char._combat_context = None  # no planner: LW plans skip routes and requests
    return char.combat_plan()
