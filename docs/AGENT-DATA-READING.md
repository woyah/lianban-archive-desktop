# 连板档案数据读取指南（给 agent）

这份文档是 agent 读取本地“连板档案”数据的统一入口。目标是让 agent 能够在不改写用户数据的前提下，快速找到当前安装所使用的档案数据库、读取所有已有的股票资料，并正确区分公开事实、缓存、个人资料和运行日志。

## 先做这三件事

1. **确认当前实际数据目录。** 不能假定仓库里的 `data/` 就是用户正在使用的目录。应用允许用户在设置中选择另一个数据文件夹。
2. **只读打开数据库。** 查询 agent 使用 SQLite 的 `mode=ro`，不要调用会创建表或写入缓存的初始化函数。
3. **先检查覆盖和来源，再解释股票数据。** `days`、`source`、`fetched_at`、`report_date`、`raw_path` 和 `note` 是数据口径的一部分；缺失记录不能直接解释成“没有涨停”或“没有股东”。

## 数据目录和读取顺序

在项目源码目录或已安装源码旁运行 Python 时，优先使用项目自己的路径解析：

```python
from pathlib import Path
import sqlite3
import sys

ROOT = Path("/path/to/lianban-archive-desktop").resolve()
sys.path.insert(0, str(ROOT))

import database
import intraday

# 会读取 .lianban-storage.json；如果用户没有选择其他目录，返回 ROOT/data/archive.sqlite3。
archive_path = Path(database.local_db_path()).resolve()
intraday_path = Path(intraday.store_path(archive_path)).resolve()
print("档案数据库:", archive_path)
print("盘中数据库:", intraday_path)
```

`database.DEFAULT_DB` 只是默认路径；当存在项目根目录的 `.lianban-storage.json` 时，实际档案在配置中的目录下。安装版通常把以下文件放在同一个数据目录中：

| 路径 | 作用 | 读取建议 |
| --- | --- | --- |
| `archive.sqlite3` | 主档案、股票索引、公开资料、个人记录 | 首选入口，使用只读连接 |
| `intraday.sqlite3` | 历史分时、竞价、封板时间、自由流通股本等 | 需要盘中或细分行情时读取 |
| `archive.sqlite3.queries.sqlite3` | 查询缓存 | 只用于诊断或复现缓存，不当作事实来源 |
| `personal-preferences.sqlite3` | 选择的数据目录中的个人偏好 | 只有用户要求读取偏好时才打开 |
| `raw/` | 公开接口原始响应和来源文件 | 用于核对原始证据，不直接替代结构化表 |
| `intraday_raw/` | 盘中/竞价原始缓存 | 用于核对分时和竞价字段 |
| `shareholders/`、`control_owners/` | 股东及控制关系的公开缓存 | 结构化表缺项时按 `raw_path` 或文件名核验 |
| `suspension_history_raw/` | 停牌历史原始缓存 | 与 `suspension_records` 配合核验 |
| `free_float_financial/` | 自由流通股本财报压缩包 | 只在需要核对估算依据时读取 |
| `concept_tags/` | 概念标签来源缓存 | 与标签表中的来源字段一起使用 |

目录中的 `server.log`、`server-error.log`、`seal-sampling-*.log`、`desktop-session.json` 和公告/更新缓存属于运行状态或通知数据，不能当作股票事实库。

## 安全的只读连接

不要直接调用 `database.connect()` 或 `intraday.connect()` 来做分析：这些函数会创建表、执行迁移并可能改变文件。agent 只读时使用 SQLite URI：

```python
from pathlib import Path
from contextlib import closing
import sqlite3

def open_readonly(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    uri = path.as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn

with closing(open_readonly(archive_path)) as conn:
    integrity = conn.execute("PRAGMA quick_check").fetchone()[0]
    if integrity != "ok":
        raise RuntimeError(f"数据库完整性检查失败: {integrity}")
    tables = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )]
    print(tables)
```

所有查询使用参数绑定，不拼接股票代码、日期或用户输入：

```python
rows = conn.execute(
    "SELECT date, code, name, boards, close, pct_change, source "
    "FROM events WHERE code = ? AND date BETWEEN ? AND ? "
    "ORDER BY date",
    ("000001", "2025-01-01", "2025-12-31"),
).fetchall()
```

日期统一为 `YYYY-MM-DD`，股票代码按六位字符串处理，例如 `000001`，不要转换成整数。

## 主档案 `archive.sqlite3`

主档案是“连板档案”的首选事实入口。下面的表是当前版本的完整目录；查询前可用 `sqlite_master` 和 `PRAGMA table_info()` 再确认本机版本，因为旧安装可能缺少新表或新列。

### 公开股票与交易事实

| 表 | 关键字段 | 用途和口径 |
| --- | --- | --- |
| `stocks` | `code`, `name`, `market`, `last_seen` | 去重后的股票索引；不能当作某天一定有行情 |
| `events` | `date`, `code`, `name`, `boards`, `close`, `pct_change`, `turnover`, `first_time`, `last_time`, `open_times`, `source` | 每个交易日的涨停/连板事件；`boards=1` 是首板，连板数沿用来源字段 |
| `days` | `date`, `status`, `source`, `note`, `count`, `fetched_at`, `raw_path` | 每日档案是否成功、来源和覆盖说明；优先筛 `status='ok'` |
| `live_pools` | `date`, `records_json`, `source`, `fetched_at`, `raw_path`, `note` | 盘中暂定涨停池，不能和收盘归档混为一谈 |
| `abnormal_daily_snapshots` | `date`, `kind`, `payload` | 异动日快照，内容在 JSON 中，先看 `kind` 和来源 |
| `market_context_snapshots` | `date`, `code`, `name`, `close`, `previous_close`, `pct_change`, `status`, `source`, `fetched_at`, `note` | 复盘时的市场环境和个股背景 |
| `convertible_bonds` | `bond_code`, `stock_code`, `listed`, `delisted`, `expires` | 可转债与正股的对应关系 |

最常用的“某日所有股票”查询：

```sql
SELECT e.date, e.code, e.name, e.market, e.industry,
       e.boards, e.close, e.pct_change, e.turnover,
       e.first_time, e.last_time, e.open_times, e.source
FROM events AS e
JOIN days AS d ON d.date = e.date AND d.status = 'ok'
WHERE e.date = ?
ORDER BY e.boards DESC, e.first_time, e.code;
```

“某只股票的完整历史”查询：

```sql
SELECT date, code, name, market, industry, boards,
       close, pct_change, turnover, first_time, last_time,
       open_times, source
FROM events
WHERE code = ?
ORDER BY date;
```

如果要统计历史覆盖，使用实际事件和成功日期分别统计：

```sql
SELECT MIN(date) AS first_event, MAX(date) AS last_event,
       COUNT(*) AS event_rows
FROM events
WHERE code = ?;

SELECT MIN(date) AS first_ok_day, MAX(date) AS last_ok_day,
       COUNT(*) AS ok_days
FROM days
WHERE status = 'ok';
```

### 行业、公司和公开股东资料

| 表 | 关键字段 | 用途和注意事项 |
| --- | --- | --- |
| `stock_industries` | `code`, `industry`, `industry_level2`, `industry_level3`, `industry_code`, `effective_from`, `source_updated_at`, `source`, `fetched_at` | 股票行业归类；要保留生效日期和来源更新时间 |
| `company_registrations` | `code`, `province`, `city`, `location`, `address`, `source`, `fetched_at` | 注册地资料；当前共享版可能只保留省级信息，空字段不要自行补全 |
| `shareholder_profiles` | `code`, `scope`, `report_date`, `source`, `fetched_at`, `ratio_checked`, `shares_checked` | 股东缓存的报告期和核验状态 |
| `stock_shareholders` | `code`, `scope`, `holder_key`, `holder_name`, `holder_type`, `report_date`, `holding_ratio`, `holding_shares` | 股东集合、类型、持股比例和数量；比例/数量为空表示尚未核验或来源没有提供 |
| `stock_control_profiles` | `code`, `source`, `fetched_at` | 控制关系缓存状态 |
| `stock_control_owners` | `code`, `kind`, `holder_key`, `holder_name`, `holder_type`, `via_name`, `source_url`, `fetched_at` | 控制股东、实际控制关系及穿透名称 |
| `subsidiary_profiles` | `code`, `disclosure_date`, `companies_json`, `source_url`, `fetched_at`, `attempted_at`, `error` | 成功获取的子公司披露缓存；`error` 非空时不能当作“没有子公司” |

股东读取示例：

```sql
SELECT p.code, p.scope, p.report_date, p.source,
       s.holder_key, s.holder_name, s.holder_type,
       s.holding_ratio, s.holding_shares
FROM shareholder_profiles AS p
LEFT JOIN stock_shareholders AS s
  ON s.code = p.code AND s.scope = p.scope
WHERE p.code = ?
ORDER BY p.scope, s.holder_key;
```

解释股东时必须同时展示 `report_date` 和 `scope`。不同报告期、不同口径的集合不能直接合并；公开缓存优先于重新猜测，现有个人记录不能覆盖公开来源。

### 标签、备注和其他个人记录

以下表可能包含用户自己的判断或界面选择。它们可以读取，但必须标为个人资料，不能写入共享事实结论：

| 表 | 内容 |
| --- | --- |
| `stock_tag_overrides`, `stock_tag_exclusions` | 用户为股票增加、移除或屏蔽的标签 |
| `tag_aliases`, `tag_nodes`, `deleted_tags` | 用户维护的标签名称、层级和删除历史 |
| `stock_notes`, `stock_note_entries`, `stock_note_options` | 个股备注及历史记录 |
| `tier_notes`, `first_board_notes` | 梯队和首板复盘备注 |
| `stock_blacklist` | 用户黑名单 |
| `review_plans`, `review_outcomes` | 复盘计划和结果 |
| `settings` | 范围、来源、口径、迁移标记等设置；不要把其中的个人设置当作市场事实 |

`stock_default_tags` 是随档案保存的默认/公开标签快照，仍需同时看 `source` 和 `fetched_at`。网页端浏览器的筛选、最近查看和部分标签状态可能在浏览器存储中，不会全部出现在主数据库；只有用户明确要求迁移或解释个人界面状态时才读取。

### 停牌与档案修订

| 表 | 用途 |
| --- | --- |
| `suspension_days` | 某日停牌数据的抓取状态、来源、原始路径和错误 |
| `suspension_records` | 具体股票的停牌起止、复牌时间、原因和是否全天停牌 |
| `verified_suspension_days` | 已核验的停牌日期/股票组合 |
| `suspension_gap_checks` | 个股停牌间隔的连续性核查 |
| `seven_archive_revision` | 七板及以上扩展档案的修订令牌 |

停牌会影响连板连续性的解释。需要判断“断板”或“连续交易日”时，先读取 `suspension_records` / `verified_suspension_days`，不能只按自然日相减。

## 盘中数据库 `intraday.sqlite3`

只有在需要历史分时、开盘竞价、封板时刻、自由流通股本或盘中复盘证据时才读取。主要表如下：

| 表 | 内容 |
| --- | --- |
| `sessions` | 个股历史分钟数据，`points_json` 保存分钟点，`previous_close` 是该日参考昨收 |
| `auction_history` | 历史竞价过程、采集状态及原始路径，存在该表时优先读取 |
| `auctions` | 正式撮合价量、状态、来源和备注 |
| `auction_one_price_days`, `auction_one_price_coverage` | 按日核验的一字板及候选覆盖状态，地域由主库 `company_registrations.province` 提供 |
| `auction_one_price_snapshots` | 手动补取成功后保存的开盘竞价快照、来源和抓取时间，按交易日和股票代码关联 |
| `seven_openings` | 七板扩展的开盘、昨收和收盘 |
| `seal_times` | 某日封板时间集合 |
| `broken_pools` | 盘中炸板/回封池 |
| `seven_minutes`, `seven_halts` | 七板及以上个股分钟数据和停牌标记 |
| `closing_speed_days` | 尾盘速度复盘缓存，正文在 `payload` |
| `free_float_snapshots`, `free_float_history` | 自由流通股本快照与历史 |
| `universe`, `universe_meta` | 盘中股票全集及来源元数据 |
| `sector_cache` | 盘中板块缓存，正文在 `payload` |
| `session_context` | 分时复盘所用的个股上下文 |
| `attempts` | 未成功获取的尝试和错误；用于解释缺项，不是行情数据 |
| `seven_minute_revisions` | 分钟数据修订令牌 |

竞价一字卡片采用 09:24:00 至 09:25:00 的最后一笔开盘竞价快照，显示该笔实际时刻。`price`（元）乘同一笔 `unmatched_volume`（股）得到未匹配金额，`unmatched_side` 表示买方、卖方或平衡。09:25 正式撮合价量单独核验，缺少快照时金额留空。网页的补取操作会联网并写入缓存，查询已有档案时只读。

分时点位通常是 JSON：

```python
import json

with closing(open_readonly(intraday_path)) as conn:
    row = conn.execute(
        "SELECT date, code, previous_close, points_json, source, fetched_at "
        "FROM sessions WHERE date = ? AND code = ?",
        ("2026-12-10", "000001"),
    ).fetchone()
    if row:
        points = json.loads(row["points_json"])
        # 不要自行补造缺失分钟；按点位原有 time/price/volume/amount/average 读取。
```

`sessions.status`、`attempts.error`、`note` 和 `raw_path` 需要与点位一起查看。来源没有提供的成交额、均价或时间点不能自行估算成事实。

## 原始缓存的使用方式

结构化表是首选；只有需要核对来源、重建一条记录或解释字段缺失时才读原始文件：

1. 先从结构化表取 `source`、`fetched_at`、`raw_path`、报告期或抓取时间。
2. 只打开对应的原始文件，不要遍历整个 `data/raw` 或解压所有缓存。
3. 保留原始响应的日期和来源，不把抓取时间当成交易日期或报告期。
4. 原始缓存只用于证据核对；不要直接把原始响应写回数据库。

文件名带有抓取时间和内容摘要，不能据此推断数据已经成功或覆盖全部股票。压缩 JSON 使用 Python 的 `gzip.open()`，普通 JSON 使用 `Path.read_text(encoding='utf-8')`；未知格式先检查扩展名和文件头。

## 常见查询模板

### 统计某日各板高度

```sql
SELECT boards, COUNT(*) AS stocks
FROM events
WHERE date = ?
GROUP BY boards
ORDER BY boards DESC;
```

### 找出某只股票的档案、行业、股东摘要

```sql
SELECT s.code, s.name, s.market, s.last_seen,
       i.industry, i.industry_level2, i.industry_level3,
       p.scope, p.report_date, p.source AS shareholder_source
FROM stocks AS s
LEFT JOIN stock_industries AS i ON i.code = s.code
LEFT JOIN shareholder_profiles AS p ON p.code = s.code
WHERE s.code = ?;
```

### 读取某日停牌股票

```sql
SELECT date, code, name, start, end, resume, reason, full_day
FROM suspension_records
WHERE date = ?
ORDER BY code;
```

### 快速了解本机实际覆盖

```python
with closing(open_readonly(archive_path)) as conn:
    for table in ("stocks", "events", "days", "stock_shareholders", "stock_control_owners"):
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if not exists:
            print(table, "缺少")
            continue
        count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        print(table, count)
```

## 解释数据时必须遵守的边界

- 没有 `events` 记录只表示当前档案没有收录该股票该日的事件；结合 `days.status`、`days.note` 和来源覆盖说明后才能下结论。
- `boards` 使用来源字段，首板是 `1`；不要用收盘涨幅自行重算连板数。
- `close`、`pct_change`、`turnover` 的单位和缺失值按列定义读取；空值不能用 `0` 代替。
- 股东资料必须带 `scope` 和 `report_date`；控制关系必须带 `kind`、`via_name` 和 `source_url`。
- 公开数据、个人备注、黑名单、标签屏蔽和最近查看是不同层级；回答时明确标注来源层级。
- 只读分析不得创建、迁移、删除或覆盖任何数据库、原始缓存或个人文件。
- 需要写入或刷新数据时，应调用项目已有流程并先取得用户明确授权；本指南只授权读取。
