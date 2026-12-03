#!/usr/bin/env python3
"""
Track AG-26 Tool 3: Jetsam Overlay Sharded Merger for 13.822 GiB RAM (Y700 Elden).
Incrementally overrides ActiveSoftMemoryLimit / InactiveHardMemoryLimit for whitelisted
processes while preserving deterministic key order and rejecting negative/out-of-range values.
"""
import copy
import plistlib
import unittest

MAX_LIMIT_MB = 8192  # <= 8 GiB per-process ceiling inside 13.822 GiB system


def merge_jetsam_overlay(base_plist: bytes, overrides: dict[str, dict[str, int]]) -> bytes:
    data = plistlib.loads(base_plist)
    if not isinstance(data, dict) or not isinstance(data.get("Process"), dict):
        raise ValueError("Invalid Jetsam plist structure")
    out = copy.deepcopy(data)
    for proc, limits in sorted(overrides.items()):
        for k, v in limits.items():
            if k not in ("ActiveSoftMemoryLimit", "InactiveHardMemoryLimit"):
                raise ValueError(f"Unsupported jetsam key: {k}")
            if not isinstance(v, int) or v <= 0 or v > MAX_LIMIT_MB:
                raise ValueError(f"Invalid jetsam limit {k}={v}")
        entry = out["Process"].setdefault(proc, {})
        entry.update(limits)
    return plistlib.dumps(out, fmt=plistlib.FMT_BINARY, sort_keys=True)


class TestJetsamOverlay(unittest.TestCase):
    def test_merge_and_validation(self):
        base = plistlib.dumps({"Process": {"SpringBoard": {"ActiveSoftMemoryLimit": 512}}}, fmt=plistlib.FMT_BINARY)
        merged = plistlib.loads(merge_jetsam_overlay(base, {
            "SpringBoard": {"ActiveSoftMemoryLimit": 1536, "InactiveHardMemoryLimit": 2048},
            "backboardd": {"ActiveSoftMemoryLimit": 1024},
        }))
        self.assertEqual(merged["Process"]["SpringBoard"]["ActiveSoftMemoryLimit"], 1536)
        self.assertEqual(merged["Process"]["backboardd"]["ActiveSoftMemoryLimit"], 1024)
        with self.assertRaises(ValueError):
            merge_jetsam_overlay(base, {"SpringBoard": {"ActiveSoftMemoryLimit": -1}})
        with self.assertRaises(ValueError):
            merge_jetsam_overlay(base, {"SpringBoard": {"ActiveSoftMemoryLimit": 99999}})


if __name__ == "__main__":
    unittest.main(verbosity=2)
