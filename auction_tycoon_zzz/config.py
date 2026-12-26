from dataclasses import fields

from one_dragon.base.operation.application.application_config import ApplicationConfig

from .const import APP_ID
from .strategy import Limits


class AuctionConfig(ApplicationConfig):
    def __init__(self, instance_idx: int, group_id: str):
        super().__init__(APP_ID, instance_idx, group_id)

    @property
    def continuous(self) -> bool:
        return self.get('continuous', False) is True

    @property
    def match_count(self) -> int:
        count = self.get('match_count', 1)
        return count if type(count) is int and 1 <= count <= 99 else 1

    @property
    def convert_collectibles(self) -> bool:
        return self.get('convert_collectibles', False) is True

    @property
    def restore_cursor(self) -> bool:
        return self.get('restore_cursor', True) is True

    @property
    def auto_focus_window(self) -> bool:
        return self.get('auto_focus_window', True) is True

    @property
    def arena_tier(self) -> str:
        value = self.get('arena_tier', 'vip')
        return value if value in ('vip', 'mid') else 'vip'

    @property
    def save_debug_images(self) -> bool:
        return self.get('save_debug_images', False) is True

    @property
    def zzz_enabled(self) -> bool:
        return self.get('zzz_enabled', True) is True

    @property
    def zzz_agent(self) -> str:
        value = self.get('zzz_agent', 'general')
        return value if value in ('general', 'miyabi', 'yexuguang') else 'general'

    @property
    def zzz_risk_mode(self) -> str:
        value = self.get('zzz_risk_mode', 'conservative')
        return value if value in ('conservative', 'balanced_agg', 'aggressive') else 'conservative'

    @property
    def zzz_calibration(self) -> bool:
        return self.get('zzz_calibration', True) is True

    @property
    def zzz_bid_strategy(self) -> str:
        value = self.get('zzz_bid_strategy', 'calibrated_margin')
        return value if value in ('engine', 'calibrated_margin') else 'calibrated_margin'

    @property
    def auto_actions(self) -> bool:
        return self.limits.auto_actions

    @property
    def clue_budget(self) -> int:
        return self.limits.clue_budget

    @property
    def bid_limit(self) -> int:
        return self.limits.bid_limit

    @property
    def profit(self) -> int:
        return self.limits.profit

    @property
    def show_hud(self) -> bool:
        return self.limits.show_hud

    @property
    def auto_snipe(self) -> bool:
        return self.limits.auto_snipe

    @property
    def learned_clues(self) -> bool:
        return self.limits.learned_clues

    @property
    def supplemental_bid(self) -> bool:
        return self.limits.supplemental_bid

    @property
    def limits(self) -> Limits:
        defaults = Limits()
        values = {}
        for item in fields(defaults):
            default = getattr(defaults, item.name)
            value = self.get(item.name, default)
            if type(value) is not type(default) or not 0 <= value <= 100_000_000:
                raise ValueError(f'无效的拍卖设置 {item.name}')
            values[item.name] = value
        return Limits(**values)
