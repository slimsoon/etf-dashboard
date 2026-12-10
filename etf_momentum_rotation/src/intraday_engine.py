# -*- coding: utf-8 -*-
"""盘中时点回测引擎：在指定时点(11:30/14:30/14:50/15:00)算截面信号并当场成交。
无未来函数：时点t的价格在该时刻已知，信号=成交同一时刻。
复用主引擎的五指标/评分/绝对动量/信号/绩效逻辑，仅把"收盘价"替换为"时点价"。

对比口径：每个时点跑一个独立策略；同一份起始资金、同一套V1.1参数。
"""
import os
import sys
import csv
from common import load_config, abs_path
from data_manager import DataManager
from indicator_engine import IndicatorEngine
from signal_engine import SignalEngine
from position_manager import Position
from execution_engine import ExecutionEngine
from tdx_reader import read_lc5

TIMES = ['1130', '1430', '1450', '1500']
TIME_LABEL = {'1130': '11:30 午间收盘', '1430': '14:30',
              '1450': '14:50', '1500': '15:00 收盘'}


class IntradayDataManager(DataManager):
    """在 DataManager 基础上，把指定日的 bar 收盘价替换为盘中时点价。
    用法：dm.set_time(date, hhmm) 设定"当前日"要用哪个时点价；
    之后 bar()/bar_at_offset() 对该日返回替换后的 bar。
    """
    def __init__(self, cfg=None, timepoint='1500'):
        super().__init__(cfg)
        # 保存完整日线日历（父类DataManager的），供历史bar偏移用
        self.full_calendar = list(self.calendar)
        self.full_cal_idx = dict(self.cal_idx)
        self.timepoint = timepoint
        self.cur_date = None
        # 预加载全池分钟线: {code: {date: {hhmm: bar}}}
        self.intraday = {}
        self.intraday_factor = {}
        self._load_intraday()
        # 用分钟线日期重建日历（分钟数据区间）
        self._rebuild_calendar()

    def _load_intraday(self):
        """加载分钟线，并逐日对齐到 kline_long 的前复权口径。
        因子 factor[date] = kline_long[date].c / lc5[date]['1500'].c，
        时点价 × 当日因子 = 前复权价，与历史bar同口径（解决份额折算跳变）。"""
        for c in self.stock_codes():
            rows = read_lc5(c)
            if not rows:
                continue
            d = {}
            for r in rows:
                d.setdefault(r['d'], {})[r['t']] = r
            factor = {}
            kl = {b['d']: b for b in self.bars.get(c, [])}
            for dt, bars in d.items():
                p15 = bars.get('1500', {}).get('c')
                kc = kl.get(dt, {}).get('c')
                if p15 and kc:
                    factor[dt] = kc / p15
            self.intraday[c] = d
            self.intraday_factor[c] = factor

    def _rebuild_calendar(self):
        """cal_idx 保持父类完整日线日历(IndicatorEngine.calc依赖它算date_a)，
        绝不覆盖。cal_min 仅用于 date_range 限定分钟数据区间。"""
        cal = [d for d in self.calendar if '2025-02-05' <= d <= '2026-12-31']
        self.cal_min = cal if cal else self.calendar
        # 不覆盖 self.cal_idx / self.calendar，保持完整日线索引供指标计算

    def set_time(self, date, hhmm):
        self.cur_date = date
        # 不使用全局 timepoint 覆盖，允许按日设定（尾盘缺失时回退）
        self._day_tp = hhmm

    def _adj(self, code, date, price):
        """分钟原始价 -> 前复权价（与kline_long同口径）。"""
        f = self.intraday_factor.get(code, {}).get(date)
        return price * f if f else price

    def _patched_bar(self, code, date):
        """返回指定日 bar；若是当前时点日且有分钟价，则替换 o/h/l/c 为截至时点的价格（已复权）。"""
        b = super().bar(code, date)
        tp = getattr(self, '_day_tp', self.timepoint)
        if date == self.cur_date and code in self.intraday:
            byd = self.intraday[code].get(date, {})
            if tp in byd:
                m = byd[tp]
                f = self.intraday_factor.get(code, {}).get(date, 1.0)
                # 构造替换bar：所有价格×当日复权因子，与日线前复权口径一致
                nb = dict(b) if b else {'d': date, 'v': m.get('v', 0)}
                nb['c'] = m['c'] * f
                nb['o'] = m.get('o', (b or {}).get('o', m['c'])) * f
                nb['h'] = m['h'] * f
                nb['l'] = m['l'] * f
                nb['v'] = m.get('v', nb.get('v', 0))
                return nb
        return b

    def bar(self, code, date):
        return self._patched_bar(code, date)

    def bar_at_offset(self, code, date, offset):
        """offset=0 当日返回时点价bar；offset>0 走完整日线日历(保证MA60可算)。"""
        if offset == 0:
            return self._patched_bar(code, date)
        i = self.full_cal_idx.get(date)
        if i is None or i - offset < 0:
            return None
        d = self.full_calendar[i - offset]
        return self.by_code.get(code, {}).get(d)

    def intraday_price(self, code, date, hhmm=None):
        tp = hhmm or self._day_tp or self.timepoint
        d = self.intraday.get(code, {}).get(date, {})
        b = d.get(tp)
        if not b:
            return None
        f = self.intraday_factor.get(code, {}).get(date, 1.0)
        return b['c'] * f  # 前复权价，与历史bar同口径

    def has_time(self, code, date, hhmm=None):
        tp = hhmm or self._day_tp or self.timepoint
        return tp in self.intraday.get(code, {}).get(date, {})

    def date_range(self):
        s, e = self.cfg['data']['start_date'], self.cfg['data']['end_date']
        cal = self.cal_min
        i0 = self.cal_idx.get(s, 0)
        i1 = self.cal_idx.get(e, len(cal) - 1) if e else len(cal) - 1
        return cal[i0:i1 + 1]


class IntradayBacktest:
    """单时点策略回测。"""
    def __init__(self, cfg, timepoint):
        self.cfg = cfg
        self.tp = timepoint
        self.dm = IntradayDataManager(cfg, timepoint)
        self.ie = IndicatorEngine(self.dm, cfg)
        self.se = SignalEngine(cfg, self.dm)  # 高溢价过滤：盘中价/T日净值
        self.pos = Position(cfg)
        self.ex = ExecutionEngine(cfg)
        self.trades = []
        self.daily_positions = []

    def run(self):
        dates = self.dm.date_range()
        for date in dates:
            self.dm.set_time(date, self.tp)
            rank = self.ie.rank_day(date)
            # 决策（与基准同构：持股票只判平仓，持现金才判开仓）
            action = None
            if self.pos.is_holding_stock():
                trig, why = self.se.check_exits(
                    self.pos.stock_code, date, self.dm, self.ie, self.pos, rank)
                if trig:
                    action = {'type': 'SELL_STOCK', 'code': self.pos.stock_code, 'reasons': why}
            elif self.pos.state == 'CASH':
                code, ind = self.se.find_entry(rank, self.ie, date)
                if code and self.pos.can_buy(code, date) and self.dm.has_time(code, date):
                    action = {'type': 'BUY_STOCK', 'code': code}
            if action:
                self._execute(action, date, rank)
            # 收盘快照：用该时点价估值
            self.daily_positions.append({
                'date': date, 'state': self.pos.state,
                'code': self.pos.stock_code or '',
                'shares': round(self.pos.shares, 2),
                'cash': round(self.pos.cash, 2),
                'equity': round(self._equity(date), 2),
            })
        return self

    def _equity(self, date):
        p = self.pos
        if p.is_holding_stock():
            px = self.dm.intraday_price(p.stock_code, date)
            if px is None:
                px = p.buy_price or 0
            return p.cash + p.shares * px
        return p.cash

    def _log(self, a, c, r, extra=''):
        self.trades.append({'signal_date': '', 'exec_date': self.dm.cur_date,
                            'action': a, 'code': c, 'result': r, 'detail': extra})

    def _exec_buy(self, code, date, cash):
        """用盘中时点价成交（含滑点/佣金），复用 execution 的费用口径。"""
        px = self.dm.intraday_price(code, date)
        if px is None or px <= 0:
            return None
        slip = self.cfg['execution']['slippage']
        comm = self.cfg['execution']['commission_rate']
        minf = self.cfg['execution']['commission_min']
        deal_px = px * (1 + slip)
        max_sh = int(cash / (deal_px * (1 + comm)))
        if max_sh <= 0:
            return None
        # ETF按100份整数倍
        max_sh = (max_sh // 100) * 100
        if max_sh <= 0:
            return None
        amount = deal_px * max_sh
        fee = max(amount * comm, minf)
        if amount + fee > cash:
            max_sh -= 100
            if max_sh <= 0:
                return None
            amount = deal_px * max_sh
            fee = max(amount * comm, minf)
        return {'price': deal_px, 'shares': float(max_sh),
                'fee': fee, 'cash_left': cash - amount - fee}

    def _exec_sell(self, code, date, shares):
        px = self.dm.intraday_price(code, date)
        if px is None or px <= 0:
            return None
        slip = self.cfg['execution']['slippage']
        comm = self.cfg['execution']['commission_rate']
        minf = self.cfg['execution']['commission_min']
        deal_px = px * (1 - slip)
        amount = deal_px * shares
        fee = max(amount * comm, minf)
        return {'price': deal_px, 'proceeds': amount - fee, 'fee': fee}

    def _execute(self, action, date, rank):
        p = self.pos
        if action['type'] == 'SELL_STOCK':
            code = action['code']
            r = self._exec_sell(code, date, p.shares)
            if not r:
                self._log('SELL_STOCK', code, 'FAILED', 'no_intraday_price')
                return
            p.cash += r['proceeds']
            p.mark_cooldown(code, date, self.dm.cal_min)
            why = '；'.join(action.get('reasons') or [])
            self._log('SELL_STOCK', code, 'OK',
                      f"px={r['price']:.4f} why={why}")
            p.to_cash()  # 卖出后留现金，不再买入防御ETF
        elif action['type'] == 'BUY_STOCK':
            code = action['code']
            b = self._exec_buy(code, date, p.cash)
            if b:
                p.set_stock(code, b['shares'], b['price'], date)
                p.cash = b['cash_left']
                sc = rank.get(code, {}).get('score', '?')
                self._log('BUY_STOCK', code, 'OK', f"px={b['price']:.4f} score={sc}")
            else:
                self._log('BUY_STOCK', code, 'FAILED', 'no_price_or_cash')


def run_all(cfg=None):
    """跑4个时点，返回 {timepoint: backtest}。"""
    cfg = cfg or load_config()
    out = {}
    for tp in TIMES:
        print(f'  [{TIME_LABEL[tp]}] 回测中...')
        bt = IntradayBacktest(cfg, tp).run()
        out[tp] = bt
        print(f'    权益 {bt.daily_positions[-1]["equity"] if bt.daily_positions else "?"} '
              f'| 交易 {len(bt.trades)} 笔')
    return out


if __name__ == '__main__':
    cfg = load_config()
    res = run_all(cfg)
