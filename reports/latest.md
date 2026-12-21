# Paper-trading simulation report 模拟盘日报

- Date / 日期: 2026-12-21
- Symbol / 标的: SPY
- Data / 数据: SYNTHETIC FALLBACK demo data (not real market data) 合成演示数据，非真实行情
- Bars / K线: 750 (2021-01-04 → 2023-11-17), last close / 最新收盘: 109.0564

> Paper only: no broker connection, no real orders, no real money.
> 纯模拟：不连券商、不下真单、不动真钱。回测收益不代表未来。

## Ten Masters leaderboard 十大高手排行榜

```
数据 2021-01-04 → 2023-11-17，750 根 K 线

十大高手排行榜（同数据、同成本、只做多）：

策略                       总收益       年化  Sharpe      最大回撤      胜率    交易
buffett               85.16%   23.00%    1.10   -12.46%    100%     1  巴菲特
lynch                 71.84%   19.95%    0.97   -12.46%    100%     1  林奇
druckenmiller         67.44%   18.91%    0.91   -12.46%     43%     7  德鲁肯米勒
darvas                63.51%   17.97%    0.77   -22.07%     33%     3  达瓦斯
livermore             36.07%   10.90%    0.55   -10.97%    100%     3  利弗莫尔
soros                 28.53%    8.80%    0.36   -13.73%     33%    24  索罗斯
oneil                 11.71%    3.79%    0.03   -12.41%     33%     3  欧奈尔
graham               -21.76%   -7.91%   -0.68   -43.52%      0%     1  格雷厄姆
rogers                -9.22%   -3.20%   -0.78   -19.81%      0%     1  罗杰斯
munger               -35.68%  -13.78%   -1.01   -51.18%      0%     1  芒格
```

## Value-investing leaderboard 价值投资三人组

```
数据 2021-01-04 → 2023-11-17，750 根 K 线

三个价值投资策略（基本面版，同数据、同成本、只做多）：
注：基本面参数为虚构示例，跑真实股票请用 backtest --param 换成该公司财报数字。

策略                       总收益       年化  Sharpe      最大回撤      胜率    交易
graham_value          35.09%   10.63%    0.47   -21.96%    100%     1  格雷厄姆价值投资
buffett_value         33.31%   10.14%    0.38   -35.44%    100%     1  巴菲特价值投资
munger_value          24.26%    7.57%    0.26   -43.52%    100%     1  芒格价值投资
```
