#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""增量补齐 nav_all.json 最近单位净值（东方财富 f10/lsjz）。
- 只补/覆盖 START 之后的日期，历史值不动（净值本就来自同源，重拉更准）。
- 默认 dry-run；--apply 落盘并先备份。
- 用于修正「溢价率因净值滞后2日而虚高」问题。
"""
import json, os, sys, time, shutil, urllib.request
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, 'data')
OUT = os.path.join(DATA, 'nav_all.json')
PROXY = 'http://127.0.0.1:7890'
START = '2026-12-01'
END = datetime.now().strftime('%Y-%m-%d')
URL = ('https://api.fund.eastmoney.com/f10/lsjz?fundCode={code}'
       '&pageIndex={page}&pageSize=20&startDate=' + START + '&endDate=' + END)
HEADERS = {'Referer': 'https://fundf10.eastmoney.com/',
           'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                          'AppleWebKit/537.36 Chrome/124.0 Safari/537.36')}


def opener(use_proxy=False):
    """直连优先(CI海外runner无本地代理), 直连全失败才回退本机代理(PROXY)。
    本地直连与代理均验证可用; 海外 runner 走直连。"""
    if use_proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({'http': PROXY, 'https': PROXY}))
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch_one(code, max_retry=4):
    rows, page, total = [], 1, None
    # 两轮: 先直连, 整轮失败再回退本机代理(CI无代理时直连必通, 不会走第二轮)
    for use_proxy in (False, True):
        rows, page, total = [], 1, None
        while True:
            err = None
            for attempt in range(max_retry):
                try:
                    req = urllib.request.Request(URL.format(code=code, page=page), headers=HEADERS)
                    with opener(use_proxy).open(req, timeout=25) as r:
                        d = json.loads(r.read().decode('utf-8'))
                    data = d.get('Data')
                    if not data:
                        return code, rows, 'Data=null'
                    lst = data.get('LSJZList') or []
                    if total is None:
                        total = int(d.get('TotalCount') or 0)
                    for x in lst:
                        dt, nv = x.get('FSRQ'), x.get('DWJZ')
                        if dt and dt >= START and nv not in (None, ''):
                            try:
                                v = float(nv)
                                if v > 0:
                                    rows.append((dt, v))
                            except ValueError:
                                pass
                    if not lst or len(rows) >= total or page >= 10:
                        return code, rows, None
                    page += 1
                    break
                except Exception as e:  # noqa
                    err = str(e)[:80]
                    time.sleep(1 + attempt)
            if err:
                break  # 本轮(直连/代理)失败, 进下一轮
        if use_proxy:
            return code, rows, err
    return code, rows, None


def main():
    apply = '--apply' in sys.argv
    nav = json.load(open(OUT, encoding='utf-8'))
    codes = list(nav.keys())
    print(f'净值标的 {len(codes)} 只 | 窗口 {START}~{END} | {"APPLY" if apply else "DRY-RUN"}', flush=True)
    updated, added_bars, fails, sample = 0, 0, [], []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(fetch_one, c): c for c in codes}
        for i, fu in enumerate(as_completed(futs), 1):
            code, rows, err = fu.result()
            if err:
                fails.append((code, err))
            elif rows:
                d = dict(rows)
                new = {k: v for k, v in d.items() if nav[code].get(k) != v}
                if new:
                    nav[code].update(new)
                    updated += 1
                    added_bars += len(new)
                    if len(sample) < 5:
                        sample.append((code, {k: (nav[code].get(k), v) for k, v in sorted(new.items())}))
            if i % 30 == 0 or i == len(codes):
                print(f'  进度 {i}/{len(codes)} 更新{updated}只 失败{len(fails)}', flush=True)
    print(f'更新 {updated} 只 / 新增或修正 {added_bars} 条净值 | 失败 {len(fails)}')
    for s in sample:
        print('  样例', s[0], s[1])
    for c, e in fails[:10]:
        print('  失败', c, e)
    if apply and not fails:
        bak = OUT + '.bak_' + datetime.now().strftime('%Y%m%d_%H%M%S')
        shutil.copy2(OUT, bak)
        json.dump(nav, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False)
        print('已备份', bak)
        print('已写回', OUT)
    elif apply and fails:
        print('有失败项，未写回（避免半更新）')


if __name__ == '__main__':
    main()
