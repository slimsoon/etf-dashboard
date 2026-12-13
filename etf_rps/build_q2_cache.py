#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用看板同窗口同数据源生成「基准+拦截+连续2日跌出前3换可下单第一」replay缓存。
先验证 rank_exit_need=0 复刻现役与 replay_cache.json 0差异, 再生成 replay_q2_cache.json。
"""
import os, json, sys
BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
sys.path.insert(0, BASE)
import engine_v2 as ev

RUN10 = 15.0
Q2_PATH = os.path.join(DATA, 'replay_q2_cache.json')


def main():
    # 与 engine_v2.main() 完全相同的数据加载
    kl = json.load(open(ev.LONG_CACHE, encoding='utf-8'))
    codes = json.load(open(ev.CODES_JSON, encoding='utf-8'))
    # 关键: 现有 replay_cache.json 是用 names=code(名称未接入)生成的, T+0判断按code。
    # 用同样的方式才能逐点复刻出 426.1%, 保证 q2 与看板基准版可比(分叉仅来自排名卖出)。
    names = {c: c for c in codes}
    snaps = ev.load_snapshots()
    trend = ev.precompute_trend(snaps)

    # [1] 验证默认参数复刻现役
    base = ev.build_replay(snaps, names, codes, trend_data=trend, run10_limit=RUN10,
                           save=False)
    cur = json.load(open(ev.REPLAY_CACHE, encoding='utf-8'))
    d_eq = sum(1 for a, b in zip(base['curve'], cur['curve'])
               if a['eq'] != b['eq'] or a['pos'] != b['pos'])
    print(f'[verify] 现役复刻 vs replay_cache: 逐日不一致 {d_eq} 处 | '
          f'复刻{base["cumulative"]}%/{base["maxDrawdown"]}% '
          f'缓存{cur["cumulative"]}%/{cur["maxDrawdown"]}%', flush=True)
    if d_eq or base['cumulative'] != cur['cumulative']:
        print('[ABORT] 现役复刻不一致, 停止生成', flush=True)
        return

    # [2] 生成连续2日版 (基准 gap=0 + run10 + 排名连续2日跌出前3)
    q2 = ev.build_replay(snaps, names, codes, trend_data=trend, run10_limit=RUN10,
                         rank_exit_need=2, save=False)
    # 名称回填(仅展示字段, 不改 t0 判断/交易路径): 与 build_rps._fix_names 同口径
    realnames = {r['code']: r.get('tencent', r['code']) for r in
                 json.load(open(os.path.join(DATA, 'etf_names_verified.json'), encoding='utf-8'))['rows']}
    for key in ('trades', 'rankExits', 'premiumFiltered', 'run10Blocked', 'skippedGaps'):
        for x in q2.get(key) or []:
            if isinstance(x, dict) and x.get('code') and x.get('name') == x.get('code'):
                x['name'] = realnames.get(x['code'], x['code'])
    if isinstance(q2.get('holding'), dict) and q2['holding']:
        h = q2['holding']
        if h.get('name') == h.get('code'):
            h['name'] = realnames.get(h.get('code'), h.get('code'))
    # 补等权曲线(与现役/高开版同结构, 前端指数对比用)
    eqw = json.load(open(ev.EQWEIGHT_CACHE, encoding='utf-8'))
    q2['eqWeight'] = eqw['curve']
    json.dump(q2, open(Q2_PATH, 'w', encoding='utf-8'), ensure_ascii=False)
    print(f'[q2] 累计{q2["cumulative"]}% 回撤{q2["maxDrawdown"]}% | '
          f'轮次{q2["rounds"]} 排名卖出{q2["rankExitCount"]}次 | '
          f'曲线{len(q2["curve"])}点 {q2["curve"][0]["date"]}~{q2["curve"][-1]["date"]}', flush=True)
    print(f'[done] {Q2_PATH} ({os.path.getsize(Q2_PATH)//1024} KB)', flush=True)


if __name__ == '__main__':
    main()
