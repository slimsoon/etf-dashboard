# ETF中短期动量轮动系统 V1.1

独立 Python 工程。固定参数基准策略，**不做参数优化**。后续接入 WorkBuddy 看板。

## 运行

```bash
# 使用含 pandas/numpy/yaml/matplotlib/openpyxl 的 Python
python src/main.py            # 完整回测 + 报告
python src/data_audit.py      # 数据审计
python tests/test_all.py      # 15项测试
```

## 目录

- `config/config.yaml` — 唯一参数源（冻结 V1.1 基准）
- `config/etf_universe.csv` — 138只股票ETF（已剔除511880）
- `src/` — data_manager / indicator_engine / momentum_ranker(in indicator) / absolute_filter(in indicator) / signal_engine / position_manager / execution_engine / backtest_engine / performance_analyzer / report_generator
- `tests/test_all.py` — 15项自动化测试
- `results/` — 审计报告、每日排名、每日持仓、交易明细、绩效Excel/MD、三张图

## 策略规则（冻结）

单只ETF 100%持仓；五指标横截面评分（30/15/10/30/15）；评分降序找第一个过绝对动量且≥75分的ETF；全不合格空仓持币；T日收盘信号、T+1开盘执行；持仓查「趋势1-5 + 相对4-5 + 三段式风控」平仓条件（2026-12-20 起现役，三段式=固定止损−8%兜底 / 浮盈<5%且最高收盘价回撤≥6%守本 / 浮盈≥5%且最高收盘价回撤≥4%锁利，替换旧风控7移动止盈）；卖出后留现金＋1交易日冷却；peak 用最高收盘价。

## 数据与局限

- 源：`kline_long.json`（新浪不复权＋自研 fix_split）
- 起点：2025-01-02（滚动池，约113只已入池）
- 成交额：v×close 估算（K线无成交额字段）
- **幸存者偏差 + 数据统一截断**：138只起始日均2024-01-16，"上市满120日"实为"数据满120日"
- 有限历史，**不代表长期策略表现**

## 验证

15/15 测试通过；未来函数静态检查无违规；冷却期真实回测 0 次违规买回；执行失败1次（跌停）正确保留持仓。
