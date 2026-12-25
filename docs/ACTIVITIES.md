# 活动与定时唤醒

v0.7.0 把三种活动作为独立任务。控制台右上角打开「活动与定时」，选任务后点「立即运行」。F8 急停。日常清单沿用你已保存的配置，不会附加活动。下面的命令在 BetterSP 根目录运行。

```powershell
.\.venv\Scripts\bettersp-cli.exe run --task hotel --use-config
.\.venv\Scripts\bettersp-cli.exe run --task hotel --no-auto-combat
.\.venv\Scripts\bettersp-cli.exe run --task coffee --use-config
.\.venv\Scripts\bettersp-cli.exe run --task vine --use-config
```

MCP 使用 `sp_run_task(task_name="hotel", use_saved_config=True)`，其余名称同 CLI。每个活动有动作数、空等、重复或总时长限制。遇到消费确认、画面不明、识别置信度不足时停止。查看结果中的 `status`、`reason`、`metrics` 和本地脱敏截图。未接入付费模型。所有自动化都有账号受限风险。

| 活动 | 行为 | 边界 |
| --- | --- | --- |
| 希尔伯特旅馆 | 从大世界先验证简化模式，F2 进入旅馆，用每周报酬详情复核进度，满 3000 后仅核对周奖励。未满且启用战斗时进入辉煌岁月层级，沿用当前难度和队伍。 | 每 500 分检查一个档位。只尝试已达且没有绿色勾选的报酬，未确认回执会停。无战斗模式只查领。住宿激励、商店和特殊事件不自动消费。 |
| 咖啡工坊 | 从城中动向经万能事务传送。已解锁时尝试峰值一局。未解锁时，只对关卡列表末尾已开放、零星且暂无记录的经典关卡尝试一次首通。 | 经典结算跳过另收费的可选奖励，核对首通回执。峰值停在结算。制作中可以重新接管，未记录开局来源时留在结算页。 |
| 红藤秘弈 | 从万能事务传送，沿用所选角色和关卡。两帧核对手牌，选中位置逐张核实，识别到分数与次数时可推演弃牌。跳过桌边交易。 | 当前仅按基础牌型计分，不主动购买知情者或调整阵容。高难度胜率有限。失败后不重开，结算不消耗行程。 |

适配基准为国服中文、16:10 窗口，控制器画面 1152×720。红藤牌桌按底部对齐，咖啡订单按顶部、操作条按底部、火候表按中部对齐。其他比例和语言未实机验收。旅馆只认实机确认的固定六档周报酬布局。红藤和咖啡由用户安排日期，不把行程当作每周免费次数。

## 国服实测记录

2026-12-25 在 16:10 客户端完成经典第 3 至第 7 关，解锁峰值营业。峰值两局分别为 9 单 1128 分与 14 单 2460 分。结算由 2 箱 4 行程变为 4 箱 8 行程，开局数字不能用作本局总价。经典测试用 MCP 短按空格，按火候动态释放仍待原生复测。旅馆核对 1700/3000 和三档已领，分步打完第一间并保留进度，未验证自动连续过门。红藤实测前三回合胜利，第四回合失败，后续新增的弃牌推演只通过离线测试。没有注册或实际唤醒电脑。

## Windows 定时唤醒

在控制台选任务、周几或每天、本地时间，点「预览」只构造计划，点「启用 / 更新」才注册。每个任务有一个独立时段，同名同目录的计划会更新。查询和移除只针对当前任务。命令行示例如下。

```powershell
.\.venv\Scripts\bettersp-cli.exe wake preview --task hotel --day Monday --at 09:15
.\.venv\Scripts\bettersp-cli.exe wake enable --task hotel --day Monday --at 09:15
.\.venv\Scripts\bettersp-cli.exe wake status --task hotel
.\.venv\Scripts\bettersp-cli.exe wake disable --task hotel
```

- 任务名支持 `daily_suite`、`hotel`、`coffee`、`vine`。省略 `--day` 表示每天。日常和活动共用 Windows 文件锁，重叠时后来的任务停止，不排队。
- [Windows 任务计划程序](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtasksettingsset?view=windowsserver2025-ps)使用 WakeToRun 和 IgnoreNew。需要系统允许唤醒计时器、交流供电、已登录的交互桌面。锁屏、关机、休眠恢复要求身份验证、服务离线或 UAC 尚未确认都会阻止自动操作。不会保存密码、解锁桌面或修改电源设置。
- 启动新版 `scripts/BetterSP-启动管理员MCP服务.cmd` 并保持默认端口 18765 在线。更新代码后需重启旧服务。计划本身以普通权限调用本机 MCP，使用新游戏会话和已保存的启动选项。未开自动启动时请保持客户端已运行且未最小化。仅在游戏可用的交互桌面运行。触发状态写入本地 `wake` 审计。
- 预览和任务查询不触发实机操作。未预设或注册任何用户计划。

## 复用记录

- [Gloaming02/silverpalace-auto](https://github.com/Gloaming02/silverpalace-auto/tree/677bf7e4d415ffaef5ebe18c82acee1a525368ed) 使用 MIT 许可。提取 coffee/coffee.py 的订单、选中、火候、奶泡、关卡检测及所用 ui.npz 子集，recog.py 的手牌角标、花色和抬牌校验，templates 中点数字形打包为 glyphs.npz，score.py 计分和 strategy.py 的基础换牌模拟。去掉外部输入、进程、网络、截图和日志代码，模板禁用 pickle，保留 [许可](../bettersp/vendor/Gloaming02-LICENSE.txt)。
- [MurasakiYou/silver-palace-bureau](https://github.com/MurasakiYou/silver-palace-bureau/tree/627e5e9e44aa34e75d1d1ead99d3b5ec5e43d83b) 使用 MIT 许可。提取 automation/tasks/hilbert_zh.py 的中文动作和房间目标映射，保留[许可](../bettersp/vendor/MurasakiYou-LICENSE.txt)。
- 对照 [ok-sp](https://github.com/Els00Qan/ok-sp)、[Xicheng-Z 分支](https://github.com/Xicheng-Z/ok-sp)、[ok-spa 咖啡说明](https://github.com/yiboTvT/ok-spa/blob/8d26971432/docs/coffee.md)与[红藤说明](https://github.com/yiboTvT/ok-spa/blob/8d26971432/docs/cardgame.md)，复核路线、重复领奖风险与入口丢失处理。未调用这些程序或导入其执行器。玩法资料参照[旅馆资料](https://silverpalace.life/zh-hans/database/hotel/)与[咖啡攻略](https://silvernia.dev/zh-tw/guides/coffeehouse/)，费用与可用状态以国服实机为准。
