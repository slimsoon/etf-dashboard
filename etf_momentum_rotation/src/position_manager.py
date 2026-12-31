# -*- coding: utf-8 -*-
"""仓位与状态机管理。空仓=持币（不使用511880）；冷却期按交易日历（卖出日T+1不计，T+2冷却，T+3恢复）。"""
from common import load_config


class Position:
    """单账户持仓：同一时刻只持一只股票ETF或现金（已停用防御ETF）。"""
    def __init__(self, cfg=None):
        self.cfg = cfg or load_config()
        self.defensive = self.cfg['universe'].get('defensive_code')  # None=持币
        self.reset()

    def reset(self):
        self.state = 'CASH'
        self.stock_code = None      # 股票ETF代码
        self.shares = 0.0
        self.buy_price = 0.0
        self.buy_date = None
        self.peak_close = 0.0
        self.max_gain = 0.0
        self.consecutive = {}
        self.cash = self.cfg['capital']['initial']
        self.cooldown = {}          # code -> 恢复可买日(交易日历字符串)
        self.exec_failures = []

    def is_holding_stock(self):
        return self.state == 'HOLD_RISK_ETF' and self.stock_code

    def is_holding_defensive(self):
        return self.state == 'HOLD_DEFENSIVE_ETF'

    def set_stock(self, code, shares, price, date):
        self.state = 'HOLD_RISK_ETF'
        self.stock_code = code
        self.shares = shares
        self.buy_price = price
        self.buy_date = date
        self.peak_close = price
        self.consecutive = {}

    def set_defensive(self, shares, price, date):
        """已废弃：当前策略空仓持币，不再买卖防御ETF。保留仅为兼容旧实验脚本。"""
        self.state = 'HOLD_DEFENSIVE_ETF'
        self.stock_code = self.defensive
        self.shares = shares
        self.buy_price = price
        self.buy_date = date
        self.consecutive = {}

    def to_cash(self):
        prev = self.stock_code
        self.state = 'CASH'
        self.stock_code = None
        self.shares = 0.0
        self.buy_price = 0.0
        self.consecutive = {}
        return prev

    def mark_cooldown(self, code, sell_date, calendar):
        """卖出日不计；其后 cooldown_days 个完整交易日为冷却期禁止买回；再下一交易日恢复。
        默认 cooldown_days=1 → T+2冷却、T+3恢复（与V1.1规则一致）。
        cooldown[code] = 恢复可买日（含当日）。"""
        n = self.cfg['state_machine']['cooldown_days']
        i = calendar.index(sell_date)
        resume_idx = i + n + 1
        # 日历末端越界时写未来哨兵而非 None：None 会被 can_buy 视为无冷却，
        # 导致盘中末日快照把尚在冷却期的标的误放行买回（如 12-30 的 159530）。
        self.cooldown[code] = calendar[resume_idx] if resume_idx < len(calendar) else '9999-12-31'

    def can_buy(self, code, date):
        resume = self.cooldown.get(code)
        if resume is None:
            return True
        # resume=T+3(可买日) → date >= resume 才允许
        return date >= resume

    def log_failure(self, date, action, code, reason):
        self.exec_failures.append({'date': date, 'action': action,
                                   'code': code, 'reason': reason})

    def equity(self, dm, date):
        """账户当日收盘市值（用收盘价估值，非成交价）。
        收盘价缺失时向前找最近可用收盘价（仅估值用，不影响成交），全部缺失则用买入价。
        """
        eq = self.cash
        code = self.stock_code
        if code and self.shares > 0:
            px = None
            for k in range(30):  # 最多向前30个交易日
                b = dm.bar_at_offset(code, date, k)
                if b and b.get('c') and b['c'] > 0:
                    px = b['c']
                    break
            eq += self.shares * (px if px else self.buy_price)
        return eq
