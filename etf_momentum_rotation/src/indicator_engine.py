# -*- coding: utf-8 -*-
"""五指标计算 + 横截面百分位评分。
严格 V1.1：M1=P/P(t-N)-1; M2=P/MA20-1; M3=P/MA20(t-A)-1;
M4=MA20/MA60-1; M5=MA20/MA60(t-A)-1。
每日独立横截面；无法算全5项的ETF不参与当日排名；511880不参与。
"""
from common import load_config


class IndicatorEngine:
    def __init__(self, dm, cfg=None):
        self.dm = dm
        self.cfg = cfg or load_config()
        self.N = self.cfg['indicators']['N']
        self.M = self.cfg['indicators']['M']
        self.A = self.cfg['indicators']['A']
        self.weights = self.cfg['indicators']['weights']

    def _ma(self, code, date, period):
        """截至date(含)的period日SMA。用交易日历偏移，缺失bar返回None。"""
        vals = []
        for k in range(period):
            b = self.dm.bar_at_offset(code, date, k)
            if not b or b.get('c') is None:
                return None
            vals.append(b['c'])
        return sum(vals) / period if len(vals) == period else None

    def _close_at(self, code, date, offset):
        b = self.dm.bar_at_offset(code, date, offset)
        return b.get('c') if b and b.get('c') is not None else None

    def calc(self, code, date):
        """返回该ETF当日五项指标dict；任一无法计算→None。"""
        p = self._close_at(code, date, 0)
        p_n = self._close_at(code, date, self.N)
        ma20 = self._ma(code, date, self.N)
        ma60 = self._ma(code, date, self.M)
        # MA20(t-A)/MA60(t-A)：截至 t-A 收盘的 N/M 日均线（V1.1 A1定义）
        i = self.dm.cal_idx.get(date)
        if i is None or i - self.A < 0:
            return None
        date_a = self.dm.calendar[i - self.A]
        ma20_a = self._ma(code, date_a, self.N)
        ma60_a = self._ma(code, date_a, self.M)
        if None in (p, p_n, ma20, ma60, ma20_a, ma60_a) or ma20 == 0 or ma60 == 0:
            return None
        return {
            'm1': p / p_n - 1,
            'm2': p / ma20 - 1,
            'm3': p / ma20_a - 1,
            'm4': ma20 / ma60 - 1,
            'm5': ma20 / ma60_a - 1,
            'price': p,
            'ma20': ma20,
            'ma60': ma60,
            'ma20_a': ma20_a,
            'ma60_a': ma60_a,
        }

    @staticmethod
    def _percentile_ranks(values):
        """并列取平均百分位 (rank-1)/(N-1)*100。"""
        n = len(values)
        if n == 0:
            return []
        if n == 1:
            return [100.0]
        order = sorted(range(n), key=lambda i: values[i])
        ranks = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and values[order[j + 1]] == values[order[i]]:
                j += 1
            avg = (i + j) / 2.0  # 0-based 平均名次
            for k in range(i, j + 1):
                ranks[order[k]] = avg / (n - 1) * 100.0
            i = j + 1
        return ranks

    def rank_day(self, date, codes=None):
        """当日横截面评分。返回 {code: {m1..m5, R1..R5, score, rank}}。
        只有五指标全部可算的股票型ETF参与；非参与标的返回None值不入排名。"""
        codes = codes or self.dm.stock_codes()
        raw = {}
        for c in codes:
            if not self.dm.is_listed_enough(c, date):
                continue
            if not self.dm.liquidity_ok(c, date):
                continue
            ind = self.calc(c, date)
            if ind:
                raw[c] = ind
        if len(raw) < self.cfg['ranking']['min_pool_size']:
            return {}
        keys = ['m1', 'm2', 'm3', 'm4', 'm5']
        rmat = {k: self._percentile_ranks([raw[c][k] for c in raw]) for k in keys}
        out = {}
        codes_list = list(raw.keys())
        for idx, c in enumerate(codes_list):
            R = {k: rmat[k][idx] for k in keys}
            score = sum(self.weights['momentum' + str(i + 1)] * R[keys[i]]
                        for i in range(5))
            d = dict(raw[c])
            d.update({'R' + str(i + 1): R[keys[i]] for i in range(5)})
            d['score'] = round(score, 4)
            out[c] = d
        # 排名：评分降序；平局→m1降序；再平局→代码升序
        ordered = sorted(out.items(),
                         key=lambda kv: (-kv[1]['score'], -kv[1]['m1'], kv[0]))
        for rank, (c, _) in enumerate(ordered, 1):
            out[c]['rank'] = rank
        return out

    # 绝对动量过滤
    def passes_absolute(self, ind, code, date):
        """五项绝对动量 + 评分门槛 + 上市/流动性（上市流动性已在rank_day过滤）。"""
        e = self.cfg['entry']
        if ind['score'] < e['min_score']:
            return False
        if not (ind['m1'] > e['absolute_momentum']['m1_20d_return_gt']):
            return False
        if not (ind['price'] > ind['ma20']):
            return False
        if not (ind['ma20'] > ind['ma60']):
            return False
        if not (ind['price'] > ind['ma20_a']):
            return False
        if not (ind['ma20'] > ind['ma60_a']):
            return False
        return True
