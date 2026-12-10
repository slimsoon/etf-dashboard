# -*- coding: utf-8 -*-
"""统计每笔买入信号时的20日涨幅(m1)/乖离(m2)，与持仓段实际收益配对，
判断"入场过热过滤"能否规避追高亏损。只读，不修改产物。"""
import os, csv, statistics
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import sys
sys.path.insert(0, os.path.join(ROOT, 'src'))
from common import load_config
from data_manager import DataManager
from indicator_engine import IndicatorEngine

cfg = load_config()
dm = DataManager(cfg)
ie = IndicatorEngine(dm, cfg)
RES = os.path.join(ROOT, 'results')

# 买入信号
buys = []
with open(os.path.join(RES, 'trade_records.csv'), encoding='utf-8-sig') as f:
    for r in csv.DictReader(f):
        if r['action'] == 'BUY_STOCK' and r['result'] == 'OK':
            ind = ie.calc(r['code'], r['signal_date'] if False else r['signal_date'])
            if ind:
                buys.append({'sd': r['signal_date'], 'ed': r['exec_date'],
                             'code': r['code'], 'm1': ind['m1'] * 100,
                             'm2': ind['m2'] * 100})

# 持仓段收益：daily_positions 按 code 连续段
pos = []
with open(os.path.join(RES, 'daily_positions.csv'), encoding='utf-8-sig') as f:
    for r in csv.DictReader(f):
        pos.append({'date': r['date'], 'code': r['code'], 'eq': float(r['equity'])})

# 每笔exec_date对应的持仓段：从exec_date起，到code切换为止
seg_ret = {}
for b in buys:
    ed, code = b['ed'], b['code']
    i = next((k for k, p in enumerate(pos) if p['date'] == ed), None)
    if i is None:
        continue
    j = i
    while j + 1 < len(pos) and pos[j + 1]['code'] == code:
        j += 1
    if j > i and pos[i]['eq']:
        seg_ret[(ed, code)] = (pos[j]['eq'] / pos[i]['eq'] - 1) * 100

print('=' * 84)
print('%-11s %-8s %8s %8s %10s' % ('买入日', '代码', '20日涨%', '离MA20%', '持仓段收益%'))
print('-' * 84)
for b in buys:
    r = seg_ret.get((b['ed'], b['code']))
    if r is None:
        continue
    print('%-11s %-8s %8.1f %8.1f %10.2f' %
          (b['sd'], b['code'], b['m1'], b['m2'], r))

# 过热阈值效果
print('\n' + '=' * 84)
print('入场20日涨幅阈值过滤效果（过滤掉 m1>阈值的买入）')
print('-' * 84)
data = [(b['m1'], seg_ret[(b['ed'], b['code'])])
        for b in buys if (b['ed'], b['code']) in seg_ret]
for th in (20, 25, 30, 35, 40, 50):
    filt = [r for m, r in data if m > th]
    kept = [r for m, r in data if m <= th]
    if filt:
        print('m1>%2d%%: 过滤%2d笔 平均%+.2f%% (合计%+.1f%%) | 保留%2d笔 平均%+.2f%%' %
              (th, len(filt), sum(filt)/len(filt), sum(filt),
               len(kept), sum(kept)/len(kept) if kept else 0))

print('\n入场离MA20乖离(m2)过滤效果')
print('-' * 84)
data2 = [(b['m2'], seg_ret[(b['ed'], b['code'])])
         for b in buys if (b['ed'], b['code']) in seg_ret]
for th in (8, 10, 12, 15, 20):
    filt = [r for m, r in data2 if m > th]
    kept = [r for m, r in data2 if m <= th]
    if filt:
        print('m2>%2d%%: 过滤%2d笔 平均%+.2f%% (合计%+.1f%%) | 保留%2d笔 平均%+.2f%%' %
              (th, len(filt), sum(filt)/len(filt), sum(filt),
               len(kept), sum(kept)/len(kept) if kept else 0))
