# -*- coding: utf-8 -*-
"""补抓 2022-2024 K线：低并发+长退避，修复首次拉取的 501 限流缺失年份。"""
import os, json, time, urllib.request, concurrent.futures

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.dirname(ROOT)
CODES = json.load(open(os.path.join(BASE, 'etf_rps', 'data', 'codes.json'), encoding='utf-8'))
OUT = os.path.join(ROOT, 'results_hist', 'kline_2022_2024.json')
YEARS = ['2022', '2023', '2024']
data = json.load(open(OUT, encoding='utf-8'))


def need_years(c):
    have = {b['d'][:4] for b in data.get(c, [])}
    return [y for y in YEARS if y not in have]


def fetch_year(code, year):
    sym = ('sh' if code[0] == '5' else 'sz') + code
    url = (f'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?'
           f'param={sym},day,{year}-01-01,{year}-12-31,300,qfq')
    for attempt in range(6):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            d = json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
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
            if attempt == 5:
                return code, year, [], str(e)
            time.sleep(2 * (attempt + 1))
    return code, year, [], 'exhausted'


def main():
    todo = [(c, y) for c in CODES for y in need_years(c)]
    print(f'需补抓 {len(todo)} 个 code-year 组合')
    t0 = time.time()
    errors = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(fetch_year, c, y) for c, y in todo]
        for i, f in enumerate(concurrent.futures.as_completed(futs)):
            c, y, rows, err = f.result()
            if rows:
                data.setdefault(c, []).extend(rows)
            else:
                errors.append((c, y, err))
            if (i + 1) % 40 == 0:
                print(f'  {i+1}/{len(todo)} ...')
    for c in data:
        seen = {b['d']: b for b in data[c]}
        data[c] = [seen[d] for d in sorted(seen)]
    json.dump(data, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False)
    eligible = sum(1 for c, v in data.items() if len(v) >= 120)
    print(f'[done] 有数据 {sum(1 for v in data.values() if v)}/{len(CODES)}, '
          f'满足120根 {eligible} 只, 仍失败 {len(errors)}, 耗时 {time.time()-t0:.1f}s')
    if errors:
        print('  失败示例', errors[:10])


if __name__ == '__main__':
    main()
