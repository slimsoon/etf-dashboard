# -*- coding: utf-8 -*-
"""轮动策略溢价过滤稳健性检验：净值口径(lag1)、回测起点、阈值细扫。
复用 experiment_rotation_premium.replay，通过替换模块级 premium/SNAPS 实现。不改基准。
"""
import bisect
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import experiment_rotation_premium as exp  # noqa: E402

ORIG_SNAPS = exp.SNAPS
ORIG_PREMIUM = exp.premium


def premium_lag1(code, date, px):
    if code not in exp.NAV or not px:
        return None
    ds, vs = exp.NAV[code]
    i = bisect.bisect_left(ds, date) - 1   # T日只用T前已公布净值
    if i < 0:
        return None
    nav = vs[ds[i]]
    return (px / nav - 1) * 100 if nav > 0 else None


def run(thr, start=None, lag1=False):
    exp.SNAPS = ([s for s in ORIG_SNAPS if s['date'] >= start]
                 if start else ORIG_SNAPS)
    exp.premium = premium_lag1 if lag1 else ORIG_PREMIUM
    td = exp.precompute_trend(exp.SNAPS)
    r = exp.replay(thr, td)
    exp.SNAPS, exp.premium = ORIG_SNAPS, ORIG_PREMIUM
    return r


def main():
    scenarios = [
        ('全样本 same净值', None, False),
        ('全样本 lag1净值', None, True),
        ('起点2025-07 same', '2025-07-01', False),
        ('起点2026-01 same', '2026-01-01', False),
    ]
    print('=' * 108)
    print('%-22s %10s %9s %9s %8s %8s %8s' %
          ('场景', '方案', '累计%', '回撤%', '轮次', '胜率%', '剔除'))
    print('-' * 108)
    for label, start, lag1 in scenarios:
        b = run(None, start, lag1)
        print('%-22s %10s %9.1f %9.1f %8d %8.1f %8d' %
              (label, '基准', b['cumulative'], b['maxDrawdown'],
               b['rounds'], b['winRate'], 0))
        for thr in (3, 5, 10):
            r = run(thr, start, lag1)
            print('%-22s %10s %9.1f %9.1f %8d %8.1f %8d  Δ%+.1f' %
                  (label, f'溢>{thr}%', r['cumulative'], r['maxDrawdown'],
                   r['rounds'], r['winRate'], len(r['blocked']),
                   r['cumulative'] - b['cumulative']))
        print('-' * 108)
    print('\n[5%邻域细扫 - 全样本same]')
    for thr in (4, 4.5, 5, 5.5, 6):
        r = run(thr)
        print('  溢>%4.1f%%: 累计%7.1f 回撤%6.1f 轮次%3d 剔除%2d' %
              (thr, r['cumulative'], r['maxDrawdown'], r['rounds'], len(r['blocked'])))


if __name__ == '__main__':
    main()
