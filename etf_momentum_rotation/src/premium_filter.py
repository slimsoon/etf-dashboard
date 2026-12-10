# -*- coding: utf-8 -*-
"""高溢价过滤：用历史单位净值计算场内溢价率，开仓时剔除高溢价ETF。
溢价率 = T日收盘价 / T日单位净值 - 1（缺失净值不过滤）。
V1.1落地口径：溢价>5% 剔除后按评分顺延下一名；T日净值近似盘中IOPV。
"""
import bisect
import json
from common import abs_path


class PremiumFilter:
    def __init__(self, cfg, dm):
        pf = cfg.get('premium_filter') or {}
        self.enabled = bool(pf.get('enabled', False))
        self.threshold_pct = float(pf.get('threshold', 0.05)) * 100
        self.nav_date_mode = pf.get('nav_date', 'same')
        self.on_missing = pf.get('on_missing_nav', 'allow')
        self.action = pf.get('action', 'skip_to_next')
        src = pf.get('nav_source_file')
        self.nav = {}
        if src and self.enabled:
            with open(abs_path(src), encoding='utf-8') as f:
                raw = json.load(f)
            self.nav = {
                code: (sorted(vals.keys()), vals)
                for code, vals in raw.items() if vals
            }
        self.dm = dm
        self.blocked = []

    def premium(self, code, date):
        """返回溢价率(%)，净值/价格缺失返回 None。"""
        if not self.enabled or code not in self.nav:
            return None
        dates, vals = self.nav[code]
        if self.nav_date_mode == 'lag1':
            # 严格无未来：T日只能用T日之前已公布的净值
            i = bisect.bisect_left(dates, date) - 1
        else:
            # 主口径：T日单位净值近似盘中实时IOPV（收盘可见）
            i = bisect.bisect_right(dates, date) - 1
        if i < 0:
            return None
        nav = vals[dates[i]]
        bar = self.dm.bar(code, date)
        if not bar or not bar.get('c') or nav <= 0:
            return None
        return (bar['c'] / nav - 1) * 100

    def is_high(self, code, date):
        """返回 (是否高溢价, 溢价率)。未启用/数据缺失→不过滤。"""
        prem = self.premium(code, date)
        if prem is None:
            return False, None
        return prem > self.threshold_pct, prem
