# -*- coding: utf-8 -*-
"""隔离实验：利润保护闸(曾浮盈≥X%但当前盈利<Y%离场)能否压低最大回撤。

动机: 最大回撤-32.73%来自2025年初159529"浮盈+26%→-15%、扛81天"的温水阴跌,
移动止盈(单日从峰值回撤6%)卡不住慢慢阴跌。利润保护闸看的是"利润回吐总量",
与单日回撤是两个维度。

基准=当前已落地S1(收盘峰/5%触发/回撤6%/固定止损-8%/连续2日)。
纯隔离: 不写 results/, 不改 config.yaml, 不改看板。
"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from backtest_engine import BacktestEngine
from performance_analyzer import PerformanceAnalyzer
from signal_engine import SignalEngine
from compare_drawdown import check_exits_variant

BacktestEngine._write_csv = lambda self: None


class GuardSignal(SignalEngine):
    """在基准退出逻辑上叠加利润保护闸: 曾浮盈≥trigger且当前盈利<floor即离场。
    disable_tt=True 时关掉移动止盈,单看利润闸的独立效果。"""

    def __init__(self, cfg, guard_trigger=None, guard_floor=None, disable_tt=False):
        super().__init__(cfg)
        self.peak_mode = 'close'   # 基准口径
        tt = cfg['exit']['trailing_take_profit']
        self.dd = tt['drawdown']            # 当前已落地6%
        self.trigger_gain = tt['trigger_gain']  # 5%
        self.guard_trigger = guard_trigger
        self.guard_floor = guard_floor
        self.disable_tt = disable_tt
        self.guard_fires = 0

    def check_exits(self, code, date, dm, ie, position, rank_map):
        # 先跑基准退出逻辑(同时会更新 position.peak_close)
        trig, why = check_exits_variant(self, code, date, dm, ie, position, rank_map)
        if self.disable_tt:
            # 移除移动止盈触发(仅用于对照:利润闸单独作用)
            why = [w for w in why if not w.startswith('风控7')]
            trig = len(why) > 0
        if self.guard_trigger is not None:
            ind = ie.calc(code, date)
            if ind:
                p = ind['price']
                buy_px = position.buy_price
                peak = max(position.peak_close or buy_px, p)
                peak_gain = peak / buy_px - 1      # 曾浮盈(按最高收盘)
                cur_gain = p / buy_px - 1          # 当前盈利
                if peak_gain >= self.guard_trigger and cur_gain < self.guard_floor:
                    if not any(w.startswith('风控8') for w in why):
                        self.guard_fires += 1
                    why.append('风控8:利润保护闸')
                    trig = True
        return trig, why


def run(cfg, name, gt=None, gf=None, disable_tt=False):
    bt = BacktestEngine(cfg)
    se = GuardSignal(cfg, gt, gf, disable_tt)
    bt.se = se
    bt.run()
    p = PerformanceAnalyzer(cfg).analyze(bt)
    eq = [x['equity'] for x in bt.daily_positions]
    byq = {}
    for x in bt.daily_positions:
        q = f"{x['date'][:4]}Q{(int(x['date'][5:7])-1)//3+1}"
        byq.setdefault(q, []).append(x['equity'])
    qr = {q: (v[-1]/v[0]-1)*100 for q, v in byq.items()}
    g8 = sum(1 for t in bt.trades if t['action'] == 'SELL_STOCK'
             and t['result'] == 'OK' and '风控8' in t.get('detail', ''))
    return {
        'name': name, 'cum': p['累计收益率'], 'mdd': p['最大回撤'],
        'sharpe': p['夏普比率'], 'calmar': p['卡玛比率'],
        'trades': p['交易次数'], 'win': p['胜率'],
        'badq': sum(1 for v in qr.values() if v < 0),
        'r20': (eq[-1]/eq[-21]-1)*100, 'r60': (eq[-1]/eq[-61]-1)*100,
        'q': qr, 'g8': g8, 'bt': bt,
    }


def main():
    cfg = load_config()
    # (名称, 曾浮盈门槛, 当前盈利下限, 是否关掉移动止盈)
    cases = [
        ('G0 基准(移动止盈6%无闸)',        None, None, False),
        ('G1 基准+闸(≥15%,<3%)',          0.15, 0.03, False),
        ('G2 基准+闸(≥20%,<3%)',          0.20, 0.03, False),
        ('G3 基准+闸(≥12%,<3%)',          0.12, 0.03, False),
        ('G4 基准+闸(≥15%,<5%)',          0.15, 0.05, False),
        ('G5 基准+闸(≥15%,<0%)',          0.15, 0.00, False),
        ('G6 基准+闸(≥10%,<2%)',          0.10, 0.02, False),
        ('G7 基准+闸(≥8%,<5%)',           0.08, 0.05, False),
        ('G8 基准+闸(≥10%,<5%)',          0.10, 0.05, False),
        ('G9 基准+闸(≥8%,<0%)',           0.08, 0.00, False),
        ('H1 关移动止盈+闸(≥15%,<3%)',    0.15, 0.03, True),
        ('H2 关移动止盈+闸(≥12%,<5%)',    0.12, 0.05, True),
        ('H3 关移动止盈+闸(≥20%,<0%)',    0.20, 0.00, True),
    ]
    res = [run(cfg, n, gt, gf, dt) for n, gt, gf, dt in cases]
    print('=' * 116)
    print('%-30s %9s %9s %8s %8s %6s %7s %6s %6s %9s %9s %6s' %
          ('方案', '累计%', '回撤%', '夏普', '卡玛', '交易', '胜率%', '负季', '闸触发', '近20日%', '近60日%', ''))
    print('-' * 116)
    for r in res:
        print('%-30s %9.2f %9.2f %8.3f %8.3f %6d %7.1f %6d %6d %9.2f %9.2f' %
              (r['name'], r['cum'], r['mdd'], r['sharpe'], r['calmar'],
               r['trades'], r['win'], r['badq'], r['g8'], r['r20'], r['r60']))
    print('\n分季度收益 %')
    print('%-9s' % '季度' + ''.join(f"{r['name'][1:4]:>11}" for r in res))
    print('-' * 116)
    qs = sorted({q for r in res for q in r['q']})
    for q in qs:
        print('%-9s' % q + ''.join(f"{r['q'].get(q,0):11.2f}" for r in res))
    print('\n[相对基准]')
    b = res[0]
    for r in res[1:]:
        print('%-30s 累计%+.2f 回撤%+.2f 夏普%+.3f 近60日%+.2f 闸触发%d' %
              (r['name'], r['cum']-b['cum'], r['mdd']-b['mdd'],
               r['sharpe']-b['sharpe'], r['r60']-b['r60'], r['g8']))
    print('=' * 116)


if __name__ == '__main__':
    main()
