/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Standard Sensor Page HID (0x20/0x73 Accel, 0x20/0x7a Gyro, 0x20/0x8a Device
 * Orientation with 0xff00/0x23 -> 0xff15/0x02 64-bit timestamp) and pure-integer
 * Q16.16 orientation classifier for iPadOS 17 auto-rotation. */
#ifndef ELDEN_MOTION_SENSOR_PAGE_HID_H
#define ELDEN_MOTION_SENSOR_PAGE_HID_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

enum {
    ELDEN_SENSOR_HID_ACCEL = 0,
    ELDEN_SENSOR_HID_GYRO = 1,
    ELDEN_SENSOR_HID_ORIENT = 2,
    ELDEN_SENSOR_HID_COUNT = 3
};

enum {
    ELDEN_SENSOR_REPORT_ID_ACCEL = 4,
    ELDEN_SENSOR_REPORT_ID_ORIENT = 5,
    ELDEN_SENSOR_REPORT_ID_GYRO = 6
};

enum {
    ELDEN_SENSOR_ACCEL_REPORT_BYTES = 7,
    ELDEN_SENSOR_GYRO_REPORT_BYTES = 7,
    ELDEN_SENSOR_ORIENT_REPORT_BYTES = 10,
    ELDEN_SENSOR_MAX_DESC_BYTES = 160
};

/* UIDeviceOrientation order: HID usage is 0xff0c / (0x64 + state). */
enum {
    ELDEN_ORIENT_UNKNOWN = 0,
    ELDEN_ORIENT_PORTRAIT = 1,
    ELDEN_ORIENT_UPSIDE_DOWN = 2,
    ELDEN_ORIENT_LANDSCAPE_LEFT = 3,
    ELDEN_ORIENT_LANDSCAPE_RIGHT = 4,
    ELDEN_ORIENT_FACE_UP = 5,
    ELDEN_ORIENT_FACE_DOWN = 6,
    ELDEN_ORIENT_STATES = 7
};

#define ELDEN_ORIENT_HOLD_MS 250u

typedef struct {
    int state;         /* last emitted state (ELDEN_ORIENT_UNKNOWN initially) */
    int candidate;     /* current candidate state */
    uint64_t since_ms; /* monotonic ms when candidate started */
} EldenOrientState;

/* Build HID report descriptor for kind (0=Accel, 1=Gyro, 2=Orient).
 * When with_kbd_prefix != 0, prepends the boot keyboard collection (reports 1/2)
 * so iPadOS 17 HID event system opens a user client on the IOHIDEventDriver.
 * Returns descriptor length in bytes, or 0 on error. */
size_t elden_sensor_hid_build_descriptor(unsigned kind, int with_kbd_prefix,
                                         uint8_t *out, size_t capacity);

/* Convert Q16.16 value (g or rad/s) to clamped int16 milli-units (mg or mrad/s). */
int16_t elden_sensor_q16_to_milli(int32_t q16);

/* Encode Report 4 (Accel, 7B) or Report 6 (Gyro, 7B) from Q16.16 XYZ. */
size_t elden_sensor_hid_encode_accel(const int32_t q16[3], uint8_t out[ELDEN_SENSOR_ACCEL_REPORT_BYTES]);
size_t elden_sensor_hid_encode_gyro(const int32_t q16[3], uint8_t out[ELDEN_SENSOR_GYRO_REPORT_BYTES]);

/* Encode Report 5 (Device Orientation, 10B):
 *   out[0] = 0x05
 *   out[1] = flags (0 for clear, or (1u << state) for state in 0..6)
 *   out[2..9] = little-endian 64-bit mach_absolute_time() timestamp (0xff15/0x02)
 * Pass state = -1 to encode flags = 0x00 (clear pulse before keepalive). */
size_t elden_sensor_hid_encode_orient(int state, uint64_t mach_time,
                                      uint8_t out[ELDEN_SENSOR_ORIENT_REPORT_BYTES]);

void elden_orient_init(EldenOrientState *s);
const char *elden_orient_name(int state);

/* Pure-integer Q16.16 gravity classifier with 1.3x diagonal hysteresis and
 * ELDEN_ORIENT_HOLD_MS hold timer. Returns new state (1..6) on transition, or -1. */
int elden_orient_update(EldenOrientState *s, int32_t x_q16, int32_t y_q16,
                        int32_t z_q16, uint64_t now_ms);

#ifdef __cplusplus
}
#endif
#endif
