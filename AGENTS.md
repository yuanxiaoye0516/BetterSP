# BetterSP Agent 接手与开发宪章 (`AGENTS.md`)

> 本文件面向所有接手 `D:\白银之城\BetterSP` 的 AI Agent 与人类开发者。

## 1. 必读启动顺序（5 分钟建立上下文）

在修改任何代码或执行游戏操作前，依次阅读与检查：

1. [HANDOVER.md](docs/HANDOVER.md) — 本机环境、venv、离线 OCR 模型、启动/挂载命令与已知避坑清单
2. [WORKLOG.md](docs/WORKLOG.md) — 按时间顺序记录的每次变更、验证数据、已修 Bug 与下一步待办
3. [ROADMAP.md](docs/ROADMAP.md) — 里程碑状态与演进路线
4. [ARCHITECTURE.md](docs/ARCHITECTURE.md) — 双脑架构、模块职责、数据契约与 ADR 决策记录
5. 运行只读状态检查：
   ```powershell
   .\.venv\Scripts\bettersp-cli.exe status
   .\.venv\Scripts\bettersp-cli.exe audit --limit 20
   ```

## 2. 不可违背的硬红线

1. **隐私与凭据脱敏（Zero-Leak）**：
   - 绝不在 `stdout`/`stderr`、日志、Markdown、测试用例或聊天回复中输出真实玩家 UID、Token、邮箱、密码、API Key 或订阅链接。
   - OCR 文本必须经过 `bettersp.perception.redact_uid_text()`；运行日志必须经过 `bettersp.audit.sanitize_audit_value()`；保存的 SoM 截图必须经过 `mask_uid_region()`。
   - 测试用例统一使用合成占位值（如 `1234567890`）。
2. **账号资产护栏（SafetyGuard）**：
   - 严禁绕过、削弱或注释 `bettersp/safety.py` 中的 `BLOCKED_BY_SAFETY_GUARD` 拦截逻辑。
   - 严禁自动点击充值、抽卡（唤取/寻访）、付费行录/购买等级、消耗晶钻补充精力、销毁/分解等高危操作。
3. **系统安全边界（UIPI / UAC / 代理）**：
   - 绝不尝试绕过 Windows UAC 或 UIPI；提权需求统一通过 `scripts/BetterSP-启动管理员MCP服务.cmd` 由用户授权。
   - 严禁擅自修改全局/系统代理；临时安装依赖需清空子进程代理环境变量（`$env:NO_PROXY='*'`）并走国内镜像。
   - 严禁将 `runtime/`（截图、账本、JSONL 审计日志）或 `assets/resource/model/ocr/*.onnx` 大文件提交到 Git。
4. **每次改动必须留痕与回归**：
   - 提交前必须通过 `.\.venv\Scripts\pytest.exe -v`；
   - 必须同步更新 [WORKLOG.md](docs/WORKLOG.md)（涉及功能/接口变化时同步更新 [CHANGELOG.md](CHANGELOG.md) 与 [ROADMAP.md](docs/ROADMAP.md)）；
   - 必须使用语义清晰的 Git Commit message 提交到 `main` 分支。
