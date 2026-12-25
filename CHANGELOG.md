# Changelog

All notable changes to `BetterSP` will be documented in this file.

## [0.7.0] - 2026-12-25 活动与唤醒

- 控制台、CLI 和 MCP 增加旅馆每周报酬与房间流程、经典前置与峰值营业、红藤连续出牌。付费、补充和消耗行程领奖均不自动执行。
- 增加独立 Windows 唤醒计划、交互桌面检查、跨进程任务互斥及旧服务拒绝执行。详见[活动说明](docs/ACTIVITIES.md)。

### 国服实机校准

- 标题动画、资源校验、着色器编译和进入游戏后的等待分别处理。检查简化战斗时忽略经典模式的伤害对比说明。
- 地产等待片头结束，定位收益数值和冷却，按协助在岗、首次派遣和再次派遣分别处理。首次编队核对两张角色卡、序号、时长和派遣回执。邮件区分禁用按钮和投递失败。
- 战后只在大世界找奖励，结合屏幕边缘图标和光球调整方向并限制步数。计费行点击避开价格数字，校验单倍或双倍圆点、价格、余额和回执。
- 足迹按实际数字读取，支持超过 100 和一次领取多档，战报区分已领和本轮领取。隔离回归测试战报目录。
- 增加受大世界页面、动作白名单和幅度限制的 `sp_field_step`。按住按键或鼠标期间持续检查 F8。管理员启动脚本支持指定备用测试端口 18766，默认仍使用 18765。

## [0.6.0] - 2026-12-25

- 增加角色与材料选择、每日上限、跨天培养进度、周本共享额度、剩余预算保底开关和待定领奖核对。CLI 与 MCP 目录返回来源和扣除已领份数后的分配。
- 校验领取价格、余额、普通本选中圆点和回执，确认点击只发送一次。恢复时不重复计算已领目标。
- 地产入口按页面验证重试，漫游最高档未确认时战报提示。加入显式单段剧情跳过与日常模型请求总上限。修复高 DPI 下队列按钮不可见。
- [玩法清单与验证边界](docs/GAMEPLAY.md)列出待实机校准项目。

## [0.5.0] - 2026-12-24

### Added & Fixed (Full Daily Closed-Loop Release from `18:50–18:54` Live Audit)
- **Two-Stage Dungeon Claim & Multi-Round Repeat (`bettersp/combat.py`)**:
  - Separated Stage 1 (`历练领取页`) from Stage 2 (`历练结算`). Fixed clicking the top modal header `领取奖励` (`(327, 209)`) instead of the real bottom-right confirm button (`(678, 492)` / fallback `(0.589, 0.705)`).
  - Polls up to `8` checks for Stage 2 transition before billing stamina (with one retry at check 4); refuses false billing if Stage 1 never transitions.
  - Supports right-side multiplier radio selection, live stamina capping via `extract_stamina_balance()`, multi-round `再来一次` / `继续挑战` looping until budget is fully spent (`max_rounds=12`), and non-double-billing resume on Stage 2 receipts.
- **3D Post-Combat Reward Beacon Approach (`bettersp/perception.py`, `bettersp/actuator.py`, `bettersp/combat.py`)**:
  - Added `locate_reward_beacon()` (blue-white glowing beacon detector masking minimap and right shortcut HUD; verified on `som_20261224_185412_644_main_world.png`).
  - Added `SilverPalaceSession.turn_camera()` (relative Win32 `SendInput` yaw with `WM_MOUSEMOVE` fallback).
  - Waits `post_combat_peace_ticks >= 3` before searching so brief Ultimate animations hiding combat HUD no longer burn walking steps, then turns toward the beacon or sweeps 360°.
- **Complete City Estate & One-Click Assist Dispatch (`bettersp/perception.py`, `bettersp/fast_tasks.py`)**:
  - Expanded `ESTATE_ANCHORS` (`房产证券`, `协助总览`, `协助编队`, `一键派遣`, `再次派遣`, `开始协助`).
  - Rewrote `claim_estate_and_dispatch()` to wait for `GAME_MENU -> ESTATE` transition, claim the top-left graphical passive income widget (`(0.185, 0.106)`), dismiss `已获得` popups, open the top-right Assist Overview (`(0.957, 0.153)`), collect completed rewards, trigger one-click/repeat dispatch (`一键派遣`/`再次派遣`/`一键协助` or `协助报告`), recognize active teams (`召回` -> busy/complete), or dispatch 2 characters on idle slots — while still hard-blocking paid/acceleration keywords.
- **F2 Roam 100-Activity Red Dots, Detective Pass Animation Wait & Stage Plan (`bettersp/perception.py`, `bettersp/fast_tasks.py`)**:
  - Added `has_red_dot()` and `find_roam_milestone_red_dots()` for left-side `20/40/60/80/100` activity gift boxes.
  - `claim_roam_and_pass()` verifies `F2` actually opened (fallback `ESC -> 待办事项`), switches from `历练` to `城中漫游`, claims exact right-side `领取` task rows + red-dot milestone gifts, waits up to `~4.4s` for `侦探行令`'s `~2.85s` opening animation before claiming `纪事` (respecting weekly XP cap) and `行录` free tiers, and checks `阶段计划` when a red dot is visible.

## [0.4.1] - 2026-12-24

### Fixed (Live Combat & Dungeon-Entry Calibration from `00:34:23–00:35:58` Audit)
- **45s Freeze at Dungeon Gate (`bettersp/perception.py`)**: After `快速移动`, standing in `MAIN_WORLD` facing the dungeon hourglass gate showed `实战锻炼` + `历练`/`前往` in the quest tracker, triggering `v0.4.0`'s `F2_TRAINING_LIST` rule before `MAIN_WORLD`. Added `WORLD_OR_ENTRY_EXCLUSIONS` (`功能轮盘`, `召唤马匹`, `下马`, `抓取`, `观察`, `冲刺`, `跳跃`, `开启历练`, `进入历练`, `快速移动`, `开始战斗`, `击败所有敌人`) to exclude world and entry screens from `F2_TRAINING_LIST`.
- **`IN_COMBAT` Priority & `REWARD_SETTLEMENT` Guard (`bettersp/perception.py`, `bettersp/combat.py`)**: Added high-priority `IN_COMBAT` classification (recognizing `击败所有敌人`, `2+` combat HUD anchors, or `简化模式` + combat anchor while excluding `SETTINGS`-only screens) and guarded `REWARD_SETTLEMENT` / `is_billing_or_settlement` against pre-entry/combat screens containing `快速移动` / `进入历练` / `开启历练` / `思维图钉` / `击败所有敌人`.
- **Direct Combat Resume (`bettersp/fast_tasks.py`)**: When `clear_stamina()` starts while already in `IN_COMBAT` or `REWARD_SETTLEMENT`, it immediately hands off to `run_dungeon_combat_and_claim()` instead of calling `escape_to_world()` and toggling the pause menu with `ESC`. Also re-senses if `go_res` fails in case combat already began.
- **Foreground `Seize` Input & Sustained Attacks (`bettersp/actuator.py`, `bettersp/combat.py`)**: Added `SilverPalaceSession.ensure_seize_for_combat()` (no-op for headless mock controllers and UIPI-blocked sessions), raised `max_ticks_per_round` from `90` to `320`, increased post-`进入历练` fade settle delay to `1.2s`, extended `teleport_steps` from `5` to `8`, switched Simplified Mode basic attacks to sustained `1.0s` LMB holds with `E`/`Q` rotation every 3 ticks and tighter `0.08s` loop pacing.

## [0.4.0] - 2026-12-24

### Added (True Dual-Brain Release)
- **Built-in Vision Slow-Brain Agent (`bettersp/slow_brain.py`)**: Zero-extra-dependency (`urllib.request`) OpenAI-compatible VLM client (`SlowBrainConfig`, `SlowBrainAgent`) that automatically takes over on `NEEDS_SLOW_BRAIN_TAKEOVER` using the UID-masked SoM screenshot + `[#mark_id]` OCR list, strictly guarded by `SafetyGuard` and `F8` emergency stop. Bypasses system proxy only for loopback endpoints (`127.0.0.1` / `localhost` / `::1`) and never leaks `api_key` in `to_public_dict()`, MCP payloads, or logs.
- **Auto-Takeover Retry Loop (`bettersp/fast_tasks.py`)**: `run_daily_suite()` auto-loads `runtime/slow_brain.json` (when enabled and ready), calls `SlowBrainAgent.takeover()` on `NEEDS_SLOW_BRAIN_TAKEOVER`, and retries the interrupted step once upon `RESOLVED`.
- **Dual-Brain Control Panel in GUI (`bettersp/gui.py`)**: Added a compact **双脑慢脑接管 (Slow-Brain)** bar supporting BOTH modes: ① 1-click launch of elevated local MCP daemon (`127.0.0.1:18765/mcp`) for Antigravity takeover; ② built-in VLM auto-takeover configuration (`Base URL`, `Model`, masked `API Key`) persisted locally in `runtime/slow_brain.json` (git-ignored). Also streams `slow_brain` audit entries into the live log.
- **MCP Tools (`bettersp/server.py`)**: Added `sp_slow_brain_status` and `sp_configure_slow_brain` (now **19 `sp_*` tools**).

### Fixed (`00:19:26` Live Dungeon Bug)
- **`F2_TRAINING_LIST` Misclassified as `F2_ROAM_TODO` (`bettersp/perception.py`)**: Because `城中漫游` and `历练` remain visible in the top tab bar across all `F2` sub-tabs, missing `动机分析`/`资金筹集` (or opening another category like `潜质探索` / `行装整顿` / `手法积累` / `重案回顾`) misclassified `F2_TRAINING_LIST` as `F2_ROAM_TODO` and skipped dungeon selection entirely. Added `TRAINING_LIST_ANCHORS` prioritized ahead of `F2_ROAM_TODO`.
- **Stuck-Screen SoM Overwrite (`bettersp/fast_tasks.py`)**: `clear_stamina()` now captures `stuck_payload` **before** calling `escape_to_world()` when failing to find a travel/entry button, preserving the actual stuck page screenshot for Slow-Brain inspection.

## [0.3.2] - 2026-12-24

### Fixed (Dungeon Farming & Folded-HUD Live Calibration)
- **Folded `MAIN_WORLD` HUD Classification (`bettersp/perception.py`)**: Added real exploration HUD anchors (`召唤马匹`, `下马`, `抓取`, `观察`, `缓行`, `冲刺`, `跳跃`) so exiting `SETTINGS`/`F2` recognizes `MAIN_WORLD` even when `功能轮盘 Tab` is obscured.
- **`F2 -> 历练` Tab ROI (`bettersp/fast_tasks.py`)**: Expanded search band from `ny <= 0.22` to `0.12 <= ny <= 0.36` (real `历练` tab sits at `ny ≈ 0.243` on `1152×720`).
- **Dungeon Card `前往` Pairing & Map-Scroll Guard (`bettersp/perception.py`, `fast_tasks.py`)**: Added `find_dungeon_card_go_button()` to pair dungeon titles with their clickable `前往` button (supports both card-grid and list-row layouts), and stopped scrolling immediately upon leaving `F2_TRAINING_LIST` so it never zooms the Map.
- **Real Entry & Billing Loop (`bettersp/combat.py`, `fast_tasks.py`)**: Added `"进入历练"`, `"快速移动"` teleport settle, gate approach walk (`W`), `F` prompt disambiguation for in-arena `F 领取奖励`, and real multiplier billing labels (`获取2倍奖励` / `领取奖励`).
- **Mail & Combat Settings Minor Fixes (`perception.py`, `fast_tasks.py`, `combat.py`)**: Excluded `领取全部`/`删除已读` from `GAME_MENU` rule; disabled unnecessary `Seize` escalation for empty inbox `领取全部`; skipped clicking `简化模式` when already active on the right dropdown (`nx >= 0.65`).

## [0.3.1] - 2026-12-23

### Fixed (Live-Game Calibration)
- **`GAME_MENU` vs `DETECTIVE_PASS` Misclassification (`bettersp/perception.py`)**: Real Esc menu tiles include `侦探行令` and `地产`, which previously triggered `DETECTIVE_PASS`. Added `GAME_MENU_ANCHORS` priority matching (requires 3+ tiles, excludes `一键收取`/`本周经验`).
- **`SETTINGS` Graphics Tab Recognition (`bettersp/perception.py`)**: Added `SETTINGS_ANCHORS` (`图像质量`, `显示模式`, `分辨率`, `帧率`, `垂直同步`, `当前设备负载`, etc.) so opening Settings no longer reports `UNKNOWN_MODAL`.
- **Icon-Only Mail / Settings Buttons & `地产` Tile (`bettersp/perception.py`, `fast_tasks.py`, `combat.py`)**: Added `locate_menu_icon()` anchored dynamically above Row 1 tiles on `GAME_MENU` (falling back to literal OCR text when present), fixed Estate matching for the exact tile label `地产`, and added direct Combat Settings tab jump (left of top-bar `[E]`) + 8-step `E` cycling.
- **`escape_to_world()` Fade-In Ping-Pong (`bettersp/unstuck.py`)**: Added post-`ESC` settle delay and single re-sense guard for transient `<=4`-mark fade-in frames so `Esc` no longer re-opens `GAME_MENU`.
- **`ensure_game_entered()` 180s Hang on In-Game Pages (`bettersp/launcher.py`)**: Immediately calls `escape_to_world()` when started on any `IN_GAME_PAGES` screen, and fast-fails after 4 ticks on dialogue/unknown overlays with an annotated SoM takeover payload.
- **GUI Silent Execution (`bettersp/gui.py`)**: Added real-time streaming of new `AuditLogger` entries into the log pane, automatic SoM preview updates on takeover/sense, and a prominent non-admin UIPI warning when starting a task without elevation.

## [0.3.0] - 2026-12-23

### Fixed (2026-12-23 Launcher Hotfix)
- Fixed `.cmd` black-box flash-and-exit bug caused by bare LF line endings + UTF-8 Chinese text in Windows `cmd.exe`: rewrote all 4 `.cmd` wrappers as pure-ASCII strict-CRLF (`\r\n`) shims delegating to `scripts/launch.py` (handles UAC elevation with graceful non-admin fallback, UTF-8 console output, redacted `runtime/logs/gui_crash.log`, and `MessageBoxW` error popups).
- Added `.gitattributes` enforcing `eol=crlf` for `*.cmd` and `*.bat`.
- Hardened `bettersp/gui.py` with Windows DPI awareness (`SetProcessDpiAwareness(1)`), console-free `pythonw.exe` admin relaunch, and crash-log/dialog fallback.
- Added `tests/test_launchers.py` verifying pure-ASCII CRLF encoding and real `cmd.exe /c` execution (`--dry-run` and `--smoke-gui`).

### Added
- `bettersp/stop_signal.py`: Global `F8` emergency stop controller (`StopController`, `EmergencyStopError`) integrated across all `SilverPalaceSession` actions with automatic `release_all_inputs()` cleanup.
- `bettersp/planner.py`: Full 5-category / 26-dungeon Silver Palace catalog (`DUNGEON_GROUPS`, `TIER_LABELS`, `PREP_MATERIAL_LABELS`), persistent `UserConfig` (`runtime/user_config.json`, atomic save + `.corrupt.json` fallback), and `plan_stamina_runs()` supporting multi-goal queues and shared weekly boss quota (`3`).
- `bettersp/launcher.py`: Official launcher discovery (`discover_launcher_path`), safe login/monthly-card classifier (`classify_startup_screen`, never types passwords/captchas/agreements), and `ensure_game_entered()` cold-start flow.
- `bettersp/report.py`: Redacted Chinese Morning Battle Report generator (`runtime/reports/report_<game_day>.md` and `latest_report.md`).
- `bettersp/gui.py`: Dark-mode Tkinter Control Center (`bettersp-gui`, `scripts/BetterSP-可视化控制台.cmd`, and workspace shortcut `D:\白银之城\启动-BetterSP可视化控制台.cmd`) featuring Admin status/relaunch, 26-dungeon multi-goal queue, live UID-masked SoM preview, `F8` stop, and Morning Battle Report viewer.
- MCP tools: `sp_launch_and_enter`, `sp_get_catalog`, `sp_configure_plan`, `sp_get_morning_report`, `sp_stop` (total **17 `sp_*` tools** + upstream `MaaMCP 1.3.0`).
- CLI commands: `bettersp-cli gui`, `catalog`, `report`, `launch`, and `--use-config` / `--tier` flags on `run`.
- `SilverPalaceSession.hold_key()`, `lock_target()`, `release_all_inputs()`, and automatic screencap backend fallback (`FramePool` -> `PrintWindow` -> `GDI`).

### Fixed
- **False Window Match Bug (`bettersp/win32_admin.py`)**: Replaced loose `"白银之城" in title` matching with strict `is_silver_palace_game_window()` (matching `SilverPalaceClient-Win64-Shipping.exe` / `UnrealWindow`) and separated `find_silver_palace_launcher_windows()`, preventing minimized Launcher or browser tabs from being mistaken for the game client.
- **Combat QTE False Triggers (`bettersp/combat.py`)**: Added `detect_central_combat_qte()` restricted to the central transient QTE zone (`0.36..0.64, 0.48..0.84`) so permanent right-side HUD legends no longer trigger continuous parry/dodge spam.
- **Folded Main-World HUD (`bettersp/perception.py`)**: Added fallback `MAIN_WORLD` classification when `功能轮盘` is visible after closing Combat Settings.
- **Combat Settings Dropdowns & Post-Battle Beacon**: `ensure_simplified_combat()` now cycles top settings tabs with `E` and expands `经典模式` dropdowns; `run_dungeon_combat_and_claim()` now locks target once per round, walks forward after combat to trigger reward beacon, and enforces weekly `0/3` quota guard.

## [0.2.0] - 2026-12-22

### Security
- Added `redact_uid_text()` in `bettersp/perception.py` and applied it to every `OcrBox.text` emitted by `MaaOcrEngine.recognize()` so numeric player UIDs never leak into JSON, stdout, logs, or MCP payloads.
- Added recursive UID and credential redaction (`sanitize_audit_value`) in `bettersp/audit.py`.

### Added
- `bettersp/audit.py`: Game-day-partitioned (04:00 rollover) append-only JSONL runtime audit logger (`runtime/logs/audit_YYYY-MM-DD.jsonl`) with `tail(limit, kind)`.
- `bettersp/combat.py`: `ensure_simplified_combat()` and `run_dungeon_combat_and_claim()` supporting multiplier selection (`双倍`/`单倍`), retry loop, `DailyLedger` billing, and `思维图钉` un-unlocked blind-walk guard.
- `SilverPalaceSession.hold_mouse_left()` for timed basic-attack hold pulses during simplified combat.
- Pipeline nodes `SP_FastTravelDungeon` and `SP_ClaimDungeonReward` in `assets/resource/pipeline/sp_training.json`.
- MCP tools `sp_recent_audit` and `sp_ensure_simplified_combat`; CLI subcommand `bettersp-cli audit`, task `verify_combat`, and flag `--no-auto-combat`.
- Complete handover and traceability docs: `AGENTS.md`, `docs/ARCHITECTURE.md`, `docs/HANDOVER.md`, `docs/ROADMAP.md`, `docs/WORKLOG.md`, and `CHANGELOG.md`.

### Changed
- `clear_stamina()` now prefers `快速移动` before `前往` and invokes `run_dungeon_combat_and_claim()` when `auto_combat=True`.
- Expanded `REWARD_SETTLEMENT` and `DUNGEON_DETAIL_MAP` OCR anchors in `PAGE_RULES`.
- Wired `AuditLogger` into `SilverPalaceSession`, `escape_to_world`, and `run_daily_suite`.

## [0.1.0] - 2026-12-22

### Added
- Initial `BetterSP` dual-brain automation and MCP server scaffold built on upstream `MaaMCP 1.3.0` (`AGPL-3.0-or-later`) and `MaaFramework 5.9.2`.
- Dual-transport MCP serving (`stdio` + loopback `streamable-http` `127.0.0.1:18765/mcp`) for elevated Windows UIPI bridging.
- Offline `ppocr_v5` perception with normalized `[0..1]` coordinates, 13-state `PageClassifier`, Set-of-Mark (`[#id]`) rendering, and bottom-left UID pixel masking.
- Closed-loop Win32 actuator with frame-delta verification and 3-tier input escalation (`PostMessage` -> `PostMessageWithCursorPos` -> `Seize`).
- Self-healing `escape_to_world()` recovery engine and server-side `SafetyGuard` + atomic `DailyLedger`.
- Initial test suite (`15 passed`), one-click Admin `.cmd` launchers, and Antigravity operator skill.
