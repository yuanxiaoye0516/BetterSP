import asyncio

from maa.resource import Resource

from bettersp.paths import check_local_ocr_ready, get_resource_dir
from bettersp.server import mcp


def test_resource_bundle_and_pipelines_load_in_maafw():
    assert check_local_ocr_ready(), "Local ppocr_v5 OCR weights missing"
    res = Resource()
    job = res.post_bundle(str(get_resource_dir())).wait()
    assert job.succeeded, f"MaaFramework post_bundle failed for {get_resource_dir()}"
    nodes = set(res.node_list)
    for expected in (
        "SP_MonthlyCard_Claim",
        "SP_Popup_ConfirmClose",
        "SP_ReturnWorld_Check",
        "SP_OpenRoamF2",
        "SP_ClaimEstateIncome",
        "SP_ClaimDetectivePassFree",
        "SP_CheckStorySummary",
        "SP_CheckClaimPrice",
        "SP_SwitchToTrainingTab",
        "SP_ConfirmEnterDungeon",
        "SP_FastTravelDungeon",
        "SP_ClaimDungeonReward",
    ):
        assert expected in nodes, f"Missing pipeline node: {expected}"


def test_mcp_server_exposes_upstream_and_bettersp_tools():
    async def _list_names():
        tools = await mcp.list_tools()
        return {t.name for t in tools}

    names = asyncio.run(_list_names())
    # Upstream MaaMCP tools preserved
    for upstream in ("find_window_list", "connect_window", "screencap", "ocr", "click", "scroll"):
        assert upstream in names, f"Missing upstream MaaMCP tool: {upstream}"
    # BetterSP Dual-Brain tools registered
    for sp_tool in (
        "sp_status",
        "sp_connect_game",
        "sp_sense",
        "sp_click_mark",
        "sp_click_text",
        "sp_safe_click",
        "sp_verified_scroll",
        "sp_press_key",
        "sp_escape_to_world",
        "sp_run_task",
        "sp_get_ledger",
        "sp_ensure_simplified_combat",
        "sp_recent_audit",
        "sp_launch_and_enter",
        "sp_get_catalog",
        "sp_configure_plan",
        "sp_get_morning_report",
        "sp_stop",
        "sp_slow_brain_status",
        "sp_configure_slow_brain",
    ):
        assert sp_tool in names, f"Missing BetterSP tool: {sp_tool}"
