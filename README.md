# stock_selection：巴菲特式选股初筛

先找好生意（第2关），再等好价格（第5关）。数据全部来自免费来源：SEC XBRL frames API、yfinance 和 FRED。

## 安装与运行（Windows）
```
py -m pip install -r requirements.txt
copy config.example.toml config.toml   # 然后把 config.toml 里的 user_agent 改成你的真实邮箱（SEC 要求）；config.toml 不进 git
py run_screen.py                      # 全美上市公司，首次运行约15–30分钟（下载约800个frames，之后走缓存）
py run_screen.py --no-market          # 只跑质量筛选，不取股价
py run_screen.py --analysts           # 额外抓取分析师覆盖数（较慢）
py run_screen.py --tickers NVDA,KLAC  # 只看指定股票
py run_screen.py --offline            # 只用本地缓存
py -m pytest tests -q                 # 离线测试（模拟数据）
```
输出在 `output/YYYYMMDD/`：
- `summary.md`：漏斗统计，以及 BUY-ZONE、WATCH、near-miss 三张表
- `candidates.csv`：通过质量筛选（含 near-miss）的公司，附估值
- `quality_all.csv`：所有公司的10年指标，以及每条检查的通过/失败结果

## 流程
| 步骤 | 做什么 | 代码 |
|---|---|---|
| 数据 | SEC frames：每个概念、每年一个文件，覆盖所有申报公司；资产负债表数据按财年末对齐（±15天） | `frames.py`、`concepts.py` |
| 第2关：生意质量 | 最近10个财年的指标：ROIC中位数和低于底线的年数、ROE（并要求负债/权益≤1）、毛利率中位数、毛利率下行波动和近期下滑（毛利率上升不扣分）、盈利年份占比、FCF/净利润、资本开支/净利润、债务偿还年数、5年股本变化 | `fundamentals.py` |
| 过滤 | 剔除金融、保险、地产（SIC 6000–6799）和只在OTC交易的公司；`include_sic=[3674]` 可以只看半导体 | `screen.py` |
| 第5关：估值 | 股东盈余（3年平均）÷ 市值，与10年期国债收益率比较；反向DCF算出当前股价隐含的增长率；保守DCF（增速取历史下沿，线性衰减到终值增速）+ 净现金，得到内在价值 | `valuation.py` |
| 结论 | **BUY-ZONE**：价格 ≤ 内在价值×70%，且盈余收益率高于国债。**WATCH**：隐含增长 ≤ 保守增长，但折扣还不到30%。**EXPENSIVE**：其他情况 | |
| 规模 | 3亿–100亿美元为主战场，大盘股单独列表 | |

## 已知近似（看结果时要记住）
- 维持性资本开支 ≈ min(资本开支, 折旧摊销)；营运资本变化通过3年平均来平滑。
- ROIC = 营业利润×(1−税率) ÷ (权益 + 债务 − 现金)。投入资本为负（例如大量回购导致权益为负）时，ROIC记为缺失，会计为失败，这类公司可以在 near-miss 列表里找到。
- 没有申报债务标签的公司按无债务处理；没有毛利率的公司跳过毛利率相关检查。
- 股东权益 ≤ 0 但有负债的，负债/权益记为无穷大，杠杆检查不通过。
- 拆股和单位变化：较早年份的股数不会按后来的拆股重述。所以某一年股数突然跳到1.8倍以上，或者缩到0.55倍以下，就当作拆股或单位变化，自动调整之前年份，并在 Notes 列标注"股数已按拆股调整"。
- Notes 列还会标注：外国公司（20-F/40-F）、市值低于净现金、资本极轻（ROIC > 200%）。
- frames 按自然年对齐财年。个别公司换标签或重述时，数据可能会错位，最终候选务必对照原始10-K核实。
- 第1、3、4关（能力圈、护城河、管理层）需要人工判断，检查清单在 summary.md 末尾。
