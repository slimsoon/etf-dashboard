# -*- coding: utf-8 -*-
"""诊断：逐日跟踪持仓段的 peak_close/浮盈/回撤/触发原因，
搞清楚159529为何扛81天、以及利润保护闸是否有用武之地。纯读不写。"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from backtest_engine import BacktestEngine
from signal_engine import SignalEngine
from compare_drawdown import check_exits_variant

BacktestEngine._write_csv = lambda self: None


class DiagSignal(SignalEngine):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.peak_mode = 'close'
        self.dd = cfg['exit']['trailing_take_profit']['drawdown']
        self.trigger_gain = cfg['exit']['trailing_take_profit']['trigger_gain']
        self.log = []

    def check_exits(self, code, date, dm, ie, position, rank_map):
        ind = ie.calc(code, date)
        if not ind:
            return check_exits_variant(self, code, date, dm, ie, position, rank_map)
        p = ind['price']
        buy = position.buy_price
        peak_before = position.peak_close or buy
        peak_after = max(peak_before, p)
        rec = dict(date=date, code=code, p=p, buy=buy,
                   ret=(p/buy-1)*100, peak_gain=(peak_after/buy-1)*100,
                   from_peak=(p/peak_after-1)*100)
        trig, why = check_exits_variant(self, code, date, dm, ie, position, rank_map)
        rec['trig'] = trig
        rec['why'] = '|'.join(why)
        self.log.append(rec)
        return trig, why


def main():
    cfg = load_config()
    bt = BacktestEngine(cfg)
    se = DiagSignal(cfg)
    bt.se = se
    bt.run()

    # 按 code 切成连续持仓段
    segs = []
    cur = None
    for r in se.log:
        if cur is None or r['code'] != cur['code']:
            cur = dict(code=r['code'], rows=[])
            segs.append(cur)
        cur['rows'].append(r)

    print('=' * 110)
    print('所有持仓段：最长浮盈 / 末日浮盈 / 触发原因（找利润回吐型）')
    print('-' * 110)
    for s in segs:
        rows = s['rows']
        max_pg = max(r['peak_gain'] for r in rows)
        last = rows[-1]
        print('  %-8s %s~%s 天数%2d 峰浮盈%+7.1f%% 末浮盈%+7.1f%% 末回撤%+6.1f%% [%s]' %
              (s['code'], rows[0]['date'], last['date'], len(rows),
               max_pg, last['ret'], last['from_peak'], last['why']))

    print('\n=== 浮盈曾≥12%但靠趋势/固定止损离场(非移动止盈)的段=利润闸目标 ===')
    cnt = 0
    for s in segs:
        rows = s['rows']
        max_pg = max(r['peak_gain'] for r in rows)
        last = rows[-1]
        if max_pg >= 12 and '风控7' not in last['why']:
            cnt += 1
            print('  %s %s~%s 峰浮盈%+.1f%% 末浮盈%+.1f%% [%s]' %
                  (s['code'], rows[0]['date'], last['date'], max_pg, last['ret'], last['why']))
    print('  共 %d 段' % cnt)

    print('\n=== 最大浮盈段逐日(159529) ===')
    worst = max(segs, key=lambda s: max(r['peak_gain'] for r in s['rows']))
    print('  段 %s %s~%s 共%d日' % (worst['code'], worst['rows'][0]['date'],
                                    worst['rows'][-1]['date'], len(worst['rows'])))
    rows = worst['rows']
    for i, r in enumerate(rows):
        if i % 5 == 0 or i == len(rows)-1:
            print('    %s 价%.4f 浮盈%+7.1f%% 峰浮盈%+7.1f%% 距峰%+6.1f%% [%s]' %
                  (r['date'], r['p'], r['ret'], r['peak_gain'], r['from_peak'], r['why']))
    print('=' * 110)


if __name__ == '__main__':
    main()
