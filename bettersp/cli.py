"""CLI entry point for BetterSP diagnostics, read-only sensing, task runs, and MCP serving."""

from __future__ import annotations

import argparse
import json
import sys

from bettersp import __version__
from bettersp.activities import ACTIVITIES, run_activity
from bettersp.actuator import SilverPalaceSession
from bettersp.audit import get_audit_logger
from bettersp.combat import ensure_simplified_combat
from bettersp.fast_tasks import (
    claim_estate_and_dispatch,
    claim_monthly_and_mail,
    claim_roam_and_pass,
    clear_stamina,
    run_daily_suite,
)
from bettersp.launcher import discover_launcher_path, ensure_game_entered
from bettersp.paths import bridge_ocr_to_maamcp, check_local_ocr_ready, ensure_runtime_dirs, get_ocr_dir, get_resource_dir
from bettersp.materials import CHARACTER_SOURCES, DROPS
from bettersp.planner import (
    DUNGEON_GROUPS,
    PREP_MATERIAL_LABELS,
    TIER_LABELS,
    load_user_config,
    plan_stamina_runs,
)
from bettersp.report import read_latest_morning_report
from bettersp.safety import DailyLedger
from bettersp.story import skip_current_story
from bettersp.unstuck import escape_to_world
from bettersp.win32_admin import (
    find_silver_palace_launcher_windows,
    find_silver_palace_windows,
    is_current_process_admin,
)


def _dump(obj: object) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    ensure_runtime_dirs()
    bridge_ocr_to_maamcp()

    parser = argparse.ArgumentParser(prog="bettersp-cli", description="BetterSP Dual-Brain Silver Palace CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show window, UIPI elevation, OCR model, and daily ledger status")

    p_sense = sub.add_parser("sense", help="Read-only screenshot + ppocr_v5 OCR + SoM annotation")
    p_sense.add_argument("--no-annotate", action="store_true")

    p_unstuck = sub.add_parser("unstuck", help="Escape current modal/detail page back to MAIN_WORLD")
    p_unstuck.add_argument("--max-steps", type=int, default=6)

    p_audit = sub.add_parser("audit", help="Show recent redacted JSONL audit trail entries")
    p_audit.add_argument("--limit", type=int, default=30)
    p_audit.add_argument("--kind", default=None)

    p_run = sub.add_parser("run", help="Run a Fast-Brain task module")
    p_run.add_argument(
        "--task",
        default="daily_suite",
        choices=(
            "daily_suite", *ACTIVITIES,
            "monthly_mail",
            "estate_dispatch",
            "clear_stamina",
            "roam_pass",
            "skip_story",
            "verify_combat",
            "launch_and_enter",
        ),
    )
    p_run.add_argument("--budget", type=int, default=210)
    p_run.add_argument("--dungeon", default="实战锻炼")
    p_run.add_argument("--tier", type=int, default=0)
    p_run.add_argument("--use-config", action="store_true")
    p_run.add_argument("--no-auto-combat", action="store_true")

    sub.add_parser("gui", help="Launch BetterSP dark-mode desktop control center")
    sub.add_parser("catalog", help="Show 26-dungeon catalog, UserConfig, and stamina plan preview")

    p_report = sub.add_parser("report", help="Print the latest Morning Battle Report")
    p_report.add_argument("--json", action="store_true")

    p_launch = sub.add_parser("launch", help="Launch official Silver Palace client and wait for MAIN_WORLD")
    p_launch.add_argument("--no-monthly", action="store_true")
    p_launch.add_argument("--timeout", type=float, default=180.0)

    p_serve = sub.add_parser("serve", help="Run BetterSP MCP server")
    p_serve.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=18765)

    from bettersp.wake import DAYS, TASKS, schedule
    wake = sub.add_parser("wake", help="Windows 交互式定时唤醒")
    wake.add_argument("mode", choices=("preview", "enable", "status", "disable"))
    wake.add_argument("--task", choices=TASKS, default="daily_suite")
    wake.add_argument("--at", default="")
    wake.add_argument("--day", choices=DAYS, default="Daily")
    args = parser.parse_args(argv)
    if args.cmd == "wake":
        try:
            _dump(schedule(args.mode, args.task, args.at, args.day))
        except (ValueError, RuntimeError) as exc:
            parser.error(str(exc))
        return 0
    if args.cmd == "status":
        _dump(
            {
                "name": "BetterSP",
                "version": __version__,
                "caller_is_admin": is_current_process_admin(),
                "ocr_model_ready": check_local_ocr_ready(),
                "ocr_model_dir": str(get_ocr_dir()),
                "resource_dir": str(get_resource_dir()),
                "game_windows": find_silver_palace_windows(),
                "launcher_windows": find_silver_palace_launcher_windows(),
                "discovered_launcher": str(discover_launcher_path() or ""),
                "user_config": load_user_config().to_dict(),
                "ledger": DailyLedger().summary(),
            }
        )
        return 0

    if args.cmd == "gui":
        from bettersp.gui import main as gui_main

        return gui_main()

    if args.cmd == "catalog":
        cfg = load_user_config()
        _dump(
            {
                "groups": {k: list(v) for k, v in DUNGEON_GROUPS.items()},
                "character_sources": CHARACTER_SOURCES,
                "drops": DROPS,
                "prep_materials": PREP_MATERIAL_LABELS,
                "tiers": list(TIER_LABELS),
                "user_config": cfg.to_dict(),
                "planned_runs": plan_stamina_runs(cfg, summary=DailyLedger().summary()),
            }
        )
        return 0

    if args.cmd == "report":
        rep = read_latest_morning_report()
        if args.json:
            _dump(rep)
        else:
            print(rep["markdown"])
        return 0

    if args.cmd == "launch":
        session = SilverPalaceSession()
        cfg = load_user_config()
        res = ensure_game_entered(
            session,
            DailyLedger(),
            launcher_path=cfg.launcher_path,
            auto_launch=True,
            claim_monthly=not args.no_monthly,
            timeout_s=args.timeout,
        )
        _dump(res)
        return 0 if res.get("status") == "OK" else 1

    if args.cmd == "sense":
        session = SilverPalaceSession()
        info = session.connect()
        snap = session.sense(annotate=not args.no_annotate)
        _dump({"connection": info, "sense": snap.to_payload()})
        return 0

    if args.cmd == "unstuck":
        session = SilverPalaceSession()
        session.connect()
        rep = escape_to_world(session, max_steps=args.max_steps)
        _dump(rep.to_dict())
        return 0 if rep.recovered else 1

    if args.cmd == "audit":
        _dump(get_audit_logger().tail(limit=args.limit, kind=args.kind))
        return 0

    if args.cmd == "run":
        session = SilverPalaceSession()
        ledger = DailyLedger()
        auto_combat = not args.no_auto_combat
        cfg = load_user_config() if args.use_config else None
        if args.task in ACTIVITIES:
            res = run_activity(session, ledger, args.task, auto_combat=auto_combat, config=cfg)
            _dump(res)
            return 0 if res["status"] in ("OK", "SKIPPED_WEEKLY_CAP") else 1
        if args.task == "launch_and_enter":
            c = cfg or load_user_config()
            res = ensure_game_entered(
                session,
                ledger,
                launcher_path=c.launcher_path,
                auto_launch=c.auto_launch,
                claim_monthly=c.claim_monthly_and_mail,
            )
            _dump(res)
            return 0 if res.get("status") == "OK" else 1
        if args.task == "daily_suite" and cfg is not None:
            res = run_daily_suite(session, ledger, auto_combat=auto_combat, config=cfg)
            _dump(res)
            return 0 if res.get("status") in ("OK", "IN_PROGRESS_ENTERED", "SKIPPED") else 1

        session.connect()
        dispatch = {
            "skip_story": lambda: skip_current_story(session),
            "daily_suite": lambda: run_daily_suite(
                session,
                ledger,
                budget=args.budget,
                dungeon=args.dungeon,
                tier=args.tier,
                auto_combat=auto_combat,
            ),
            "monthly_mail": lambda: claim_monthly_and_mail(session, ledger),
            "estate_dispatch": lambda: claim_estate_and_dispatch(session, ledger),
            "clear_stamina": lambda: clear_stamina(
                session,
                ledger,
                dungeon=args.dungeon,
                budget=args.budget,
                tier=args.tier,
                auto_combat=auto_combat,
            ),
            "roam_pass": lambda: claim_roam_and_pass(session, ledger),
            "verify_combat": lambda: ensure_simplified_combat(session, ledger),
        }
        res = dispatch[args.task]()
        _dump(res)
        return 0 if res.get("status") in ("OK", "IN_PROGRESS_ENTERED", "SKIPPED") else 1

    if args.cmd == "serve":
        from bettersp.server import run_server

        run_server(transport=args.transport, host=args.host, port=args.port)
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
