# -*- coding: utf-8 -*-
"""临时对比脚本：无缝换仓 vs 基准（511880停泊一天）。
只读复用主引擎模块，不改任何源文件、不覆盖 results/。
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from common import load_config
from data_manager import DataManager
from indicator_engine import IndicatorEngine
from signal_engine import SignalEngine
from position_manager import Position
from execution_engine import ExecutionEngine
from performance_analyzer import PerformanceAnalyzer


class SeamlessEngine:
    """状态机唯一改动：平仓触发时同时预选下一只合格标的，T+1开盘一次性卖旧买新。"""
    def __init__(self, cfg=None):
        self.cfg = cfg or load_config()
        self.dm = DataManager(self.cfg)
        self.ie = IndicatorEngine(self.dm, self.cfg)
        self.se = SignalEngine(self.cfg)
        self.pos = Position(self.cfg)
        self.ex = ExecutionEngine(self.cfg)
        self.defensive = self.cfg['universe']['defensive_code']
        self.trades = []
        self.pos.daily = []

    def run(self):
        dates = self.dm.date_range()
        cal = self.dm.calendar
        for date in dates[:-1]:
            rank = self.ie.rank_day(date)
            action = None
            if self.pos.is_holding_stock():
                trig, why = self.se.check_exits(
                    self.pos.stock_code, date, self.dm, self.ie, self.pos, rank)
                if trig:
                    old = self.pos.stock_code
                    nxt, _ = self.se.find_entry(rank, self.ie, date)
                    if nxt == old:
                        nxt = None
                    if nxt and self.pos.can_buy(nxt, date):
                        action = {'type': 'SWITCH', 'old': old, 'new': nxt, 'reasons': why}
                    else:
                        action = {'type': 'SELL_STOCK', 'code': old, 'reasons': why}
            elif self.pos.is_holding_defensive() or self.pos.state == 'CASH':
                code, ind = self.se.find_entry(rank, self.ie, date)
                if code and self.pos.can_buy(code, date):
                    action = {'type': 'BUY_STOCK', 'code': code}
            nextdate = cal[cal.index(date) + 1]
            if action and self.dm.bar(self.defensive, nextdate):
                self._execute(action, date, nextdate, rank)
            self.pos.daily.append({
                'date': date, 'state': self.pos.state,
                'code': self.pos.stock_code or '',
                'shares': round(self.pos.shares, 2),
                'cash': round(self.pos.cash, 2),
                'equity': round(self.pos.equity(self.dm, date), 2),
            })
        return self

    def _execute(self, action, sig_date, exec_date, rank):
        pos, ex = self.pos, self.ex
        def log(a, c, r, extra='', seamless=False):
            self.trades.append({'signal_date': sig_date, 'exec_date': exec_date,
                                'action': a, 'code': c, 'result': r, 'detail': extra,
                                'seamless': seamless})
        if action['type'] == 'SWITCH':
            old, new = action['old'], action['new']
            sh = pos.shares
            sr = ex.sell(self.dm, old, exec_date, sh)
            if not sr['success']:
                pos.log_failure(exec_date, 'SELL_STOCK', old, sr['reason'])
                log('SELL_STOCK', old, 'FAILED', sr['reason'])
                return
            pos.cash += sr['proceeds']
            pos.to_cash()
            pos.mark_cooldown(old, exec_date, self.dm.calendar)
            log('SELL_STOCK', old, 'OK',
                f"px={sr['price']:.4f} shares={sh:.1f} fee={sr['fee']:.2f}")
            b = ex.buy(self.dm, new, exec_date, pos.cash)
            if b['success']:
                pos.set_stock(new, b['shares'], b['price'], exec_date)
                pos.cash = b['cash_left']
                log('BUY_STOCK', new, 'OK',
                    f"px={b['price']:.4f} fee={b['fee']:.2f} "
                    f"score={rank.get(new,{}).get('score','?')}", seamless=True)
            else:
                log('BUY_STOCK', new, 'FAILED', b['reason'])
                d = ex.buy(self.dm, self.defensive, exec_date, pos.cash)
                if d['success']:
                    pos.set_defensive(d['shares'], d['price'], exec_date)
                pos.cash = d['cash_left'] if d['success'] else pos.cash
        elif action['type'] == 'SELL_STOCK':
            code = action['code']
            sh = pos.shares
            r = ex.sell(self.dm, code, exec_date, sh)
            if not r['success']:
                pos.log_failure(exec_date, 'SELL_STOCK', code, r['reason'])
                log('SELL_STOCK', code, 'FAILED', r['reason'])
                return
            pos.cash += r['proceeds']
            pos.mark_cooldown(code, exec_date, self.dm.calendar)
            pos.to_cash()
            b = ex.buy(self.dm, self.defensive, exec_date, pos.cash)
            if b['success']:
                pos.set_defensive(b['shares'], b['price'], exec_date)
                pos.cash = b['cash_left']
        elif action['type'] == 'BUY_STOCK':
            code = action['code']
            if pos.is_holding_defensive():
                sr = ex.sell(self.dm, self.defensive, exec_date, pos.shares)
                if not sr['success']:
                    return
                pos.cash += sr['proceeds']
                pos.to_cash()
            b = ex.buy(self.dm, code, exec_date, pos.cash)
            if b['success']:
                pos.set_stock(code, b['shares'], b['price'], exec_date)
                pos.cash = b['cash_left']


def perf_of(engine):
    pa = PerformanceAnalyzer(engine.cfg)
    class B: pass
    daily = getattr(engine, 'daily_positions', None) or engine.pos.daily
    b = B(); b.daily_positions = daily; b.trades = engine.trades; b.pos = engine.pos
    r = pa.analyze(b)
    return r


if __name__ == '__main__':
    from backtest_engine import BacktestEngine
    print('=== 基准（511880停泊一天）===')
    base = BacktestEngine().run()
    br = perf_of(base)
    print('=== 无缝切换 ===')
    sea = SeamlessEngine().run()
    sr = perf_of(sea)
    keys = ['累计收益率', '年化收益率', '最大回撤', '夏普比率', '卡玛比率',
            '胜率', '盈亏比', '交易次数', '511880持仓比例', '股票型ETF持仓比例']
    print('\n{:<16}{:>12}{:>12}{:>12}'.format('指标', '基准', '无缝', '差异'))
    for k in keys:
        a, b = br.get(k, 0), sr.get(k, 0)
        print('{:<16}{:>12}{:>12}{:>+12}'.format(k, a, b, round(b-a, 2)))
    print('\n基准笔数:', len(base.trades), '| 无缝笔数:', len(sea.trades))
    sw = sum(1 for t in sea.trades if t.get('seamless') and t['result'] == 'OK')
    print('无缝直接换仓次数:', sw)
    print('基准511880买卖笔数:', sum(1 for t in base.trades if '511880' in t['code']))
    print('无缝511880买卖笔数:', sum(1 for t in sea.trades if '511880' in t['code']))
