# -*- coding: utf-8 -*-
"""隔离实验：控制回撤的候选方案对比。不修改源文件、不覆盖 results/。
基准=S1已落地(收盘峰/5%触发/回撤6%/止损-8%/连续2日)。
候选：
  A 连续确认 2→1(趋势条件更快触发)
  B 大盘闸门: 等权基准收盘<MA20 时不开新仓(仍允许持仓按原规则退出)
  C 移动止盈回撤 6%→4%
  D 移动止盈回撤 6%→5%
  E 入场确认: 需连续2日截面评分第一才买(而非当日第一)
  F 组合 B+C
"""
import os, sys, copy, json
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from backtest_engine import BacktestEngine
from performance_analyzer import PerformanceAnalyzer
from signal_engine import SignalEngine
from compare_drawdown import check_exits_variant, VariantSignal

BacktestEngine._write_csv = lambda self: None

# 等权基准曲线
EQW = {}
_eqp = os.path.join(os.path.dirname(ROOT), 'etf_rps', 'data', 'eqweight_cache.json')
if os.path.exists(_eqp):
    _d = json.load(open(_eqp, encoding='utf-8'))
    if isinstance(_d, list):
        EQW = {x['d']: x['eq'] for x in _d if isinstance(x, dict) and 'd' in x}
    elif isinstance(_d, dict):
        for k in ('curve', 'equity', 'data'):
            if isinstance(_d.get(k), list):
                EQW = {x.get('d') or x.get('date'): x.get('eq') for x in _d[k]}
                break


def eqw_below_ma20(date, dm):
    """等权基准当日收盘是否<其20日均线。用dm日历偏移取历史eq。"""
    ds = sorted(EQW)
    if date not in EQW:
        return None
    i = ds.index(date)
    if i < 20:
        return None
    cur = EQW[date]
    ma20 = sum(EQW[d] for d in ds[i-19:i+1]) / 20
    return cur < ma20


class CtrlSignal(SignalEngine):
    def __init__(self, cfg, dd=0.06, consec=None, market_gate=False, entry2=False):
        super().__init__(cfg)
        self.peak_mode = 'close'   # 基准口径: 最高收盘价
        self.dd = dd
        self.trigger_gain = 0.05   # 5%浮盈门槛
        self.consec = consec
        self.market_gate = market_gate
        self.entry2 = entry2
        self.dm_ref = None
        self._prev_top = None

    def check_exits(self, code, date, dm, ie, position, rank_map):
        c2 = copy.copy(self.ex)
        if self.consec is not None:
            c2 = dict(c2); c2['consecutive_days'] = self.consec
        old = self.ex
        self.ex = c2
        try:
            trig, why = check_exits_variant(self, code, date, dm, ie, position, rank_map)
        finally:
            self.ex = old
        return trig, why

    def find_entry(self, rank, ie, date):
        code, ind = super().find_entry(rank, ie, date)
        if code is None:
            return None, None
        # 大盘闸门
        if self.market_gate and self.dm_ref is not None:
            if eqw_below_ma20(date, self.dm_ref):
                return None, None
        # 入场确认: 需连续2日评分第一
        if self.entry2:
            if self._prev_top == code:
                self._prev_top = code
                return code, ind
            self._prev_top = code
            return None, None
        return code, ind


def run(name, dd=0.06, consec=None, gate=False, entry2=False, gap=0):
    cfg = load_config()
    bt = BacktestEngine(cfg, gap_limit=gap)
    se = CtrlSignal(cfg, dd=dd, consec=consec, market_gate=gate, entry2=entry2)
    se.dm_ref = bt.dm
    bt.se = se
    bt.run()
    p = PerformanceAnalyzer(cfg).analyze(bt)
    eq = [x['equity'] for x in bt.daily_positions]
    # 分季度
    byq = {}
    for x in bt.daily_positions:
        q = f"{x['date'][:4]}Q{(int(x['date'][5:7])-1)//3+1}"
        byq.setdefault(q, []).append(x['equity'])
    qrets = {q: (v[-1]/v[0]-1)*100 for q, v in byq.items()}
    return {'name': name, 'cum': p['累计收益率'], 'mdd': p['最大回撤'],
            'sharpe': p['夏普比率'], 'calmar': p['卡玛比率'],
            'trades': p['交易次数'], 'win': p['胜率'],
            'q': qrets, 'badq': sum(1 for v in qrets.values() if v < 0)}


def main():
    print('eqw cache:', len(EQW), 'dates')
    cases = [
        ('S0 基准(S1已落地)', dict()),
        ('A 连续确认1日', dict(consec=1)),
        ('B 大盘闸门(等权<MA20不买)', dict(gate=True)),
        ('C 移动止盈4%', dict(dd=0.04)),
        ('D 移动止盈5%', dict(dd=0.05)),
        ('E 入场连续2日评分第一', dict(entry2=True)),
        ('F 大盘闸门+止盈4%', dict(gate=True, dd=0.04)),
    ]
    print('=' * 104)
    print('%-30s %9s %9s %8s %8s %7s %7s %8s' %
          ('方案', '累计%', '回撤%', '夏普', '卡玛', '交易', '胜率%', '负季度'))
    print('-' * 104)
    rows = []
    for name, kw in cases:
        r = run(name, **kw)
        rows.append(r)
        print('%-30s %9.2f %9.2f %8.3f %8.3f %7d %7.1f %8d' %
              (name, r['cum'], r['mdd'], r['sharpe'], r['calmar'],
               r['trades'], r['win'], r['badq']))
    print('=' * 104)
    base = rows[0]
    print('\n[相对基准]')
    for r in rows[1:]:
        print('%-30s 累计%+.2f 回撤%+.2f 夏普%+.3f 交易%+d' %
              (r['name'], r['cum']-base['cum'], r['mdd']-base['mdd'],
               r['sharpe']-base['sharpe'], r['trades']-base['trades']))


if __name__ == '__main__':
    main()
