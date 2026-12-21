# Ten Masters, One Machine 十大高手，一台机器

**What if Buffett, Soros and Livermore traded the same stock, on the same
data, under the same costs — who wins?**

A dependency-free US-stock backtesting toolkit that turns the public
frameworks of ten legendary investors into rules you can actually run:
**Warren Buffett, Charlie Munger, Benjamin Graham, George Soros, Stanley
Druckenmiller, Jim Rogers, Jesse Livermore, William O'Neil, Nicolas
Darvas and Peter Lynch** — three value investors, three macro minds,
three short-term traders, one growth legend. Plus ten classic technical
strategies — and three fundamental value-investing strategies that actually
compute intrinsic value: Buffett-style DCF (`buffett_value`),
Munger-style great-company-at-a-fair-price (`munger_value`) and
Graham-style margin of safety (`graham_value`). Pure Python standard library, **no pip install**, long-only,
no leverage, no shorting, no lookahead.

把十位投资大师的公开框架翻译成能跑的代码：3 位价值派（巴菲特、芒格、
格雷厄姆）+ 3 位宏观派（索罗斯、德鲁肯米勒、罗杰斯）+ 3 位短线派
（利弗莫尔、欧奈尔、达瓦斯）+ 1 位成长派（林奇）。同一份数据、同一套
成本、同一台回测引擎，谁赢谁输，一跑便知。另外还有三个真正算
内在价值的价值投资策略（见下）。

```bash
python3 main.py            # 十大高手排行榜（合成演示数据，零配置）
python3 main.py masters --csv your.csv    # 用你的真实数据比十位高手
python3 main.py backtest --csv your.csv --strategy buffett --chart
```

演示数据（合成虚构行情）上的排行榜长这样——注意价值派在趋势市里
一笔交易吃满全程，逆向抄底派则在下跌途中接刀，这正是回测要告诉你的事：

```
策略                       总收益       年化  Sharpe      最大回撤  胜率  交易
buffett               85.16%   23.00%    1.10   -12.46%   100%     1  巴菲特
lynch                 71.84%   19.95%    0.97   -12.46%   100%     1  林奇
druckenmiller         67.44%   18.91%    0.91   -12.46%    43%     7  德鲁肯米勒
darvas                63.51%   17.97%    0.77   -22.07%    33%     3  达瓦斯
livermore             36.07%   10.90%    0.55   -10.97%   100%     3  利弗莫尔
soros                 28.53%    8.80%    0.36   -13.73%    33%    24  索罗斯
oneil                 11.71%    3.79%    0.03   -12.41%    33%     3  欧奈尔
graham               -21.76%   -7.91%   -0.68   -43.52%      0%     1  格雷厄姆
rogers                -9.22%   -3.20%   -0.78   -19.81%      0%     1  罗杰斯
munger               -35.68%  -13.78%   -1.01   -51.18%      0%     1  芒格
```

（合成数据只演示流程，不是真实行情，更不是收益承诺。换上你自己的
CSV，排名完全可能反过来——这恰恰是重点：没有哪位大师的框架在
所有市场里都赢。）

## 十大高手策略一览

| 策略 | 大师 | 流派 | 规则一句话 |
|---|---|---|---|
| `buffett` | Warren Buffett 巴菲特 | 价值 | 好公司长期持有：200 日线上方+动量为正+不过热才持有，跌破趋势才走 |
| `munger` | Charlie Munger 芒格 | 价值 | 平时不动：距一年高点回撤 >12% 且超卖才出手，买后长期拿 |
| `graham` | Benjamin Graham 格雷厄姆 | 价值 | 安全边际：比一年高点便宜 25% 以上才买，涨 30% 或回前高就卖 |
| `soros` | George Soros 索罗斯 | 宏观趋势 | 反身性顺势：60 日动量为正且在 50 日线上方持有，转负立刻跑 |
| `druckenmiller` | Stanley Druckenmiller 德鲁肯米勒 | 宏观趋势 | 大趋势重仓：100 日线上方+强动量+波动收敛，跌破趋势线无条件砍 |
| `rogers` | Jim Rogers 罗杰斯 | 宏观逆向 | 没人要时抄底：深跌区 RSI 拐头向上才进，回到 200 日线上方卖 |
| `livermore` | Jesse Livermore 利弗莫尔 | 短线 | 关键点突破：放量突破 60 日新高才追，跌破 20 日新低走 |
| `oneil` | William O'Neil 欧奈尔 | 短线 | CANSLIM 价格版：距一年高点 15% 内放量突破 50 日新高，跌破 50 日线卖 |
| `darvas` | Nicolas Darvas 达瓦斯 | 短线 | 箱体理论：20 日横盘收窄后突破箱顶买入，跌回箱底卖出 |
| `lynch` | Peter Lynch 林奇 | 成长 | 成长股回调上车：200 日线上方回调到 20 日线附近买，故事变了（跌破 200 日线）就走 |

每个策略的参数都能调：`--param dip=0.15`、`--param margin=0.3` 等，
再用 `sweep` 扫参数、`walkforward` 做样本外验证，别被过拟合骗了。

### 诚实声明（重要）

- 这是**致敬版近似**：把大师公开讲过的框架翻译成只用 OHLCV 的价格
  规则。阈值是示例参数，不是大师公布的公式；本项目与上述人物及
  其机构无关，未获背书。
- 大师的判断力代码化不了：巴菲特的护城河、欧奈尔的财报增速、
  索罗斯的宏观判断，都不在 K 线里。本工具只复刻**进出节奏与纪律**，
  选股和基本面请自己做。
- 价值派在本工具里是“主线”，宏观与短线派建议先模拟验证；
  只做多、不加杠杆、不做空、不高频。

## 三个价值投资策略（基本面版）

十大高手里的价值派是只用 K 线的“价格版”；这三个是**真估值版**——
把财报数字算成内在价值，价格够便宜才买：

| 策略 | 价值投资流派 | 规则一句话 |
|---|---|---|
| `buffett_value` | 巴菲特：好公司 + 合理价格 | ROE ≥ 15%（质量门槛）且股价 ≤ DCF 内在价值 × 0.75 才买，涨到内在价值或 ROE 变质才卖 |
| `munger_value` | 芒格：伟大公司 + 合理价格 | 先过逆向清单（ROIC ≥ 20%、负债权益比 ≤ 0.5、现金流为正），股价 ≤ DCF 内在价值 × 0.9 就买，涨到 1.15 倍或质量变质才卖，坐着不动 |
| `graham_value` | 格雷厄姆：安全边际 | 内在价值 = Graham Number = √(22.5 × EPS × 每股净资产)，股价便宜 30% 以上才买，回到估值 95% 就卖 |

```bash
python3 main.py value                       # 三个价值策略排行榜（演示数据）
python3 main.py compare --csv your.csv --value

# 跑真实股票：基本面参数换成该公司自己的财报数字（示例为虚构）
python3 main.py backtest --csv your.csv --strategy graham_value \
    --param eps=8 --param bvps=50 --param margin=0.3 --chart
python3 main.py backtest --csv your.csv --strategy buffett_value \
    --param fcf_per_share=6 --param roe=0.18 --param growth=0.06 \
    --param discount_rate=0.10 --chart
python3 main.py backtest --csv your.csv --strategy munger_value \
    --param fcf_per_share=6 --param roic=0.25 --param debt_to_equity=0.3 \
    --param growth=0.05 --chart
```

参数说明：`eps` 每股收益、`bvps` 每股净资产、`fcf_per_share`
每股自由现金流、`roe` 净资产收益率（0.18 = 18%）、`growth`
未来现金流增速、`discount_rate` 折现率、`margin` 安全边际、
`min_roe` 质量门槛、`roic` 投入资本回报率、`debt_to_equity`
负债权益比、`min_roic` / `max_debt_to_equity` 芒格逆向清单门槛、
`sell_at` 卖出价 = 内在价值的倍数。

**诚实警告**：①默认值是与演示数据配套的虚构示例，跑真实股票
必须换财报数字；②传单个数字 = 假设整个回测期基本面不变，
用今天的财报回看历史有未来函数风险，严谨做法是传与 K 线等长的
逐日基本面序列（财报披露日之后才更新，库用法见下）；③DCF 对
`growth` 和 `discount_rate` 极敏感，参数一变估值天差地别，
这正是价值投资难的地方——模型不替你判断护城河。

## 经典技术策略（另外十个）

| 策略 | 说明 | 默认参数 |
|---|---|---|
| `buy_hold` | 买入持有（基准） | — |
| `sma_cross` | 双均线交叉，趋势跟踪 | fast=20, slow=60 |
| `ema_cross` | EMA 交叉，响应更快 | fast=12, slow=26 |
| `price_above_sma` | 价格在长期均线上方才持有 | window=200 |
| `rsi_reversion` | RSI 超卖买入、回升卖出 | window=14, oversold=30, exit_level=55 |
| `macd` | MACD 金叉死叉 | 12/26/9 |
| `bollinger` | 跌破布林下轨买入、回中轨卖出 | window=20, num_std=2 |
| `momentum` | 时间序列动量（过去 N 日涨幅为正持有） | window=120 |
| `donchian` | 唐奇安突破（海龟式） | entry=20, exit_=10 |
| `dual_filter` | 均线金叉 + 长期趋势双重过滤 | 20/60/200 |

## 快速开始

```bash
python3 main.py                 # 十大高手排行榜演示 + 零配置
python3 main.py strategies      # 列出全部 23 个策略
python3 main.py masters --csv your.csv     # 十大高手同数据排行榜
python3 main.py compare --csv your.csv     # 全部 23 个策略对比
python3 main.py compare --csv your.csv --masters   # 只比十大高手
python3 main.py value --csv your.csv       # 只比三个价值投资策略

# 单跑一位大师，带权益曲线、报告、蒙特卡洛
python3 main.py backtest --csv your.csv --strategy buffett \
    --chart --report report.md --json result.json \
    --equity-csv equity.csv --trades-csv trades.csv --monte-carlo 1000

python3 main.py sweep --csv your.csv --strategy graham \
    --grid margin=0.15,0.25,0.35 --grid target=0.2,0.3,0.5
python3 main.py walkforward --csv your.csv --strategy soros \
    --train 504 --test 126
python3 main.py demo --out demo.csv --bars 750   # 生成合成演示数据
```

数据从哪来：券商/行情软件导出的日线 CSV，或 Yahoo Finance 历史数据下载
（`Date,Open,High,Low,Close,Adj Close,Volume` 格式直接可用，优先用
Adj Close 复权价）。仓库里的 `examples/demo.csv` 是合成虚构数据，
只用来演示流程，不是真实行情。

通用选项：`--cash` 初始资金、`--commission-bps` 单边佣金基点、
`--slippage-bps` 单边滑点基点、`--position-fraction` 满仓投入比例、
`--stop-loss 0.08` 止损、`--take-profit 0.25` 止盈、
`--risk-free-rate` 无风险利率。

## 回测假设（先看清，再相信结果）

- **执行**：第 i 日收盘信号 → 第 i+1 日开盘成交，无未来函数；
  买入价含滑点上浮、卖出价含滑点下浮，佣金按成交额扣。
  止损/止盈盘中触发，跳空越过触发价时按开盘价成交。
- **仓位**：目标仓位只有 0 和 1（乘以 `--position-fraction`），
  碎股成交，不模拟整股取整与最小佣金。
- **不含**：分红（请用复权价）、税费、借券、盘前盘后、停牌涨跌停。
- **偏差警告**：单标的回测有幸存者偏差；参数扫描挑最优必然过拟合，
  请看参数高原并用 `walkforward` 做样本外验证；`--monte-carlo`
  看结果有多少是运气。

## 指标说明

总收益、CAGR、年化波动、Sharpe、Sortino、Calmar、最大回撤（含起止日期）、
胜率、盈亏比（Profit Factor）、平均持有天数、持仓占比、换手率、
总交易成本、相对买入持有的 Alpha/Beta、单日 VaR/CVaR 95%。
`--report` 输出 Markdown 报告（指标表 + 年度收益 + 全部交易记录）。

## 作为库使用

```python
import main as q

bars = q.load_csv("your.csv")

# 十大高手排行榜
for r in q.compare_strategies(bars, strategies=q.MASTER_STRATEGIES):
    print(r.strategy, r.metrics["sharpe"], r.metrics["max_drawdown"])

result = q.backtest_strategy(bars, "buffett",
                             q.BacktestConfig(stop_loss_pct=0.08))

# 三个价值投资（基本面版）：参数换成该公司财报数字
print(q.graham_number(eps=8, bvps=50))          # 格雷厄姆内在价值
print(q.dcf_intrinsic_value(6.0, growth=0.06))  # 巴菲特式 DCF 内在价值
print(q.munger_inversion_check(0.25, 0.3, 6.0))  # 芒格逆向清单，[] = 过关
for r in q.compare_strategies(bars, strategies=q.VALUE_STRATEGIES):
    print(r.strategy, r.metrics["total_return"], r.metrics["max_drawdown"])
# 基本面也可传等长序列（逐日、财报披露后才更新，防未来函数）：
# q.strat_graham_value(bars, eps=[...]*len(bars), bvps=[...]*len(bars))
print(q.format_summary(result))

# 自定义策略：返回与 K 线等长的目标仓位序列（0~1）
def my_strategy(bars):
    closes = [b.close for b in bars]
    line = q.sma(closes, 50)
    return [1.0 if m and c > m else 0.0 for c, m in zip(closes, line)]

result = q.run_backtest(bars, my_strategy(bars))
```

指标函数可单独用：`sma / ema / rsi / macd / bollinger / atr /
momentum / rolling_volatility / donchian`。

## 免费云部署：GitHub Actions 模拟盘（¥0、无需绑卡）

公开仓库的 GitHub Actions 免费运行，不用买服务器、不用绑信用卡：

- **自动跑**：每个美股交易日收盘后（UTC 22:30，北京时间次日 06:30）
  自动抓 SPY 近 5 年日线（Yahoo 免费接口，无 key），跑十大高手 +
  价值投资三人组排行榜，报告提交回仓库 `reports/latest.md`。
- **一键跑**：仓库页 → **Actions** → *Paper Trading Simulation* →
  **Run workflow**，可改标的（如 QQQ），点一下就跑。
- **看结果**：`reports/latest.md` 是最新日报，`reports/paper-日期.md`
  是历史存档；Actions 运行页的 Summary 也能直接看。
- **纯模拟**：不连券商、不下真单、不动真钱。抓不到真实数据时自动
  降级为合成演示数据并在报告里明确标注，绝不冒充真实行情。
- 本地跑同款：`python3 paper_run.py`（`--symbol QQQ` 换标的，
  `--demo` 强制演示数据）。

## 测试

```bash
python3 -m unittest test_main test_paper_run -v    # 57 个测试，覆盖指标/引擎/十大高手/价值投资/防过拟合/CLI/模拟盘
```

## 免责声明

仅供学习研究，不构成投资建议。回测不代表未来收益；
实盘前请先用模拟盘验证，并自行承担交易风险。MIT License.
