# 连板晋级 walk-forward 回测

`review_backtest.py` 用于评估已经冻结的历史复盘锚点。它不会修改档案数据库，也不会把验证日结果写回复盘正文。

## 运行

先用项目自己的数据目录解析方式取得档案路径，再运行：

```sh
ARCHIVE=$(python3 -B - <<'PY'
import sys
sys.path.insert(0, '.')
import database
print(database.local_db_path())
PY
)

python3 -B review_backtest.py \
  --archive "$ARCHIVE" \
  --run-id historical-review-20261223-ladder-aware-v8 \
  --output-dir /private/tmp/review-backtest-result \
  --window-pairs 10 \
  --train-days 60 \
  --min-train-days 30
```

输出四个文件：

- `*-summary.json`：参数、汇总指标、分市场状态结果和 bootstrap 区间；
- `*-report.md`：适合阅读的回测摘要；
- `*-daily.csv`：逐复盘日的候选、策略和命中结果；
- `*-candidates.csv`：每只候选的梯队率、封板质量、排名和结果。

## 回测口径

- 每个复盘日只使用该日收盘前和更早的同源完整复盘—验证对计算梯队率；不会使用当前日之后的验证结果。
- 最近 `window-pairs` 个可用相邻交易日对用于梯队先验；梯队样本少时向滚动全局率收缩，避免一次成功把小样本率抬到 100%。
- 三只晋级候选从复盘日 `boards>=2` 的冻结候选全集中产生。经过复盘日证据确认的 `large_one_price_watch_only` 和 `excluded_locked_one_price` 股票单列，不进入三只晋级名单。
- 每天最多选三只；候选不足时只选实际数量，不用其他股票凑数。验证日来源不一致、缺档或未归档记为不可评分，不算命中或失败。
- 回测同时保留固定基准：按板数、按滚动梯队率、按证据质量、按组合规则，以及冻结复盘锚点自身的选择结果。

## 指标

- `Precision@3`：被选中的候选中，实际完成 `N→N+1` 的比例；
- `Hit@3`：当天三只候选中至少一只晋级的交易日比例；
- `Recall`：候选全集实际晋级股票中，被三只名单覆盖的比例；
- `Lift@3`：`Precision@3 / 候选全集自然晋级率`；
- bootstrap 区间按交易日重采样，避免把同一天的多只股票当成相互独立样本。

大单一字观察、连板事件命中和实际可交易收益是三件不同的事。本工具只对连板事件评分；成交窗口和 T+1 执行应在独立的执行回测中处理。
