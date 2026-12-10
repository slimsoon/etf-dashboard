# -*- coding: utf-8 -*-
"""隔离数据：从本地通达信 .day 构建 2022-2024 动量轮动回测K线。

实测确认（用 sh510300 与现役 kline_long 逐日对齐）：
- 该券商版价格缩放 = /1000（现役 tdx_reader.py 写的 /100 是 bug，本脚本不用它）
- 成交量字段直接就是现役 kline_long 的 v（多数日完全一致，个别日差100倍为手/股混用）
- 日期格式 YYYYMMDD → YYYY-MM-DD

输出 results_hist/kline_tdx_2022_2024.json，不动现役 kline_long.json / 配置 / 看板。
"""
import os, struct, json, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.dirname(ROOT)
TDX = 'D:/soft/zd_gfzq_new/vipdoc'
CODES = json.load(open(os.path.join(BASE, 'etf_rps', 'data', 'codes.json'), encoding='utf-8'))
OUT_DIR = os.path.join(ROOT, 'results_hist')
OUT = os.path.join(OUT_DIR, 'kline_tdx_2022_2024.json')
START, END = '2022-01-01', '2024-12-31'


def fix_split(rows):
    """复用现役口径：|日涨跌|>20% 的跳变，把跳变前所有价格按比例归一化到跳变后。
    不 fix_split 时 512100/512200 有 +176% 假跳变，会让动量策略误买后巨亏。"""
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
    os.makedirs(OUT_DIR, exist_ok=True)
    data = {}
    total_jumps = 0
    for code in CODES:
        rows = read_day(code)
        if rows:
            fixed, jumps = fix_split(rows)
            data[code] = fixed
            total_jumps += len(jumps)
    json.dump(data, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False)
    print(f'  fix_split 跳变修复 {total_jumps} 处')
    eligible = sum(1 for v in data.values() if len(v) >= 120)
    print(f'[done] {OUT}')
    print(f'  有数据 {len(data)}/{len(CODES)} 只, 满足120根入池 {eligible} 只')
    all_d = [b['d'] for v in data.values() for b in v]
    print(f'  日期 {min(all_d)} ~ {max(all_d)}, 耗时 {time.time() - t0:.1f}s')
    # 抽样对齐检查
    kl = json.load(open(os.path.join(BASE, 'etf_rps', 'data', 'kline_long.json'), encoding='utf-8'))
    for code in ('510300', '159915'):
        if code not in data or code not in kl:
            continue
        tdx_map = {b['d']: b for b in data[code]}
        kl_map = {b['d']: b for b in kl[code]}
        common = sorted(set(tdx_map) & set(kl_map))
        if not common:
            continue
        px_diff = [abs(tdx_map[d]['c'] - kl_map[d]['c']) for d in common]
        v_diff = sum(1 for d in common if tdx_map[d]['v'] != kl_map[d]['v'])
        print(f'  校验 {code}: 重叠{len(common)}日, 收盘价最大差{max(px_diff):.6f}, '
              f'成交量不一致{v_diff}日')


if __name__ == '__main__':
    main()
