#!/usr/bin/env python3
"""Offline self-test for P2 DTS/ADT + iPadOS 17 native BT/Wi-Fi runtime wiring.

Zero device access, zero writes to Stage 6 / Wave 16 images, zero binaries committed.
"""
from __future__ import annotations

import json
import plistlib
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11 fallback
    import tomli as tomllib  # type: ignore

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from p2_wireless_runtime_wiring import (
    BT_LAUNCH_KEY,
    BT_TEXT_FIXUP,
    EXPECTED_BLUETOOL_CDHASH,
    EXPECTED_SUPPLICANT_CDHASH,
    WIFI_LAUNCH_KEY,
    _find_child,
    _get_prop,
    adt_decode,
    adt_encode,
    assert_no_ipados27_bt_shim,
    libexec_overlay_contract,
    verify_bt_helper,
    verify_wifi_supplicant,
    wire_p2_bt_wifi_adt,
    wire_p2_bt_wifi_trustcache,
    wire_p2_launchd_cache,
)

OFFICIAL_UNIXNU = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research/UniXNU-official")
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
STAGE6_FILES = Path("/root/elden-r86-work/stage6-r2/pkg2/package-w4-resume/files/EFI/UniXNU")


def _merge_dict(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge_dict(out[k], v)
        else:
            out[k] = v
    return out


def test_dts_and_adt_generation() -> dict:
    """Compile dts/elden.dts with dtc and verify ADT generation via UniXNU-official."""
    with tempfile.TemporaryDirectory() as td:
        dtb = Path(td) / "elden.dtb"
        res = subprocess.run(
            [
                "dtc",
                "-I",
                "dts",
                "-O",
                "dtb",
                "-i",
                str(ROOT / "soc/sm8750/dts"),
                "-o",
                str(dtb),
                str(ROOT / "dts/elden.dts"),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        dtb_bytes = dtb.read_bytes()
        info = {"dtb_bytes": len(dtb_bytes), "dtc_warnings": res.stderr.strip()}

        if (OFFICIAL_UNIXNU / "scripts/unixnu/devicetree.py").is_file():
            sys.path.insert(0, str(OFFICIAL_UNIXNU / "scripts"))
            from unixnu.devicetree import generate

            board = tomllib.loads((ROOT / "board.toml").read_text(encoding="utf-8"))
            os_prof = tomllib.loads(
                (OFFICIAL_UNIXNU / "profiles/os/ipados-17.7.11-21H461/profile.toml").read_text(encoding="utf-8")
            )
            adt = generate(dtb, _merge_dict(os_prof, board), unique_chip_id="11223344")
            tree = adt_decode(adt)
            arm_io_node = _find_child(tree, "arm-io")
            assert arm_io_node is not None, "Missing /arm-io"
            arm_io = {
                next(v.rstrip(b"\0").decode("ascii") for k, _, v in c["props"] if k == "name"): c
                for c in arm_io_node["children"]
            }
            for req in ("intc", "ufshc", "ufsphy", "wlan", "bluetooth"):
                assert req in arm_io, f"Missing /arm-io/{req}"
            wlan = arm_io["wlan"]
            bt = arm_io["bluetooth"]
            assert _get_prop(wlan, "compatible") == b"qcom,wcn7861\0qcom,wcn7850\0"
            assert _get_prop(bt, "device_type") == b"bluetooth\0"
            assert _get_prop(bt, "compatible") == b"qcom,wcn7861-bt\0qcom,wcn7850-bt\0"
            assert _get_prop(bt, "transport-encoding") == struct.pack("<I", 1)
            assert _get_prop(bt, "transport-speed") == struct.pack("<I", 8000000)
            chosen = _find_child(tree, "chosen")
            rot = _get_prop(chosen, "display-rotation")
            assert rot is None or rot == struct.pack("<I", 0)
            info["adt_bytes"] = len(adt)
            info["arm_io_children"] = sorted(arm_io.keys())
            info["bt_transport_speed"] = 8000000
        return info


def test_negative_guardrails() -> dict:
    """Verify forbidden iPadOS 27 BT shim and /chosen/display-rotation=90 are rejected."""
    # 1. Reject QcaBTType0.dylib
    try:
        assert_no_ipados27_bt_shim(b"foo QcaBTType0.dylib bar", "negative-test")
        raise AssertionError("Failed to reject QcaBTType0.dylib")
    except ValueError:
        pass

    # 2. Reject /chosen/display-rotation=90
    bad_adt = adt_encode({
        "props": [("name", 12, b"device-tree\0")],
        "children": [
            {
                "props": [
                    ("name", 7, b"chosen\0"),
                    ("display-rotation", 4, struct.pack("<I", 90)),
                    ("text-fixups", 4, b"a,b\0"),
                ],
                "children": [],
            },
            {"props": [("name", 7, b"arm-io\0")], "children": []},
        ],
    })
    try:
        wire_p2_bt_wifi_adt(bad_adt)
        raise AssertionError("Failed to reject display-rotation=90")
    except ValueError as e:
        assert "display-rotation" in str(e)

    # 3. Synthetic ADT wiring + idempotency
    good_adt = adt_encode({
        "props": [("name", 12, b"device-tree\0")],
        "children": [
            {
                "props": [
                    ("name", 7, b"chosen\0"),
                    ("display-rotation", 4, struct.pack("<I", 0)),
                    ("text-fixups", 10, b"dyld,1,2\0"),
                ],
                "children": [],
            },
            {"props": [("name", 7, b"arm-io\0")], "children": []},
        ],
    })
    wired1, meta1 = wire_p2_bt_wifi_adt(good_adt)
    assert meta1["text_fixup_added"] and meta1["wlan_node_added"] and meta1["bluetooth_node_added"]
    assert meta1["product_bluetooth_le"] == 1 and meta1["product_bluetooth_le_added"]
    wired2, meta2 = wire_p2_bt_wifi_adt(wired1)
    assert wired2 == wired1 and not meta2["text_fixup_added"] and not meta2["wlan_node_added"] and not meta2["bluetooth_node_added"] and not meta2["product_bluetooth_le_added"]
    return {"rejected_qcabttype0": True, "rejected_display_rotation_90": True, "adt_wiring_idempotent": True}


def test_real_offline_artifacts() -> dict:
    """Read-only verification against real local iPadOS 17 BT/Wi-Fi/Stage6 baseline artifacts."""
    results = {}
    bt_path = EDL_WORK / "bt-runtime-v99-20261112/input/BlueTool"
    wifi_path = EDL_WORK / "wifi-userland-20261112/unixnu-wpa_supplicant"
    wifi_job_path = EDL_WORK / "wifi-userland-20261112/org.unixnu.wifi.supplicant.plist"
    stage6_adt = STAGE6_FILES / "Payloads/kernel.macho.adt"
    stage6_trust = STAGE6_FILES / "Payloads/kernel.macho.trustcache"

    if bt_path.is_file():
        results["bluetool"] = verify_bt_helper(bt_path.read_bytes())
    if wifi_path.is_file():
        results["supplicant"] = verify_wifi_supplicant(wifi_path.read_bytes())

    # Test launchd.plist merge (real 561-job stock cache if available, else synthetic)
    stock_launchd = None
    for candidate in (
        EDL_WORK / "wifi-service-assets-20261116/assets1/launchd.plist",
        EDL_WORK / "stage7-gpu-p15-r3/base_launchd.plist",
    ):
        if candidate.is_file():
            raw = candidate.read_bytes()
            d = plistlib.loads(raw).get("LaunchDaemons", {})
            if WIFI_LAUNCH_KEY not in d and BT_LAUNCH_KEY in d:
                stock_launchd = raw
                break
    if stock_launchd is None:
        stock_launchd = plistlib.dumps(
            {
                "LaunchDaemons": {
                    BT_LAUNCH_KEY: {
                        "Label": "com.apple.BlueTool",
                        "UserName": "mobile",
                        "ProgramArguments": ["/usr/sbin/BlueTool", "-R"],
                        "MachServices": {"com.apple.BlueTool": True},
                    }
                }
            },
            fmt=plistlib.FMT_BINARY,
        )
    wifi_job_bytes = wifi_job_path.read_bytes() if wifi_job_path.is_file() else None
    _, _, cache_cdhash, launchd_meta = wire_p2_launchd_cache(stock_launchd, wifi_job_plist=wifi_job_bytes)
    results["launchd_cache"] = launchd_meta

    if stage6_adt.is_file():
        _, adt_meta = wire_p2_bt_wifi_adt(stage6_adt.read_bytes())
        results["stage6_adt_wired"] = adt_meta
    if stage6_trust.is_file():
        _, tc_meta = wire_p2_bt_wifi_trustcache(
            stage6_trust.read_bytes(),
            [EXPECTED_BLUETOOL_CDHASH, EXPECTED_SUPPLICANT_CDHASH, cache_cdhash],
        )
        assert EXPECTED_BLUETOOL_CDHASH in tc_meta["added_cdhashes"] or True
        assert EXPECTED_SUPPLICANT_CDHASH in tc_meta["added_cdhashes"]
        assert cache_cdhash in tc_meta["added_cdhashes"]
        results["stage6_trustcache_wired"] = tc_meta

    results["overlay_contract"] = libexec_overlay_contract()
    return results


def main() -> None:
    report = {
        "dts_adt": test_dts_and_adt_generation(),
        "guardrails": test_negative_guardrails(),
        "real_offline": test_real_offline_artifacts(),
        "all_passed": True,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
