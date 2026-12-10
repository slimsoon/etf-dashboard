#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取候选池每只 ETF 的跟踪标的（东方财富基金概况），支持断点续抓。"""
import json, os, re, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
OUT = os.path.join(DATA, 'fund_index.json')
CODES = json.load(open(os.path.join(DATA, 'codes.json'), encoding='utf-8'))
NAMES = {r['code']: r['tencent'] for r in
         json.load(open(os.path.join(DATA, 'etf_names_verified.json'), encoding='utf-8'))['rows']}

result = {}
if os.path.exists(OUT):
    result = json.load(open(OUT, encoding='utf-8'))

PAT = re.compile(r'跟踪标的\s*</[^>]+>\s*<[^>]+>\s*([^<◆]+)', re.S)


def fetch_one(code):
    if result.get(code, {}).get('done'):
        return code, result[code]
    last = ''
    for host in ['https://fundf10.eastmoney.com/jbgk_{}.html',
                 'http://fundf10.eastmoney.com/jbgk_{}.html',
                 'https://fund.eastmoney.com/f10/jbgk_{}.html']:
        for attempt in range(2):
            try:
                req = urllib.request.Request(host.format(code), headers={
                    'User-Agent': 'Mozilla/5.0',
                    'Referer': 'https://fundf10.eastmoney.com/'})
                html = urllib.request.urlopen(req, timeout=25).read().decode('utf-8', 'ignore')
                i = html.find('跟踪标的')
                if i < 0:
                    last = 'no_keyword'
                    continue
                seg = re.sub(r'<[^>]+>', ' ', html[i:i + 500])
                seg = re.sub(r'\s+', ' ', seg).strip()
                m = re.search(r'跟踪标的\s+([^◆]+)', seg)
                idx = m.group(1).strip() if m else ''
                idx = idx.replace('什么是保本基金的保本模式?', '').strip()
                if idx:
                    return code, {'done': True, 'index': idx, 'name': NAMES.get(code, code)}
                last = 'empty_index:' + seg[:80]
            except Exception as e:
                last = str(e)[:80]
            time.sleep(0.6)
    return code, {'done': True, 'index': None, 'error': last, 'name': NAMES.get(code, code)}


if __name__ == '__main__':
    todo = [c for c in CODES if not result.get(c, {}).get('done')]
    print('待抓', len(todo), '已有', len(result))
    with ThreadPoolExecutor(max_workers=5) as ex:
        futs = {ex.submit(fetch_one, c): c for c in todo}
        for n, f in enumerate(as_completed(futs), 1):
            c, v = f.result()
            result[c] = v
            if n % 20 == 0:
                json.dump(result, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
                print('  ...', n, '/', len(todo))
    json.dump(result, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    ok = sum(1 for v in result.values() if v.get('index'))
    print('完成', len(result), '有跟踪指数', ok, '无/失败', len(result) - ok)
