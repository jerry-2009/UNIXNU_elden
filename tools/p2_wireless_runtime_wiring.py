"""Offline P2 wireless runtime wiring for iPadOS 17.7.11 (21H461) on Y700 Elden.

Pure-offline, importable helpers ready to integrate into fullstack packaging scripts:
  - iPadOS 17 native BlueTool (NEVER iPadOS 27 QcaBTType0.dylib)
  - 4K-signed unixnu-wpa_supplicant + /usr/libexec bindfs overlay contract
  - /arm-io/wlan + /arm-io/bluetooth ADT nodes (matching dts/elden.dts)
  - /chosen/text-fixups Bluetooth patch (bluetoothd,ddd20,a0050034,1f2003d5)
  - iPadOS 17 launchd.plist merge + 4K detached ad-hoc signature
  - runtime.trustcache append (deduplicated, sorted, original modules preserved)
  - Strict guardrails: no QcaBTType0.dylib, no /chosen/display-rotation=90, no binaries committed.
"""
from __future__ import annotations

import copy
import hashlib
import plistlib
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "tools/legacy-workbench", ROOT / "drivers/EldenGpu"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from icon_cpu_trust import cdhash as macho_cdhash, parts as trust_parts
from Phase15LaunchSource import (
    ADRENOPROBED_JOB_KEY,
    ADRENOPROBED_PATH,
    add_adrenoprobed_job,
    sign_detached_adhoc,
)

# Pinned iPadOS 17 native BlueTool (v98-bt-bootstrap)
EXPECTED_BLUETOOL_SHA256 = "464432d5308fa0998f9b25ed77ff0c2b9a7751377dc0cc992679a32dc7cc571e"
EXPECTED_BLUETOOL_CDHASH = "e88b9aee568d043baf7a20caf4696c051b2ca802"
BT_TEXT_FIXUP = b"bluetoothd,ddd20,a0050034,1f2003d5\0"
BT_LAUNCH_KEY = "/System/Library/LaunchDaemons/com.apple.BlueTool.plist"

# Pinned iPadOS 17 native unixnu-wpa_supplicant (wifi-userland-20261112)
EXPECTED_SUPPLICANT_SHA256 = "f54eb63475c7f3b3cb0d1d1ed78728a941fb8c07e363f88cf8c5095a69adecb7"
EXPECTED_SUPPLICANT_CDHASH = "b02572b5f0fd9e79790645ad33df708b24530295"
WIFI_LAUNCH_KEY = "/System/Library/LaunchDaemons/org.unixnu.wifi.supplicant.plist"
WIFI_SUPPLICANT_PATH = "/usr/libexec/unixnu-wpa_supplicant"
WIFI_CONF_PATH = "/private/var/ngpu/etc/wifi/wpa_supplicant.conf"
WIFI_DEFAULT_JOB = {
    "Label": "org.unixnu.wifi.supplicant",
    "ProgramArguments": [
        WIFI_SUPPLICANT_PATH,
        "-Dsheng",
        "-ien0",
        f"-c{WIFI_CONF_PATH}",
        "-q",
        "-s",
    ],
    "RunAtLoad": True,
    "KeepAlive": True,
    "ThrottleInterval": 3,
    "UserName": "root",
    "Umask": 0o77,
    "ProcessType": "Interactive",
}
WIFI_LAUNCHD_CACHE_IDENT = "org.unixnu.elden.p2.wireless.launchd-cache"

# Forbidden iPadOS 27 Bluetooth shim tokens
FORBIDDEN_IPADOS27_TOKENS = (b"QcaBTType0.dylib", b"QcaBTType0")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def assert_no_ipados27_bt_shim(blob: bytes, context: str = "blob") -> None:
    for tok in FORBIDDEN_IPADOS27_TOKENS:
        if tok in blob:
            raise ValueError(f"Forbidden iPadOS 27 BT token {tok!r} found in {context}")


def verify_bt_helper(helper_bytes: bytes) -> dict:
    assert_no_ipados27_bt_shim(helper_bytes, "BlueTool")
    digest = sha256_bytes(helper_bytes)
    if digest != EXPECTED_BLUETOOL_SHA256:
        raise ValueError(f"BlueTool SHA256 mismatch: {digest} != {EXPECTED_BLUETOOL_SHA256}")
    cd = macho_cdhash(helper_bytes).hex()
    if cd != EXPECTED_BLUETOOL_CDHASH:
        raise ValueError(f"BlueTool CDHash mismatch: {cd} != {EXPECTED_BLUETOOL_CDHASH}")
    return {"sha256": digest, "cdhash": cd, "bytes": len(helper_bytes)}


def verify_wifi_supplicant(supplicant_bytes: bytes) -> dict:
    digest = sha256_bytes(supplicant_bytes)
    if digest != EXPECTED_SUPPLICANT_SHA256:
        raise ValueError(f"unixnu-wpa_supplicant SHA256 mismatch: {digest} != {EXPECTED_SUPPLICANT_SHA256}")
    cd = macho_cdhash(supplicant_bytes).hex()
    if cd != EXPECTED_SUPPLICANT_CDHASH:
        raise ValueError(f"unixnu-wpa_supplicant CDHash mismatch: {cd} != {EXPECTED_SUPPLICANT_CDHASH}")
    return {"sha256": digest, "cdhash": cd, "bytes": len(supplicant_bytes)}


# ---------------------------------------------------------------------------
# Minimal Apple Device Tree (ADT) binary codec (little-endian, 4-byte aligned)
# ---------------------------------------------------------------------------
def _adt_decode_node(data: bytes, off: int) -> tuple[dict, int]:
    nprops, nchildren = struct.unpack_from("<II", data, off)
    off += 8
    props = []
    for _ in range(nprops):
        name = data[off : off + 32].split(b"\0", 1)[0].decode("ascii")
        size = struct.unpack_from("<I", data, off + 32)[0]
        off += 36
        raw_size = size & 0x7FFFFFFF
        val = data[off : off + raw_size]
        off += (raw_size + 3) & ~3
        props.append((name, size, val))
    children = []
    for _ in range(nchildren):
        child, off = _adt_decode_node(data, off)
        children.append(child)
    return {"props": props, "children": children}, off


def _adt_encode_node(node: dict, out: bytearray) -> None:
    props = node["props"]
    children = node["children"]
    out += struct.pack("<II", len(props), len(children))
    for name, size, val in props:
        nb = name.encode("ascii")
        if len(nb) >= 32:
            raise ValueError(f"ADT property name too long: {name}")
        out += nb + bytes(32 - len(nb))
        out += struct.pack("<I", size)
        out += val
        pad = (-len(val)) & 3
        if pad:
            out += bytes(pad)
    for child in children:
        _adt_encode_node(child, out)


def adt_decode(data: bytes) -> dict:
    tree, end = _adt_decode_node(data, 0)
    if end != len(data):
        raise ValueError(f"ADT trailing bytes: decoded {end} of {len(data)}")
    return tree


def adt_encode(tree: dict) -> bytes:
    out = bytearray()
    _adt_encode_node(tree, out)
    return bytes(out)


def _node_name(node: dict) -> str:
    for k, _, v in node["props"]:
        if k == "name":
            return v.rstrip(b"\0").decode("ascii")
    return ""


def _find_child(parent: dict, name: str) -> dict | None:
    for c in parent["children"]:
        if _node_name(c) == name:
            return c
    return None


def _get_prop(node: dict, name: str) -> bytes | None:
    for k, _, v in node["props"]:
        if k == name:
            return v
    return None


def _set_prop(node: dict, name: str, val: bytes) -> None:
    for i, (k, _, _) in enumerate(node["props"]):
        if k == name:
            node["props"][i] = (name, len(val), val)
            return
    node["props"].append((name, len(val), val))


def wire_p2_bt_wifi_adt(adt_bytes: bytes) -> tuple[bytes, dict]:
    """Wire /arm-io/wlan, /arm-io/bluetooth, and /chosen/text-fixups into a binary ADT.

    Enforces:
      - /chosen/display-rotation stays 0 (or absent); NEVER 90.
      - No iPadOS 27 QcaBTType0.dylib references.
      - Existing /arm-io children and /chosen/text-fixups entries are preserved.
    """
    tree = adt_decode(adt_bytes)
    chosen = _find_child(tree, "chosen")
    arm_io = _find_child(tree, "arm-io")
    if chosen is None or arm_io is None:
        raise ValueError("ADT missing /chosen or /arm-io")

    # Guardrail: /chosen/display-rotation must NOT be 90
    rot = _get_prop(chosen, "display-rotation")
    if rot is not None and rot != struct.pack("<I", 0):
        raise ValueError(f"Forbidden /chosen/display-rotation={rot.hex()} (must remain 0)")

    # 1. /chosen/text-fixups += bluetoothd,ddd20,a0050034,1f2003d5\0
    tf = _get_prop(chosen, "text-fixups")
    if tf is None:
        raise ValueError("ADT /chosen missing baseline text-fixups")
    assert_no_ipados27_bt_shim(tf, "/chosen/text-fixups")
    if not tf.endswith(b"\0"):
        raise ValueError("ADT /chosen/text-fixups must be NUL-terminated")
    if BT_TEXT_FIXUP in tf:
        tf_added = False
    elif b"bluetoothd," in tf:
        raise ValueError("Conflicting bluetoothd entry in /chosen/text-fixups")
    else:
        tf = tf + BT_TEXT_FIXUP
        _set_prop(chosen, "text-fixups", tf)
        tf_added = True

    # 2. /arm-io/wlan (matching dts/elden.dts)
    wlan = _find_child(arm_io, "wlan")
    wlan_added = False
    if wlan is None:
        wlan = {
            "props": [
                ("name", 5, b"wlan\0"),
                ("compatible", len(b"qcom,wcn7861\0qcom,wcn7850\0"), b"qcom,wcn7861\0qcom,wcn7850\0"),
            ],
            "children": [],
        }
        arm_io["children"].append(wlan)
        wlan_added = True

    # 3. /arm-io/bluetooth (matching dts/elden.dts & tools/bt_registry_adt.py)
    bt = _find_child(arm_io, "bluetooth")
    bt_added = False
    if bt is None:
        bt = {
            "props": [
                ("name", 10, b"bluetooth\0"),
                ("device_type", 10, b"bluetooth\0"),
                ("compatible", len(b"qcom,wcn7861-bt\0qcom,wcn7850-bt\0"), b"qcom,wcn7861-bt\0qcom,wcn7850-bt\0"),
                ("transport-encoding", 4, struct.pack("<I", 1)),
                ("transport-speed", 4, struct.pack("<I", 8000000)),
            ],
            "children": [],
        }
        arm_io["children"].append(bt)
        bt_added = True

    # 4. /product/bluetooth-le = uint32 1 (so launchd/mobilegestaltd sees BT capability at first boot query)
    product = _find_child(tree, "product")
    if product is None:
        product = {"props": [("name", 8, b"product\0")], "children": []}
        tree["children"].append(product)
    bt_le_val = struct.pack("<I", 1)
    bt_le_added = _get_prop(product, "bluetooth-le") != bt_le_val
    if bt_le_added:
        _set_prop(product, "bluetooth-le", bt_le_val)

    out = adt_encode(tree)
    verify_tree = adt_decode(out)
    v_chosen = _find_child(verify_tree, "chosen")
    v_arm_io = _find_child(verify_tree, "arm-io")
    v_product = _find_child(verify_tree, "product")
    assert BT_TEXT_FIXUP in _get_prop(v_chosen, "text-fixups")
    v_bt = _find_child(v_arm_io, "bluetooth")
    v_wlan = _find_child(v_arm_io, "wlan")
    assert v_wlan is not None and v_bt is not None
    assert _get_prop(v_bt, "transport-encoding") == struct.pack("<I", 1)
    assert _get_prop(v_bt, "transport-speed") == struct.pack("<I", 8000000)
    assert v_product is not None and _get_prop(v_product, "bluetooth-le") == bt_le_val
    assert_no_ipados27_bt_shim(out, "wired ADT")

    meta = {
        "adt_before_sha256": sha256_bytes(adt_bytes),
        "adt_after_sha256": sha256_bytes(out),
        "adt_bytes": len(out),
        "text_fixup_added": tf_added,
        "wlan_node_added": wlan_added,
        "bluetooth_node_added": bt_added,
        "product_bluetooth_le": 1,
        "product_bluetooth_le_added": bt_le_added,
        "display_rotation": 0,
    }
    return out, meta


def wire_p2_launchd_cache(
    base_launchd_plist: bytes,
    wifi_job_plist: bytes | None = None,
    adrenoprobed_job_plist: bytes | None = None,
    identifier: str = WIFI_LAUNCHD_CACHE_IDENT,
) -> tuple[bytes, bytes, str, dict]:
    """Merge org.unixnu.wifi.supplicant (and optional adrenoprobed) into iPadOS 17 launchd.plist.

    Preserves com.apple.BlueTool.plist untouched (UserName=mobile, ['/usr/sbin/BlueTool','-R'],
    MachServices={'com.apple.BlueTool': True}) and signs with 4K-page SHA256 ad-hoc CodeSignature.
    """
    before = plistlib.loads(base_launchd_plist)
    daemons = before.get("LaunchDaemons")
    if not isinstance(daemons, dict):
        raise ValueError("Invalid launchd.plist: missing LaunchDaemons dict")
    if BT_LAUNCH_KEY not in daemons:
        raise ValueError("Missing stock com.apple.BlueTool.plist in launchd.plist")
    bt_job = daemons[BT_LAUNCH_KEY]
    if (
        bt_job.get("UserName") not in ("mobile", "root")
        or bt_job.get("ProgramArguments") != ["/usr/sbin/BlueTool", "-R"]
        or bt_job.get("MachServices") != {"com.apple.BlueTool": True}
    ):
        raise ValueError("Stock com.apple.BlueTool.plist launch contract unexpected")

    working = base_launchd_plist
    adreno_added = False
    if adrenoprobed_job_plist is not None and ADRENOPROBED_JOB_KEY not in daemons:
        working = add_adrenoprobed_job(working, adrenoprobed_job_plist)
        adreno_added = True

    job = plistlib.loads(wifi_job_plist) if wifi_job_plist is not None else copy.deepcopy(WIFI_DEFAULT_JOB)
    if job.get("Label") != "org.unixnu.wifi.supplicant" or job.get("UserName") != "root":
        raise ValueError("Invalid org.unixnu.wifi.supplicant job contract")
    if job.get("ProgramArguments") != WIFI_DEFAULT_JOB["ProgramArguments"]:
        raise ValueError(f"Unexpected supplicant ProgramArguments: {job.get('ProgramArguments')}")

    merged_obj = plistlib.loads(working)
    if WIFI_LAUNCH_KEY in merged_obj["LaunchDaemons"]:
        raise ValueError("org.unixnu.wifi.supplicant already in launchd.plist")
    merged_obj["LaunchDaemons"][WIFI_LAUNCH_KEY] = job
    cache_bytes = plistlib.dumps(merged_obj, fmt=plistlib.FMT_BINARY)
    if len(cache_bytes) > 1048576:
        raise ValueError(f"Merged launchd.plist exceeds 1 MiB limit: {len(cache_bytes)}")

    decoded = plistlib.loads(cache_bytes)
    assert decoded["LaunchDaemons"][BT_LAUNCH_KEY] == bt_job
    assert decoded["LaunchDaemons"][WIFI_LAUNCH_KEY] == job
    assert_no_ipados27_bt_shim(cache_bytes, "launchd.plist")

    sig_bytes, cache_cdhash = sign_detached_adhoc(cache_bytes, identifier)
    meta = {
        "base_jobs": len(daemons),
        "merged_jobs": len(decoded["LaunchDaemons"]),
        "adrenoprobed_added": adreno_added,
        "wifi_supplicant_added": True,
        "bluetool_job_unchanged": True,
        "cache_bytes": len(cache_bytes),
        "cache_sha256": sha256_bytes(cache_bytes),
        "sig_sha256": sha256_bytes(sig_bytes),
        "cache_cdhash": cache_cdhash,
    }
    return cache_bytes, sig_bytes, cache_cdhash, meta


def wire_p2_bt_wifi_trustcache(
    base_trustcache: bytes,
    cdhash_hexes: list[str],
) -> tuple[bytes, dict]:
    """Append deduplicated, sorted v2 trustcache module while preserving all prior modules."""
    old_modules = trust_parts(base_trustcache)
    existing = {
        part[i : i + 20]
        for part in old_modules
        for i in range(24, len(part), 24)
    }
    new_digests = []
    seen = set()
    for h in cdhash_hexes:
        b = bytes.fromhex(h)
        if len(b) != 20:
            raise ValueError(f"Invalid CDHash length: {h}")
        if b in existing or b in seen:
            continue
        seen.add(b)
        new_digests.append(b)
    new_digests.sort()

    if not new_digests:
        return base_trustcache, {
            "base_sha256": sha256_bytes(base_trustcache),
            "out_sha256": sha256_bytes(base_trustcache),
            "old_modules": len(old_modules),
            "new_modules": len(old_modules),
            "added_cdhashes": [],
        }

    uid = hashlib.sha256(base_trustcache + b"".join(new_digests)).digest()[:16]
    added_mod = (
        struct.pack("<I16sI", 2, uid, len(new_digests))
        + b"".join(d + bytes([2, 0, 0, 0]) for d in new_digests)
    )
    all_modules = old_modules + [added_mod]
    offsets = []
    at = 4 * (len(all_modules) + 1)
    for m in all_modules:
        offsets.append(at)
        at += len(m)
    out = (
        struct.pack("<I", len(all_modules))
        + struct.pack("<" + "I" * len(offsets), *offsets)
        + b"".join(all_modules)
    )

    out_parts = trust_parts(out)
    assert out_parts[:-1] == old_modules
    assert out_parts[-1] == added_mod
    return out, {
        "base_sha256": sha256_bytes(base_trustcache),
        "out_sha256": sha256_bytes(out),
        "old_modules": len(old_modules),
        "new_modules": len(out_parts),
        "added_cdhashes": [d.hex() for d in new_digests],
    }


def libexec_overlay_contract() -> dict:
    """Return the verified /usr/libexec & /usr/sbin bindfs overlay coexistence layout."""
    return {
        "usr_libexec_overlay": {
            "mount_point": "/usr/libexec",
            "fstype": "bindfs",
            "flags": ["MNT_RDONLY", "MNT_UNION"],
            "entries": {
                ADRENOPROBED_PATH: {
                    "backing": "/private/var/ngpu/bin/adrenoprobed",
                    "mode": "0755",
                    "owner": "0:0",
                },
                WIFI_SUPPLICANT_PATH: {
                    "backing": "/private/var/root/elden-wifi-runtime/bin/unixnu-wpa_supplicant",
                    "alt_shared_backing": "/private/var/ngpu/bin/unixnu-wpa_supplicant",
                    "mode": "0755",
                    "owner": "0:0",
                    "cdhash": EXPECTED_SUPPLICANT_CDHASH,
                    "config": WIFI_CONF_PATH,
                },
            },
            "preserved_lower_probe": "/usr/libexec/amfid",
        },
        "usr_sbin_overlay": {
            "mount_point": "/usr/sbin",
            "fstype": "bindfs",
            "flags": ["MNT_RDONLY", "MNT_UNION"],
            "entries": {
                "/usr/sbin/BlueTool": {
                    "backing": "/private/var/root/elden-bt-runtime/sbin/BlueTool",
                    "mode": "0555",
                    "owner": "0:0",
                    "cdhash": EXPECTED_BLUETOOL_CDHASH,
                    "launchd_job": BT_LAUNCH_KEY,
                    "launchd_job_unchanged": True,
                }
            },
            "preserved_lower_probe": "/usr/sbin/bluetoothd",
        },
        "ipados27_qcabttype0_forbidden": True,
    }
