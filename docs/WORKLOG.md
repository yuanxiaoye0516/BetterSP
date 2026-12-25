# BetterSP 工作留痕日志 (`WORKLOG.md`)

> 每次重要开发、Bug 修复、实机验证或架构调整均在此留痕，便于随时无缝接手。严禁写入任何真实玩家 UID、密钥或个人隐私。

---

## 2026-12-25 · v0.7.0 独立活动与定时

- 用户确认日常可从零跑通。沿用原配置，活动以独立入口接入，未注册计划，未消费付费资源。新增 Windows 交互式唤醒、加锁和单次调用的新窗口会话。预览通过，锁屏阻断及重叠互斥有测试，未让机器实际睡眠。
- 检索对照五个社区仓库，保留两份 MIT 许可和固定版本，详见[活动说明](ACTIVITIES.md)。未改动 ok-sp、游戏客户端、代理或 OCR 模型。
- 旅馆实机核对 F2 及每周报酬详情均为 1700/3000，前三档已有绿勾。大厅小字漏掉首位 1，已禁止用它判断。实测入驻辉煌岁月 III、保留进度、自动续住。第一间靠近、简化战斗、催化剂及礼宾卡选择通过 MCP 分步完成，保存至选门。补入战斗 HUD 隐藏进度、增益确认亮度与无门时的有限镜头扫描。未跑通多房间、事件和未领周档。
- 红藤实机难度 III 静默廊道打赢三回合，第 4/10 回合落败，获得 30 窥秘度。未花 5 行程领奖。修复低饱和绿色羽毛、外侧选中后偏移及鼠标遮挡。新增基础换牌抽样尚待实机复测。上游双帧样例可确认 11 张手牌及抬起位置 7–11。
- 咖啡从大世界进入并识别峰值锁定，实机完成经典第 3–7 关。第七关 2778 PT，峰值解锁。实测跳过需 6、15、20 行程的可选结算，领取免费首通。修复 16:10 上中下对齐、纯色错误匹配、动画等待、奶泡结束及跳过回读。实机调试由本地识别加 sp_* 执行，热度用短按空格验证，原生逐帧长按仍需在新版服务复测。
- 峰值营业已解锁。第一局 9 单 1128 分，途中因特写漏点提前停，结算 2 箱需 4 行程。补上两帧核对和一次限重试后，第二局自动 14 单 2460 分，4 箱需 8 行程。两局均通过 MCP 选择跳过并退出。结算页动画期间点击无效，补充对同一界面的限定重试。
- 最终回归 `pytest -v` 131 项通过。实机已退出咖啡工坊并确认 MAIN_WORLD。控制台活动窗口构建、每日/每周接口和周一、周日的本机计划预览检查完成。
- 测试用本机 18765 和 18766 运行的进程加载过早期代码。使用最终定时接口前需重启默认服务。后续优先测持续长按、旅馆过门与红藤换牌。


## 2026-12-21 · M0 前期部署与基线痛点定位

- **已完成**：
  - 安装《白银之城》国服官方 PC 启动器 `1.2.8.2416` 至 `D:\白银之城\SilverPalaceLauncherCN`（EV 签名验证通过）。
  - 备份 WinINET 与用户 `NO_PROXY` 至 `D:\白银之城\proxy_bypass_backup.json`，为游戏 CDN（`*.leyuansu.com` / `*.happyelements.*` / `*.happyelement.*` / `*.silverpalace.cn`）配置直连分流。
  - 部署社区 `Els00Qan/ok-sp v0.2.15` 作为早期基线，定位其在 `1462×914`（16:10）窗口下的三大痛点：① 分段纵向压扁破坏模板识别；② UE5 后台吞 `PostMessage` 点击与滚轮；③ 卡死在二级详情页无自愈脱困与慢脑接管通道。
- **决策**：基于 `MaaXYZ/MaaMCP 1.3.0` + `MaaFramework 5.9.2` 独立立项 `BetterSP`。

---

## 2026-12-22 20:25 · M1 `v0.1.0` 双脑架构立项与实机只读验证 (`f36792f`)

- **已完成**：
  - 初始化 Git 仓库 `D:\白银之城\BetterSP`（`main` 分支）与 `.venv`（`Python 3.13.5`）。
  - 集成上游 `MaaMCP 1.3.0`（21 个源码文件 + `AGPL-3.0-or-later` `LICENSE` + `THIRD_PARTY_NOTICES.md`）。
  - 离线部署 `ppocr_v5` ONNX 权重至 `assets/resource/model/ocr/`（不入 Git）。
  - 完成核心模块：`paths.py`、`win32_admin.py`、`perception.py`、`safety.py`、`actuator.py`、`unstuck.py`、`fast_tasks.py`、`server.py`、`cli.py` 与 3 份 Pipeline JSON（`sp_common.json`、`sp_daily.json`、`sp_training.json`）。
  - 提供管理员一键脚本与 `scripts/register_antigravity_mcp.py`（默认不篡改用户全局 `mcp_config.json`）。
  - 创建 Antigravity 工作区技能 `D:\白银之城\.agents\skills\bettersp-operator\SKILL.md`。
- **验证结果**：
  - `pytest -v`：**15 passed**（含 `1280×720`、`1920×1080`、`1462×914` 真实 `ppocr_v5` OCR 与 `Resource.post_bundle` 校验）。
  - 实机只读测试（`SilverPalace` `1462×914` 16:10，管理员权限）：`status` 准确识别 `uipi_blocked: true`；`sense` 零输入捕获 `MAIN_WORLD`（置信度 `0.87`），识别 16 个 HUD 元素并生成 UID 打码 SoM 截图。
- **遗留问题（转入 M2）**：
  - 保存的 SoM 截图已打码左下角 UID，但 OCR JSON `marks[].text` 仍会输出原始数字 `UID:...`，违反零泄露红线。

---

## 2026-12-22 22:00 · M2 `v0.2.0` 隐私脱敏加固、运行态留痕、简化战斗/领奖闭环与交接文档体系

- **已完成**：
  1. **版本升级至 `0.2.0`**（`bettersp/__init__.py`、`pyproject.toml`、`assets/interface.json`）。
  2. **修复 OCR JSON UID 泄露**：在 `bettersp/perception.py` 新增 `redact_uid_text()` 并在 `MaaOcrEngine.recognize()` 内强制脱敏；扩展 `REWARD_SETTLEMENT` 与 `DUNGEON_DETAIL_MAP` 页面锚点词；对本地 `runtime/maa.log` 执行就地扫描脱敏（`MAA_LOG_SCRUBBED_MATCHES=0`）。
  3. **新增脱敏 JSONL 运行态审计日志 (`bettersp/audit.py`)**：按游戏日（04:00 刷新）追加写入 `runtime/logs/audit_YYYY-MM-DD.jsonl`，自动脱敏 UID 与凭据字段；已接入 `SilverPalaceSession`（`connect`/`sense`/`action`）、`escape_to_world`（`recovery`）、`fast_tasks` 与 `combat`（`task`）。
  4. **新增简化战斗校验与副本领奖闭环 (`bettersp/combat.py`)**：
     - `ensure_simplified_combat()`：自动导航 `MAIN_WORLD` → `GAME_MENU` → `SETTINGS` 校验「简化模式」并返回大世界；
     - `run_dungeon_combat_and_claim()`：支持普攻长按脉冲（`hold_mouse_left`）、E/Q 技能轮转、闪避/化解提示响应、双倍/单倍奖励选择、再来一次与预算账单扣减，以及「思维图钉」未解锁副本直传时的安全接管保护；
     - `clear_stamina()` 升级为优先点击「快速移动」并支持 `auto_combat=True` 衔接战斗闭环。
  5. **扩展 Pipeline、MCP 与 CLI**：
     - `assets/resource/pipeline/sp_training.json` 新增 `SP_FastTravelDungeon`、`SP_ClaimDungeonReward`；
     - `server.py` 新增 `sp_recent_audit`、`sp_ensure_simplified_combat`，`sp_run_task` 支持 `verify_combat` 与 `auto_combat`；
     - `cli.py` 新增 `audit` 子命令、`verify_combat` 任务与 `--no-auto-combat` 选项。
  6. **建立完整交接与留痕文档**：新增 `AGENTS.md`（工作区根 + `BetterSP/`）、`docs/ARCHITECTURE.md`、`docs/HANDOVER.md`、`docs/ROADMAP.md`、`docs/WORKLOG.md`、`CHANGELOG.md`，并同步更新 `README.md`、`SKILL.md` 与 `安装与自动化指南.md`。
- **验证结果**：
  - `pytest -v`: **22 passed in 5.03s** (`PYTEST_EXIT=0`); `bettersp-cli status` -> `v0.2.0`, `ocr_model_ready=true`; `bettersp-cli audit` -> `[]`.
- **下一步（M3 交接入口）**：
  - 启动《白银之城》后，运行 `scripts/BetterSP-启动管理员MCP服务.cmd`；
  - 用 `sp_status` → `sp_connect_game` → `sp_sense` 实机验证 `UID:[REDACTED]`；
  - 逐页实机校准 `ensure_simplified_combat` 与 `clear_stamina(dungeon="实战锻炼", budget=60)` 的真实 OCR 文本与等待间隔，再推进 `TrainingBatch` 多目标材料规划器。

---

## 2026-12-23 00:03 · M3 `v0.3.0` 晨间可用版：窗口/QTE 关键修复、全 26 副本规划、冷启动、F8 急停、战报与深色控制台

- **已完成**：
  1. **修复两大实机隐患**：
     - **窗口误识别 Bug (`bettersp/win32_admin.py`)**：此前 `"白银之城" in title` 会误把最小化的官方启动器或浏览器标签当成游戏窗口；现改为 `is_silver_palace_game_window()` 严格校验 `SilverPalaceClient-Win64-Shipping.exe` / `UnrealWindow`，并拆分 `find_silver_palace_launcher_windows()`。
     - **战斗右侧常驻键位误触 QTE Bug (`bettersp/combat.py`)**：新增 `detect_central_combat_qte()` 仅检测画面中央瞬态提示区（`nx ∈ [0.36, 0.64], ny ∈ [0.48, 0.84]`），避免右侧常驻 `化解`/`闪避` 说明图例无限触发闪避/右键。
  2. **全局急停与执行鲁棒性**：
     - 新增 `bettersp/stop_signal.py`（`F8` 全球轮询急停 + `EmergencyStopError`）接入 `SilverPalaceSession` 全部动作；任务退出/急停时自动调用 `release_all_inputs()` 释放鼠标/W 键；
     - `connect()` 新增截图后端自动回退（`FramePool` → `PrintWindow` → `GDI`）；新增 `hold_key()`、`lock_target()`；
     - `PageClassifier` 兼容设置退出后的折叠快捷栏大世界 HUD（仅有「功能轮盘」也识别为 `MAIN_WORLD`）。
  3. **26 副本完整目录与多目标体力规划 (`bettersp/planner.py`)**：
     - 收录 5 大分类 26 个副本（日常筹备/潜质探索/行装整顿/手法积累/重案回顾）、一至六阶难度、共享周本 3 次额度与 `UserConfig` 原子持久化（`runtime/user_config.json`，损坏自动备份 `.corrupt.json`）；
     - `plan_stamina_runs()` 支持多目标队列与剩余 30 点跳过 60 点周本保留给 30 点副本。
  4. **官方启动器冷启动与安全登录 (`bettersp/launcher.py`)**：
     - 自动发现 `D:\白银之城\SilverPalaceLauncherCN\Launcher.exe`；遇密码/验证码/扫码/用户协议立即停手返回 `NEEDS_MANUAL_AUTH`，仅在双按钮齐备时点击「一键登录」并自动处理小月卡。
  5. **战斗闭环升级与晨间战报 (`bettersp/combat.py`, `fast_tasks.py`, `report.py`)**：
     - `ensure_simplified_combat()` 支持 `E` 切设置页签、展开 `经典模式` 下拉框、按 HWND 缓存免重复校验；
     - `run_dungeon_combat_and_claim()` 支持每轮首帧中键锁敌、战后短步 `W` 靠近奖励光点、周本 `0/3` 跳过；
     - `claim_estate_and_dispatch()` 增加花费/加速词拦截；`claim_roam_and_pass()` 支持「已达本周经验上限」跳过及纪事/行录双页领取；
     - 自动生成脱敏中文晨间战报 `runtime/reports/report_<game_day>.md` 与 `latest_report.md`。
  6. **开箱即用深色 Tkinter 控制台 (`bettersp/gui.py`) 与快捷入口**：
     - 新增 `bettersp-gui`、`scripts/BetterSP-可视化控制台.cmd` 与根目录一键入口 `D:\白银之城\启动-BetterSP可视化控制台.cmd`；
     - 同步更新 `scripts/BetterSP-一键双脑清日常.cmd`（运行后直接打印晨间战报）与 `scripts/BetterSP-启动管理员MCP服务.cmd`；
     - MCP 工具扩展至 **17 个 `sp_*` 工具**（新增 `sp_launch_and_enter`、`sp_get_catalog`、`sp_configure_plan`、`sp_get_morning_report`、`sp_stop`）。
- **验证结果**：
  - `pip install --no-build-isolation --no-deps -e .`: **`bettersp 0.3.0`** 安装成功（`PIP_EDITABLE_EXIT=0`）。
  - `pytest -v`: **28 passed in 6.91s**（`PYTEST_EXIT=0`），含真实 `ppocr_v5` 16:9 & 16:10 推理、UID 文本脱敏、启动器/浏览器窗口防误识别、26 副本规划器、登录/月卡门禁、中央 QTE 过滤、`F8` 急停释放按键、战报脱敏与 Tkinter 隐藏窗口冒烟测试。
  - `bettersp-cli status`: `version: "0.3.0"`, `ocr_model_ready: true`, `game_windows: []`（不再误匹配最小化启动器）, `discovered_launcher: "D:\\白银之城\\SilverPalaceLauncherCN\\Launcher.exe"`（`STATUS_EXIT=0`）。
  - `bettersp-cli catalog`: 完整输出 5 类 26 副本与默认 `实战锻炼 × 7份 (210点)` 规划（`CATALOG_EXIT=0`）。
- **未验证边界（需白天开游戏实机确认）**：
  - 今晚未主动拉起 `Launcher.exe` 或弹 UAC，实机点击坐标/页间等待延迟、`PrintWindow`/`FramePool` 截图延迟与 `PostMessage`/`Seize` 升级比例将在明早首次运行时由 `runtime/logs/audit_*.jsonl` 与晨间战报记录，供 M4 针对性微调。

---

## 2026-12-23 22:13 · Hotfix 修复 `.cmd` 启动脚本黑框闪退问题

- **根因定位（已实测复现）**：
  - 4 个 `.cmd` 启动脚本此前误用了 Unix `LF`（`CRLF=0`）换行并包含 `chcp 65001` + UTF-8 中文文本，导致 Windows `cmd.exe` 按字节偏移解析断行错乱（`if errorlevel 1` 被截成 `'rlevel' is not recognized...`），黑框闪一下即退出，GUI 从未被拉起。
- **修复方案**：
  1. 新增统一 Python 启动器 `scripts/launch.py`：接管 `gui` / `daily` / `mcp` 的 `ShellExecuteW("runas")` 提权（用户取消 UAC 时平滑降级为非提权 GUI，不静默消失）、UTF-8 横幅打印、异常落盘 `runtime/logs/gui_crash.log` 与 `MessageBoxW` 报错弹窗。
  2. 将全部 4 个 `.cmd`（根目录 `启动-BetterSP可视化控制台.cmd` 及 `scripts/BetterSP-*.cmd`）重写为 **100% 纯 ASCII + 严格 Windows CRLF (`\r\n`)** 的极薄包装层，并新增 `.gitattributes` 锁定 `*.cmd/*.bat text eol=crlf`。
  3. 加固 `bettersp/gui.py`：增加高分屏 DPI 感知（`SetProcessDpiAwareness(1)`）、通过 `pythonw.exe scripts/launch.py` 无黑框提权重启、主循环异常落盘脱敏日志 + 弹窗提示。
  4. 新增回归测试 `tests/test_launchers.py`：校验纯 ASCII + 严格 CRLF，并通过真实 `cmd.exe /c` 端到端验证 `--dry-run` 与 `pythonw.exe` `--smoke-gui`。
- **验证结果**：
  - `pytest -v`: **31 passed in 16.61s**（`PYTEST_EXIT=0`），含真实 `cmd.exe /c` 端到端调用 4 个 `.cmd` `--dry-run` 与 `启动-BetterSP可视化控制台.cmd --smoke-gui`（输出 `SMOKE_GUI_OK`）。
  - 4 个 `.cmd` 均已逐字节校验：`CRLF=6 | bareLF=0 | ascii=True`。

---

## 2026-12-23 22:30 · `v0.3.1` 实机日志校准：修复 6 个阻碍日常跑通的真实 Bug

- **实机诊断证据**（来源：`runtime/logs/audit_2026-12-23.jsonl` + 两张实机 SoM 图）：
  1. `GAME_MENU` 含 `侦探行令` 瓷贴被误判为 `DETECTIVE_PASS`；
  2. `GAME_MENU` 上 `邮件`/`设置` 是纯图标（无文字），地产瓷贴仅写 `地产`；
  3. `escape_to_world()` 在 UE5 `ESC` 淡出期（仅 3 个标记）误判 `UNKNOWN_MODAL` 并连按 `ESC` 反复开关菜单；
  4. `SETTINGS` 图像页（`图像质量`/`分辨率`/`帧率`）被判为 `UNKNOWN_MODAL`；
  5. `ensure_game_entered()` 在已进游戏但非大世界页面（如设置页/剧情对话）时干等 `UNKNOWN_STARTUP` 满 180s；
  6. GUI 后台任务运行期未实时流式打印审计日志，导致用户以为“卡死不动”。
- **修复内容**：
  - `perception.py`：新增 `GAME_MENU_ANCHORS` / `SETTINGS_ANCHORS` 优先分类规则与 `locate_menu_icon()` 图标相对锚定；
  - `unstuck.py`：`ESC` 大帧差后等待淡出并对 `<=4` 标记过渡帧重感一次，消除双按乒乓；
  - `fast_tasks.py` & `combat.py`：改用图标锚定打开邮件/设置、支持精确瓷贴 `地产`、战斗设置支持点击 `[E]` 左侧图标直跳并放宽至 8 次 `E` 轮询；
  - `launcher.py`：`IN_GAME_PAGES` 直接调 `escape_to_world()` 回大世界，剧情/未知画面连续 4 tick 快速接管退出；
  - `gui.py`：实时流式刷出 `AuditLogger` 新条目、自动显示接管 SoM 预览图，并在非提权运行前发出醒目警告。
- **当前游戏实机状态说明**：诊断期间检测到玩家客户端正停留在剧情对话（`法索·医生：`），按零干扰原则未向实机发键。
- **验证结果**：
  - `pip install --no-build-isolation --no-deps -e .`: **`bettersp 0.3.1`** 安装成功（`PIP_EDITABLE_EXIT=0`）。
  - `pytest -v`: **37 passed in 28.98s**（`PYTEST_EXIT=0`）。

---

## 2026-12-24 00:18 · `v0.3.2` 刷关链路实机校准：修复折返大世界、`F2→历练`、卡片「前往」与计费领奖

- **实机诊断证据**（来源：`2026-12-24 00:07~00:10` 审计日志 + 实机 SoM 图）：
  1. `MAIN_WORLD` 退出设置/F2 后 `功能轮盘 Tab` 偶发漏检，实际可读到 `抓取`/`观察`/`召唤马匹`/`跳跃`/`冲刺`，旧规则判为 `UNKNOWN_MODAL` 导致 `escape_to_world()` 反复按 `ESC`；
  2. `F2_ROAM_TODO` 实机 `历练` 页签在 `ny≈0.243`，旧 ROI `<=0.22` 将其切掉；
  3. `F2_TRAINING_LIST` 直接点了不可点击的标题文字 `实战锻炼` `(508,229)`（`Δ=0.364`），且切到地图页后继续滚轮 `-360` 缩放地图；
  4. 缺少 `进入历练` 按钮与实机结算计费文案（`消耗60获取2倍奖励` / `领取奖励`），且邮件空箱与简化模式右侧下拉被多余点击。
- **修复内容**：
  - `perception.py`：扩展 `MAIN_WORLD` 锚点词、邮件排除 `GAME_MENU`、新增 `find_dungeon_card_go_button()`（兼容卡片网格与列表行布局）；
  - `fast_tasks.py`：放宽 `F2→历练` 搜索范围至 `ny∈[0.12,0.36]`、点击配对 `前往` 按钮并加地图页禁滚保护、`快速移动` 优先且支持 `进入历练` 与 `思维图钉` 拦截；
  - `combat.py`：右侧 `简化模式` 已生效时跳过误点下拉；支持传送后短步靠近门禁、`F 开启历练`、`进入历练` 及区分场内 `F 领取奖励` 与计费弹窗 `获取2倍奖励`/`领取奖励`。
- **验证结果**：
  - `pip install --no-build-isolation --no-deps -e .`: **`bettersp 0.3.2`** 安装成功（`PIP_EDITABLE_EXIT=0`）。
  - `pytest -v`: **41 passed in 18.76s**（`PYTEST_EXIT=0`）。

---

## 2026-12-24 · `v0.4.0` 真双脑落地：内置 VLM 慢脑自动接管 + `F2_TRAINING_LIST` 误判修复

- **实机诊断证据**（来源：`2026-12-24 00:19:23~00:19:54` 审计日志）：
  1. `click(398,178) 历练` 已成功切换页面（标记数 `32 -> 23`，`Δ=14.606`），但因顶栏仍含 `城中漫游`/`历练` 且 OCR 漏检 `动机分析`/`资金筹集`，`PageClassifier` 误判为 `F2_ROAM_TODO`（`0.92`），导致整个选关逻辑被跳过；
  2. `clear_stamina()` 在返回接管结果前先执行了 `escape_to_world()`，导致 `takeover_payload` 保存的是大世界图而非真实卡住页面；
  3. 此前版本在独立 GUI 中未接通任何慢脑闭环（Antigravity `mcp_config.json` 中 `bettersp` 未启用，且无内置 VLM 客户端），运行期实际上只有确定性快脑脚本在跑。
- **修复与新增**：
  - `bettersp/perception.py`：新增 `TRAINING_LIST_ANCHORS` 并在 `F2_ROAM_TODO` 前优先识别 `F2_TRAINING_LIST`；
  - `bettersp/slow_brain.py`：新增零外部依赖 OpenAI 兼容视觉慢脑（`SlowBrainConfig` / `SlowBrainAgent`），仅对本地回环地址绕过系统代理，严格经由 `SilverPalaceSession` 与 `SafetyGuard`/`F8` 执行，且 `to_public_dict()` 永不泄露 `api_key`；
  - `bettersp/fast_tasks.py`：`clear_stamina()` 在脱困前保存真实卡住页面 SoM 图；`run_daily_suite()` 自动加载就绪慢脑并在 `RESOLVED` 后重试当前步骤一次；
  - `bettersp/server.py`：新增 `sp_slow_brain_status`、`sp_configure_slow_brain`（共 **19 个 `sp_*` 工具**）；
  - `bettersp/gui.py`：右侧新增「双脑慢脑接管 (Slow-Brain)」栏（模式一：一键启动管理员 MCP 服务供 Antigravity 接管；模式二：内置 VLM 自动接管配置，Key 掩码输入并仅存本地 `runtime/slow_brain.json`）；
  - `tests/test_v040_dual_brain.py`：新增 7 项回归测试并同步更新 `tests/test_mcp_server.py`。
- **说明**：未擅自修改全局 `C:\Users\28030\.gemini\config\mcp_config.json`，将在回复中征得用户授权后再启用。

---

## 2026-12-24 · `v0.4.1` 实机战斗与进本链路校准：修复门口发呆、超时未出手、进战乱按 `ESC` 与 `Seize` 长按普攻

- **实机诊断证据**（来源：`2026-12-24 00:34:23~00:35:58` 审计日志 + `som_20261224_003537_451_unknown_modal.png` + `som_20261224_003558_583_in_combat.png`）：
  1. `快速移动` 后站在副本门前 `MAIN_WORLD`，左侧任务追踪含 `实战锻炼` + `历练`/`前往`，被 `v0.4.0` 的 `F2_TRAINING_LIST` 抢先匹配，空转约 45s 未按 `W` 靠近门禁；
  2. 点击 `进入历练` 后 2s 即因旧 `max_ticks_per_round=90` 超时，正好卡在沙漏开场动画结束前，一刀未出；
  3. 已在 `IN_COMBAT`（`击败所有敌人: 0/10`）重跑任务时，`clear_stamina()` 调了 `escape_to_world()` 连按 4 次 `ESC` 反复开关暂停菜单；
  4. 地图详情页（`快速移动` + `消耗精力`）于 `00:34:35.859` 被误判为 `REWARD_SETTLEMENT`；战斗期仅用 `0.25s` 短点按且未强制切 `Seize` 前台输入。
- **修复内容**：
  - `bettersp/perception.py`：新增 `WORLD_OR_ENTRY_EXCLUSIONS` 与 `COMBAT_HUD_ANCHORS`，`IN_COMBAT` 提权至 `F2_TRAINING_LIST`/`SETTINGS`/`GAME_MENU` 之前（排除设置页独有词），`REWARD_SETTLEMENT` 排除进本前/战斗中锚点词；
  - `bettersp/actuator.py`：新增 `ensure_seize_for_combat()`（无 `hwnd` 或 UIPI 受阻时自动跳过）；
  - `bettersp/fast_tasks.py`：`clear_stamina()` 检测到 `IN_COMBAT`/`REWARD_SETTLEMENT` 直接衔接战斗领奖，不按 `ESC`；点击进本返回 `ok=False` 前先重感确认是否已进入战斗；
  - `bettersp/combat.py`：`is_billing_or_settlement` 排除进本前与战斗中界面；`max_ticks_per_round` 提升至 `320`、`teleport_steps` 提升至 `8`、点击 `进入历练` 后等待 `1.2s` 淡入；进战切 `Seize` 后使用 `1.0s` 持续长按左键、每 3 tick 轮转 `E`/`Q`，循环间隔压缩至 `0.08s`；
  - `tests/test_v041_combat_calibration.py`：新增 5 项回归测试。

---

## 2026-12-24 19:10 · `v0.5.0` 全链路日常闭环：多轮刷关领奖、3D 奖励信标转向、地产一键派遣与漫游/行令/阶段计划

- **实机诊断证据**（来源：`audit_2026-12-24.jsonl` `18:50:12~18:54:26` + `som_20261224_185412_644_main_world.png`）：
  1. 大招动画隐藏战斗 HUD 导致提前耗尽 `beacon_steps`，战后蓝白奖励光球位于左侧（`cx≈8.6, cy≈222`），角色原地罚站 36s；
  2. 两阶段领奖弹窗顶栏标题也叫 `领取奖励` `(327, 209)`，脚本点中标题未触发切换至第二页 `历练结算`，却误记账 `+60` 并按 `ESC` 退出，导致只打 1 次且未真领到奖；
  3. `城市地产` 左上角收益 `(0.185, 0.106)` 与右上角 `协助总览` `(0.957, 0.153)` 是纯图形控件，无对应 OCR 字面量，旧逻辑直接放弃；
  4. `F2` 未确认打开也未从 `历练` 切回 `城中漫游`，左侧活跃礼盒靠红点识别；`侦探行令` 存在约 `2.85s` 开场动画，旧 `0.8s` 等待导致全空点。
- **社区日常机制核验**：结合网上《白银之城》公测日常攻略与 `ok-sp` 只读基线核对（活跃度冲 100、城市地产收证券+古董币+协助派遣 12h、历练两阶段领奖与 `再来一次`、侦探行令纪事/行录、阶段计划）。
- **修复与新增**：
  - `bettersp/perception.py`：新增 `ESTATE_ANCHORS`、`locate_reward_beacon()`、`has_red_dot()`、`find_roam_milestone_red_dots()`；
  - `bettersp/actuator.py`：新增 `turn_camera(dx, dy)`（`SendInput` 相对转向 + `WM_MOUSEMOVE` 兜底）；
  - `bettersp/combat.py`：拆分 Stage 1/2 领奖弹窗，强制只点右下确认按钮、校验切换成功后再记账并循环点击 `再来一次` 刷满预算；增加战后 `post_combat_peace_ticks >= 3` 防大招误走及奖励光球转向靠近；
  - `bettersp/fast_tasks.py`：完整实现地产收租 + `协助总览` 收取/一键或再次派遣/`召回` 识别/空闲槽派 2 人、`F2` 可靠打开切回漫游领任务+红点礼盒、`侦探行令` 等动画完再领免费档、`阶段计划` 红点领奖；
  - `tests/test_v050_full_daily_loop.py`：新增 5 项全链路回归测试。

---

## 2026-12-25 · v0.6.0 角色材料、断点续刷与日常核验

- 接手 main 的 8f5ccbf。只读 status 识别 v0.5.0、离线 OCR 已就绪、游戏窗口为零。最近 20 条审计两次地产请求均停在 GAME_MENU。对两份已脱敏标注图做本地 OCR，只核对已知菜单标签。两次点击的帧差约 2.2，菜单锚点仍在。
- 阅读 BWiki 入坑、开荒和版本攻略，并核对 GameKee、ok-sp 文档与本机只读实现、BetterGI 路径和剧情设计。汇总到 [GAMEPLAY.md](GAMEPLAY.md)。归纳 SilverWiki 静态来源，未执行或改动参考工程。
- 培养配置新增按角色筛选的材料、缺口、每份预计量、持久目标编号、保底开关。预览、执行、战报共用账单。每日队列和跨天培养分别抵扣已领份数，同周周本共享额度。旧版日总额继续生效。
- 计费前验证价目、余额及普通本选中圆点。确认只发一次，预先写待定记录，明确回执后才合并入账。空白过场、错价、错倍率、标题误点、未核对的重启均有反例。调整旧回放以提供价格、回执和锁敌、普攻两个不同的动作帧。参考控件只读校验在 1152 和 1280 宽画布上均通过。
- 地产按页面变化验证并最多重试一次。未确认漫游 100 档不再报告领满。增加单段跳剧情按钮和 CLI/MCP 任务，分支留人。模型请求上限由全套日常共享，战报显示请求数。修复 175% DPI 下培养、保存与预览按钮被裁切。
- 本机离线可编辑安装 v0.6.0，status 和 catalog 核对版本、21 个角色、18 个有材料数据的副本和 26 个可选副本。pytest -v 全套 **83 passed in 12.40s**，含实际离线 OCR、Maa 资源、启动脚本、Tk 控件保存、打断与账单恢复。运行文件均未加入 Git。
- 未启动客户端、未发游戏输入、未连接模型。待授权实机核对地产入口、普通和周本结算行、跨页难度与活跃读数。尚无自动背包盘点、活动一条龙、全地图定位或机关路线。配置与账单按单账号单进程使用。


## 2026-12-25 · 国服日常实机测试和管家入口核验

- 接手 main 74a0640，按授权使用官方客户端和项目管理员 MCP。16:10 归一化帧 1152×720。未改保存的用户配置，未操作充值、抽卡、购买精力、消耗恢复道具、买房、升级或召回。日常视觉模型请求为零。游戏中途退出后重新连接，未把两次之间的账号进度计为程序成绩。
- 标题页遇到资源完整性检查、着色器加载和拆分的英文入口。PostMessage 在动画中产生帧差却没进游戏。实测切换 Seize 后进入，新增停留重试和切换上限，延长过场容忍时间。启动器冷启动到日常全程无人干预还需重测。简化模式说明里提到经典模式，改为读取右侧选择框。实机复测设置返回成功。
- 邮件灰色按钮加邮件页标识判空。地产片头需要等待，收益浮标下的数值区可点，到账后出现五分钟冷却。早间经 MCP 分步选择两张低等级角色卡开始 12 小时协助，见到协助开始、1/1、倒计时和召回。新流程实测收收益和跳过在岗，首次编队通过合成回放。未等待到期续派。中心环塔提示待探索，无法执行扫荡，资料和实测边界见 GAMEPLAY。
- 早间第一场战后对墙超时，无领奖。第二场分步修正方向，识别 x60 和小圆点后完成双倍实领。中午复测时发现居中且有距离的图标也会被误当作身后，调整方向后光球靠近，队伍生命恢复。悬停价格使 30 误读成 3Q，改点同一行空白，严格原价复核后实领 30。新逻辑只在世界 HUD 恢复后导航，结合白色标志、光球和视野位置，限制步数。
- 早间从右侧任务一次领到 70，左侧一次领到 20、40、60 档。中午再进时已经 210 点且五档全勾。程序领完采集和空闲行程两项已完成任务后为 260 点。已领最高档可独立识别。行令只操作免费一键收取，另见行录 15 级已勾。阶段计划检查时没有发现可领取项。
- 中午总预算 90 重跑，账本已用完，脚本按预期跳过战斗。随后以总上限 120，从大世界运行一轮日常，依次通过邮件、实战锻炼、自动战后寻路、交互和单倍结算、地产、漫游、行令与阶段计划检查，返回 MAIN_WORLD。本轮 30，全天实领 60 + 30 + 30，无待核对。测试由本地工作树执行流程，经已授权 MCP 传递输入，最后一轮普攻为连续短按，没有中键锁敌和右键化解。原生长按与新寻路还需结合验证。未验证从零足迹到满档的连续无人流程。
- 旧版测试曾覆盖正式战报，依据最后一轮真实返回和本地账本恢复当日及最新战报。新增测试目录隔离，最终 pytest -v **100 passed in 29.42s**，两份战报和账本的测试前后哈希一致。仅提交代码、测试和文档。保留本地运行文件，不纳入 Git。
