# -*- coding: utf-8 -*-
"""执行引擎：T+1开盘成交模拟。含佣金/滑点、停牌/涨跌停/缺价/量能不足处理。
禁止负现金、禁止持仓市值超资产。成交失败返回失败原因，不改持仓。
"""
from common import load_config


class ExecutionEngine:
    def __init__(self, cfg=None):
        self.cfg = cfg or load_config()
        e = self.cfg['execution']
        self.comm_rate = e['commission_rate']
        self.comm_min = e['commission_min']
        self.slip = e['slippage']

    def _can_trade(self, dm, code, date):
        """开盘可成交性检查。返回 (ok, reason)。"""
        b = dm.bar(code, date)
        if not b:
            return False, '无当日K线(停牌/缺失)'
        o = b.get('o')
        if not isinstance(o, (int, float)) or o <= 0:
            return False, '开盘价缺失或非正'
        # 涨跌停：开盘价相对昨收±10%（ETF按10%近似，货币基金511880波动极小不会触发）
        prev = dm.bar_at_offset(code, date, 1)
        if prev and prev.get('c'):
            chg = o / prev['c'] - 1
            if chg >= 0.099:
                return False, '开盘涨停无法买入'
            if chg <= -0.099:
                return False, '开盘跌停无法卖出'
        # 量能不足：开盘量/20日均量 < 1% 视为无法成交
        v = b.get('v', 0)
        if v and isinstance(v, (int, float)):
            vols = [dm.bar_at_offset(code, date, k).get('v', 0)
                    for k in range(20) if dm.bar_at_offset(code, date, k)]
            avg = sum(vols) / len(vols) if vols else 0
            if avg > 0 and v / avg < 0.01:
                return False, '成交量严重不足'
        return True, ''

    def buy(self, dm, code, date, cash):
        """全额买入。返回 dict(success, shares, price, cost, cash_left, reason)。"""
        ok, why = self._can_trade(dm, code, date)
        if not ok:
            return {'success': False, 'reason': why, 'cash_left': cash}
        raw = dm.open_price(code, date)
        px = raw * (1 + self.slip)  # 买入滑点：买贵
        if cash <= 0 or px <= 0:
            return {'success': False, 'reason': '资金非正或价格非正', 'cash_left': cash}
        shares = cash / px
        gross = shares * px
        fee = max(gross * self.comm_rate, self.comm_min)
        # 保证费用后不透支：用 (cash - fee) 反解 shares
        shares = (cash - fee) / px
        gross = shares * px
        if shares <= 0 or gross + fee > cash + 1e-6:
            return {'success': False, 'reason': '费用后资金不足', 'cash_left': cash}
        return {'success': True, 'shares': shares, 'price': px,
                'gross': gross, 'fee': fee, 'cash_left': max(0.0, cash - gross - fee)}

    def sell(self, dm, code, date, shares, at_close=False):
        """全额卖出。返回 dict(success, proceeds, fee, reason)。
        at_close=True: 用 date 当日收盘价成交(2026-12-12拍板的收盘卖口径, 与RPS轮动一致)。
        默认 False 仍用开盘价, 保持旧行为可回退。"""
        ok, why = self._can_trade(dm, code, date)
        if not ok:
            return {'success': False, 'reason': why}
        if at_close:
            raw = (dm.bar(code, date) or {}).get('c')
            if not isinstance(raw, (int, float)) or raw <= 0:
                return {'success': False, 'reason': '收盘价缺失或非正'}
        else:
            raw = dm.open_price(code, date)
        px = raw * (1 - self.slip)  # 卖出滑点：卖便宜
        gross = shares * px
        fee = max(gross * self.comm_rate, self.comm_min)
        return {'success': True, 'price': px, 'gross': gross, 'fee': fee,
                'proceeds': max(0.0, gross - fee)}
