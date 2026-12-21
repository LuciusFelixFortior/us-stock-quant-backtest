# Paper-trading simulation report 模拟盘日报

- Date / 日期: 2026-12-21
- Symbol / 标的: SPY
- Data / 数据: Yahoo Finance daily bars (free, no key), adjusted close
- Bars / K线: 1255 (2021-12-20 → 2026-12-18), last close / 最新收盘: 727.39

> Paper only: no broker connection, no real orders, no real money.
> 纯模拟：不连券商、不下真单、不动真钱。回测收益不代表未来。

## Ten Masters leaderboard 十大高手排行榜

```
数据 2021-12-20 → 2026-12-18，1255 根 K 线

十大高手排行榜（同数据、同成本、只做多）：

策略                       总收益       年化  Sharpe      最大回撤      胜率    交易
darvas                69.44%   11.17%    0.50   -20.69%     33%     3  达瓦斯
lynch                 44.03%    7.60%    0.37   -10.21%     44%     9  林奇
buffett               38.77%    6.80%    0.28   -18.86%     50%     6  巴菲特
druckenmiller         34.62%    6.15%    0.25   -11.56%     56%     9  德鲁肯米勒
graham                 0.00%    0.00%    0.00     0.00%      0%     0  格雷厄姆
rogers                 0.00%    0.00%    0.00     0.00%      0%     0  罗杰斯
soros                 14.79%    2.81%   -0.08   -16.84%     33%    42  索罗斯
munger                12.51%    2.39%   -0.08   -16.68%    100%     2  芒格
livermore              6.94%    1.36%   -0.48    -7.62%     40%     5  利弗莫尔
oneil                  3.62%    0.72%   -0.62    -6.40%     40%     5  欧奈尔
```

## Value-investing leaderboard 价值投资三人组

```
数据 2021-12-20 → 2026-12-18，1255 根 K 线

三个价值投资策略（基本面版，同数据、同成本、只做多）：
注：基本面参数为虚构示例，跑真实股票请用 backtest --param 换成该公司财报数字。

策略                       总收益       年化  Sharpe      最大回撤      胜率    交易
buffett_value          0.00%    0.00%    0.00     0.00%      0%     0  巴菲特价值投资
munger_value           0.00%    0.00%    0.00     0.00%      0%     0  芒格价值投资
graham_value           0.00%    0.00%    0.00     0.00%      0%     0  格雷厄姆价值投资
```
