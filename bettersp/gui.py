"""Dark-mode Tkinter Control Center GUI for BetterSP."""

from __future__ import annotations

import ctypes
import queue
import subprocess
import sys
import threading
import tkinter as tk
import traceback
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from PIL import Image, ImageTk

from bettersp import __version__
from bettersp.actuator import SilverPalaceSession
from bettersp.audit import get_audit_logger
from bettersp.fast_tasks import run_daily_suite
from bettersp.launcher import discover_launcher_path
from bettersp.materials import CHARACTER_SOURCES, material_sources
from bettersp.paths import check_local_ocr_ready, get_logs_dir, get_project_root
from bettersp.perception import redact_uid_text
from bettersp.planner import (
    DUNGEON_GROUPS,
    TIER_LABELS,
    DungeonGoal,
    UserConfig,
    format_dungeon_display,
    load_user_config,
    parse_dungeon_display,
    plan_stamina_runs,
    remaining_goals,
    resolve_dungeon_group,
    save_user_config,
)
from bettersp.report import read_latest_morning_report
from bettersp.safety import DailyLedger
from bettersp.slow_brain import SlowBrainConfig, load_slow_brain_config, save_slow_brain_config
from bettersp.stop_signal import get_stop_controller
from bettersp.story import skip_current_story
from bettersp.unstuck import escape_to_world
from bettersp.win32_admin import (
    find_silver_palace_launcher_windows,
    find_silver_palace_windows,
    is_current_process_admin,
)

BG = "#12161f"
CARD = "#1b2230"
INPUT_BG = "#252f42"
FG = "#e6edf7"
MUTED = "#98a6bd"
ACCENT = "#3b82f6"
OK = "#10b981"
WARN = "#f59e0b"
DANGER = "#ef4444"


class BetterSPControlApp:
    """Morning-ready desktop control panel wrapping BetterSP's Fast-Brain and safety layers."""

    def __init__(self, root: tk.Tk, *, auto_poll: bool = True) -> None:
        self.root = root
        self.root.title(f"BetterSP v{__version__} · 《白银之城》双脑控制中心")
        scale = min(float(root.tk.call("tk", "scaling")) * 0.75,
                    (root.winfo_screenwidth() - 32) / 1200, (root.winfo_screenheight() - 96) / 820)
        self.scale = max(0.8, scale)
        root.tk.call("tk", "scaling", self.scale * 4 / 3)
        width, height = round(1200 * self.scale), round(820 * self.scale)
        self.root.geometry(f"{width}x{height}")
        self.root.minsize(width, height)
        self.root.configure(bg=BG)

        self._events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._last_audit_ts: str = ""
        self._preview_photo: ImageTk.PhotoImage | None = None
        self._session = SilverPalaceSession()
        self._ledger = DailyLedger()
        self._config = load_user_config()
        self._sb_config = load_slow_brain_config()
        self._goals: list[DungeonGoal] = list(self._config.goals)

        self._configure_styles()
        self._build_vars()
        self._build_layout()
        self._refresh_goals_listbox()
        self.refresh_status()
        self._pump_events()
        if auto_poll:
            self._schedule_status_poll()

    def _configure_styles(self) -> None:
        self.root.option_add("*Font", ("Microsoft YaHei UI", 9))
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", background=BG, foreground=FG, fieldbackground=INPUT_BG)
        style.configure("Card.TFrame", background=CARD)
        style.configure("TLabel", background=CARD, foreground=FG, font=("Microsoft YaHei UI", 9))
        style.configure("Header.TLabel", background=BG, foreground=FG, font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=("Microsoft YaHei UI", 9))
        style.configure("TCheckbutton", background=CARD, foreground=FG, font=("Microsoft YaHei UI", 9))
        style.map("TCheckbutton", background=[("active", CARD)])
        style.configure("TCombobox", fieldbackground=INPUT_BG, background=INPUT_BG, foreground=FG)
        style.configure("TSpinbox", fieldbackground=INPUT_BG, background=INPUT_BG, foreground=FG)
        style.configure("TEntry", fieldbackground=INPUT_BG, foreground=FG)

    def _build_vars(self) -> None:
        cfg = self._config
        cur_group, _ = resolve_dungeon_group(cfg.dungeon)
        self.var_auto_launch = tk.BooleanVar(value=cfg.auto_launch)
        self.var_monthly_mail = tk.BooleanVar(value=cfg.claim_monthly_and_mail)
        self.var_verify_combat = tk.BooleanVar(value=cfg.verify_simplified_combat)
        self.var_clear_stamina = tk.BooleanVar(value=cfg.clear_stamina)
        self.var_prefer_double = tk.BooleanVar(value=cfg.prefer_double)
        self.var_estate = tk.BooleanVar(value=cfg.claim_estate_and_dispatch)
        self.var_roam_pass = tk.BooleanVar(value=cfg.claim_roam_and_pass)
        self.var_group = tk.StringVar(value=cur_group)
        self.var_dungeon = tk.StringVar(value=format_dungeon_display(cfg.dungeon))
        self.var_tier = tk.StringVar(value=TIER_LABELS[cfg.tier])
        self.var_budget = tk.IntVar(value=cfg.budget)
        self.var_fallback = tk.BooleanVar(value=cfg.use_fallback)
        self.var_goal_runs = tk.IntVar(value=1)
        default_launcher = cfg.launcher_path or str(discover_launcher_path() or "")
        self.var_launcher = tk.StringVar(value=default_launcher)
        sb = self._sb_config
        self.var_sb_enabled = tk.BooleanVar(value=sb.enabled)
        self.var_sb_base_url = tk.StringVar(value=sb.base_url)
        self.var_sb_model = tk.StringVar(value=sb.model)
        self.var_sb_api_key = tk.StringVar(value=sb.api_key)

    def _build_layout(self) -> None:
        # Top status banner
        top = tk.Frame(self.root, bg="#161b26", padx=14, pady=10)
        top.pack(fill=tk.X)

        self.lbl_admin = tk.Label(top, text="", bg="#161b26", fg=FG, font=("Microsoft YaHei UI", 9, "bold"))
        self.lbl_admin.pack(side=tk.LEFT, padx=(0, 14))
        self.lbl_game = tk.Label(top, text="", bg="#161b26", fg=MUTED, font=("Microsoft YaHei UI", 9))
        self.lbl_game.pack(side=tk.LEFT, padx=(0, 14))
        self.lbl_ocr = tk.Label(top, text="", bg="#161b26", fg=OK, font=("Microsoft YaHei UI", 9))
        self.lbl_ocr.pack(side=tk.LEFT, padx=(0, 10))

        tk.Button(
            top,
            text="刷新状态",
            command=self.refresh_status,
            bg=INPUT_BG,
            fg=FG,
            relief=tk.FLAT,
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side=tk.RIGHT, padx=(6, 0))
        if not is_current_process_admin() and sys.platform == "win32":
            tk.Button(
                top,
                text="管理员提权重启",
                command=self._relaunch_as_admin,
                bg=WARN,
                fg="#10141c",
                relief=tk.FLAT,
                padx=10,
                pady=4,
                font=("Microsoft YaHei UI", 9, "bold"),
                cursor="hand2",
            ).pack(side=tk.RIGHT, padx=(6, 0))

        tk.Button(top, text="活动与定时", command=self._activities, bg=ACCENT, fg=FG,
                  relief=tk.FLAT, padx=10, pady=4, cursor="hand2").pack(side=tk.RIGHT, padx=5)

        # Main split area
        main = tk.Frame(self.root, bg=BG, padx=12, pady=10)
        main.pack(fill=tk.BOTH, expand=True)

        # Left panel: Configuration & Multi-Goal Queue
        left = tk.Frame(main, bg=CARD, padx=14, pady=12, width=round(430 * self.scale))
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 10))
        left.pack_propagate(False)

        tk.Label(
            left,
            text="日常任务与清体力配置",
            bg=CARD,
            fg=FG,
            font=("Microsoft YaHei UI", 11, "bold"),
        ).pack(anchor=tk.W, pady=(0, 8))

        for label_text, var in (
            ("自动启动官方启动器并进入游戏（含小月卡）", self.var_auto_launch),
            ("领取全部游戏邮件", self.var_monthly_mail),
            ("战前自动核对「简化战斗模式」", self.var_verify_combat),
            ("按预算自动刷历练清体力", self.var_clear_stamina),
            ("优先双倍领取（省时）", self.var_prefer_double),
            ("领取城市地产收益 & 一键协助派遣", self.var_estate),
            ("领取城中漫游活跃 & 侦探行令免费档", self.var_roam_pass),
        ):
            ttk.Checkbutton(left, text=label_text, variable=var).pack(anchor=tk.W, pady=1)

        form = tk.Frame(left, bg=CARD)
        form.pack(fill=tk.X, pady=(10, 4))
        form.columnconfigure(1, weight=1)

        tk.Label(form, text="历练分类", bg=CARD, fg=MUTED).grid(row=0, column=0, sticky=tk.W, pady=3)
        self.cmb_group = ttk.Combobox(form, textvariable=self.var_group, values=list(DUNGEON_GROUPS.keys()), state="readonly")
        self.cmb_group.grid(row=0, column=1, sticky=tk.EW, padx=(8, 0), pady=3)
        self.cmb_group.bind("<<ComboboxSelected>>", self._on_group_changed)

        tk.Label(form, text="保底副本", bg=CARD, fg=MUTED).grid(row=1, column=0, sticky=tk.W, pady=3)
        self.cmb_dungeon = ttk.Combobox(form, textvariable=self.var_dungeon, state="readonly")
        self.cmb_dungeon.grid(row=1, column=1, sticky=tk.EW, padx=(8, 0), pady=3)
        self._update_dungeon_options(keep_current=True)

        tk.Label(form, text="难度阶数", bg=CARD, fg=MUTED).grid(row=2, column=0, sticky=tk.W, pady=3)
        self.cmb_tier = ttk.Combobox(form, textvariable=self.var_tier, values=list(TIER_LABELS), state="readonly")
        self.cmb_tier.grid(row=2, column=1, sticky=tk.EW, padx=(8, 0), pady=3)

        tk.Label(form, text="每日上限", bg=CARD, fg=MUTED).grid(row=3, column=0, sticky=tk.W, pady=3)
        self.spn_budget = ttk.Spinbox(form, from_=0, to=240, increment=30, textvariable=self.var_budget, width=10)
        self.spn_budget.grid(row=3, column=1, sticky=tk.W, padx=(8, 0), pady=3)

        tk.Label(form, text="启动器路径", bg=CARD, fg=MUTED).grid(row=4, column=0, sticky=tk.W, pady=3)
        path_row = tk.Frame(form, bg=CARD)
        path_row.grid(row=4, column=1, sticky=tk.EW, padx=(8, 0), pady=3)
        ttk.Entry(path_row, textvariable=self.var_launcher, width=8).pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Button(
            path_row,
            text="选择",
            command=self._browse_launcher,
            bg=INPUT_BG,
            fg=FG,
            relief=tk.FLAT,
            padx=6,
            cursor="hand2",
        ).pack(side=tk.LEFT, padx=(4, 0))

        # Multi-goal queue section
        tk.Label(
            left,
            text="培养队列 · 从上到下执行",
            bg=CARD,
            fg=FG,
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(anchor=tk.W, pady=(12, 4))

        self.lst_goals = tk.Listbox(
            left,
            height=3,
            bg=INPUT_BG,
            fg=FG,
            selectbackground=ACCENT,
            relief=tk.FLAT,
            highlightthickness=0,
            font=("Microsoft YaHei UI", 9),
        )
        self.lst_goals.pack(fill=tk.X)

        goal_btns = tk.Frame(left, bg=CARD)
        goal_btns.pack(fill=tk.X, pady=(6, 0))
        tk.Label(goal_btns, text="份数", bg=CARD, fg=MUTED).pack(side=tk.LEFT)
        ttk.Spinbox(goal_btns, from_=1, to=7, textvariable=self.var_goal_runs, width=4).pack(side=tk.LEFT, padx=(4, 6))
        tk.Button(
            goal_btns,
            text="+ 每日副本",
            command=self.add_selected_goal,
            bg=INPUT_BG,
            fg=FG,
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        ).pack(side=tk.LEFT, padx=(0, 6))
        for label, fn in (("+ 角色材料", self._add_material), ("删除", self._remove_goal),
                          ("清空", self.clear_goals)):
            tk.Button(goal_btns, text=label, command=fn, bg=INPUT_BG, fg=FG,
                      relief=tk.FLAT, padx=6, pady=3, cursor="hand2").pack(side=tk.LEFT, padx=(0, 4))
        ttk.Checkbutton(left, text="剩余预算继续刷保底副本", variable=self.var_fallback).pack(
            anchor=tk.W, pady=(4, 0))

        tk.Button(
            left,
            text="保存当前配置",
            command=self._on_save_clicked,
            bg=ACCENT,
            fg="white",
            relief=tk.FLAT,
            pady=7,
            font=("Microsoft YaHei UI", 9, "bold"),
            cursor="hand2",
        ).pack(fill=tk.X, pady=(5, 0))

        tk.Label(
            left,
            text="提示：紧急停止热键为 F8；高危付费/抽卡/买体力已被服务端硬拦截。",
            bg=CARD,
            fg=MUTED,
            wraplength=375,
            justify=tk.LEFT,
            font=("Microsoft YaHei UI", 8),
        ).pack(anchor=tk.W, pady=(8, 0))

        # Right panel: Action controls, SoM preview & battle report log
        right = tk.Frame(main, bg=BG)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        actions = tk.Frame(right, bg=CARD, padx=12, pady=10)
        actions.pack(fill=tk.X, pady=(0, 10))

        btn_row1 = tk.Frame(actions, bg=CARD)
        btn_row1.pack(fill=tk.X, pady=(0, 6))
        self.btn_run = tk.Button(
            btn_row1,
            text="一键全自动清日常",
            command=self._on_run_daily,
            bg=OK,
            fg="#0b1512",
            relief=tk.FLAT,
            pady=8,
            font=("Microsoft YaHei UI", 10, "bold"),
            cursor="hand2",
        )
        self.btn_run.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        tk.Button(
            btn_row1,
            text="跳过当前剧情",
            command=self._on_skip_story,
            bg=INPUT_BG,
            fg=FG,
            relief=tk.FLAT,
            padx=10,
            pady=8,
        ).pack(side=tk.LEFT, padx=(0, 8))
        tk.Button(
            btn_row1,
            text="紧急停止 (F8)",
            command=self._on_stop,
            bg=DANGER,
            fg="white",
            relief=tk.FLAT,
            padx=16,
            pady=8,
            font=("Microsoft YaHei UI", 10, "bold"),
            cursor="hand2",
        ).pack(side=tk.LEFT)

        btn_row2 = tk.Frame(actions, bg=CARD)
        btn_row2.pack(fill=tk.X)
        for text, cmd in (
            ("只读感知当前画面 (SoM)", self._on_sense),
            ("一键自愈脱困", self._on_unstuck),
            ("查看晨间战报", self._on_show_report),
            ("预览体力分配", self._on_preview_plan),
        ):
            tk.Button(
                btn_row2,
                text=text,
                command=cmd,
                bg=INPUT_BG,
                fg=FG,
                relief=tk.FLAT,
                padx=10,
                pady=5,
                cursor="hand2",
            ).pack(side=tk.LEFT, padx=(0, 6))

        sb_card = tk.Frame(right, bg=CARD, padx=10, pady=8)
        sb_card.pack(fill=tk.X, pady=(0, 10))
        sb_row1 = tk.Frame(sb_card, bg=CARD)
        sb_row1.pack(fill=tk.X, pady=(0, 5))
        tk.Label(
            sb_row1,
            text="双脑慢脑接管 (Slow-Brain)",
            bg=CARD,
            fg=FG,
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(side=tk.LEFT)
        tk.Button(
            sb_row1,
            text="启动管理员 MCP 服务",
            command=self._on_start_mcp_daemon,
            bg=INPUT_BG,
            fg=FG,
            relief=tk.FLAT,
            padx=10,
            pady=3,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

        sb_row2 = tk.Frame(sb_card, bg=CARD)
        sb_row2.pack(fill=tk.X)
        ttk.Checkbutton(sb_row2, text="启用 VLM", variable=self.var_sb_enabled).pack(side=tk.LEFT, padx=(0, 8))
        tk.Label(sb_row2, text="URL", bg=CARD, fg=MUTED, font=("Microsoft YaHei UI", 8)).pack(side=tk.LEFT)
        ttk.Entry(sb_row2, textvariable=self.var_sb_base_url, width=19).pack(side=tk.LEFT, padx=(3, 6))
        tk.Label(sb_row2, text="Model", bg=CARD, fg=MUTED, font=("Microsoft YaHei UI", 8)).pack(side=tk.LEFT)
        ttk.Entry(sb_row2, textvariable=self.var_sb_model, width=13).pack(side=tk.LEFT, padx=(3, 6))
        tk.Label(sb_row2, text="Key", bg=CARD, fg=MUTED, font=("Microsoft YaHei UI", 8)).pack(side=tk.LEFT)
        ttk.Entry(sb_row2, textvariable=self.var_sb_api_key, width=11, show="*").pack(side=tk.LEFT, padx=(3, 6))
        tk.Button(
            sb_row2,
            text="保存慢脑",
            command=self._on_save_slow_brain,
            bg=ACCENT,
            fg="white",
            relief=tk.FLAT,
            padx=8,
            pady=2,
            cursor="hand2",
        ).pack(side=tk.LEFT)

        preview_card = tk.Frame(right, bg=CARD, padx=10, pady=8)
        preview_card.pack(fill=tk.X, pady=(0, 10))
        tk.Label(preview_card, text="脱敏 SoM 画面预览（左下角 UID 自动打码）", bg=CARD, fg=MUTED, font=("Microsoft YaHei UI", 8)).pack(anchor=tk.W)
        self.lbl_preview = tk.Label(
            preview_card,
            text="点击「只读感知当前画面 (SoM)」可预览当前游戏识别结果",
            bg="#0d1017",
            fg=MUTED,
            height=9,
        )
        self.lbl_preview.pack(fill=tk.X, pady=(4, 0))

        log_card = tk.Frame(right, bg=CARD, padx=10, pady=8)
        log_card.pack(fill=tk.BOTH, expand=True)
        tk.Label(log_card, text="运行日志与晨间战报", bg=CARD, fg=MUTED, font=("Microsoft YaHei UI", 8)).pack(anchor=tk.W)
        self.txt_log = tk.Text(
            log_card,
            bg="#0d1017",
            fg=FG,
            insertbackground=FG,
            relief=tk.FLAT,
            wrap=tk.WORD,
            font=("Consolas", 9),
            height=8,
        )
        self.txt_log.pack(fill=tk.BOTH, expand=True, pady=(4, 0))
        self._append_log(f"BetterSP v{__version__} 已就绪。已加载 {len(self._goals)} 条培养队列目标。\n")

    def _update_dungeon_options(self, *, keep_current: bool = False) -> None:
        grp = self.var_group.get()
        names = DUNGEON_GROUPS.get(grp, DUNGEON_GROUPS["日常筹备"])
        display = [format_dungeon_display(n) for n in names]
        self.cmb_dungeon.configure(values=display)
        if not keep_current or self.var_dungeon.get() not in display:
            self.var_dungeon.set(display[0])

    def _on_group_changed(self, _event: Any = None) -> None:
        self._update_dungeon_options(keep_current=False)

    def _browse_launcher(self) -> None:
        selected = filedialog.askopenfilename(
            title="选择《白银之城》官方 Launcher.exe",
            filetypes=[("Executable", "*.exe"), ("All files", "*.*")],
        )
        if selected:
            self.var_launcher.set(selected)

    def _refresh_goals_listbox(self) -> None:
        self.lst_goals.delete(0, tk.END)
        cfg = UserConfig(goals=self._goals)
        left = {id(g): runs for g, runs in remaining_goals(cfg, self._ledger.summary())}
        for g in self._goals:
            title = f"{g.character} · {g.material}" if g.character else "每日"
            remaining = f"余 {left[id(g)]}/{g.runs_needed} 份" if g.enabled else "已停用"
            self.lst_goals.insert(tk.END, f"{title} · {g.dungeon} {TIER_LABELS[g.tier]}  {remaining}")

    def _remove_goal(self) -> None:
        for index in reversed(self.lst_goals.curselection()):
            del self._goals[index]
        self._refresh_goals_listbox()

    def _add_material(self) -> None:
        dialog = tk.Toplevel(self.root, bg=CARD, padx=18, pady=14)
        dialog.title("添加角色材料")
        dialog.transient(self.root)
        dialog.grab_set()
        character = tk.StringVar(value=next(iter(CHARACTER_SOURCES)))
        item = tk.StringVar()
        tier = tk.StringVar(value=self.var_tier.get())
        owned, target, drop = (tk.StringVar(value=v) for v in ("0", "", ""))
        fields = (("角色", character, tuple(CHARACTER_SOURCES)), ("材料", item, ()),
                  ("难度", tier, TIER_LABELS), ("现有数量", owned, None),
                  ("目标总量", target, None), ("每份预计掉落", drop, None))
        for row, (title, var, options) in enumerate(fields):
            tk.Label(dialog, text=title, bg=CARD, fg=FG).grid(row=row, column=0, sticky="w", pady=5)
            if options is None:
                field = ttk.Entry(dialog, textvariable=var, width=29)
            else:
                field = ttk.Combobox(dialog, textvariable=var, values=options, state="readonly", width=27)
                if var is item:
                    items = field
            field.grid(row=row, column=1, padx=(12, 0))
        hint = tk.Label(dialog, bg=CARD, fg=MUTED, justify=tk.LEFT)
        hint.grid(row=6, columnspan=2, pady=10, sticky="w")

        def build() -> DungeonGoal:
            return DungeonGoal.for_material(character.get(), item.get(), int(owned.get()),
                                            int(target.get()), int(drop.get()), TIER_LABELS.index(tier.get()))

        def preview(*_) -> None:
            dungeon = material_sources(character.get())[item.get()]
            try:
                goal = build()
                cost = resolve_dungeon_group(dungeon)[1] * goal.runs_needed
                line = f"缺 {goal.material_gap} 个，预计 {goal.runs_needed} 份，共 {cost} 点精力"
            except ValueError:
                line = "请填目标总量与每份预计掉落，均为正整数"
            hint.configure(text=f"{dungeon} · {line}\n按已领份数跨天续刷，实际库存请在游戏中核对。")

        def update_items(*_) -> None:
            items.configure(values=tuple(material_sources(character.get())))
            items.current(0)

        def add() -> None:
            try:
                goal = build()
            except ValueError:
                messagebox.showerror("数量无效", "请用整数填写，目标须高于库存，每份掉落至少为 1。", parent=dialog)
                return
            self._goals.append(goal)
            self.var_fallback.set(False)
            self._refresh_goals_listbox()
            dialog.destroy()

        character.trace_add("write", update_items)
        for var in (item, owned, target, drop):
            var.trace_add("write", preview)
        update_items()
        tk.Button(dialog, text="加入队列并关闭保底刷取", command=add, bg=ACCENT, fg="white",
                  relief=tk.FLAT, pady=6).grid(row=7, columnspan=2, sticky="ew")

    def add_selected_goal(self) -> None:
        dungeon = parse_dungeon_display(self.var_dungeon.get())
        tier_idx = TIER_LABELS.index(self.var_tier.get()) if self.var_tier.get() in TIER_LABELS else 0
        runs = max(1, int(self.var_goal_runs.get() or 1))
        self._goals.append(DungeonGoal(dungeon=dungeon, tier=tier_idx, target_runs=runs))
        self._refresh_goals_listbox()

    def clear_goals(self) -> None:
        self._goals.clear()
        self._refresh_goals_listbox()

    def collect_config(self) -> UserConfig:
        dungeon = parse_dungeon_display(self.var_dungeon.get())
        tier_idx = TIER_LABELS.index(self.var_tier.get()) if self.var_tier.get() in TIER_LABELS else 0
        budget = max(0, min(240, int(self.var_budget.get() or 0)))
        return UserConfig(
            auto_launch=bool(self.var_auto_launch.get()),
            claim_monthly_and_mail=bool(self.var_monthly_mail.get()),
            verify_simplified_combat=bool(self.var_verify_combat.get()),
            clear_stamina=bool(self.var_clear_stamina.get()),
            dungeon=dungeon,
            tier=tier_idx,
            budget=budget,
            prefer_double=bool(self.var_prefer_double.get()),
            claim_estate_and_dispatch=bool(self.var_estate.get()),
            claim_roam_and_pass=bool(self.var_roam_pass.get()),
            launcher_path=self.var_launcher.get().strip(),
            goals=list(self._goals),
            use_fallback=self.var_fallback.get(),
        )

    def save_config(self) -> Path:
        cfg = self.collect_config()
        self._config = cfg
        return save_user_config(cfg)

    def collect_slow_brain_config(self) -> SlowBrainConfig:
        return SlowBrainConfig(
            enabled=bool(self.var_sb_enabled.get()),
            base_url=self.var_sb_base_url.get().strip(),
            model=self.var_sb_model.get().strip(),
            api_key=self.var_sb_api_key.get(),
            max_takeover_steps=self._sb_config.max_takeover_steps,
            timeout_s=self._sb_config.timeout_s,
        )

    def save_slow_brain_config(self) -> Path:
        sb_cfg = self.collect_slow_brain_config()
        self._sb_config = sb_cfg
        return save_slow_brain_config(sb_cfg)

    def _on_save_slow_brain(self) -> None:
        try:
            p = self.save_slow_brain_config()
            status = "已启用" if self._sb_config.is_ready() else "未就绪（需勾选并填 URL 与 Model）"
            self._append_log(f"[慢脑] 配置已保存到 {p}（状态：{status}，Key={'已设置' if self._sb_config.api_key else '未设置'}）\n")
        except Exception as exc:
            messagebox.showerror("慢脑配置无效", str(exc))

    def _on_start_mcp_daemon(self) -> None:
        root_dir = get_project_root()
        launch_py = root_dir / "scripts" / "launch.py"
        python_exe = root_dir / ".venv" / "Scripts" / "python.exe"
        exe = str(python_exe) if python_exe.is_file() else sys.executable
        flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        try:
            subprocess.Popen(
                [exe, str(launch_py), "mcp"],
                cwd=str(root_dir),
                creationflags=flags,
            )
            self._append_log("[慢脑] 已拉起管理员 MCP 服务窗口 (127.0.0.1:18765/mcp)，供 Antigravity 实时接管。\n")
        except Exception as exc:
            self._append_log(f"[慢脑] 启动 MCP 服务失败：{exc}\n")

    def _on_save_clicked(self) -> None:
        try:
            p = self.save_config()
            self._append_log(f"[配置] 已保存到 {p}\n")
        except Exception as exc:
            messagebox.showerror("配置无效", str(exc))

    def _append_log(self, text: str) -> None:
        self.txt_log.insert(tk.END, text)
        self.txt_log.see(tk.END)

    def _show_som_image(self, img_path: str | Path) -> None:
        p = Path(img_path)
        if not p.is_file():
            return
        with Image.open(p) as im:
            im.thumbnail((540, 260))
            photo = ImageTk.PhotoImage(im.copy())
        self._preview_photo = photo
        self.lbl_preview.configure(image=photo, text="", height=0)

    def refresh_status(self) -> None:
        admin = is_current_process_admin()
        self.lbl_admin.configure(
            text="管理员权限：已就绪" if admin else "普通权限：请提权重启",
            fg=OK if admin else WARN,
        )
        ocr_ok = check_local_ocr_ready()
        self.lbl_ocr.configure(
            text="OCR: ppocr_v5 离线就绪" if ocr_ok else "OCR: 模型缺失",
            fg=OK if ocr_ok else DANGER,
        )
        game_wins = find_silver_palace_windows()
        if game_wins:
            w = game_wins[0]
            self.lbl_game.configure(
                text=f"游戏运行中 ({w['client_width']}x{w['client_height']})",
                fg=OK,
            )
        else:
            launcher_wins = find_silver_palace_launcher_windows()
            if launcher_wins:
                self.lbl_game.configure(text="启动器已打开（游戏未启动）", fg=WARN)
            else:
                self.lbl_game.configure(text="游戏未启动（可勾选自动启动）", fg=MUTED)

    def _schedule_status_poll(self) -> None:
        self.refresh_status()
        self.root.after(4000, self._schedule_status_poll)

    def _format_audit_entry(self, entry: dict[str, Any]) -> str:
        ts = str(entry.get("ts", ""))
        hhmmss = ts.split("T")[-1][:8] if "T" in ts else ts[:8]
        kind = str(entry.get("kind", "event"))
        if kind == "sense":
            detail = f"{entry.get('page_id')} ({entry.get('mark_count', 0)} marks)"
        elif kind == "action":
            detail = f"{entry.get('action')} -> ok={entry.get('ok')} [{entry.get('method_used')}] Δ={entry.get('frame_delta')}"
        elif kind == "recovery":
            detail = f"{entry.get('status')} final={entry.get('final_page')} steps={entry.get('steps_taken')}"
        elif kind == "slow_brain":
            detail = f"step#{entry.get('step', '?')} {entry.get('action') or entry.get('task', '')} {entry.get('status', '')} {entry.get('reason', '')}".strip()
        elif kind == "task":
            detail = f"{entry.get('task')} -> {entry.get('status')}"
        else:
            detail = ", ".join(f"{k}={v}" for k, v in entry.items() if k not in ("ts", "game_day", "kind"))
        return f"[{hhmmss}] {kind}: {detail}\n"

    def _poll_live_audit(self) -> None:
        if not (self._worker and self._worker.is_alive()):
            return
        entries = get_audit_logger().tail(limit=10)
        for entry in entries:
            ts = str(entry.get("ts", ""))
            if ts and ts > self._last_audit_ts:
                self._last_audit_ts = ts
                self._append_log(self._format_audit_entry(entry))
                som = entry.get("som_path")
                if som:
                    self._show_som_image(som)

    def _pump_events(self) -> None:
        try:
            while True:
                kind, payload = self._events.get_nowait()
                if kind == "log":
                    self._append_log(str(payload))
                elif kind == "som":
                    self._show_som_image(payload)
                elif kind == "done":
                    self._refresh_goals_listbox()
                    self.btn_run.configure(state=tk.NORMAL)
        except queue.Empty:
            pass
        self._poll_live_audit()
        self.root.after(150, self._pump_events)

    def _start_worker(self, title: str, fn) -> None:
        if self._worker and self._worker.is_alive():
            self._append_log("[提示] 已有任务正在运行，请等待完成或按 F8 停止。\n")
            return
        tail = get_audit_logger().tail(limit=1)
        self._last_audit_ts = str(tail[-1].get("ts", "")) if tail else ""
        if not is_current_process_admin():
            self._append_log("[警告] 当前为普通权限，无法向管理员权限游戏发送点击/按键，请先点击右上角「管理员提权重启」！\n")
        self.btn_run.configure(state=tk.DISABLED)
        self._append_log(f"\n[{title}] 开始执行...\n")

        def _runner() -> None:
            try:
                fn()
            except Exception as exc:
                self._events.put(("log", f"[{title}] 异常中断：{exc}\n"))
            finally:
                self._events.put(("done", None))

        self._worker = threading.Thread(target=_runner, daemon=True)
        self._worker.start()

    def _activities(self):
        from bettersp.activities import run_activity
        from bettersp.wake import TASKS, DAYS, schedule

        window = tk.Toplevel(self.root, bg=CARD, padx=20, pady=16)
        window.title("BetterSP · 活动与定时唤醒")
        window.transient(self.root)
        labels = ("已保存的日常", "希尔伯特旅馆", "峰值营业咖啡", "红藤秘弈")
        days = ("每天", "每周一", "每周二", "每周三", "每周四", "每周五", "每周六", "每周日")
        def label(text, color=FG):
            tk.Label(window, text=text, bg=CARD, fg=color, justify=tk.LEFT).pack(anchor="w", pady=5)
        label("独立任务   ·   每项可单独定时")
        row = tk.Frame(window, bg=CARD)
        row.pack(fill=tk.X)
        choice = ttk.Combobox(row, values=labels, width=18, state="readonly")
        choice.current(1)
        choice.pack(side=tk.LEFT, padx=(0, 6))

        def start():
            task, title = TASKS[choice.current()], choice.get()
            if task == "daily_suite":
                window.destroy()
                self._on_run_daily()
                return
            def job():
                res = run_activity(self._session, self._ledger, task, config=self._config)
                path = res.get("takeover_payload", {}).get("som_image_path")
                if path:
                    self._events.put(("som", path))
                self._events.put(("log", f"[{title}] {res.get('status')} {res.get('reason', '')} "
                                         f"{res.get('metrics', {})}\n"))
            window.destroy()
            self._start_worker(title, job)

        ttk.Button(row, text="立即运行", command=start).pack(side=tk.LEFT)
        label("旅馆检查周报酬后沿用队伍挑战辉煌岁月。\n峰值未解锁时尝试一关经典首通。\n咖啡和红藤均不消耗行程领奖。", MUTED)
        label("本地时间   ·   HH:mm")
        timer = tk.Frame(window, bg=CARD)
        timer.pack(fill=tk.X)
        day = ttk.Combobox(timer, values=days, width=10, state="readonly")
        day.current(1)
        day.pack(side=tk.LEFT)
        at = ttk.Entry(timer, width=9)
        at.pack(side=tk.LEFT, padx=6)
        label("唤醒需系统允许唤醒计时器、交流供电和已解锁桌面。\n请保持新版管理员 MCP 服务运行。启用会更新所选任务。", WARN)
        controls = tk.Frame(window, bg=CARD)
        controls.pack(fill=tk.X)
        def update(mode):
            task, title = TASKS[choice.current()], choice.get()
            weekday, clock = DAYS[day.current()], at.get().strip()
            def job():
                info = schedule(mode, task, clock, weekday)
                self._events.put(("log", f"[唤醒 · {title}] {info}\n"))
            self._start_worker("定时唤醒", job)
        for text, mode in (("预览", "preview"), ("启用 / 更新", "enable"), ("查询", "status"), ("移除", "disable")):
            ttk.Button(controls, text=text, command=lambda m=mode: update(m)).pack(side=tk.LEFT, padx=3)

    def _on_run_daily(self) -> None:
        claim = self._ledger.load().get("pending_claim")
        if claim:
            answer = messagebox.askyesnocancel(
                "请先核对上次领奖",
                f"{claim['day']} · {claim['dungeon']} · {claim['amount']} 点精力\n"
                "游戏内已按此金额领奖吗？是 = 补记，否 = 撤销待定，取消 = 保留。\n本次只核对账单。")
            if answer is not None:
                self._ledger.resolve_claim(answer)
                self._refresh_goals_listbox()
            return
        try:
            self.save_config()
            self.save_slow_brain_config()
        except Exception as exc:
            messagebox.showerror("配置无效", str(exc))
            return
        cfg = self._config

        def _job() -> None:
            res = run_daily_suite(self._session, self._ledger, config=cfg)
            for step in res.get("results", []):
                payload = step.get("takeover_payload")
                if isinstance(payload, dict) and payload.get("som_image_path"):
                    self._events.put(("som", payload["som_image_path"]))
            self._events.put(("log", f"[完成] 状态={res.get('status')} | 战报={res.get('report_path', '')}\n"))
            report = read_latest_morning_report()
            self._events.put(("log", "\n" + report["markdown"] + "\n"))

        self._start_worker("一键清日常", _job)

    def _on_stop(self) -> None:
        get_stop_controller().request_stop("STOPPED_BY_GUI_BUTTON")
        self._session.release_all_inputs()
        self._append_log("[停止] 已发送紧急停止信号并尝试释放按键。\n")

    def _on_sense(self) -> None:
        def _job() -> None:
            self._session.connect()
            snap = self._session.sense(annotate=True)
            self._events.put(
                (
                    "log",
                    f"[感知] 页面={snap.page_state.page_id} ({snap.page_state.confidence:.2f}) | 标记={len(snap.ocr_boxes)}\n",
                )
            )
            if snap.som_path:
                self._events.put(("som", str(snap.som_path)))

        self._start_worker("只读感知", _job)

    def _on_unstuck(self) -> None:
        def _job() -> None:
            self._session.connect()
            rep = escape_to_world(self._session, max_steps=6)
            self._events.put(("log", f"[脱困] status={rep.status} final={rep.final_page} steps={rep.steps_taken}\n"))
            if rep.takeover_payload and rep.takeover_payload.get("som_image_path"):
                self._events.put(("som", rep.takeover_payload["som_image_path"]))

        self._start_worker("自愈脱困", _job)

    def _on_skip_story(self) -> None:
        def job() -> None:
            result = skip_current_story(self._session)
            self._events.put(("log", f"[仅当前剧情] {result['status']} · 若出现分支请手动处理。\n"))

        self._start_worker("跳过当前剧情", job)

    def _on_show_report(self) -> None:
        report = read_latest_morning_report()
        self.txt_log.delete("1.0", tk.END)
        self._append_log(report["markdown"] + "\n")

    def _on_preview_plan(self) -> None:
        cfg = self.collect_config()
        summary = DailyLedger().summary()
        allocs = plan_stamina_runs(cfg, summary=summary)
        self._append_log(f"\n[体力分配预览] 每日上限 {cfg.budget} · 今日已用 {summary['stamina_spent']} · 周本已记 {summary['weekly_claims']}/3\n")
        if not allocs:
            self._append_log("  - 没有可刷份数，请检查目标、预算、待核对记录和周本次数\n")
            return
        for item in allocs:
            self._append_log(
                f"  - [{item['source']}] {item['group']} · {item['dungeon']} × {item['planned_runs']}份 ({item['allocated_budget']}点)\n"
            )

    def _relaunch_as_admin(self) -> None:
        if sys.platform != "win32":
            return
        root_dir = get_project_root()
        pythonw = root_dir / ".venv" / "Scripts" / "pythonw.exe"
        exe = str(pythonw) if pythonw.is_file() else sys.executable
        launch_py = root_dir / "scripts" / "launch.py"
        ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            exe,
            f'"{launch_py}" gui --elevated --foreground',
            str(root_dir),
            1,
        )
        self.root.destroy()


def _enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (OSError, AttributeError):
        pass


def build_gui(*, withdraw: bool = False, auto_poll: bool = True) -> tuple[tk.Tk, BetterSPControlApp]:
    _enable_dpi_awareness()
    root = tk.Tk()
    if withdraw:
        root.withdraw()
    app = BetterSPControlApp(root, auto_poll=auto_poll)
    return root, app


def main() -> int:
    try:
        root, _app = build_gui(withdraw=False, auto_poll=True)
        root.mainloop()
        return 0
    except BaseException as exc:
        tb = redact_uid_text(traceback.format_exc())
        log_path = get_logs_dir() / "gui_crash.log"
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().isoformat(timespec="seconds")
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"\n=== [{stamp}] BetterSP GUI Crash ===\n{tb}\n")
        except OSError:
            pass
        if sys.platform == "win32":
            msg = redact_uid_text(f"BetterSP 可视化控制台异常退出：{exc}\n\n日志：{log_path}")
            try:
                ctypes.windll.user32.MessageBoxW(0, msg, "BetterSP 错误", 0x10)
            except OSError:
                pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
