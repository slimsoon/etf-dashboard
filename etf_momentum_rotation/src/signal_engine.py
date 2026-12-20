# -*- coding: utf-8 -*-
"""信号引擎：T日收盘生成平仓/开仓信号（严格无未来函数）。
持有股票ETF只查平仓；空仓持币时只查开仓；风控优先于趋势。
"""
from common import load_config
from premium_filter import PremiumFilter


class SignalEngine:
    # exit_mode: 'b_stage'=现役三段式(固定止损-8%兜底 + 浮盈<5%收盘peak回撤6%守本 + 浮盈≥5%收盘peak回撤4%锁利);
    #            'legacy'=旧风控7(收盘peak, 需浮盈≥5%才启动, 回撤4%, 仅对照)
    def __init__(self, cfg=None, dm=None, run10_limit=0, exit_mode='b_stage'):
        self.exit_mode = exit_mode
        self.cfg = cfg or load_config()
        self.ex = self.cfg['exit']
        # 高溢价过滤：dm缺失时保持旧行为（兼容隔离实验脚本）
        self.pf = PremiumFilter(self.cfg, dm) if dm is not None else None
        # 前10日涨幅拦截（2026-12-12 拍板落地）：run10>阈值→买入信号作废、保持空仓。
        # 默认0=不启用（基准版行为完全不变）。长历史验证: 前10日涨幅是双策略唯一显著
        # 负向因子(RPS r=-0.135/动量 r=-0.209), 与高开过滤互补; 高开版设为15.0。
        self.run10_limit = float(run10_limit or 0)
        self._dm = dm
        self.run10_blocked = []  # 被拦截信号明细，供看板展示

    def _runup10(self, code, date):
        """前10日涨幅 = 当日收盘/10交易日前收盘-1（百分数），口径同隔离试算 mom_runup。"""
        if self._dm is None:
            return None
        b1 = self._dm.bar(code, date)
        b0 = self._dm.bar_at_offset(code, date, 10)
        if not b0 or not b1 or not b0.get('c') or not b1.get('c') or b0['c'] <= 0:
            return None
        return (b1['c'] / b0['c'] - 1) * 100

    def check_exits(self, code, date, dm, ie, position, rank_map):
        """检查持仓股票ETF的平仓条件。返回 (触发?, 触发原因列表)。
        position: {code, buy_date, buy_price, peak_close, max_gain, consecutive}
        """
        reasons = []
        ind = ie.calc(code, date)
        if not ind:
            return False, ['指标缺失']
        p, ma20, ma60 = ind['price'], ind['ma20'], ind['ma60']
        p20 = ie._close_at(code, date, self.cfg['indicators']['N'])

        # 条件1-5：连续2日确认（用position里的连续计数器，由调用方逐日更新）
        cons = position.consecutive

        def streak(key, cond):
            if cond:
                cons[key] = cons.get(key, 0) + 1
            else:
                cons[key] = 0
            return cons[key]

        need = self.ex['consecutive_days']
        conds = self.ex['conditions']
        # 计数器始终更新（保证开关重新打开时状态准确），布尔开关只控制是否触发平仓
        n_below = streak('below_ma20', p < ma20)
        if conds['price_below_ma20'] and n_below >= need:
            reasons.append(f'趋势1:连续{need}日收盘<MA20')
        n_ma = streak('ma20_below_ma60', ma20 < ma60)
        if conds['ma20_below_ma60'] and n_ma >= need:
            reasons.append(f'趋势2:连续{need}日MA20<MA60')
        n_ret = streak('ret20_neg', p20 is not None and p / p20 - 1 < 0)
        if conds['return20_below_zero'] and n_ret >= need:
            reasons.append(f'趋势3:连续{need}日20日涨幅<0')
        rank = rank_map.get(code, {}).get('rank', 999)
        out_top = self.ex['conditions']['rank_out_of_top']
        if streak('rank_out', rank > out_top) >= need:
            reasons.append(f'相对4:连续2日排名跌出前{out_top}')
        score = rank_map.get(code, {}).get('score', 0)
        if streak('score_low', score < self.ex['conditions']['score_below']) >= need:
            reasons.append(f"相对5:连续2日评分<{self.ex['conditions']['score_below']}")

        # 风控条件（独立，无需连续2日，优先级高）
        buy_px = position.buy_price
        ret = p / buy_px - 1
        tt = self.ex['trailing_take_profit']
        # peak_close 口径两档一致: 都取最高收盘价(动量现役本就是收盘peak, 不用盘中high)
        peak = max(position.peak_close or buy_px, p)
        position.peak_close = peak
        if self.exit_mode == 'b_stage':
            # 三段式替换风控7(风控6固定止损保留, 作为-8%兜底优先级最高)
            if ret <= self.ex['stop_loss']:
                reasons.append(f"配法-固定止损{ret*100:.1f}%≤{self.ex['stop_loss']*100:.0f}%")
            gain = peak / buy_px - 1
            dd = p / peak - 1
            if gain < tt['trigger_gain'] and dd <= -0.06:
                reasons.append(f"配法-守本6%(浮盈{gain*100:.1f}%,回撤{dd*100:.1f}%)")
            elif gain >= tt['trigger_gain'] and dd <= -tt['drawdown']:
                reasons.append(f"配法-锁利4%(浮盈{gain*100:.1f}%,回撤{dd*100:.1f}%)")
        else:
            # 旧口径风控7(仅对照): 必须先浮盈≥5%才启动, 回撤4%触发
            if ret <= self.ex['stop_loss']:
                reasons.append(f"风控6:固定止损{ret*100:.1f}%≤{self.ex['stop_loss']*100:.0f}%")
            if peak / buy_px - 1 >= tt['trigger_gain'] and p / peak - 1 <= -tt['drawdown']:
                reasons.append(f"风控7:移动止盈(浮盈曾达{tt['trigger_gain']*100:.0f}%,回撤{(p/peak-1)*100:.1f}%)")
        return len(reasons) > 0, reasons

    def find_entry(self, rank_map, ie, date):
        """T日收盘：按评分降序找第一个过绝对动量+评分≥75的ETF。
        返回 (code, ind) 或 (None, None)。"""
        ordered = sorted(rank_map.items(), key=lambda kv: (-kv[1]['score'], -kv[1]['m1'], kv[0]))
        for code, ind in ordered:
            if not ie.passes_absolute(ind, code, date):
                continue
            if self.pf is not None:
                high, prem = self.pf.is_high(code, date)
                if high:
                    self.pf.blocked.append({
                        'date': date, 'code': code,
                        'premium': round(prem, 2),
                        'score': ind.get('score'),
                    })
                    # 溢价>阈值：剔除该候选，按评分顺延下一个合格ETF
                    if self.pf.action == 'stay_cash':
                        return None, None
                    continue
            # 前10日涨幅拦截：选中候选若已透支（run10>阈值），整条买入信号作废、
            # 保持空仓（A节奏不动：下一交易日收盘会重新找新信号，不顺延下一名、不当天回买）。
            if self.run10_limit > 0:
                r10 = self._runup10(code, date)
                if r10 is not None and r10 > self.run10_limit:
                    self.run10_blocked.append({'date': date, 'code': code,
                                               'run10': round(r10, 2),
                                               'threshold': self.run10_limit})
                    return None, None
            return code, ind
        return None, None
