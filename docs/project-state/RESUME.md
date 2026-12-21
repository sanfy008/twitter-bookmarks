---
updated: 2026-12-21T09:10:00+08:00
session: S-20261221-0900
project_version: v0.7.0
status: active
evidence_level: mixed
---

# Resume Card

## Current Contract

- Goal: 在本地把 X 书签/点赞沉淀为可离线检索、可验证备份、可长期维护的归档；数据可信、中文可检索、迁移可验证。
- Scope / non-goals: 只读采集（不读 cookie、不调用 X 写接口）；手动、低频、可停止；不下载媒体、不做无人值守后台抓取、不上传数据。唯一对外请求是手动 opt-in 的 `x-archive enrich`（只把本地库里的 tweet id 发给 `api.fxtwitter.com`，不带任何凭据）。
- Constraints: Python 3.12 + uv；Windows PowerShell 5.1；SQLite FTS5；`data/`、`backups/`、`inbox/` 私有且 Git 忽略；用户要求保留现有 `README.md`，不改写；新增第三方数据源必须先写 `CANDIDATE_AUDIT.md` 审计条目。
- Acceptance check: `pytest --cov=x_local_archive --cov-fail-under=85`、`mypy src/x_local_archive` 与 `mypy --platform linux src/x_local_archive`、`node scripts/check-userscript.mjs`、`ruff check` / `ruff format --check` 全绿；`x-archive verify` 三项 `ok`；新导出经 `x-archive inspect` 后 `non_numeric_ids=0`、`empty_text=0`、`unknown_author=0`、`declared.newest_id/oldest_id == actual`、`completed=true`，且导出只含主推文。

## Verified State

- [verified] 82 个 Python 测试通过，覆盖率 90.58%（≥85% 门槛）— `uv run pytest --cov=x_local_archive --cov-fail-under=85`，2026-12-21。
- [verified] `mypy src/x_local_archive` 与 `mypy --platform linux src/x_local_archive` 均 0 error（6 source files）；`ruff check` / `ruff format --check` 通过（29 files）；`node scripts/check-userscript.mjs` 通过。
- [verified] `x-archive enrich`（package 0.7.0）：默认 dry-run 只报候选；`--apply` 写前备份；`--only author|media|status`（`all` = author+media）；`--limit`、`--sleep`（默认 1s）、`--max-age-days`、`--base-url`、`--timeout`；只补缺失字段（作者、媒体元数据、relations、空正文），不覆盖已有值，`tweets.raw_json` 不动；每次响应入 `enrich_snapshots`；HTTP 429 中止。
- [verified] schema v11：`tweets.enriched_at`、`tweets.status_checked_at`（+索引）、`enrich_snapshots`（+索引）；v0→v11 迁移测试通过。
- [verified] `stats` 增加 `tweet_status`、`enriched`；`doctor` 增加 `tweets_dead`、`enriched`。
- [verified] 真实 API 端到端（临时库 `%TEMP%/xa-e2e`）：匿名 `GET /2/status/20` → HTTP 200，回填 jack / `just setting up my twttr` / `2006-03-21T20:50:14+00:00` / `favorite_count=324992`，FTS 可检索；不存在的 id `1700000000000000000` → 404 → `status=unavailable`；写入前备份存在。
- [verified] `api.fxtwitter.com` 匿名可用：无需注册账户、无需 API key（2026-12-21 实测）；OpenAPI 规范 `GET /2/openapi.json` 可下载（104,990 bytes）。自托管 FxEmbed 需 Cloudflare 账号、可选 X `auth_token`/`ct0` cookie——本项目不采用。
- [verified] `CANDIDATE_AUDIT.md` 已补 `api.fxtwitter.com` 审计条目（只读、无凭据、每推文一次 GET、隐私提示、不自动化）。
- [verified] （沿用）66 个旧测试、userscript 2.6.0 行为测试、真实库 schema v10 迁移与 `verify` 三项 ok 见 `docs/daily__pipeline_reviews/2026-12-19.md`。
- [inferred] 真实库尚未跑 `enrich`；1,342 条 `unknown_author` 与 1,035 条 `media_type=unknown` 等待回填（先 dry-run 看候选数）。

## Blockers and Do-Not-Repeat

- 不要直接导入 v2.2 的 1,202 条文件：104 条 `id` 是 t.co URL，且没有 v2.3 元数据（该文件已在 `inbox/processed/`，run 7 的 104 条错误在 `import_errors`）。
- 只有在 `inspect` 显示 `non_numeric_ids=0` 后才导入。
- 1,342 条 `unknown_author` 与 1,035 条 `media_type=unknown` 来自 10-07 首轮全量导入；现在可先用 `x-archive enrich` 回填，或等一次「全量」重抓补齐。
- 不要裸 SQL 删除 `tweets`/`accounts`；只用 `x-archive prune` / `forget` / `undo` / `clean-quoted`。
- 不要改写 `README.md`。
- 不要假设 `archive_entries.run_id` 能表达“谁还拥有这条目” —— 来源信息在 `entry_runs`（schema 9）。
- 不要再给导入加“整行覆盖”语义：thin 记录会清空已捕获的作者/时间/正文，而本地无法恢复。
- 导入统一走 `scripts/sync.ps1`（record-level 错误会进 `inbox/failed/`），不要手动 `x-archive import` 后把文件直接挪进 `processed/`。
- `enrich` 不得改成自动/后台轮询，也不得向 `api.fxtwitter.com` 发送 cookie、token 或会话头；自托管 FxEmbed（需 X cookie）不采用。
- `tweets.last_checked_at` 在导入/更新时就会被写入，不能当“未巡检”判据；巡检用 `tweets.status_checked_at`。

## One Next Action

- action: 在真实库先 `uv run x-archive enrich`（dry-run 看 `candidates`/`by_category`），确认后 `uv run x-archive enrich --apply`（默认 1s/请求、写入前自动备份）；再 `uv run x-archive stats` / `doctor` 核对 `unknown_author`、`enriched`、`tweets_dead`。
- completion check: 备份文件存在且 `verify` 三项 ok；`enrich` 报告 `errors=0`（或列出 `error_samples` 并重跑）；`stats.unknown_author` 下降；`doctor` 无新增 issue。

## Read First

- `README.md`（产品文档，不改写）
- `Handover Book.md`
- `docs/daily__pipeline_reviews/2026-12-21.md`
- `CANDIDATE_AUDIT.md`（`api.fxtwitter.com` 条目）
- `src/x_local_archive/enrich.py`
- `src/x_local_archive/db.py`（`MIGRATIONS[11]`、`stats`、`doctor`）
- `tests/test_enrich.py`
