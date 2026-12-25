# BetterSP 系统架构与决策记录 (`ARCHITECTURE.md`)

## 1. 双脑架构总览

```mermaid
flowchart LR
    subgraph SlowBrain["慢脑 Slow-Brain (LLM / VLM)"]
        AG["Antigravity / MCP Client"]
    end

    subgraph Bridge["双传输 MCP 服务层 (bettersp/server.py)"]
        STDIO["stdio (非提权场景)"]
        HTTP["streamable-http 127.0.0.1:18765/mcp (管理员提权绕过 UIPI 隔离)"]
        MAAMCP["上游 MaaMCP 1.3.0 工具集"]
        SPTOOLS["BetterSP 19 个 sp_* 双脑工具"]
    end

    subgraph FastBrain["快脑 Fast-Brain (bettersp/)"]
        TASKS["fast_tasks.py 日常编排"]
        COMBAT["combat.py 简化模式校验与副本战斗/领奖"]
        UNSTUCK["unstuck.py 自愈脱困引擎"]
        PERCEPT["perception.py ppocr_v5 + 13态分类 + SoM"]
        SAFETY["safety.py SafetyGuard + DailyLedger"]
        AUDIT["audit.py 脱敏 JSONL 审计日志"]
        ACT["actuator.py 闭环视觉校验 + 三级输入升级"]
    end

    subgraph Game["《白银之城》PC 客户端 (UE5, 管理员权限)"]
        WIN["Win32Controller (FramePool 截图 / PostMessage→Seize)"]
    end

    AG <--> HTTP
    AG <--> STDIO
    HTTP --> SPTOOLS
    HTTP --> MAAMCP
    STDIO --> SPTOOLS
    SPTOOLS --> TASKS
    SPTOOLS --> COMBAT
    SPTOOLS --> UNSTUCK
    SPTOOLS --> PERCEPT
    SPTOOLS --> AUDIT
    TASKS --> COMBAT
    TASKS --> UNSTUCK
    COMBAT --> ACT
    UNSTUCK --> ACT
    ACT --> SAFETY
    ACT --> PERCEPT
    ACT --> AUDIT
    ACT <--> WIN
```

## 2. 三级输入自动升级闭环

```mermaid
flowchart TD
    A["发起点击 / 滚轮 / 按键"] --> B{"UIPI 阻断?"}
    B -- "是" --> B1["返回 blocked=True (UIPI_BLOCKED)"]
    B -- "否" --> C{"SafetyGuard 校验"}
    C -- "拦截" --> C1["返回 BLOCKED_BY_SAFETY_GUARD"]
    C -- "放行" --> D["截取动作前帧 before"]
    D --> E["Tier 1: PostMessage"]
    E --> F{"frame_delta >= 阈值?"}
    F -- "是" --> OK["返回 ok=True 并写审计日志"]
    F -- "否" --> G["Tier 2: PostMessageWithCursorPos"]
    G --> H{"frame_delta >= 阈值?"}
    H -- "是" --> OK
    H -- "否" --> I["Tier 3: Seize (前台抢占兜底)"]
    I --> J{"frame_delta >= 阈值?"}
    J -- "是" --> OK
    J -- "否" --> FAIL["返回 ok=False (供上层触发脱困或慢脑接管)"]
```

## 3. 模块清单

| 模块 | 职责 |
| --- | --- |
| `bettersp/paths.py` | 统一路径管理、运行时目录初始化、`ppocr_v5` 权重离线桥接到上游 `maa_mcp` |
| `bettersp/win32_admin.py` | 游戏窗口枚举、客户区/DPI/宽高比采样、UIPI 权限差距诊断、左下角 UID 像素打码 `mask_uid_region()` |
| `bettersp/perception.py` | `MaaOcrEngine`（`MaaFramework` `ppocr_v5` `JOCR`）、`redact_uid_text()`、13 态 `PageClassifier`、`extract_stamina_balance()`、SoM `[#mark_id]` 标注图渲染、`compute_frame_delta()` |
| `bettersp/safety.py` | 服务端硬护栏 `SafetyGuard`（拦截充值/抽卡/付费解锁/买体力/销毁）、原子持久化账单 `DailyLedger`（04:00 游戏日切换） |
| `bettersp/audit.py` | `AuditLogger` 追加式脱敏 JSONL 审计日志（`runtime/logs/audit_YYYY-MM-DD.jsonl`），支持 `tail(limit, kind)` 查询 |
| `bettersp/actuator.py` | `SilverPalaceSession`：连接管理、感知缓存、闭环点击/滚轮/按键、三级输入升级、`hold_mouse_left()` 普攻长按脉冲、全动作审计记录 |
| `bettersp/unstuck.py` | `escape_to_world()`：优先点击安全关闭/返回词，次选 `Esc`（自动升级），死循环检测后立即导出 SoM 图返回 `NEEDS_SLOW_BRAIN_TAKEOVER` |
| `bettersp/combat.py` | `ensure_simplified_combat()`（含页签切换与下拉展开）；`detect_central_combat_qte()` 仅响应中央瞬态提示；`run_dungeon_combat_and_claim()` 含锁敌、战后前进领奖、周本 0/3 检查、双倍/单倍领奖与「思维图钉」保护 |
| `bettersp/stop_signal.py` | 全局 `F8` 紧急停止控制器（`StopController` / `EmergencyStopError`） |
| `bettersp/planner.py` | 5 分类 26 副本完整目录、`UserConfig` 原子持久化（`runtime/user_config.json`）与多目标体力规划器 `plan_stamina_runs()` |
| `bettersp/launcher.py` | 官方启动器自动发现、登录/验证码/协议门禁（绝不自动填密码）、已保存账号一键登录与小月卡领取 |
| `bettersp/report.py` | 脱敏晨间代肝战报生成与读取（`runtime/reports/latest_report.md`） |
| `bettersp/gui.py` | 深色 Tkinter 桌面控制中心（管理员状态与提权重启、26 副本队列、SoM 预览、`F8` 急停、战报查看） |
| `bettersp/fast_tasks.py` | `claim_monthly_and_mail`、`clear_stamina`（优先「快速移动」）、`claim_estate_and_dispatch`、`claim_roam_and_pass`、`run_daily_suite` |
| `bettersp/server.py` | FastMCP 双传输服务（`stdio` / 仅限回环 `streamable-http`），挂载全部上游 `MaaMCP 1.3.0` 工具与 19 个 `sp_*` 工具 |
| `bettersp/cli.py` | `bettersp-cli`：`status` / `sense` / `unstuck` / `audit` / `run` / `serve` |
| `maa_mcp/` | 完整保留并遵循 `AGPL-3.0-or-later` 的上游 `MaaMCP 1.3.0` 源码 |

## 4. 跨分辨率归一化几何（解决 16:10 压扁 Bug）

- `Win32Controller` 统一配置 `set_screenshot_target_short_side(720)`：
  - `1920×1080`（16:9）→ `1280×720`
  - `1462×914`（16:10）→ `1152×720`
- 所有 OCR 区域与 `OcrBox.norm_center` 均以 `[0.0, 1.0]` 归一化坐标表示，**绝不使用 16:9 分段纵向压扁逻辑**。

## 5. 核心数据契约

- **`SenseSnapshot.to_payload()`**：`{page: {page_id, confidence, evidence, suggested_actions}, resolution: {width, height}, mark_count, marks: [{mark_id, text, score, bbox, center, norm_center}], som_image_path, timestamp}`（`text` 已过 `redact_uid_text()`，`som_image_path` 对应 PNG 已过 `mask_uid_region()`）。
- **`ActionOutcome.to_dict()`**：`{ok, action, method_used, frame_delta, escalated, blocked, reason}`。
- **`RecoveryReport.to_dict()`**：`{recovered, status, steps_taken, final_page, trace, takeover_payload}`。
- **`DailyLedger` (`runtime/ledger.json`)**：按游戏日（`04:00` 刷新）记录 `stamina_spent`、`budget_limit`、`completed_tasks` 与 `events`。
- **`AuditLogger` (`runtime/logs/audit_YYYY-MM-DD.jsonl`)**：每行一个脱敏 JSON 对象，`{ts, game_day, kind, ...}`，其中 `kind ∈ {"connect", "sense", "action", "recovery", "task"}`。

## 6. 架构决策记录（ADR）

- **ADR-001（基于 MaaMCP + MaaFramework 而非 ok-script）**：复用 `MaaFramework` 原生 `ppocr_v5`、Pipeline JSON 与 `MaaMCP` 生态，避免早期 `ok-sp` 脚本硬编码 16:9 模板和缺乏慢脑接管通道的缺陷。
- **ADR-002（双传输层解决 UIPI）**：游戏以管理员权限运行，普通权限 IDE 无法直发 Win32 输入；通过本地回环 `127.0.0.1:18765/mcp` 的提权守护进程安全桥接，严禁绑定非回环地址。
- **ADR-003（OCR + 归一化坐标 + SoM 标注）**：开服早期 UI 变动快，文本锚点 + `[#mark_id]` 编号图比静态像素模板跨分辨率鲁棒性强得多，也消除 VLM 坐标幻觉。
- **ADR-004（服务端硬护栏与账单原子化）**：即使慢脑模型误判，服务端 `SafetyGuard` 也在点击发出前拦截高危词及邻域确认按钮，防止误触付费或抽卡。
- **ADR-005（双层留痕）**：代码与架构演进留痕于 Git + `docs/WORKLOG.md`；每次游戏运行态行为留痕于脱敏 JSONL `runtime/logs/audit_*.jsonl`，确保跨会话与跨人零成本排障接手。
## 7. v0.6.0 执行契约

- `materials.py` 的静态来源表供控制台、CLI 和 MCP 共用。`planner.remaining_goals` 按编号扣材料目标，按副本和阶数扣每日份数。`plan_stamina_runs` 接收账单快照，执行与预览使用同一算法。
- `DailyLedger` 在确认点击前保存 pending_claim。看到回执后，同一次原子替换更新当日总额、份数和周本计数并清除待定。未确认时禁止自动重试。单账号、单写入进程，跨天保留材料进度与待定记录。文件替换不能保证多个并发写入者之间的互斥。
- `story.py` 只由显式单段任务调用，使用两次一致的 OCR 控件与相对位置。日常恢复遇到已识别剧情则暂停。慢脑按实际发出的视觉请求计数，整个日常共享次数上限。

## v0.7.0 独立活动与定时

- `activities.py` 统一复核 OCR、导航、超时、错误状态、审计和脱敏接管截图。三项活动不进入日常默认队列或自动慢脑重试。日常与活动在 `play_lock.py` 通过 Windows 文件锁互斥。
- `hilbert.py`、`coffee.py`、`vine.py` 持有独立状态机。`vendor/` 仅存离线识别、计分、选择逻辑与模板。[来源与改动](ACTIVITIES.md)随项目保留。按住空格通过 `hold_key(until=...)` 逐帧判断，超时、异常及 F8 均释放按键。
- `scripts/wake.ps1` 管理当前用户的交互式 Windows 计划。`pythonw -m bettersp.wake` 只连接本机默认服务，检查版本、工具签名、桌面和账单。定时调用创建新控制器避免使用过期窗口句柄，跳过锁屏和重叠任务。调度没有网页或云模型依赖。
