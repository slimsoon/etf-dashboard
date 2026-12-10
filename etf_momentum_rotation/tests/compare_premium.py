# -*- coding: utf-8 -*-
"""隔离试算：用历史单位净值计算场内溢价率，在动量轮动V1.1开仓处过滤高溢价ETF。
不修改 config.yaml / src / results/，不覆盖基准产物。

口径:
  溢价率 = T日收盘价 / T日单位净值 - 1
  nav_date='same' : 用T日净值（近似盘中IOPV，净值当日盘后公布）
  nav_date='lag1' : 用T日可见的最新净值（T-1，严格无未来函数）
  净值缺失 -> 不过滤（避免数据缺口误杀）

过滤模式:
  skip_next  : 高溢价候选剔除后继续按评分找下一个合格ETF
  stay_cash  : 最优候选高溢价则当日空仓，不换仓

基准:
  S1（回撤6%，gap_limit=0）与 S1+高开1%过滤（gap_limit=1.0，百分数口径）各跑一组。
"""
import bisect
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config                     # noqa: E402
from backtest_engine import BacktestEngine         # noqa: E402
from performance_analyzer import PerformanceAnalyzer  # noqa: E402
from signal_engine import SignalEngine             # noqa: E402

BacktestEngine._write_csv = lambda self: None

NAV_PATH = os.path.join(os.path.dirname(ROOT), 'etf_rps', 'data', 'nav_all.json')
NAV = json.load(open(NAV_PATH, encoding='utf-8'))
NAV_SORTED = {c: (sorted(v.keys()), v) for c, v in NAV.items()}


class PremiumSignal(SignalEngine):
    def __init__(self, cfg, thr=None, mode='skip_next', nav_date='same'):
        super().__init__(cfg)
        self.thr = thr
        self.mode = mode
        self.nav_date = nav_date
        self.blocked = []

    def premium(self, code, date, dm):
        if code not in NAV_SORTED:
            return None
        dates, vals = NAV_SORTED[code]
        if not dates:
            return None
        if self.nav_date == 'same':
            i = bisect.bisect_right(dates, date) - 1
        else:  # lag1: 严格只用当日之前已公布的净值
            i = bisect.bisect_left(dates, date) - 1
        if i < 0:
            return None
        nav = vals[dates[i]]
        bar = dm.bar(code, date)
        if not bar or not bar.get('c') or nav <= 0:
            return None
        return (bar['c'] / nav - 1) * 100

    def find_entry(self, rank_map, ie, date):
        ordered = sorted(rank_map.items(),
                         key=lambda kv: (-kv[1]['score'], -kv[1]['m1'], kv[0]))
        for code, ind in ordered:
            if not ie.passes_absolute(ind, code, date):
                continue
            if self.thr is not None:
                prem = self.premium(code, date, ie.dm)
                if prem is not None and prem > self.thr:
                    self.blocked.append({'date': date, 'code': code,
                                         'premium': round(prem, 2)})
                    if self.mode == 'stay_cash':
                        return None, None
                    continue
            return code, ind
        return None, None


def run(thr=None, gap=0, mode='skip_next', nav_date='same'):
    cfg = load_config()
    bt = BacktestEngine(cfg, gap_limit=gap)
    se = PremiumSignal(cfg, thr=thr, mode=mode, nav_date=nav_date)
    bt.se = se
    bt.run()
    p = PerformanceAnalyzer(cfg).analyze(bt)
    eq = [x['equity'] for x in bt.daily_positions]
    byq = {}
    for x in bt.daily_positions:
        q = f"{x['date'][:4]}Q{(int(x['date'][5:7])-1)//3+1}"
        byq.setdefault(q, []).append(x['equity'])
    qr = {q: (v[-1] / v[0] - 1) * 100 for q, v in byq.items()}
    buys = [t for t in bt.trades if t['action'] == 'BUY_STOCK' and t['result'] == 'OK']
    return {
        'cum': p['累计收益率'], 'mdd': p['最大回撤'], 'sharpe': p['夏普比率'],
        'calmar': p['卡玛比率'], 'trades': p['交易次数'], 'win': p['胜率'],
        'badq': sum(1 for v in qr.values() if v < 0),
        'r20': (eq[-1] / eq[-21] - 1) * 100, 'r60': (eq[-1] / eq[-61] - 1) * 100,
        'q': qr, 'blocked': se.blocked,
        'buy_codes': [t['code'] for t in buys],
    }


def main():
    cases = [
        ('基准 S1', None, 0, 'skip_next', 'same'),
        ('溢>2% 剔除', 2, 0, 'skip_next', 'same'),
        ('溢>3% 剔除', 3, 0, 'skip_next', 'same'),
        ('溢>5% 剔除', 5, 0, 'skip_next', 'same'),
        ('溢>10% 剔除', 10, 0, 'skip_next', 'same'),
        ('溢>3% 空仓', 3, 0, 'stay_cash', 'same'),
        ('溢>5% 空仓', 5, 0, 'stay_cash', 'same'),
        ('基准 S1+高开1%', None, 1.0, 'skip_next', 'same'),
        ('高开1%+溢>3%剔除', 3, 1.0, 'skip_next', 'same'),
        ('高开1%+溢>5%剔除', 5, 1.0, 'skip_next', 'same'),
        ('溢>3% 剔除(净值lag1)', 3, 0, 'skip_next', 'lag1'),
        ('溢>5% 剔除(净值lag1)', 5, 0, 'skip_next', 'lag1'),
    ]
    rows = []
    print('=' * 116)
    print('%-26s %9s %9s %8s %8s %7s %8s %8s %9s %9s' %
          ('方案', '累计%', '回撤%', '夏普', '卡玛', '交易', '胜率%', '负季度', '近20日%', '近60日%'))
    print('-' * 116)
    for name, thr, gap, mode, nd in cases:
        r = run(thr, gap, mode, nd)
        rows.append((name, r))
        print('%-26s %9.2f %9.2f %8.3f %8.3f %7d %8.1f %8d %9.2f %9.2f' %
              (name, r['cum'], r['mdd'], r['sharpe'], r['calmar'],
               r['trades'], r['win'], r['badq'], r['r20'], r['r60']), flush=True)
    print('=' * 116)
    base = rows[0][1]
    print('\n[相对基准S1]')
    for name, r in rows[1:]:
        print('%-26s 累计%+.2f 回撤%+.2f 夏普%+.3f 交易%+d 拦截%d次' %
              (name, r['cum'] - base['cum'], r['mdd'] - base['mdd'],
               r['sharpe'] - base['sharpe'], r['trades'] - base['trades'],
               len(r['blocked'])))
    print('\n[被过滤的买入事件(按代码统计)]')
    for name, r in rows[1:]:
        stat = {}
        for b in r['blocked']:
            stat.setdefault(b['code'], []).append(b)
        top = sorted(stat.items(), key=lambda kv: -len(kv[1]))[:8]
        txt = ' '.join(f"{c}×{len(v)}(最高{max(x['premium'] for x in v):.0f}%)"
                       for c, v in top)
        print('%-26s %s' % (name, txt))
    out = os.path.join(ROOT, 'results_premium', 'compare_premium.json')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump({name: r for name, r in rows}, open(out, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print('\n明细已保存:', out)


if __name__ == '__main__':
    main()
