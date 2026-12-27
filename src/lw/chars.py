from src.char.Requiem import Requiem
from src.lw.blackbird_sub_dps import BlackbirdSubDps
from src.lw.combat_templates import BuffSupport, HealSupport, MainDps, SakiriBuffSupport
from src.lw.daffodill_sub_dps import DaffodillSubDps
from src.lw.iroi_support import IroiSupport
from src.lw.nitsa_main_dps import NitsaMainDps
from src.lw.zankou_main_dps import ZankouMainDps


def register_lw_char_implementations(registry):
    """Register user templates that are outside the upstream character package."""
    registry.register(
        "builtin:template_main_dps",
        MainDps,
        cn_name="主C模板",
    )
    registry.register(
        "builtin:template_buff_support",
        BuffSupport,
        cn_name="辅助模板",
    )
    registry.register(
        "builtin:template_heal_support",
        HealSupport,
        cn_name="治疗模板",
    )
    registry.register(
        "builtin:template_sakiri_buff_support",
        SakiriBuffSupport,
        cn_name="早雾辅助",
    )
    registry.register(
        "builtin:requiem",
        Requiem,
        cn_name="安魂曲主C",
    )
    registry.register(
        "builtin:zankou_main_dps",
        ZankouMainDps,
        cn_name="残虹主C",
    )
    registry.register(
        "builtin:blackbird_sub_dps",
        BlackbirdSubDps,
        cn_name="黑羽副C",
    )
    registry.register(
        "builtin:daffodill_sub_dps",
        DaffodillSubDps,
        cn_name="达芙蒂尔副C",
    )
    registry.register(
        "builtin:nitsa_main_dps",
        NitsaMainDps,
        cn_name="妮夏主C",
    )
    registry.register(
        "builtin:iroi_support",
        IroiSupport,
        cn_name="伊洛伊辅助",
    )
