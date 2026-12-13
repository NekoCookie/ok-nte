"""[lw] Per-furniture daily retry and failure details.

同一房子里的家具只传送一次: 上一个家具已经传送到房子里, 下一个家具先在当前房子找;
当前房子里没领到再传送到它所在的房子领一次(兼容家具分在不同房子)。
12-13 日志: 毛团、玛门在同一处, 原流程每个家具都开房产面板传送一遍。
接线: FurnitureTask.claim_furniture 一行(teleport_to_furniture -> lw_reach_furniture)。
"""

from __future__ import annotations

from ok import TaskDisabledException

from src.Labels import Labels


class FurnitureTaskExtMixin:
    """Keep LW furniture retry state outside the RU FurnitureTask contract."""

    LW_SUPPORTED_FURNITURE = (Labels.anomaly_fluff,)

    def lw_init_furniture_retry_state(self):
        self.furniture_results = {}
        self.failure_details = []
        self._retry_furniture = ()
        self._claim_failure_reason = None
        self._lw_in_furniture_house = False
        self._lw_force_teleport = False
        self._lw_teleport_skipped = False

    def lw_reach_furniture(self, furniture):
        """到家具所在的房子。已在上一个家具的房子里时先不传送。"""

        if getattr(self, "_lw_in_furniture_house", False) and not getattr(
            self, "_lw_force_teleport", False
        ):
            self.log_info(f"已在上一个家具的房子里, 先不传送, 直接找 {furniture.value}")
            self._lw_teleport_skipped = True
            return True
        self._lw_teleport_skipped = False
        reached = self.teleport_to_furniture(furniture)
        self._lw_in_furniture_house = bool(reached)
        return reached

    def lw_claim_anomaly_furniture(self):
        """Claim each selected furniture item independently and retain failure details."""

        self.log_info("正在领取异象家具奖励")
        furniture_list = self._retry_furniture or self._lw_configured_furniture()
        self._retry_furniture = ()
        self.furniture_results = {}
        self.failure_details = []
        self._lw_in_furniture_house = False
        self._lw_force_teleport = False
        for furniture in furniture_list:
            self._lw_teleport_skipped = False
            claimed = self._lw_claim_one(furniture)
            if not claimed and self._lw_teleport_skipped:
                self.log_info(f"当前房子里没领到 {furniture.value}, 传送到它所在的房子再领")
                self._lw_leave_furniture_panel()
                self._lw_force_teleport = True
                try:
                    claimed = self._lw_claim_one(furniture)
                finally:
                    self._lw_force_teleport = False

            failure_reason = None
            if not claimed:
                failure_reason = self._claim_failure_reason or "领取流程未完成"
                self.failure_details.append(f"{furniture.value}: {failure_reason}")
            self.furniture_results[furniture] = claimed
            result = "成功" if claimed else "失败"
            message = f"异象家具 {furniture.value} 领取{result}"
            if failure_reason:
                message = f"{message}: {failure_reason}"
            self.log_info(message)

        all_claimed = all(self.furniture_results.values())
        if all_claimed:
            self.log_info("异象家具奖励全部领取成功")
        else:
            self.log_error("异象家具奖励未能全部领取成功")
        return all_claimed

    def _lw_claim_one(self, furniture):
        self._claim_failure_reason = None
        try:
            return self.claim_furniture(furniture)
        except TaskDisabledException:
            raise
        except Exception as error:
            self.log_error(f"领取异象家具失败: {furniture}", error)
            self._claim_failure_reason = str(error).strip() or type(error).__name__
            return False

    def _lw_leave_furniture_panel(self):
        """没领到时面板可能还开着, 先回主界面再去传送。"""

        try:
            self.ensure_main()
        except TaskDisabledException:
            raise
        except Exception as error:
            self.log_error("回主界面失败, 仍尝试传送", error)

    def _lw_configured_furniture(self):
        """Return the RU-selected furniture list without extending its task API."""

        furniture = list(self.LW_SUPPORTED_FURNITURE)
        config = getattr(self, "config", None)
        mammon_key = getattr(self, "CONF_MAMMON", "挑战玛门")
        if (
            config is not None
            and config.get(mammon_key, True)
            and Labels.anomaly_mammon not in furniture
        ):
            furniture.append(Labels.anomaly_mammon)
        return tuple(furniture)

    def lw_record_furniture_claim_failure(self, reason):
        self._claim_failure_reason = reason

    def prepare_retry(self):
        self._retry_furniture = tuple(
            furniture for furniture, claimed in self.furniture_results.items() if not claimed
        )
        return bool(self._retry_furniture)
