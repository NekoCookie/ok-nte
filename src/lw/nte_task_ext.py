# [lw] BaseNTETask 的用户扩展:
# - find_confirm 用 OCR 认字挑真确认键, 防游戏更新调换确认/取消位置或配色
#   (接线: BaseNTETask.find_confirm 一行委托到这里)
# - lw_daily_account_cycle: DailyRoutineTask 跑完自动换号再跑一轮的钩子
#   (接线: DailyRoutineTask.run 一行调用)
# - lw_click_phone_menu: ESC 手机菜单按图标下方文字定位入口, 游戏调整图标排列后仍能点准
#   (接线: GiftTask._enter_gift_page_from_main 一行调用)
# - lw_click_f1_sidebar: F1 探索指南侧栏按图标识别点击, 以目标页面特征确认, 游戏调整侧栏后仍能点准
#   (接线: DailyClaimTask/DailyTask 打开活跃度, BaseNTETask.open_f1_domain 各一行)
# - lw_click_f1_travel: F1 条目点"前往"后没打开地图就重点, 等到地图传送按钮再传送;
#   点了"传送"地图还停着(传送按钮又出现 3 秒)就再点, 最多 3 次
#   (接线: AnomalyHunter/AnomalyTask/CinemaDateTask/FountainTask 点"前往"处各一行)
# - lw_click_settlement_button: 副本结算页按按钮文字点击, 点到按钮消失为止, 防点击丢失后卡在结算页
#   (接线: AnomalyTask 再次挑战/退出 各一行)
# - lw_confirm_claim_settlement: 异象副本点领取后确认结算页出现, 没出现且领取按钮还在就重点,
#   否则存现场图按没领到处理 (接线: AnomalyTask.do_combat_and_claim 一行)
# - lw_leave_dialog: 回主界面时 ESC 关不掉 NPC 对话, 有选项点最下面的"离开", 收尾台词按空格,
#   防一个任务卡在对话里拖垮后面整串日常 (接线: BaseNTETask.is_main 一行)
# - lw_traced_click: 每次点击记下现场(src/lw/click_trace.py), 按钮卡在粉色时写进日志
#   (接线: BaseNTETask.click 一行)
# - click_box: 挪光标的点击点完归位(框架默认不归位)
import re
from typing import TYPE_CHECKING

from ok import Box, Logger

from src.Labels import Labels
from src.lw.daily_skip import DailySkipMixin
from src.lw.f1_sidebar import ACTIVITY, DOMAIN, click_sidebar_page, page_shown
from src.utils import clock

if TYPE_CHECKING:
    from src.tasks.BaseNTETask import BaseNTETask

    _TaskProxy = BaseNTETask
else:

    class _TaskProxy:
        pass


logger = Logger.get_logger(__name__)

confirm_text_re = re.compile("确认|确定")
cancel_text_re = re.compile("取消")

# ESC 手机菜单图标网格区域, 以及图标中心相对文字中心的上移量(均为画面比例)
PHONE_MENU_ROI = (0.70, 0.40, 0.97, 0.84)
PHONE_MENU_ICON_DY = 0.062
# 副本结算页底部按钮行(退出 / 再次挑战), 2026-11 版本 2560x1440 实测
# 点了地图"传送"后, 传送按钮又连续出现这么久(秒)就算没传送成功, 再点; 最多再点几次; 最多盯多久
TRAVEL_RECLICK_AFTER_SECONDS = 3
TRAVEL_RECLICK_TIMES = 3
TRAVEL_CONFIRM_SECONDS = 30
# 点下去那一瞬按钮本来会闪一下粉色(浅粉黑字, 不到 0.3 秒); 粉色连续这么久才算卡住。
# 两次认到粉色隔得比 PINK_GAP_SECONDS 久, 算新的一段。
TRAVEL_STUCK_SECONDS = 1.0
PINK_GAP_SECONDS = 0.6

SETTLEMENT_BUTTON_ROI = (0.25, 0.80, 0.80, 0.92)
SETTLEMENT_BUTTON_TRIES = 5
# 点领取后等结算页按钮文字出现的秒数(实测 2 秒内出现), 以及最多等几轮(每轮之间领取按钮还在就重点)
SETTLEMENT_PAGE_RE = re.compile("再次挑战|退出")
CLAIM_SETTLEMENT_WAIT = 5
CLAIM_SETTLEMENT_TRIES = 3
# NPC 选项对话的选项图标列(同 SkipDialogTask.check_options)
DIALOG_OPTION_ICON_ROI = (0.6887, 0.5160, 0.7121, 0.7764)
# 选项文字列: 图标右侧到选项条右端, 上下同图标列(底部台词在 0.82, 不在框内)
DIALOG_OPTION_TEXT_ROI = (0.700, 0.5160, 0.920, 0.7764)
dialog_leave_text_re = re.compile("^离开$")

# 取自 confirm_btn_2 模板(assets/images/0.png)的粉色实测范围
confirm_pink_color = {
    "r": (233, 255),
    "g": (74, 96),
    "b": (138, 160),
}


class NTETaskExtMixin(DailySkipMixin, _TaskProxy):
    def lw_traced_click(self, click, x=-1, y=-1, **kwargs):
        """记下绝对坐标点击的现场; Box、比例坐标最后也换成绝对坐标再走到这里。"""
        if isinstance(x, (Box, list)) or 0 < x < 1 or 0 < y < 1:
            return click(x, y, **kwargs)
        from src.lw import click_trace

        before = click_trace.snapshot(getattr(getattr(self, "hwnd", None), "hwnd", None))
        result = click(x, y, **kwargs)
        if result is not False:
            interaction = getattr(getattr(self, "executor", None), "interaction", None)
            click_trace.record(
                before,
                name=kwargs.get("name"),
                x=x,
                y=y,
                move=bool(kwargs.get("move", True)),
                operating=getattr(interaction, "_operating", None),
            )
        return result

    def click_box(self, box=None, relative_x=0.5, relative_y=0.5, raise_if_not_found=False,
                  move_back=None, move=True, down_time=0.01, after_sleep=1):
        """挪了光标就归位。框架默认挪过去不归位, wait_click_ocr / wait_click_feature 都走这里:
        12-22 22:13 实测运通全城的 5 次文字点击后光标都没回来, 之后的归位也只回到错的位置。"""
        return super().click_box(
            box, relative_x, relative_y, raise_if_not_found=raise_if_not_found,
            move_back=move if move_back is None else move_back, move=move,
            down_time=down_time, after_sleep=after_sleep,
        )

    def lw_find_dialog_leave_option(self):
        """NPC 选项对话里的"离开", 没有选项对话时返回 None。
        先认文字"离开", 不依赖选项排列和哪一项正被高亮; 12-14 喷泉现场图上三项文字都能认到。
        认不到文字再按 SkipDialogTask.check_options 的方式认图标, 取最下面一项
        (同一张图上图标只认到了被高亮的"离开", 没高亮的两项没认到, 图标法不稳定)。"""
        texts = self.ocr(box=self.box_of_screen(*DIALOG_OPTION_TEXT_ROI), match=dialog_leave_text_re)
        if texts:
            return max(texts, key=lambda b: b.y)
        boxes = self.find_feature(
            Labels.dialog_history,
            box=self.box_of_screen(*DIALOG_OPTION_ICON_ROI),
            threshold=0.6,
        )
        if not boxes:
            return None
        return max(boxes, key=lambda b: b.y)

    def lw_leave_dialog(self) -> bool:
        """ESC 关不掉 NPC 对话: 有选项点最下面的"离开", 点完的收尾台词(底部 ▼)按空格往下走。
        在对话里时返回 True。"""
        if self.is_in_team():
            return False
        leave = self.lw_find_dialog_leave_option()
        if leave is not None:
            if self.operate_click(leave, action_name="lw_leave_dialog", interval=2):
                logger.info(f"选项对话 ESC 关不掉, 点离开 {leave}")
            return True
        # 先认选项再认 ▼: 选项菜单下方也有 ▼, 那时按空格会选中当前高亮项
        in_dialog = self.find_one(
            Labels.dialog_history,
            threshold=0.8,
            box=self.pos.screen.dialog_icon.to_box(),
        )
        if in_dialog and self.find_one(Labels.dialog_click, threshold=0.8, vertical_variance=0.02):
            if self.send_key("space", action_name="lw_leave_dialog", interval=1):
                logger.info("对话台词 ESC 关不掉, 按空格继续")
            return True
        return False

    def lw_confirm_ready_color(self, button, default_color):
        """确认按钮"完全显示"该等的颜色: 白色款等白(default), 粉色款(confirm_btn_2)等粉。
        游戏更新后按钮有两种款式, 等错颜色会一直等到超时才点。"""
        if "confirm_btn_2" in str(button.name):
            return confirm_pink_color
        return default_color

    def lw_find_confirm(self, box=None, threshold=0.7, mask_function=None):
        if not isinstance(box, Box):
            box = self.pos.screen.main_viewport.to_box()
        candidates = []
        # 确认/取消可能是同一款式(如全白), 每个模板要收集多个匹配而非单个最佳,
        # 否则真确认键根本进不了候选
        for label in (Labels.confirm_btn_1, Labels.confirm_btn_2):
            boxes = self.find_feature(
                label,
                box=box,
                threshold=threshold,
                mask_function=mask_function,
            )
            if boxes:
                candidates.extend(boxes)
        if not candidates:
            return None
        return self._pick_confirm_button(candidates)

    def _pick_confirm_button(self, candidates):
        """挑出真正的确认键。

        按钮模板只认样式不认文字, 游戏更新可能调换确认/取消的位置或配色,
        点击前先 OCR 按钮文字: 优先点"确认/确定", 明确是"取消"的不点,
        识别不出文字的按模板匹配度兜底。
        """
        unknown = []
        # 无字模板可能误匹配复选框等杂项, 只保留置信度最高的几个做OCR
        candidates = sorted(candidates, key=lambda b: b.confidence, reverse=True)[:4]
        for btn in candidates:
            text = self._read_confirm_btn_text(btn)
            if confirm_text_re.search(text):
                return btn
            if cancel_text_re.search(text):
                logger.info(f"find_confirm skip cancel button {btn} text={text}")
                continue
            unknown.append(btn)
        if not unknown:
            logger.warning("find_confirm all candidates look like cancel")
            return None
        return unknown[0]

    def lw_daily_account_cycle(self):
        """DailyRoutineTask 收尾钩子: 日常配置开了"跑完自动换号再跑一轮"时, 自动换号再跑一轮日常。

        只在 DailyTask.run 的 do_run 正常结束后调用一次; 第二轮直接调 do_run,
        不再经过钩子, 天然不会无限循环。换号目标固定"另一个账号"(不读目标UID配置)。
        开了"切回原账号"开关时, 第二轮正常跑完后按第一次切号记下的原UID切回;
        第二轮异常则不切回(异常态下盲切可能更糟, 交给用户处理)。
        """
        # 局部 import: SwitchAccountTask → BaseNTETask → 本模块, 顶部引会循环
        from src.lw.daily_routine_ext import CONF_ACCOUNT_CYCLE, CONF_SWITCH_BACK
        from src.tasks.SwitchAccountTask import switch_account

        record_result = getattr(self, "lw_record_current_routine_result", None)

        def record_account_result(account_name, account_uid=None):
            if callable(record_result):
                record_result(account_name, account_uid)

        set_current_account = getattr(self, "lw_set_current_daily_account", None)

        def set_current_daily_account(account_uid):
            if callable(set_current_account):
                set_current_account(account_uid)

        if not self.config.get(CONF_ACCOUNT_CYCLE):
            record_account_result("当前账号")
            return
        self.log_info("日常任务完成, 自动切换账号再跑一轮", notify=True)
        second_account_uid, first_account_uid = switch_account(self)
        set_current_daily_account(second_account_uid)
        record_account_result("账号 1", first_account_uid)
        try:
            self.do_run()
        finally:
            # Preserve the known account identity even when the second run aborts.
            record_account_result("账号 2", second_account_uid)
        if self.config.get(CONF_SWITCH_BACK):
            # original 为 None(面板打开时已展开, 没读到折叠态原UID)时退化为"切到另一个"
            self.log_info(
                f"第二轮日常完成, 切回原账号 {first_account_uid or '<另一个账号>'}",
                notify=True,
            )
            selected_account_uid, _ = switch_account(self, first_account_uid or "")
            set_current_daily_account(selected_account_uid)

    def _read_confirm_btn_text(self, btn):
        # 模板只是按钮端头, 文字在旁边, 向左右各扩2倍宽; 越界box会被crop_image
        # 静默替换为整帧导致读到全屏文字, 必须先钳到帧内
        expand = btn.width * 2
        x = max(0, btn.x - expand)
        to_x = min(self.screen_width, btn.x + btn.width + expand)
        ocr_box = Box(x, btn.y, to_x - x, btn.height, name="confirm_btn_text")
        texts = self.ocr(box=ocr_box)
        if not texts:
            return ""
        nearest = min(texts, key=lambda t: t.center_distance(btn))
        return nearest.name or ""

    def lw_click_f1_sidebar(self, page: str) -> bool:
        """Open the F1 sidebar page ``activity`` or ``domain`` by recognizing its icon."""
        return click_sidebar_page(self, {"activity": ACTIVITY, "domain": DOMAIN}[page])

    def lw_f1_domain_shown(self):
        """The F1 domain page is open (not just any page with the stamina icon)."""
        return page_shown(self, DOMAIN)

    def lw_click_f1_travel(
        self,
        x: "float | Box",
        y: float = -1,
        time_out: float = 15,
        raise_if_not_found: bool = True,
    ) -> bool:
        """Click an F1 entry's "前往" (a Box, or ratios ``x, y``) until the map's travel
        button shows, then travel.

        A single click sometimes only highlighted "前往" without opening the map, and the
        task then waited for a travel button that never came. Re-click only while the F1
        page is still shown, so a map that opens late is never clicked into.
        Without ``raise_if_not_found`` a map that never opens returns False instead.
        """

        def click_while_on_f1_page():
            if page_shown(self, DOMAIN):
                self.operate_click(x, y, interval=3, action_name="lw_click_f1_travel")

        travel_btn = self.wait_until(
            self.find_traval_button,
            pre_action=click_while_on_f1_page,
            time_out=time_out,
            raise_if_not_found=raise_if_not_found,
        )
        if not travel_btn:
            return False
        clicked = self.click_traval_button(travel_btn)
        self.lw_reclick_travel_if_map_stays()
        return clicked

    def lw_reclick_travel_if_map_stays(self, time_out: float = TRAVEL_CONFIRM_SECONDS) -> int:
        """After "传送" was clicked, click it again while the map stays open.

        12-04 19:08 and 19:14 one click hid the travel button for a moment, so
        ``click_traval_button`` took it as travelling, but the map stayed open with the
        button for 5 minutes until the 300s main-screen wait failed. Re-click only when
        the button has been shown for a few seconds in a row, so a map that is closing
        or a loading screen is never clicked. Returns how many times it re-clicked.
        """
        clicks = 0
        shown_since = None
        deadline = clock.now() + time_out
        while clock.now() < deadline and not self.is_in_team():
            btn = self.find_traval_button()
            now = clock.now()
            if not btn:
                shown_since = None
            elif shown_since is None:
                shown_since = now
            elif now - shown_since >= TRAVEL_RECLICK_AFTER_SECONDS:
                if clicks >= TRAVEL_RECLICK_TIMES:
                    break
                clicks += 1
                if clicks == 1:
                    from src.lw.hunter_treasure import save_diag_frame

                    self.log_info(f"现场图: {save_diag_frame(self.frame, 'travel_not_started')}")
                self.log_info(
                    f"点了传送 {TRAVEL_RECLICK_AFTER_SECONDS} 秒后地图还在, 再点一次传送 (第 {clicks} 次)"
                )
                self.operate_click(btn)
                shown_since = None
            self.next_frame()
        return clicks

    def lw_find_pressed_travel_button(self, box):
        """The travel button in its pressed (pink) state, so it counts as still shown.

        RU's grey template misses it and then takes the travel as done; see
        ``src/lw/travel_button.py``. A pink lasting TRAVEL_STUCK_SECONDS is logged as
        stuck with the clicks just before it, and logged again when it goes away.
        """
        from src.lw.travel_button import find_pressed_travel_button

        btn = find_pressed_travel_button(self.frame, box)
        now = clock.now()
        pink = getattr(self, "_lw_travel_pink", None)
        if btn is None:
            if pink and pink["stuck"]:
                self.log_info(f"[lw] 传送按钮粉色 {now - pink['since']:.1f} 秒后不再是粉色")
            self._lw_travel_pink = None
            return None
        if pink is None or now - pink["last"] > PINK_GAP_SECONDS:
            pink = self._lw_travel_pink = {"since": now, "last": now, "stuck": False}
        pink["last"] = now
        if not pink["stuck"] and now - pink["since"] >= TRAVEL_STUCK_SECONDS:
            pink["stuck"] = True
            from src.lw.click_trace import describe_recent
            from src.lw.hunter_treasure import save_diag_frame

            shot = save_diag_frame(self.frame, "travel_btn_stuck")
            self.log_info(
                f"[lw] 传送按钮卡在按下状态(粉色) {now - pink['since']:.1f} 秒, 当作按钮还在并重点, "
                f"现场图: {shot}; 之前的点击: {describe_recent()}"
            )
        return btn

    def lw_save_map_travel_missing_frame(self, attempt: int) -> None:
        """Keep the screen of the first map-teleport click that showed no travel button.

        12-21 19:48 a pilgrimage exit clicked the same map teleport three times with no
        travel button and only the closed map was captured afterwards.
        """
        if attempt != 1:
            return
        from src.lw.hunter_treasure import save_diag_frame

        self.log_info(f"点了地图传送点没弹出传送按钮, 现场图: {save_diag_frame(self.frame, 'map_travel_btn_missing')}")

    def lw_click_settlement_button(self, label: str, fallback: tuple[float, float]) -> bool:
        """Click the settlement-page button captioned ``label`` until the button is gone.

        A single blind click got lost (the page was still animating or the window lost
        focus) and the task then waited in front of the page; this retries until it leaves.
        """
        pattern = re.compile(label)

        def find():
            return self.ocr(box=self.box_of_screen(*SETTLEMENT_BUTTON_ROI), match=pattern)

        texts = self.wait_until(find, time_out=5)
        if not texts:
            logger.warning(f"settlement button not found: {label}, click the old position")
            self.operate_click(*fallback)
            return False
        for _ in range(SETTLEMENT_BUTTON_TRIES):
            self.operate_click(texts[0])
            if self.wait_until(lambda: not find(), time_out=2, settle_time=0.3):
                return True
            texts = find()
            if not texts:
                return True
        logger.warning(f"settlement button {label} still shown after retries")
        return False

    def lw_confirm_claim_settlement(self, double: bool) -> bool:
        """After the reward claim was clicked, wait for the settlement page (退出 / 再次挑战).

        12-08 23:56 the third anomaly run clicked the claim like the first one, but no
        settlement page came; the run was counted as claimed, the 再次挑战 caption was
        missing, the blind click at its old position did nothing, and the task then
        waited 200s for a fight in the cleared domain until it failed. Re-click the claim
        while its buttons are still shown; otherwise report it as not claimed, so the
        caller exits and retries the target, and keep a frame of what was on screen.
        """
        for attempt in range(CLAIM_SETTLEMENT_TRIES):
            if self.wait_until(self._lw_find_settlement_buttons, time_out=CLAIM_SETTLEMENT_WAIT):
                return True
            claims = None if attempt == CLAIM_SETTLEMENT_TRIES - 1 else self.find_all_claim()
            if attempt == 0 or not claims:
                from src.lw.hunter_treasure import save_diag_frame

                self.log_info(f"现场图: {save_diag_frame(self.frame, 'claim_no_settlement')}")
            if not claims:
                break
            box = max(claims, key=lambda x: x.x) if double else min(claims, key=lambda x: x.x)
            self.log_info(
                f"点领取 {CLAIM_SETTLEMENT_WAIT} 秒后没出结算页, 领取按钮还在, 再点一次 (第 {attempt + 1} 次)"
            )
            self.operate_click(box.copy(x_offset=box.width * 3))
        self.log_warning("点了领取但没出现结算页(退出/再次挑战), 按没领到处理")
        return False

    def _lw_find_settlement_buttons(self):
        return self.ocr(box=self.box_of_screen(*SETTLEMENT_BUTTON_ROI), match=SETTLEMENT_PAGE_RE)

    def lw_click_phone_menu(self, label: str) -> bool:
        """Click the ESC phone-menu icon whose caption matches ``label``.

        Returns False without clicking when the caption is not visible, so callers
        retry instead of opening whatever now sits at an old fixed coordinate.
        """
        texts = self.ocr(box=self.box_of_screen(*PHONE_MENU_ROI), match=re.compile(label))
        if not texts:
            logger.warning(f"phone menu entry not found: {label}")
            return False
        caption = texts[0]
        x = (caption.x + caption.width / 2) / self.width
        y = (caption.y + caption.height / 2) / self.height - PHONE_MENU_ICON_DY
        self.operate_click(x, y)
        return True
