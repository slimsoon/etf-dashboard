# -*- coding: utf-8 -*-
"""隔离数据：拉取 2022-2024 腾讯 qfq 日K，构建动量轮动回测专用历史文件。

- 按年分段拉取（每年约242根），绕过单次 limit 上限；
- 覆盖全池 138 只，保留各自真实起点（新上市 ETF 自然不足）；
- 输出 results_hist/kline_2022_2024.json，不碰现有 kline_long.json；
- 复权口径=qfq（与现役 kline_long 的 fix_split 不同，需单独评估）。
"""
import os, json, time, urllib.request, concurrent.futures

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.dirname(ROOT)
CODES = json.load(open(os.path.join(BASE, 'etf_rps', 'data', 'codes.json'), encoding='utf-8'))
OUT_DIR = os.path.join(ROOT, 'results_hist')
OUT = os.path.join(OUT_DIR, 'kline_2022_2024.json')
YEARS = ['2022', '2023', '2024']


def fetch_year(code, year):
    sym = ('sh' if code[0] == '5' else 'sz') + code
    url = (f'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?'
           f'param={sym},day,{year}-01-01,{year}-12-31,300,qfq')
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            d = json.loads(urllib.request.urlopen(req, timeout=25).read().decode())
            node = d.get('data', {}).get(sym, {})
            kl = node.get('qfqday') or node.get('day') or []
            out = []
            for row in kl:
                try:
                    out.append({'d': row[0], 'o': float(row[1]), 'c': float(row[2]),
                                'h': float(row[3]), 'l': float(row[4]),
                                'v': float(row[5])})
                except (ValueError, IndexError):
                    continue
            return code, year, out, None
        except Exception as e:
            if attempt == 2:
                return code, year, [], str(e)
            time.sleep(1 + attempt)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    result = {c: [] for c in CODES}
    errors = []
    t0 = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        futs = [ex.submit(fetch_year, c, y) for c in CODES for y in YEARS]
        for i, f in enumerate(concurrent.futures.as_completed(futs)):
            c, y, rows, err = f.result()
            result[c].extend(rows)
            if err:
                errors.append((c, y, err))
            if (i + 1) % 100 == 0:
                print(f'  {i+1}/{len(futs)} ...')
    # 合并去重、按日期排序
    for c in result:
        seen = {}
        for b in result[c]:
            seen[b['d']] = b
        result[c] = [seen[d] for d in sorted(seen)]
    json.dump(result, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False)
    have = {c: len(v) for c, v in result.items() if v}
    eligible = sum(1 for c, v in result.items() if len(v) >= 120)
    print(f'[done] {OUT}')
    print(f'  有数据 {len(have)}/{len(CODES)} 只, 满足120根入池 {eligible} 只')
    print(f'  日期范围 {min(v[0]["d"] for v in result.values() if v)} ~ '
          f'{max(v[-1]["d"] for v in result.values() if v)}')
    if errors:
        print(f'  拉取失败 {len(errors)} 次, 示例 {errors[:5]}')
    print(f'  耗时 {time.time()-t0:.1f}s')


if __name__ == '__main__':
    main()
