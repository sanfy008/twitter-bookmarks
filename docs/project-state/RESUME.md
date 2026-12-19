---
updated: 2026-12-19T10:00:00+08:00
session: S-20261219-1000
project_version: v0.5.0
status: active
evidence_level: mixed
---

# Resume Card

## Current Contract

- Goal: 在本地把 X 书签/点赞沉淀为可离线检索、可验证备份、可长期维护的归档；数据可信、中文可检索、迁移可验证。
- Scope / non-goals: 只读采集（不读 cookie、不调用 X 写接口）；手动、低频、可停止；不下载媒体、不做无人值守后台抓取、不上传数据。
- Constraints: Python 3.12 + uv；Windows PowerShell 5.1；SQLite FTS5；`data/`、`backups/`、`inbox/` 私有且 Git 忽略；用户要求保留现有 `README.md`，不改写。
- Acceptance check: `pytest` 全绿、`node scripts/check-userscript.mjs` 通过、`ruff check` / `ruff format --check` 通过、`x-archive verify` 三项 `ok`；新导出经 `x-archive inspect` 后 `non_numeric_ids=0`、`empty_text=0`、`unknown_author=0`、`declared.newest_id/oldest_id == actual`，且导出只含主推文（不含引用推文）。

## Verified State

- [verified] 62 个 Python 测试通过 — `uv run pytest`，2026-12-19（新增 `tests/test_clean_quoted.py` 5 个）。
- [verified] 采集器行为测试通过 — `node scripts/check-userscript.mjs`（新增导出过滤、`oldest_id`/`newest_id`、folder 键隔离、路由切换、`collectedCount` 断言）。
- [verified] `ruff check` 与 `ruff format --check` 均通过（25 files）。
- [verified] userscript 2.5.0：`exportData` 只导出 `_isPrimary !== false` 的主推文；`oldest_id`/`newest_id`/`seenIds` 都来自主推文；`collectedCount` 只统计主推文。
- [verified] 书签文件夹状态隔离：`breakpointKey`/`seenIdsKey` 带 `_folder_<id>` 后缀，`draftStore.key` 为 `${type}:${account}:${folderId || 'root'}`；根时间线保留旧键名与旧草稿回退。
- [verified] SPA 路由监听（`pushState`/`replaceState`/`popstate`）已接入：切换路由同步 `currentFolderId`、重挂 widget、恢复草稿；抓取中切文件夹/离开页面会停止抓取。
- [verified] ego-browser 真实浏览器 E2E 两轮通过（本地 fixture + 真实 fetch hook + 导出按钮）：导出 3 条主推文（引用推文 `1600000000000000003` 被排除）、`oldest_id=1700000000000000001`、`newest_id=1800000000000000002`、UI 计数 `3`、folder 键隔离、回根路径恢复。
- [verified] 新增 `x-archive clean-quoted --exports <dir> [--apply] [--backup-dir backups]`：从导出文件重建主推文集合（引用推文紧跟引用者），dry-run 默认，`--apply` 前自动备份。
- [verified] 真实库清理：dry-run `candidates=207 / protected_primary=153 / leaks=54`（bookmark 36 + like 18，来自 run 8/9/10）；`--apply` 后 `entries_removed=54`、`orphan_tweets_removed=40`，备份 `backups/x-archive-archive-20261219-095832.sqlite3`；清理后 `tweets 2865→2825`、`bookmarks 2485→2449`、`likes 938→920`、`media 2209→2178`；`verify` 三项 ok；再跑 dry-run `leaks=0`。
- [verified] `doctor` 新增 `import_errors` 计数与 warning（当前库 104 条，来自 run 7 的 v2.2 文件）。
- [verified] 最近一次导出/入库停在 2026-11-16 15:24（审计时 32.7 天前）；`inbox/` 与 `~/Downloads` 无待处理文件。
- [inferred] 10-07 / 10-21 旧导出没有 `relations` 字段，其中 153 条「被引用但无法证明」的条目保持原样；GitHub Actions 首次运行结果仍未确认。

## Blockers and Do-Not-Repeat

- 不要直接导入 v2.2 的 1,202 条文件：104 条 `id` 是 t.co URL，且没有 v2.3 元数据（该文件已在 `inbox/processed/`，run 7 的 104 条错误在 `import_errors`）。
- 只有在 `inspect` 显示 `non_numeric_ids=0` 后才导入。
- 1,342 条 `unknown_author` 与 1,035 条 `media_type=unknown` 来自 10-07 首轮全量导入，需一次「全量」重抓才能补齐。
- 不要裸 SQL 删除 `tweets`/`accounts`；只用 `x-archive prune` / `forget` / `undo` / `clean-quoted`。
- 不要改写 `README.md`。
- 不要假设 `archive_entries.run_id` 能表达“谁还拥有这条目” —— 来源信息在 `entry_runs`（schema 9）。
- 不要再给导入加“整行覆盖”语义：thin 记录会清空已捕获的作者/时间/正文，而本地无法恢复。
- 导入统一走 `scripts/sync.ps1`（record-level 错误会进 `inbox/failed/`），不要手动 `x-archive import` 后把文件直接挪进 `processed/`。

## One Next Action

- action: 用 userscript 2.5.0 在真实 X 页面重新抓一轮（`/i/history`、`/i/history/likes`，需要时加 `/i/bookmarks/<folder>`），先 `x-archive inspect`，再 `scripts/sync.ps1`。
- completion check: 导出只含主推文（无 `quoted_id` 指向的条目混入）、`oldest_id` 是主推文最小 id、`inspect` 的 `non_numeric_ids=0`/`unknown_author=0`、`doctor` 的 `import_errors` 不增加；之后再确认 GitHub Actions 是否运行。

## Read First

- `README.md`（产品文档，不改写）
- `Handover Book.md`
- `docs/daily__pipeline_reviews/2026-12-19.md`
- `scripts/x-archive-sync.user.js`（`exportData`、`syncRouteContext`、`folderScope`）
- `src/x_local_archive/db.py`（`clean_quoted_leaks`、`_export_primary_ids`、`_update_tweet`、`undo_run`）
- `src/x_local_archive/export.py`
