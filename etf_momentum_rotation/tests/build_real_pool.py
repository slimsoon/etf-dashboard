#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""隔离数据: 从通达信 .day 构建"当年真实可交易ETF池"全历史K线。
- 池 = 所有ETF代码段(剔除511货币)中 2015-2026 期间交易过的品种(含后来被现役精选池剔除的)。
- 动态池由回测快照逐日按"当天有数据"自动处理, 无需手工指定每年名单。
- 输出 results_hist/kline_real_pool.json, 不动现役文件。
"""
import os, struct, json, time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(BASE)
TDX = 'D:/soft/zd_gfzq_new/vipdoc'
OUT = os.path.join(BASE, 'results_hist', 'kline_real_pool.json')
START, END = '2015-01-01', '2026-12-31'
SEGS = {'510', '512', '513', '515', '516', '517', '518', '520',
        '560', '561', '562', '563', '581', '588', '589', '158', '159'}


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
    return out, len(jumps)


def read_day(mkt, code):
    path = os.path.join(TDX, mkt, 'lday', f'{mkt}{code}.day')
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
    data, njump = {}, 0
    for mkt in ('sh', 'sz'):
        d = os.path.join(TDX, mkt, 'lday')
        for fn in os.listdir(d):
            if not fn.endswith('.day'):
                continue
            c = fn[2:-4]
            if c[:3] not in SEGS:
                continue
            if (mkt == 'sh') != (c[0] == '5'):
                continue
            rows = read_day(mkt, c)
            if len(rows) < 120:
                continue
            fixed, n = fix_split(rows)
            data[c] = fixed
            njump += n
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(data, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False)
    all_d = [b['d'] for v in data.values() for b in v]
    print(f'[done] {OUT}')
    print(f'  真实池 {len(data)} 只, 日期 {min(all_d)} ~ {max(all_d)}, fix_split {njump} 处, 耗时 {time.time()-t0:.1f}s')
    # 各年在交易只数(首<=年末 且 末>=年初)
    for y in range(2015, 2027):
        n = sum(1 for v in data.values() if v[0]['d'] <= f'{y}-12-31' and v[-1]['d'] >= f'{y}-01-01')
        print(f'  {y}: {n} 只')


if __name__ == '__main__':
    main()
