# -*- coding: utf-8 -*-
"""数据管理：加载长历史K线，构建按日期索引的面板，计算成交额估算。"""
import os
from common import load_config, load_json, abs_path, build_calendar


class DataManager:
    def __init__(self, cfg=None):
        self.cfg = cfg or load_config()
        d = self.cfg['data']
        # long 源：新浪不复权+fix_split（已由 etf_rps 引擎处理过）
        self.bars = load_json(d['source_file'])
        self.codes = [r['code'] for r in self._read_universe()]
        self.defensive = self.cfg['universe'].get('defensive_code')  # None=不使用防御ETF
        self.calendar = build_calendar(self.bars)
        self.cal_idx = {dt: i for i, dt in enumerate(self.calendar)}
        # 每只ETF按日期索引
        self.by_code = {}
        for code, rows in self.bars.items():
            self.by_code[code] = {b['d']: b for b in rows}
        # 成交额估算：v * close（元）；v单位是份/股
        self.liquidity = {}
        win = self.cfg['universe']['liquidity_window']
        for code, rows in self.bars.items():
            s = {}
            for i, b in enumerate(rows):
                amt = b.get('v', 0) * b.get('c', 0)
                # 20日均值：截至当日含当日的窗口
                vals = [r.get('v', 0) * r.get('c', 0)
                        for r in rows[max(0, i - win + 1):i + 1]]
                s[b['d']] = sum(vals) / len(vals) if vals else 0.0
            self.liquidity[code] = s

    def _read_universe(self):
        import csv
        path = abs_path(self.cfg['universe']['csv'])
        with open(path, encoding='utf-8-sig') as f:
            return list(csv.DictReader(f))

    def stock_codes(self):
        return [c for c in self.codes if c != self.defensive]

    def bar(self, code, date):
        return self.by_code.get(code, {}).get(date)

    def bar_at_offset(self, code, date, offset):
        """date对应交易日历位置往前offset个交易日的bar（含当日=0）。"""
        i = self.cal_idx.get(date)
        if i is None or i - offset < 0:
            return None
        d = self.calendar[i - offset]
        return self.by_code.get(code, {}).get(d)

    def is_listed_enough(self, code, date):
        """数据第120根K线为入池日（非真实上市日）。"""
        rows = self.bars.get(code, [])
        n = self.cfg['universe']['listing_min_days']
        if len(rows) < n:
            return False
        return rows[n - 1]['d'] <= date

    def liquidity_ok(self, code, date):
        threshold = self.cfg['universe']['liquidity_min_amount']
        return self.liquidity.get(code, {}).get(date, 0) >= threshold

    def open_price(self, code, date):
        b = self.bar(code, date)
        if not b:
            return None
        o = b.get('o')
        return o if isinstance(o, (int, float)) and o > 0 else None

    def date_range(self):
        s, e = self.cfg['data']['start_date'], self.cfg['data']['end_date']
        cal = self.calendar
        i0 = self.cal_idx.get(s, 0)
        i1 = self.cal_idx.get(e, len(cal) - 1) if e else len(cal) - 1
        return cal[i0:i1 + 1]
