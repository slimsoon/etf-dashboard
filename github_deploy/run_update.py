# -*- coding: utf-8 -*-
"""GitHub Actions 入口：顺序执行一键更新的 7 步，并生成 site_publish/index.html。

与本地一键更新.bat 完全同构，只是去掉 pause / start 和本机 Python 探测。
数据缓存（etf_rps/data、momentum results）会随 workflow 提交回仓库，
实现"每次基于上次缓存增量更新"，避免海外 runner 每次全量重算。
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
ETFRPS = os.path.join(ROOT, 'etf_rps')
MOM = os.path.join(ROOT, 'etf_momentum_rotation')
SRC = os.path.join(MOM, 'src')


def run(args, cwd=None):
    print('\n>>> ' + ' '.join(args), flush=True)
    env = dict(os.environ)
    env['PYTHONIOENCODING'] = 'utf-8'
    r = subprocess.run(args, cwd=cwd or ROOT, env=env)
    if r.returncode != 0:
        sys.exit('[FAIL] 步骤失败: ' + ' '.join(args))


def main():
    print('[root]', ROOT, flush=True)
    print('[py]', PY, flush=True)

    # 0 增量补净值: 保证回测闸门(溢价≤5%)用的单位净值不过期。
    #   脚本直连优先(海外runner无本地代理), --apply 落盘并先备份; 失败不阻断主流程。
    try:
        run([PY, 'update_nav_latest.py', '--apply'], cwd=ETFRPS)
    except SystemExit:
        print('[WARN] 净值增量更新失败, 沿用上次缓存继续(溢价闸门可能滞后)', flush=True)

    # 1 engine_v2: 抓数 + 长历史截面 + replay + 归档
    run([PY, 'engine_v2.py'], cwd=ETFRPS)
    # 2 RPS轮动实时判定
    run([PY, 'rotation_live_signal.py'], cwd=ETFRPS)
    # 3 信号胜率统计
    run([PY, 'signal_stats.py'], cwd=ETFRPS)
    # 4 动量轮动基准回测与绩效报告
    run([PY, 'main.py'], cwd=SRC)
    # 5 动量轮动 高开1%过滤版回测
    run([PY, 'experiment_gap_momentum.py'], cwd=SRC)
    # 5.5 动量轮动 基准+T日收盘(前视理想)参考档（含前视,不可实盘,仅看板参考）
    run([PY, 'build_tclose_results.py'], cwd=SRC)
    # 5.6 动量轮动 基准+T日收盘+信号换仓(前视理想)参考档（含前视,不可实盘,仅看板参考）
    run([PY, 'build_switch_results.py'], cwd=SRC)
    # 6 动量轮动买卖信号实时判定
    run([PY, 'live_signal.py'], cwd=SRC)
    # 7 生成看板 HTML
    run([PY, 'build_rps.py'], cwd=ETFRPS)

    # 生成干净的静态发布目录（只放 index.html）
    site = os.path.join(ETFRPS, 'site_publish')
    os.makedirs(site, exist_ok=True)
    src_html = os.path.join(ETFRPS, 'etf_rps_dashboard.html')
    with open(src_html, encoding='utf-8') as f:
        html = f.read()
    tag = ('<script async src="https://cdn.jsdelivr.net/npm/'
           '@tencent-ai/workbuddy-analytics@latest/lib/analytics.global.js"></script>')
    if 'workbuddy-analytics' not in html:
        html = html.replace('<meta charset="utf-8">',
                            '<meta charset="utf-8">\n' + tag, 1)
    with open(os.path.join(site, 'index.html'), 'w', encoding='utf-8') as f:
        f.write(html)
    print('[OK] 发布页已生成: ' + os.path.join(site, 'index.html'), flush=True)


if __name__ == '__main__':
    main()
