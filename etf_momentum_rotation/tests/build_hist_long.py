#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""隔离数据: 从本地通达信 .day 构建 2015-2024 全量历史K线(动态池+fix_split)。
输出 results_hist/kline_tdx_2015_2024.json, 不动任何现役文件, 也不覆盖 2022-2024 版。"""
import os, struct, json, time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # etf_momentum_rotation
ROOT = os.path.dirname(BASE)
TDX = 'D:/soft/zd_gfzq_new/vipdoc'
CODES = json.load(open(os.path.join(ROOT, 'etf_rps', 'data', 'codes.json'), encoding='utf-8'))
OUT = os.environ.get('HIST_OUT', os.path.join(BASE, 'results_hist', 'kline_tdx_2015_2024.json'))
START = os.environ.get('HIST_START', '2015-01-01')
END = os.environ.get('HIST_END', '2024-12-31')


def fix_split(rows):
    jumps = []
    for i in range(1, len(rows)):
        p, c = rows[i - 1]['c'], rows[i]['c']
        if p > 0 and c > 0 and (c / p < 0.8 or c / p > 1.25):
            jumps.append((i, c / p))
    out = [dict(x) for x in rows]
    for i, f in jumps:
        for j in range(i):
            for k in ('o', 'c', 'h', 'l'):
                out[j][k] = round(out[j][k] * f, 6)
    return out, jumps


def market(code):
    return 'sh' if code[0] in '569' else 'sz'


def read_day(code):
    mk = market(code)
    path = os.path.join(TDX, mk, 'lday', f'{mk}{code}.day')
    if not os.path.exists(path):
        return []
    buf = open(path, 'rb').read()
    out = []
    for i in range(len(buf) // 32):
        d, o, h, l, c, amt, v, r = struct.unpack('<IiiiifII', buf[i * 32:(i + 1) * 32])
        day = f'{d // 10000:04d}-{d // 100 % 100:02d}-{d % 100:02d}'
        if not (START <= day <= END):
            continue
        out.append({'d': day, 'o': o / 1000, 'c': c / 1000,
                    'h': h / 1000, 'l': l / 1000, 'v': float(v)})
    return out


def main():
    t0 = time.time()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    data = {}
    jumps_by_code = {}
    for code in CODES:
        rows = read_day(code)
        if rows:
            fixed, jumps = fix_split(rows)
            data[code] = fixed
            if jumps:
                jumps_by_code[code] = len(jumps)
    json.dump(data, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False)
    all_d = [b['d'] for v in data.values() for b in v]
    print(f'[done] {OUT}')
    print(f'  有数据 {len(data)}/{len(CODES)} 只, >=120根 {sum(1 for v in data.values() if len(v)>=120)} 只')
    print(f'  日期 {min(all_d)} ~ {max(all_d)}, fix_split跳变 {sum(jumps_by_code.values())} 处 '
          f'({len(jumps_by_code)}只), 耗时 {time.time()-t0:.1f}s')
    # 与现役 kline_long 重叠日对齐抽查
    try:
        ref = json.load(open(os.path.join(ROOT, 'etf_rps', 'data', 'kline_long.json'), encoding='utf-8'))
        import bisect
        checked = err = 0
        for code in ('510300', '159915', '512100'):
            if code not in ref or code not in data:
                continue
            rb = {x['d']: x['c'] for x in ref[code]}
            for row in data[code]:
                if row['d'] in rb:
                    checked += 1
                    if abs(row['c'] - rb[row['d']]) > 0.002:
                        err += 1
        print(f'  对齐抽查 {checked} 日, 收盘价偏差>0.002 的 {err} 日')
    except Exception as e:
        print('  对齐抽查跳过:', e)


if __name__ == '__main__':
    main()
