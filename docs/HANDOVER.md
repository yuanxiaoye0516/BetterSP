# BetterSP 接手指南 (`HANDOVER.md`)

本指南帮助新接手的 AI Agent 或开发者在 **5 分钟内** 跑通环境、理解边界并开始迭代。

先读 [v0.7.0 活动与定时](ACTIVITIES.md) 和 [v0.6.0 玩法与限制](GAMEPLAY.md)。已有待定记录时保留账单，控制台核对后再执行。不要同时运行多个写账单的进程。

## 1. 本机运行环境

- **项目根目录**：`D:\白银之城\BetterSP`
- **Python 虚拟环境**：`D:\白银之城\BetterSP\.venv`（Python `3.13.5`，由 `E:\Anaconda\python.exe` 创建，可编辑安装 `bettersp 0.6.0`）
- **核心依赖**：`maafw==5.9.2`、`fastmcp==3.4.17`、`mcp==1.30.0`、`opencv-python`、`pillow`、`numpy`、`pytest`
- **离线 OCR 模型（不入 Git）**：`D:\白银之城\BetterSP\assets\resource\model\ocr\`
  - `det.onnx`（4.75 MB）
  - `rec.onnx`（16.52 MB）
  - `keys.txt`（74 KB，已入 Git）
- **运行时目录（不入 Git）**：
  - `runtime/ledger.json` — 当日（04:00 刷新）体力与任务账单
  - `runtime/logs/audit_YYYY-MM-DD.jsonl` — 脱敏运行态审计日志
  - `runtime/screenshots/som_*.png` — 左下角 UID 已打码的 SoM 标注图
  - `runtime/maa.log` — `MaaFramework` 底层日志

## 2. 常用命令速查

```powershell
cd D:\白银之城\BetterSP

# 1. 查看窗口、UIPI 权限差距、OCR 就绪状态与当日账单
.\.venv\Scripts\bettersp-cli.exe status

# 2. 查看最近 30 条脱敏运行态审计日志（可按 --kind action/sense/recovery/task/connect 过滤）
.\.venv\Scripts\bettersp-cli.exe audit --limit 30

# 3. 只读感知当前游戏画面（零输入，生成脱敏 SoM 图）
.\.venv\Scripts\bettersp-cli.exe sense

# 4. 校验游戏设置「简化模式」（需游戏已启动且管理员权限）
.\.venv\Scripts\bettersp-cli.exe run --task verify_combat

# 5. 运行完整自动化测试套件（含真实 ppocr_v5 16:9 & 16:10 推理）
.\.venv\Scripts\pytest.exe -v

# 6. 打开深色可视化控制中心 / 查看 26 副本目录与体力规划 / 查看晨间战报
.\.venv\Scripts\bettersp-gui.exe
.\.venv\Scripts\bettersp-cli.exe catalog
.\.venv\Scripts\bettersp-cli.exe report

# 7. 按需启停 Antigravity 全局 MCP 挂载（不擅自修改用户配置）
.\.venv\Scripts\python.exe .\scripts\register_antigravity_mcp.py --status
.\.venv\Scripts\python.exe .\scripts\register_antigravity_mcp.py --enable
.\.venv\Scripts\python.exe .\scripts\register_antigravity_mcp.py --disable
```

一键管理员脚本（会触发 1 次 Windows UAC 弹窗）：
- `D:\白银之城\启动-BetterSP可视化控制台.cmd` — 根目录快捷入口（推荐早上直接双击）
- `scripts/BetterSP-可视化控制台.cmd` — 启动深色 Tkinter 控制中心（管理员权限，`F8` 急停）
- `scripts/BetterSP-启动管理员MCP服务.cmd` — 启动 `127.0.0.1:18765/mcp` 提权守护服务
- `scripts/BetterSP-一键双脑清日常.cmd` — 读取 `runtime/user_config.json` 一键跑完日常并打印晨间战报

## 3. 新增游戏页面 / 任务的标准 4 步流程

1. **在 `bettersp/perception.py` 的 `PAGE_RULES` 中补齐页面锚点词**（优先用高区分度中文标签，避免依赖像素位置）。
2. **在 `assets/resource/pipeline/sp_*.json` 中新增对应 Pipeline OCR 节点**，并确保 `tests/test_mcp_server.py` 的 `Resource().post_bundle(...)` 校验通过。
3. **在 `bettersp/fast_tasks.py` 或新模块中编排动作**，高危入口一律走 `session.click_text` / `click_mark` / `verified_click`（自动过 `SafetyGuard`、`AuditLogger` 和三级输入升级）；遇到未知状态立即返回 `NEEDS_SLOW_BRAIN_TAKEOVER` + SoM 截图。
4. **补充单元测试（mock `SilverPalaceSession` / `_StubOcr`）并运行 `pytest -v`**，更新 `docs/WORKLOG.md` 后提交 Git。

## 4. 已知本机避坑清单

1. **代理端口关闭导致 `pip` / 联网失败**：本机 WinINET / 用户环境变量若指向未监听的 `127.0.0.1:1001`，装包命令会失败。临时在当前 PowerShell 会话中清空代理并使用清华源即可（**勿修改用户全局代理**）：
   ```powershell
   $env:HTTP_PROXY=''; $env:HTTPS_PROXY=''; $env:ALL_PROXY=''; $env:NO_PROXY='*'
   pip install -i https://pypi.tuna.tsinghua.edu.cn/simple ...
   ```
2. **`maafw==5.9.2` Python 绑定细节**：
   - `CustomController` 位于 `maa.controller`（不是 `maa.custom_controller`）。
   - 直接 OCR 识别调用 `tasker.post_recognition(JRecognitionType.OCR, JOCR(roi=tuple(roi)), image).wait().get()`，返回结果在 `detail.nodes[0].recognition.all_results`。
   - `controller.post_screencap().wait().get()` 直接返回 `np.ndarray`。
3. **未解锁直传的副本（「思维图钉」）**：若只解锁了附近思维图钉而未解锁副本直达快速移动，`bettersp/combat.py` 会主动停止盲走并抛出 `NEEDS_SLOW_BRAIN_TAKEOVER`，避免卡在墙/花园栏杆处。
4. **UE5 客户端光追退出残留**：公测版本开启光追退出时可能触发反作弊回调与驱动死锁导致后台进程残留（可在游戏设置关闭光追规避）。
5. **反外挂合规提醒**：官方《公平运营声明》禁止自动化模拟软件，任何实机验证均需用户知情授权且控制频率。


### 12 月 25 日实机复测

- 实测国服 16:10，归一化 1152×720。通过管理员 MCP 的 `sp_connect_game` 选 Seize 鼠标和键盘。标题背景变化不能证明点击成功。复测时不要同时运行 GUI 和 MCP 的日常任务。
- 本轮从大世界调用工作树中的 `run_daily_suite`，由管理员 MCP 发送输入。对应参数为 `sp_run_task(task_name="daily_suite", budget=120, dungeon="实战锻炼", use_saved_config=False)`。120 是当日总上限，当时账本已有 90，因此实际只领了 30。此参数没有写入 GUI。执行前核对当日预算和慢脑开关。
- 新增 `sp_field_step`，仅大世界有操作提示时使用。动作限 W、A、S、D、turn、grab、observe。单次时长 50 至 1200 毫秒，转镜头横向不超过 300，纵向不超过 160。每次完成后重新感知，禁止用它盲穿地图。守护进程启动后不会热更新。改代码后使用新进程验证。
- [实测记录](WORKLOG.md)和[管家解锁条件](GAMEPLAY.md)说明证据边界。账号切换后不能共用本地账单。运行态文件只保留在本机。
