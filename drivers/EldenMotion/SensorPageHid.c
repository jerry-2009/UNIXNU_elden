/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Pure scalar integer implementation (-mgeneral-regs-only, 0 FP/SIMD). */
#include "SensorPageHid.h"

#define ELDEN_Q16_G   (1LL << 16)
#define ELDEN_Q16_TOP (8LL * ELDEN_Q16_G)

static const uint8_t kKbdPrefix[] = {
    0x05,0x01,0x09,0x06,0xa1,0x01,0x85,0x01,
    0x05,0x07,0x19,0xe0,0x29,0xe7,0x15,0x00,0x25,0x01,
    0x75,0x01,0x95,0x08,0x81,0x02,
    0x75,0x08,0x95,0x01,0x81,0x03,
    0x19,0x00,0x29,0x65,0x15,0x00,0x25,0x65,
    0x75,0x08,0x95,0x06,0x81,0x00,
    0x85,0x02,0x05,0x0c,0x09,0x40,0x09,0x30,0x09,0xe9,0x09,0xea,0x15,0x00,0x25,0x01,
    0x75,0x01,0x95,0x04,0x81,0x02,
    0x75,0x04,0x95,0x01,0x81,0x03,0xc0
};

/* 0x20/0x73 Accelerometer 3D, Report 4: 3x int16 in mg (unit exponent -3 = 0x0d). */
static const uint8_t kAccelDesc[] = {
    0x05,0x20,0x09,0x73,0xa1,0x01,0x85,0x04,
    0x0a,0x53,0x04,0x0a,0x54,0x04,0x0a,0x55,0x04,
    0x16,0x00,0x80,0x26,0xff,0x7f,0x36,0x00,0x80,0x46,0xff,0x7f,0x55,0x0d,
    0x75,0x10,0x95,0x03,0x81,0x02,0xc0
};

/* 0x20/0x7a Gyrometer 3D, Report 6: 3x int16 in mrad/s (unit exponent -3 = 0x0d). */
static const uint8_t kGyroDesc[] = {
    0x05,0x20,0x09,0x7a,0xa1,0x01,0x85,0x06,
    0x0a,0x57,0x04,0x0a,0x58,0x04,0x0a,0x59,0x04,
    0x16,0x00,0x80,0x26,0xff,0x7f,0x36,0x00,0x80,0x46,0xff,0x7f,0x55,0x0d,
    0x75,0x10,0x95,0x03,0x81,0x02,0xc0
};

/* 0x20/0x8a Device Orientation, Report 5:
 *   - 7x 1-bit flags on Apple vendor page 0xff0c, usages 0x64..0x6a + 1-bit pad
 *   - AppleVendor Message physical collection (0xff00/0x23) containing one 64-bit
 *     timestamp element on page 0xff15, usage 0x02 (mach_absolute_time()). */
static const uint8_t kOrientDesc[] = {
    0x05,0x20,0x09,0x8a,0xa1,0x01,0x85,0x05,
    0x06,0x0c,0xff,0x19,0x64,0x29,0x6a,0x15,0x00,0x25,0x01,0x75,0x01,0x95,0x07,0x81,0x02,
    0x75,0x01,0x95,0x01,0x81,0x03,
    0x06,0x00,0xff,0x09,0x23,0xa1,0x00,
    0x06,0x15,0xff,0x09,0x02,0x15,0x00,0x26,0xff,0x00,0x75,0x40,0x95,0x01,0x81,0x02,
    0xc0,0xc0
};

static void copy_bytes(uint8_t *dst, const uint8_t *src, size_t n)
{
    for (size_t i = 0; i < n; ++i) dst[i] = src[i];
}

size_t elden_sensor_hid_build_descriptor(unsigned kind, int with_kbd_prefix,
                                         uint8_t *out, size_t capacity)
{
    const uint8_t *motion = 0;
    size_t motion_len = 0;
    if (!out) return 0;
    switch (kind) {
    case ELDEN_SENSOR_HID_ACCEL:
        motion = kAccelDesc;
        motion_len = sizeof(kAccelDesc);
        break;
    case ELDEN_SENSOR_HID_GYRO:
        motion = kGyroDesc;
        motion_len = sizeof(kGyroDesc);
        break;
    case ELDEN_SENSOR_HID_ORIENT:
        motion = kOrientDesc;
        motion_len = sizeof(kOrientDesc);
        break;
    default:
        return 0;
    }
    size_t prefix_len = with_kbd_prefix ? sizeof(kKbdPrefix) : 0;
    size_t total = prefix_len + motion_len;
    if (total > capacity) return 0;
    if (prefix_len) copy_bytes(out, kKbdPrefix, prefix_len);
    copy_bytes(out + prefix_len, motion, motion_len);
    return total;
}

int16_t elden_sensor_q16_to_milli(int32_t q16)
{
    int64_t scaled;
    if (q16 >= 0) {
        scaled = ((int64_t)q16 * 1000LL + 32768LL) >> 16;
    } else {
        scaled = -(((-(int64_t)q16) * 1000LL + 32768LL) >> 16);
    }
    if (scaled > 32767LL) scaled = 32767LL;
    if (scaled < -32768LL) scaled = -32768LL;
    return (int16_t)scaled;
}

static size_t encode_axes(uint8_t report_id, const int32_t q16[3], uint8_t out[7])
{
    if (!q16 || !out) return 0;
    out[0] = report_id;
    for (unsigned i = 0; i < 3u; ++i) {
        uint16_t v = (uint16_t)elden_sensor_q16_to_milli(q16[i]);
        out[1u + i * 2u] = (uint8_t)(v & 0xffu);
        out[2u + i * 2u] = (uint8_t)((v >> 8) & 0xffu);
    }
    return 7u;
}

size_t elden_sensor_hid_encode_accel(const int32_t q16[3], uint8_t out[ELDEN_SENSOR_ACCEL_REPORT_BYTES])
{
    return encode_axes(ELDEN_SENSOR_REPORT_ID_ACCEL, q16, out);
}

size_t elden_sensor_hid_encode_gyro(const int32_t q16[3], uint8_t out[ELDEN_SENSOR_GYRO_REPORT_BYTES])
{
    return encode_axes(ELDEN_SENSOR_REPORT_ID_GYRO, q16, out);
}

size_t elden_sensor_hid_encode_orient(int state, uint64_t mach_time,
                                      uint8_t out[ELDEN_SENSOR_ORIENT_REPORT_BYTES])
{
    if (!out) return 0;
    if (state < -1 || state >= ELDEN_ORIENT_STATES) return 0;
    out[0] = ELDEN_SENSOR_REPORT_ID_ORIENT;
    out[1] = (state >= 0) ? (uint8_t)(1u << (unsigned)state) : 0u;
    for (unsigned i = 0; i < 8u; ++i) {
        out[2u + i] = (uint8_t)((mach_time >> (8u * i)) & 0xffu);
    }
    return ELDEN_SENSOR_ORIENT_REPORT_BYTES;
}

void elden_orient_init(EldenOrientState *s)
{
    if (!s) return;
    s->state = ELDEN_ORIENT_UNKNOWN;
    s->candidate = ELDEN_ORIENT_UNKNOWN;
    s->since_ms = 0;
}

const char *elden_orient_name(int state)
{
    static const char *const kNames[ELDEN_ORIENT_STATES] = {
        "unknown",
        "portrait",
        "upside-down",
        "landscape-left",
        "landscape-right",
        "face-up",
        "face-down"
    };
    if (state < 0 || state >= ELDEN_ORIENT_STATES) return "invalid";
    return kNames[state];
}

static int64_t i64_abs(int64_t v)
{
    return v < 0 ? -v : v;
}

static int classify_gravity(const EldenOrientState *s, int64_t x, int64_t y, int64_t z)
{
    const int64_t ax = i64_abs(x), ay = i64_abs(y), az = i64_abs(z);
    if (ax > ELDEN_Q16_TOP || ay > ELDEN_Q16_TOP || az > ELDEN_Q16_TOP) return s->state;
    const int64_t length = x * x + y * y + z * z;
    if (length * 100LL < 36LL * (ELDEN_Q16_G * ELDEN_Q16_G) ||
        length * 100LL > 196LL * (ELDEN_Q16_G * ELDEN_Q16_G)) {
        return s->state;
    }
    /* FaceUp (-Z) / FaceDown (+Z): |z| >= ~0.922 g (0.922^2 = 0.85). */
    if (az * az * 100LL >= 85LL * length) {
        return z < 0 ? ELDEN_ORIENT_FACE_UP : ELDEN_ORIENT_FACE_DOWN;
    }
    /* Screen-plane projection must be >= ~0.4 g (0.4^2 = 0.16). */
    if ((ax * ax + ay * ay) * 100LL < 16LL * length) return s->state;
    const int portrait = (y < 0) ? ELDEN_ORIENT_PORTRAIT : ELDEN_ORIENT_UPSIDE_DOWN;
    const int landscape = (x < 0) ? ELDEN_ORIENT_LANDSCAPE_LEFT : ELDEN_ORIENT_LANDSCAPE_RIGHT;
    const int leading = (ay >= ax) ? portrait : landscape;
    /* 1.3x diagonal hysteresis margin (~52 deg) prevents chatter near 45 deg. */
    if (leading == s->state ||
        (ay >= ax ? (ay * 10LL >= ax * 13LL) : (ax * 10LL >= ay * 13LL))) {
        return leading;
    }
    return s->state;
}

int elden_orient_update(EldenOrientState *s, int32_t x_q16, int32_t y_q16,
                        int32_t z_q16, uint64_t now_ms)
{
    if (!s) return -1;
    const int shown = classify_gravity(s, (int64_t)x_q16, (int64_t)y_q16, (int64_t)z_q16);
    if (shown == s->state) {
        s->candidate = shown;
        return -1;
    }
    if (shown != s->candidate) {
        s->candidate = shown;
        s->since_ms = now_ms;
        return -1;
    }
    if (now_ms < s->since_ms || (now_ms - s->since_ms) < ELDEN_ORIENT_HOLD_MS) {
        return -1;
    }
    s->state = shown;
    return shown;
}
