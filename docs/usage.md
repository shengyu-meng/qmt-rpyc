# 常用查询示例

先完成[连接检查](../README.md#检查连接)。除明确标注的补数外，以下示例只读取数据。Python 代码均可独立运行，默认使用与命令行相同的连接配置。

## 查找接口

想知道某个接口要传哪些参数、返回什么字段，可在本地查询已安装的契约。以下命令无需连接服务。

```sh
qmt-rpyc-client api list market
qmt-rpyc-client api describe market.get_daily_bars
```

要确认目标服务支持哪些操作，运行 `qmt-rpyc-client call system.get_capabilities`。只读自检命令 `qmt-rpyc-client self-test` 会列出 `passed`、`failed` 和 `skipped`。缺少账户参数、能力不可用或时间预算用尽时会跳过相应检查。

## 处理批量行情

[首次查询](../README.md#查询行情)中的 `require_all()` 要求所有代码都成功，任一项失败就抛出 `BatchIncompleteError`。如果希望保留其余代码的报价，直接遍历 `items`，逐项检查状态。

```python
from qmt_rpyc import QmtClient

with QmtClient.connect_profile() as client:
    result = client.market.get_ticks(["510050.SH", "600000.SH"])
    for item in result.items:
        if item.status == "ok":
            print(item.code, item.value.observed_at, item.value.last_price)
        else:
            print(item.code, item.error.error_type, item.error.message)
```

每次最多查询 500 个不同代码，结果按请求顺序返回。命令行也要检查每一项的 `status`，命令成功退出时仍可能有个别代码查询失败。

## 读取最近五根日 K

```python
from qmt_rpyc import QmtClient

with QmtClient.connect_profile() as client:
    series = client.market.get_daily_bars(["510050.SH"], count=5).require_all()
    for bar in series["510050.SH"].rows:
        print(bar.trade_date, bar.close, bar.volume)
```

默认返回未复权日 K，按交易日从早到晚排列。要查固定区间，将 `count=5` 换成 `start` 和 `end`，在 Python 中使用 `datetime.date`。命令行可将下面的 JSON 保存为 UTF-8 文件 `bars.json`，再执行 `qmt-rpyc-client call --request bars.json`。

```json
{
  "operation": "market.get_daily_bars",
  "payload": {
    "codes": ["510050.SH"],
    "start": "2026-09-01",
    "end": "2026-09-18"
  }
}
```

若只需重新查询终端，使用 `refresh=True`。复权和日期窗口规则见[持久数据读取](api/contract.md#持久数据读取)。

## 补取一个交易日的日线

此操作可能向大 QMT 提交历史数据下载。先确认客户端、服务端与终端中运行的策略均来自本分支，核对目标交易日已收盘，标的在当日有可用行情。普通行情查询保持只读。

```python
from datetime import date
from qmt_rpyc import QmtClient

with QmtClient.connect_profile() as client:
    bar = client.downloads.ensure_daily_bar(
        "510300.SH", date(2026, 6, 30), timeout=90, poll_interval=2
    )
    print(bar.trade_date, bar.close, bar.volume)
```

`ensure_daily_bar` 先回源读取指定交易日的未复权日 K，禁用填充。已有合格数据时直接返回。若源端无记录，最多提交一次下载。之后只轮询任务与行情，核对日期、开高低收、成交量和金额。超时不会取消任务。缺行也可能来自休市、停牌、未挂牌或权限限制。核验通过只说明该日有可读记录，不保证盘后结算已经完成。

## 按区间提交日线下载

以下例子显式提交一个下载任务，即使本地已有数据也会请求。请按需要选择一种调用方式，避免重复提交。

```python
from datetime import date
from qmt_rpyc import QmtClient

with QmtClient.connect_profile() as client:
    code = "510300.SH"
    start, end = date(2026, 6, 29), date(2026, 6, 30)
    ref = client.downloads.start_history(code, "1d", start, end)
    print(ref.task_id)
    client.downloads.handle(ref).require_completed(timeout=90)
    series = client.market.get_daily_bars(
        [code], start=start, end=end, refresh=True, fill_data=False
    ).require_all()[code]
    print([bar.trade_date for bar in series.rows])
```

任务完成表示大 QMT 已确认接收请求，写入行情可能还有延迟。请按交易日历核对实际返回的日期，缺数据时只重读行情。若任务状态不明，保留任务号，使用 `client.downloads.get_task(ref.task_id)` 查询，勿自动重发。旧版桥接策略不支持这一功能，需要重新生成并加载一次。

## 查询最近到期的期权链

先查标的当前可用的到期日。若有结果，选最近的一天，打印该日的合约数量和前五个代码。

```python
from qmt_rpyc import QmtClient

with QmtClient.connect_profile() as client:
    underlying = "510050.SH"
    expiries = client.options.get_expiry_dates(underlying)
    if expiries.dates:
        expiry = expiries.dates[0]
        chain = client.options.get_option_chain(underlying, expiry)
        print(expiry, len(chain.contract_codes), chain.contract_codes[:5])
    else:
        print("没有可用的到期日", expiries.market_date)
```

到期日包含当天。查询合约详情或行情时，保留返回代码原有的交易所后缀。当前期权链的范围和历史数据限制见 [API 公共约定](api/contract.md#公共约定)。

## 查询账户与委托

账户由每次请求的 `account` 参数指定。以下示例在终端中隐藏输入的账户号，只打印持仓和委托的条数。

```python
from getpass import getpass

from qmt_rpyc import QmtClient

account = getpass("请输入证券账户号 ")
with QmtClient.connect_profile() as client:
    positions = client.trading.list_positions(account)
    orders = client.trading.list_orders(account)
    print("持仓条数", len(positions), "委托条数", len(orders))
```

用 `qmt-rpyc-client api list trading` 浏览相关操作，用 `qmt-rpyc-client api describe trading.list_orders` 查看委托状态、成交数量等字段。

命令行下单和撤单需要 `--confirm-trading`。提交响应不代表成交，撤单响应也不代表最终撤销。遇到 `outcome="unknown"` 时应核对柜台委托记录，禁止自动重试。详见[委托定价](api/contract.md#委托定价)与[交易结果](api/contract.md#交易结果与参考字段)。
