#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""复核「基准+拦截+连续2日跌出前3换可下单第一」缓存（只读，不写数据）。

2026-12-14 起，q2 缓存已并入 engine_v2.py 的 main()：
与基准版/高开版用**同一份 names / snaps / trend_data** 一次生成，CI 7 步流水线的
第 1 步（engine_v2）与本地「一键更新.bat」都会自动产出 replay_q2_cache.json，
不再需要单独运行本脚本来生成缓存。

本脚本保留为独立复核工具：验证引擎生成的 q2 缓存
  1) lastDate 与基准版一致（未落后）
  2) rankExitNeed=2，差异仅来自排名卖出（曲线在首个排名卖出日之前与基准版重合）
  3) 关键字段完整（rankExits / eqWeight / holding）
不修改任何文件。若要重算缓存，直接跑 engine_v2.py。
"""
import os, json, sys
BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
sys.path.insert(0, BASE)


def main():
    q2 = json.load(open(os.path.join(DATA, 'replay_q2_cache.json'), encoding='utf-8'))
    base = json.load(open(os.path.join(DATA, 'replay_cache.json'), encoding='utf-8'))
    ok = True
    # [1] 日期一致
    same_date = q2['lastDate'] == base['lastDate']
    print(f'[1] 日期: q2={q2["lastDate"]} 基准={base["lastDate"]} '
          f'{"OK" if same_date else "不一致(缓存落后)"}')
    ok &= same_date
    # [2] rankExitNeed=2 且有排名卖出记录
    need_ok = q2.get('rankExitNeed') == 2 and len(q2.get('rankExits') or []) > 0
    print(f'[2] 规则: rankExitNeed={q2.get("rankExitNeed")} '
          f'排名卖出{len(q2.get("rankExits") or [])}次 {"OK" if need_ok else "异常"}')
    ok &= need_ok
    # [3] 首个排名卖出日之前, q2 曲线与基准逐点重合(差异仅来自排名卖出)
    qcurve = {p['date']: p['eq'] for p in q2['curve']}
    bcurve = {p['date']: p['eq'] for p in base['curve']}
    exits = sorted(x['date'] for x in (q2.get('rankExits') or []))
    first_exit = exits[0] if exits else None
    if first_exit:
        before = [d for d in qcurve if d < first_exit and d in bcurve]
        drift = sum(1 for d in before if qcurve[d] != bcurve[d])
        print(f'[3] 首个排名卖出日 {first_exit} 之前对齐 {len(before)} 日, '
              f'与基准不一致 {drift} 处 {"OK" if drift == 0 else "警告"}')
        ok &= (drift == 0)
    else:
        print('[3] 无排名卖出记录, 跳过对齐复核')
    # [4] eqWeight 完整
    eq_ok = len(q2.get('eqWeight') or []) >= len(q2['curve']) - 1
    print(f'[4] 等权曲线: {len(q2.get("eqWeight") or [])}点 '
          f'{"OK" if eq_ok else "异常"}')
    ok &= eq_ok
    # [5] 当前持仓/待买
    h = q2.get('holding') or {}
    print(f'[5] 当前持仓: {h.get("code")} {h.get("name")} '
          f'买入{h.get("buy")}@{h.get("buy_px")} 信号日{h.get("sigDate")}')
    print(f'\n[复核] {"全部通过" if ok else "存在异常, 请检查"} | '
          f'q2 累计{q2["cumulative"]}% 回撤{q2["maxDrawdown"]}% | '
          f'要重算缓存请运行 engine_v2.py')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
