#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉取全池ETF历史单位净值(东方财富 f10/lsjz)，供高溢价过滤隔离试算使用。
输出: data/nav_all.json  {code: {date: nav}}
只做数据准备，不改任何策略配置/回测基准。
"""
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
OUT = os.path.join(DATA, 'nav_all.json')
PROXY = 'http://127.0.0.1:7890'
URL = ('https://api.fund.eastmoney.com/f10/lsjz?fundCode={code}'
       '&pageIndex={page}&pageSize=20&startDate=' + '2024-12-01' + '&endDate=2026-12-10')
HEADERS = {
    'Referer': 'https://fundf10.eastmoney.com/',
    'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                   'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'),
}
START = '2024-12-01'


def _opener():
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({'http': PROXY, 'https': PROXY}))


def fetch_one(code, max_retry=4):
    rows = []
    page = 1
    total = None
    while True:
        last_err = None
        for attempt in range(max_retry):
            try:
                req = urllib.request.Request(
                    URL.format(code=code, page=page), headers=HEADERS)
                with _opener().open(req, timeout=25) as r:
                    d = json.loads(r.read().decode('utf-8'))
                data = d.get('Data')
                if not data:
                    return code, rows, f'page{page}:Data=null'
                lst = data.get('LSJZList') or []
                if total is None:
                    total = int(d.get('TotalCount') or 0)
                for r0 in lst:
                    dt, nv = r0.get('FSRQ'), r0.get('DWJZ')
                    if dt and dt >= START and nv not in (None, ''):
                        try:
                            v = float(nv)
                            if v > 0:
                                rows.append((dt, v))
                        except ValueError:
                            pass
                if not lst or len(rows) >= total or page >= 100:
                    return code, rows, None
                page += 1
                last_err = None
                break
            except Exception as e:  # noqa: BLE001
                last_err = str(e)
                time.sleep(1.0 + attempt)
        if last_err:
            return code, rows, f'page{page}: {last_err}'
    return code, rows, None


def main():
    codes = json.load(open(os.path.join(DATA, 'codes.json'), encoding='utf-8'))
    force = '--force' in sys.argv
    cache = {}
    if os.path.exists(OUT) and not force:
        cache = json.load(open(OUT, encoding='utf-8'))
    # 已有数据若未覆盖到 START（旧版每页20条只翻20页），需重抓
    def complete(v):
        ds = sorted(v)
        return len(ds) > 0 and ds[0] <= START
    todo = [c for c in codes if force or c not in cache
            or not complete(cache.get(c, {}))]
    print(f'代码总数={len(codes)} 已有净值={len(cache)} 待抓={len(todo)}')
    if not todo:
        return
    result = dict(cache)
    fails = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(fetch_one, c): c for c in todo}
        for i, fu in enumerate(as_completed(futures), 1):
            code, rows, err = fu.result()
            if err:
                fails.append((code, err))
            else:
                result[code] = {d: v for d, v in rows}
            if i % 20 == 0 or i == len(todo):
                print(f'  进度 {i}/{len(todo)} 失败{len(fails)}', flush=True)
    json.dump(result, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False)
    print(f'已保存 {OUT} 共{len(result)}只')
    for c, e in fails[:20]:
        print('  失败', c, e)
    if fails:
        sys.exit(2)


if __name__ == '__main__':
    main()
