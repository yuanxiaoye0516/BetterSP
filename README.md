# BetterSP · 《白银之城》双脑自动化与 MCP 引擎 (`v0.7.0`)

基于 [`MaaXYZ/MaaMCP` (`v1.3.0`)](https://github.com/MaaXYZ/MaaMCP) 与 [`MaaFramework`](https://github.com/MaaXYZ/MaaFramework) 二次改造立项的《白银之城》PC 端**双脑自动化架构**（Fast-Brain 视觉/Pipeline + Slow-Brain MCP/VLM 接管 + 开箱即用深色控制中心）。

## 活动与定时

从控制台「活动与定时」单独运行旅馆、咖啡或红藤。先阅读[实机进度、资源边界、开源来源与 Windows 唤醒说明](docs/ACTIVITIES.md)。计划默认关闭。升级后请重启管理员 MCP 服务。

## 先配置想刷的内容

- 阅读[日常清单、攻略依据与自动化边界](docs/GAMEPLAY.md)。日常、地产与战斗依赖实际画面，日常已有从零跑通记录，活动仍在实机校准。第三方自动化有账号受限风险。
- 「+ 角色材料」按库存缺口和预计掉落算份数，按回执跨天续刷。添加后关闭保底刷取，手动勾选可恢复。旧每日份数按游戏日重置。
- 「预览体力分配」不操作游戏。每日上限包含本工具当天已记账的消耗。若上次回执不明，控制台会先要求核对。
- 「跳过当前剧情」只处理本段及其梗概，操作可能不可撤销。日常不启用跳过。视觉模型默认关闭。

## 核心能力 (`v0.7.0`)

1. **双传输层管理员桥接（`stdio` + `127.0.0.1:18765/mcp`）**：解决普通权限 AI 客户端操控管理员权限 UE5 游戏时的 Windows UIPI 拦截；严格区分 `SilverPalaceClient-Win64-Shipping.exe` 与官方启动器/浏览器窗口。
2. **开箱即用深色控制中心 (`bettersp-gui`) + 一键冷启动**：双击 `D:\白银之城\启动-BetterSP可视化控制台.cmd` 即可选定 26 个副本与多目标队列、一键启动官方启动器（仅限已保存账号，遇密码/验证码/协议自动暂停）、实时预览 UID 打码 SoM 画面并查看晨间战报。
3. **闭环视觉校验 + 三级输入自动升级 + `F8` 全局急停**：截图后端自动回退（`FramePool` → `PrintWindow` → `GDI`），输入失败自动升级（`PostMessage` → `PostMessageWithCursorPos` → `Seize`），`F8` 随时急停并释放按键。
4. **跨分辨率归一化感知 + 中央 QTE 精准响应 + 全链路 UID 脱敏**：摒弃 16:10 压扁模板与右侧常驻键位误触，基于离线 `ppocr_v5` 中文 OCR + 像素打码 + JSON/日志/战报 `UID:[REDACTED]` 脱敏。
5. **账号资产硬护栏 + 双层留痕**：`SafetyGuard` 硬拦截高危付费/抽卡/买体力；`DailyLedger`（04:00 刷新）+ `AuditLogger` JSONL 审计 + `runtime/reports/latest_report.md` 晨间战报。

## 接手与留痕文档导航

- **Agent 接手宪章**：[AGENTS.md](AGENTS.md)
- **5 分钟接手指南**：[docs/HANDOVER.md](docs/HANDOVER.md)
- **系统架构与 ADR 决策**：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **演进路线图**：[docs/ROADMAP.md](docs/ROADMAP.md)
- **工作留痕日志**：[docs/WORKLOG.md](docs/WORKLOG.md)
- **版本变更记录**：[CHANGELOG.md](CHANGELOG.md)

## 快速使用

```powershell
# 1. 查看窗口、UIPI 权限、OCR 模型与当日账单状态
.\.venv\Scripts\bettersp-cli.exe status

# 2. 只读感知当前游戏画面并生成脱敏 SoM 标注图（不发送任何点击）
.\.venv\Scripts\bettersp-cli.exe sense

# 3. 查看最近 30 条脱敏运行态审计日志
.\.venv\Scripts\bettersp-cli.exe audit --limit 30

# 4. 提权启动本地回环 MCP 服务 (127.0.0.1:18765/mcp)
.\scripts\BetterSP-启动管理员MCP服务.cmd

# 5. 按需把 BetterSP 挂载到 Antigravity MCP（不会自动篡改全局配置）
.\.venv\Scripts\python.exe .\scripts\register_antigravity_mcp.py --status
.\.venv\Scripts\python.exe .\scripts\register_antigravity_mcp.py --enable
```

## 开源许可与致谢

本项目遵循 `AGPL-3.0-or-later` 协议，完整保留上游 `MaaMCP`（MistEO / MaaXYZ）与 `MaaFramework` 署名，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 风险提示

《白银之城》官方《公平运营声明》禁止第三方模拟/自动挂机软件，使用本项目自动化控制功能仍存在账号警告或封禁风险，请自行评估并承担全部风险。
