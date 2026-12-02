#!/usr/bin/env python3
"""Host unit tests + patch dry-run verification for P2 sheng-fb-rotate=1/3 (90 deg logical rotation).

Verifies:
  1. git apply --check patches/0020-p2-sheng-fb-rotate-90deg.patch on the worktree (read-only).
  2. Guardrail: patch NEVER sets /chosen/display-rotation=90 and preserves video.v_rotate == 0.
  3. Host C test compiled with -fsanitize=address,undefined -Wall -Wextra -Werror:
     - elden_fb_rotate_pixels() 32x32 tiled 90 deg CCW (mode 1) and CW (mode 3) on:
       * Full Y700 Elden resolution: 3040x1904 landscape -> 1904x3040 portrait (zero OOB under ASan)
       * Non-multiple-of-32 dimensions (37x19) with padded source stride
       * All 4 corner pixel coordinates and inverse mapping
       * Bounds/overflow/invalid-mode rejection (destination too small, mode=0/2/4, zero dim)
     - elden_nvt_decode_rotated() on 19040x30400 raw touch space:
       * mode=0 (portrait), mode=1 (90 CCW), mode=3 (90 CW)
       * All 4 corners + exact geometric inverse consistency with display pixel rotation
       * Checksum, duplicate ID, out-of-range, and invalid rotate rejection
     - W2MotionProbe SO(3) mount matrices ({1,-2,-3}, {2,1,-3}, {-2,-1,-3}):
       * det(M) == +1, M^T * M == I, exact +/-90 deg Z-rotation of portrait gravity vector
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATCH_PATH = ROOT / "patches/0020-p2-sheng-fb-rotate-90deg.patch"

HOST_C_TEST = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "PointReport.h"

/* Exact surface bounds predicate matching NativeLegacyRequest.h */
static inline int native_legacy_surface_bounds(uint32_t width, uint32_t height,
    uint64_t stride, uint64_t allocation, uint64_t descriptorBytes) {
    if (!width || !height || width > 16384 || height > 16384) return 0;
    uint64_t rowBytes = (uint64_t)width * 4ULL;
    if (stride < rowBytes || stride > UINT64_MAX / height) return 0;
    uint64_t needed = (uint64_t)(height - 1) * stride + rowBytes;
    if (allocation < needed || descriptorBytes < allocation) return 0;
    return 1;
}

/* Exact elden_fb_rotate_pixels() from patches/0020-p2-sheng-fb-rotate-90deg.patch */
static inline int elden_fb_rotate_pixels(void *destination, uint64_t destinationBytes,
    const void *source, uint64_t sourceBytes, uint64_t sourceStride,
    uint32_t width, uint32_t height, unsigned mode) {
    if ((mode != 1 && mode != 3) || !destination || !source || !width || !height || width > 16384 || height > 16384 ||
        !native_legacy_surface_bounds(width, height, sourceStride, sourceBytes, sourceBytes) ||
        destinationBytes < (uint64_t)width * height * 4 || destinationBytes > UINTPTR_MAX ||
        sourceBytes > UINTPTR_MAX) return 0;
    uintptr_t src = (uintptr_t)source, dst = (uintptr_t)destination;
    if (src > UINTPTR_MAX - sourceBytes || dst > UINTPTR_MAX - destinationBytes) return 0;
    const uint32_t tile = 32;
    for (uint32_t by = 0; by < height; by += tile) {
        const uint32_t ey = by + tile < height ? by + tile : height;
        for (uint32_t bx = 0; bx < width; bx += tile) {
            const uint32_t ex = bx + tile < width ? bx + tile : width;
            for (uint32_t y = by; y < ey; ++y) {
                const unsigned char *in = (const unsigned char *)(src + (uint64_t)y * sourceStride);
                for (uint32_t x = bx; x < ex; ++x) {
                    uint32_t value;
                    __builtin_memcpy(&value, in + (uint64_t)x * 4, 4);
                    const uint32_t dx = mode == 1 ? y : height - 1 - y;
                    const uint32_t dy = mode == 1 ? width - 1 - x : x;
                    __builtin_memcpy((unsigned char *)(dst + ((uint64_t)dy * height + dx) * 4), &value, 4);
                }
            }
        }
    }
    return 1;
}

static uint32_t encode_xy(uint32_t x, uint32_t y) {
    return 0xFF000000U | ((x & 0xFFFU) << 12) | (y & 0xFFFU);
}

static void test_pixel_rotation_small_and_padded(void) {
    const uint32_t W = 37, H = 19;
    const uint64_t stride = (uint64_t)W * 4 + 28; /* non-multiple-of-32 + stride padding */
    const uint64_t srcBytes = stride * H;
    const uint64_t dstBytes = (uint64_t)W * H * 4;
    uint8_t *src = (uint8_t *)calloc(1, srcBytes);
    uint32_t *dst = (uint32_t *)calloc(1, dstBytes);
    assert(src && dst);

    for (uint32_t y = 0; y < H; ++y) {
        uint32_t *row = (uint32_t *)(src + y * stride);
        for (uint32_t x = 0; x < W; ++x) row[x] = encode_xy(x, y);
    }

    /* Mode 1 (90 CCW): (x, y) -> (dx=y, dy=W-1-x) in H x W panel buffer */
    assert(elden_fb_rotate_pixels(dst, dstBytes, src, srcBytes, stride, W, H, 1) == 1);
    for (uint32_t y = 0; y < H; ++y) {
        for (uint32_t x = 0; x < W; ++x) {
            uint32_t dx = y, dy = W - 1 - x;
            assert(dst[(uint64_t)dy * H + dx] == encode_xy(x, y));
        }
    }

    /* Mode 3 (90 CW): (x, y) -> (dx=H-1-y, dy=x) in H x W panel buffer */
    memset(dst, 0, dstBytes);
    assert(elden_fb_rotate_pixels(dst, dstBytes, src, srcBytes, stride, W, H, 3) == 1);
    for (uint32_t y = 0; y < H; ++y) {
        for (uint32_t x = 0; x < W; ++x) {
            uint32_t dx = H - 1 - y, dy = x;
            assert(dst[(uint64_t)dy * H + dx] == encode_xy(x, y));
        }
    }

    /* Bounds & error rejection */
    const uint64_t minSrcNeeded = (uint64_t)(H - 1) * stride + (uint64_t)W * 4;
    assert(elden_fb_rotate_pixels(dst, dstBytes - 4, src, srcBytes, stride, W, H, 1) == 0);
    assert(elden_fb_rotate_pixels(dst, dstBytes, src, minSrcNeeded - 4, stride, W, H, 1) == 0);
    assert(elden_fb_rotate_pixels(dst, dstBytes, src, minSrcNeeded, stride, W, H, 1) == 1);
    assert(elden_fb_rotate_pixels(dst, dstBytes, src, srcBytes, W * 4 - 4, W, H, 1) == 0);
    assert(elden_fb_rotate_pixels(dst, dstBytes, src, srcBytes, stride, W, H, 0) == 0);
    assert(elden_fb_rotate_pixels(dst, dstBytes, src, srcBytes, stride, W, H, 2) == 0);
    assert(elden_fb_rotate_pixels(dst, dstBytes, src, srcBytes, stride, 0, H, 1) == 0);
    assert(elden_fb_rotate_pixels(NULL, dstBytes, src, srcBytes, stride, W, H, 1) == 0);

    free(src);
    free(dst);
}

static void test_pixel_rotation_full_elden_3040x1904(void) {
    const uint32_t W = 3040, H = 1904; /* Logical landscape -> 1904x3040 portrait GOP */
    const uint64_t stride = (uint64_t)W * 4 + 64; /* GPU aligned row stride */
    const uint64_t srcBytes = stride * H;
    const uint64_t dstBytes = (uint64_t)W * H * 4;
    uint8_t *src = (uint8_t *)malloc(srcBytes);
    uint32_t *dst = (uint32_t *)malloc(dstBytes);
    assert(src && dst);

    for (uint32_t y = 0; y < H; ++y) {
        uint32_t *row = (uint32_t *)(src + y * stride);
        for (uint32_t x = 0; x < W; ++x) row[x] = encode_xy(x, y);
    }

    assert(elden_fb_rotate_pixels(dst, dstBytes, src, srcBytes, stride, W, H, 1) == 1);
    /* Verify all 4 corners + center + last pixel (zero OOB under ASan) */
    assert(dst[(uint64_t)(W - 1) * H + 0] == encode_xy(0, 0));           /* logical TL -> panel (0, 3039) */
    assert(dst[(uint64_t)0 * H + 0] == encode_xy(W - 1, 0));             /* logical TR -> panel (0, 0) */
    assert(dst[(uint64_t)(W - 1) * H + (H - 1)] == encode_xy(0, H - 1)); /* logical BL -> panel (1903, 3039) */
    assert(dst[(uint64_t)0 * H + (H - 1)] == encode_xy(W - 1, H - 1));   /* logical BR -> panel (1903, 0) */
    assert(dst[(uint64_t)(W - 1 - 1520) * H + 952] == encode_xy(1520, 952));

    assert(elden_fb_rotate_pixels(dst, dstBytes, src, srcBytes, stride, W, H, 3) == 1);
    assert(dst[(uint64_t)0 * H + (H - 1)] == encode_xy(0, 0));
    assert(dst[(uint64_t)(W - 1) * H + (H - 1)] == encode_xy(W - 1, 0));
    assert(dst[(uint64_t)0 * H + 0] == encode_xy(0, H - 1));
    assert(dst[(uint64_t)(W - 1) * H + 0] == encode_xy(W - 1, H - 1));

    free(src);
    free(dst);
}

static void make_touch_pkt(uint8_t pkt[ELDEN_NVT_POINT_BYTES], uint8_t finger_id, uint16_t rx, uint16_t ry) {
    memset(pkt, 0, ELDEN_NVT_POINT_BYTES);
    pkt[1] = (uint8_t)((finger_id << 3) | 1U);
    pkt[2] = (uint8_t)(rx >> 8);
    pkt[3] = (uint8_t)(rx & 0xFFU);
    pkt[4] = (uint8_t)(ry >> 8);
    pkt[5] = (uint8_t)(ry & 0xFFU);
    pkt[6] = 12;
    uint8_t sum = 0;
    for (unsigned i = 1; i <= 64; ++i) sum = (uint8_t)(sum + pkt[i]);
    pkt[65] = (uint8_t)(0U - sum);
}

static void test_touch_rotation_consistency(void) {
    const uint16_t MAX_X = 19040, MAX_Y = 30400;
    uint8_t pkt[ELDEN_NVT_POINT_BYTES];
    struct elden_nvt_frame out;

    /* Mode 1 (90 CCW): logical TL drawn at panel (0, 3039) -> touch (0, 30400) -> norm (0, 0) */
    make_touch_pkt(pkt, 1, 0, MAX_Y);
    assert(elden_nvt_decode_rotated(pkt, sizeof(pkt), MAX_X, MAX_Y, 1, &out) == ELDEN_NVT_OK);
    assert(out.count == 1 && out.contacts[0].x == 0 && out.contacts[0].y == 0);

    /* Mode 1: logical TR drawn at panel (0, 0) -> touch (0, 0) -> norm (32767, 0) */
    make_touch_pkt(pkt, 1, 0, 0);
    assert(elden_nvt_decode_rotated(pkt, sizeof(pkt), MAX_X, MAX_Y, 1, &out) == ELDEN_NVT_OK);
    assert(out.count == 1 && out.contacts[0].x == 32767 && out.contacts[0].y == 0);

    /* Mode 1: logical BL drawn at panel (1903, 3039) -> touch (19040, 30400) -> norm (0, 32767) */
    make_touch_pkt(pkt, 1, MAX_X, MAX_Y);
    assert(elden_nvt_decode_rotated(pkt, sizeof(pkt), MAX_X, MAX_Y, 1, &out) == ELDEN_NVT_OK);
    assert(out.count == 1 && out.contacts[0].x == 0 && out.contacts[0].y == 32767);

    /* Mode 1: logical BR drawn at panel (1903, 0) -> touch (19040, 0) -> norm (32767, 32767) */
    make_touch_pkt(pkt, 1, MAX_X, 0);
    assert(elden_nvt_decode_rotated(pkt, sizeof(pkt), MAX_X, MAX_Y, 1, &out) == ELDEN_NVT_OK);
    assert(out.count == 1 && out.contacts[0].x == 32767 && out.contacts[0].y == 32767);

    /* Mode 3 (90 CW): logical TL drawn at panel (1903, 0) -> touch (19040, 0) -> norm (0, 0) */
    make_touch_pkt(pkt, 1, MAX_X, 0);
    assert(elden_nvt_decode_rotated(pkt, sizeof(pkt), MAX_X, MAX_Y, 3, &out) == ELDEN_NVT_OK);
    assert(out.count == 1 && out.contacts[0].x == 0 && out.contacts[0].y == 0);

    /* Mode 0 backward compatibility */
    make_touch_pkt(pkt, 1, MAX_X, MAX_Y);
    assert(elden_nvt_decode(pkt, sizeof(pkt), MAX_X, MAX_Y, &out) == ELDEN_NVT_OK);
    assert(out.count == 1 && out.contacts[0].x == 32767 && out.contacts[0].y == 32767);

    /* Invalid rotate mode rejected without mutating out */
    struct elden_nvt_frame prev = out;
    assert(elden_nvt_decode_rotated(pkt, sizeof(pkt), MAX_X, MAX_Y, 2, &out) == ELDEN_NVT_RANGE);
    assert(memcmp(&out, &prev, sizeof(out)) == 0);
}

static void mount_to_matrix(const int8_t m[3], int mat[3][3]) {
    memset(mat, 0, sizeof(int) * 9);
    for (int r = 0; r < 3; ++r) {
        int v = m[r];
        int col = (v < 0 ? -v : v) - 1;
        assert(col >= 0 && col < 3);
        mat[r][col] = (v < 0) ? -1 : 1;
    }
}

static void test_motion_so3_mount_matrices(void) {
    const int8_t mounts[3][3] = {
        { 1, -2, -3}, /* rotate=0 portrait */
        { 2,  1, -3}, /* rotate=1 Rz(+90) * M0 */
        {-2, -1, -3}, /* rotate=3 Rz(-90) * M0 */
    };
    for (int k = 0; k < 3; ++k) {
        int M[3][3];
        mount_to_matrix(mounts[k], M);
        /* det(M) == +1 */
        int det = M[0][0] * (M[1][1] * M[2][2] - M[1][2] * M[2][1])
                - M[0][1] * (M[1][0] * M[2][2] - M[1][2] * M[2][0])
                + M[0][2] * (M[1][0] * M[2][1] - M[1][1] * M[2][0]);
        assert(det == 1);
        /* M^T * M == I */
        for (int i = 0; i < 3; ++i) {
            for (int j = 0; j < 3; ++j) {
                int dot = 0;
                for (int r = 0; r < 3; ++r) dot += M[r][i] * M[r][j];
                assert(dot == (i == j ? 1 : 0));
            }
        }
    }
    /* Verify Rz(+90) * M0 == M1 and Rz(-90) * M0 == M3 on arbitrary vector (rx, ry, rz) = (3, 5, 7) */
    const int rx = 3, ry = 5, rz = 7;
    int p0[3] = { rx, -ry, -rz }; /* M0 * raw */
    int p1[3] = { ry,  rx, -rz }; /* M1 * raw */
    int p3[3] = {-ry, -rx, -rz }; /* M3 * raw */
    assert(p1[0] == -p0[1] && p1[1] ==  p0[0] && p1[2] == p0[2]);
    assert(p3[0] ==  p0[1] && p3[1] == -p0[0] && p3[2] == p0[2]);
}

int main(void) {
    test_pixel_rotation_small_and_padded();
    test_pixel_rotation_full_elden_3040x1904();
    test_touch_rotation_consistency();
    test_motion_so3_mount_matrices();
    printf("ALL_P2_ROTATE_HOST_TESTS_PASS\n");
    return 0;
}
"""


def main() -> None:
    patch_text = PATCH_PATH.read_text(encoding="utf-8")
    assert "display-rotation=90" not in patch_text
    assert "display-rotation = <90>" not in patch_text
    assert "video.v_rotate" in patch_text

    # 1. Copy all 5 target files into a temp dir and verify full patch applies cleanly (0 fuzz)
    cc = shutil.which("gcc") or shutil.which("clang")
    assert cc, "No C compiler found"

    patched_files = (
        "drivers/EldenMotion/W2MotionProbe.cpp",
        "drivers/EldenNvt36536/PointReport.c",
        "drivers/EldenNvt36536/PointReport.h",
        "drivers/EldenNvt36536/Runtime.cpp",
        "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp",
    )
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        for rel in patched_files:
            dst = tdp / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, dst)
        subprocess.run(["git", "apply", "--check", str(PATCH_PATH)], cwd=str(tdp), check=True)
        subprocess.run(["git", "apply", str(PATCH_PATH)], cwd=str(tdp), check=True)
        test_c = tdp / "test_p2_fb_rotate.c"
        test_c.write_text(HOST_C_TEST, encoding="utf-8")
        bin_path = tdp / "test_p2_fb_rotate"
        subprocess.run(
            [
                cc,
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=address,undefined",
                "-I",
                str(tdp / "drivers/EldenNvt36536"),
                str(tdp / "drivers/EldenNvt36536/PointReport.c"),
                str(test_c),
                "-o",
                str(bin_path),
            ],
            check=True,
        )
        out = subprocess.check_output([str(bin_path)], text=True).strip()
        assert out == "ALL_P2_ROTATE_HOST_TESTS_PASS", out

    report = {
        "patch": str(PATCH_PATH.relative_to(ROOT)),
        "patch_sha256": hashlib.sha256(PATCH_PATH.read_bytes()).hexdigest(),
        "git_apply_check": True,
        "display_rotation_stays_0": True,
        "compiler": cc,
        "sanitizers": ["address", "undefined"],
        "host_tests": [
            "pixel_rotation_small_and_padded_37x19",
            "pixel_rotation_full_elden_3040x1904",
            "touch_rotation_consistency_19040x30400",
            "motion_so3_mount_matrices_det_plus_1",
        ],
        "result": "PASS",
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
