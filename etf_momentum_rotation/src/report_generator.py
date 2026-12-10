# -*- coding: utf-8 -*-
"""报告生成：净值曲线、回撤曲线、持仓变化图；Excel交易明细+绩效；Markdown报告。"""
import os
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
# 中文字体：优先系统微软雅黑/黑体，避免图表中文变方块
from matplotlib import font_manager
for _f in ('Microsoft YaHei', 'SimHei', 'KaiTi'):
    if any(_f in f.name for f in font_manager.fontManager.ttflist):
        plt.rcParams['font.sans-serif'] = [_f]
        break
plt.rcParams['axes.unicode_minus'] = False
from openpyxl import Workbook
from common import abs_path, load_config


class ReportGenerator:
    def __init__(self, cfg=None):
        self.cfg = cfg or load_config()

    def generate(self, bt, perf, out_subdir=None):
        res = abs_path(out_subdir or 'results')
        os.makedirs(res, exist_ok=True)
        self._plots(bt, perf, res)
        self._excel(bt, perf, res)
        self._markdown(perf, res, bt)
        return res

    def _plots(self, bt, perf, res):
        if not perf.get('_dates'):
            return
        dates, eq = perf['_dates'], perf['_equity']
        init = self.cfg['capital']['initial']
        # 净值曲线
        plt.figure(figsize=(11, 4))
        plt.plot(dates, [v / init for v in eq], color='#c62828', lw=1.2, label='动量轮动V1.1')
        plt.axhline(1.0, color='#999', lw=0.8, ls='--')
        plt.title('策略净值曲线（起点2025-01，有限历史+幸存者偏差，不代表长期表现）')
        plt.ylabel('净值'); plt.legend(); plt.grid(alpha=0.25)
        plt.xticks(range(0, len(dates), max(1, len(dates)//8)), rotation=30)
        plt.tight_layout(); plt.savefig(os.path.join(res, 'equity_curve.png'), dpi=110); plt.close()
        # 回撤曲线
        peak = eq[0]; dd = []
        for v in eq:
            peak = max(peak, v); dd.append(v / peak - 1)
        plt.figure(figsize=(11, 3))
        plt.fill_between(dates, dd, 0, color='#c62828', alpha=0.35)
        plt.title('最大回撤曲线'); plt.ylabel('回撤'); plt.grid(alpha=0.25)
        plt.xticks(range(0, len(dates), max(1, len(dates)//8)), rotation=30)
        plt.tight_layout(); plt.savefig(os.path.join(res, 'drawdown_curve.png'), dpi=110); plt.close()
        # 持仓变化图
        pos = bt.daily_positions
        states = [1 if p['state'] == 'HOLD_RISK_ETF' else 0 for p in pos]
        plt.figure(figsize=(11, 3))
        plt.step([p['date'] for p in pos], states, where='post', color='#1565c0', lw=1)
        plt.yticks([0, 1], ['现金', '股票ETF'])
        plt.title('每日持仓变化'); plt.grid(alpha=0.25)
        plt.xticks(range(0, len(pos), max(1, len(pos)//8)), rotation=30)
        plt.tight_layout(); plt.savefig(os.path.join(res, 'position_changes.png'), dpi=110); plt.close()

    def _excel(self, bt, perf, res):
        wb = Workbook()
        # 绩效
        ws = wb.active; ws.title = '绩效指标'
        ws.append(['指标', '数值'])
        for k, v in perf.items():
            if k.startswith('_'):
                continue
            if isinstance(v, dict):
                continue
            ws.append([k, v])
        # 各ETF贡献
        ws2 = wb.create_sheet('ETF贡献')
        ws2.append(['ETF代码', '贡献收益(%)'])
        for c, v in perf.get('各ETF收益贡献', {}).items():
            ws2.append([c, v])
        # 排名
        ws3 = wb.create_sheet('每日排名')
        if bt.daily_ranking:
            ks = list(bt.daily_ranking[0].keys())
            ws3.append(ks)
            for r in bt.daily_ranking:
                ws3.append([r.get(k, '') for k in ks])
        # 交易
        ws4 = wb.create_sheet('交易明细')
        if bt.trades:
            ks = list(bt.trades[0].keys())
            ws4.append(ks)
            for r in bt.trades:
                ws4.append([r.get(k, '') for k in ks])
        # 持仓
        ws5 = wb.create_sheet('每日持仓')
        if bt.daily_positions:
            ks = list(bt.daily_positions[0].keys())
            ws5.append(ks)
            for r in bt.daily_positions:
                ws5.append([r.get(k, '') for k in ks])
        # 高溢价过滤记录
        ws6 = wb.create_sheet('溢价过滤')
        filtered = getattr(bt, 'premium_filtered', []) or []
        if filtered:
            ks = list(filtered[0].keys())
            ws6.append(ks)
            for r in filtered:
                ws6.append([r.get(k, '') for k in ks])
        else:
            ws6.append(['说明'])
            ws6.append(['无高溢价剔除记录（或过滤未启用）'])
        wb.save(os.path.join(res, 'performance_report.xlsx'))

    def _markdown(self, perf, res, bt=None):
        lines = ['# ETF中短期动量轮动系统 V1.1 — 基础回测报告', '']
        lines.append('> **重要声明**：本次回测起点为 2025年1月，历史数据范围有限，'
                     '存在历史ETF池幸存者偏差风险，不代表长期策略表现。')
        lines.append('> 数据说明：138只ETF起始日均为2024-01-16（数据源统一截断），'
                     '"上市满120日"实为"数据满120日"；成交额用 v×close 估算；'
                     '复权采用 long 源自研 fix_split。')
        lines.append('> 空仓口径：卖出信号后资金留作现金（零收益、无交易成本），不再买卖511880；'
                     '候选池已剔除511880。')
        pf_cfg = self.cfg.get('premium_filter') or {}
        if pf_cfg.get('enabled'):
            lines.append(f"> 高溢价过滤：溢价率=T日收盘价/T日单位净值−1，"
                         f">阈值{pf_cfg.get('threshold', 0.05)*100:g}% 的候选剔除后按评分顺延下一名；"
                         f"净值口径={pf_cfg.get('nav_date', 'same')}（T日净值近似盘中IOPV），"
                         f"净值缺失不过滤。")
        lines.append('')
        lines.append('## 绩效指标（14项）')
        lines.append('')
        lines.append('| 指标 | 数值 |')
        lines.append('|---|---:|')
        for k, v in perf.items():
            if k.startswith('_') or isinstance(v, dict):
                continue
            lines.append(f'| {k} | {v} |')
        lines.append('')
        lines.append('## 各ETF收益贡献')
        lines.append('')
        lines.append('| ETF | 贡献(%) |')
        lines.append('|---|---:|')
        for c, v in perf.get('各ETF收益贡献', {}).items():
            lines.append(f'| {c} | {v} |')
        lines.append('')
        lines.append('## 图表')
        lines.append('')
        lines.append('![净值](equity_curve.png)')
        lines.append('')
        lines.append('![回撤](drawdown_curve.png)')
        lines.append('')
        lines.append('![持仓](position_changes.png)')
        filtered = getattr(bt, 'premium_filtered', []) or [] if bt is not None else []
        if filtered:
            lines.append('')
            lines.append('## 高溢价剔除记录')
            lines.append('')
            lines.append('| 信号日 | 代码 | 溢价率% | 评分 |')
            lines.append('|---|---|---:|---:|')
            for r in filtered:
                lines.append(f"| {r.get('date', '')} | {r.get('code', '')} | "
                             f"{r.get('premium', 0):.2f} | {r.get('score', '')} |")
        with open(os.path.join(res, 'performance_report.md'), 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))
