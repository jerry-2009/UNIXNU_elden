/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host unit test for Wave 25 Sensor Page HID descriptors, Q16.16 orientation
 * classifier (6 orientations + hysteresis/hold + rejection), and 64-bit
 * mach_absolute_time() 0xff15/0x02 timestamp encoding. */
#include "SensorPageHid.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

#define Q16_ONE 65536

static uint64_t rd64le(const uint8_t *p)
{
    uint64_t v = 0;
    for (unsigned i = 0; i < 8u; ++i) v |= ((uint64_t)p[i]) << (8u * i);
    return v;
}

static int16_t rd16le(const uint8_t *p)
{
    return (int16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static void test_descriptors(void)
{
    uint8_t buf[ELDEN_SENSOR_MAX_DESC_BYTES];

    /* Raw Sensor Page descriptors without keyboard prefix */
    size_t alen = elden_sensor_hid_build_descriptor(ELDEN_SENSOR_HID_ACCEL, 0, buf, sizeof(buf));
    assert(alen == 38u);
    assert(buf[0] == 0x05 && buf[1] == 0x20 && buf[2] == 0x09 && buf[3] == 0x73);
    assert(buf[6] == 0x85 && buf[7] == ELDEN_SENSOR_REPORT_ID_ACCEL);
    assert(buf[alen - 1u] == 0xc0);

    size_t glen = elden_sensor_hid_build_descriptor(ELDEN_SENSOR_HID_GYRO, 0, buf, sizeof(buf));
    assert(glen == 38u);
    assert(buf[0] == 0x05 && buf[1] == 0x20 && buf[2] == 0x09 && buf[3] == 0x7a);
    assert(buf[6] == 0x85 && buf[7] == ELDEN_SENSOR_REPORT_ID_GYRO);
    assert(buf[glen - 1u] == 0xc0);

    size_t olen = elden_sensor_hid_build_descriptor(ELDEN_SENSOR_HID_ORIENT, 0, buf, sizeof(buf));
    assert(olen == 56u);
    assert(buf[0] == 0x05 && buf[1] == 0x20 && buf[2] == 0x09 && buf[3] == 0x8a);
    assert(buf[6] == 0x85 && buf[7] == ELDEN_SENSOR_REPORT_ID_ORIENT);
    /* Verify 0xff0c / 0x64..0x6a 7-bit flags */
    assert(buf[8] == 0x06 && buf[9] == 0x0c && buf[10] == 0xff);
    assert(buf[11] == 0x19 && buf[12] == 0x64 && buf[13] == 0x29 && buf[14] == 0x6a);
    /* Verify 0xff00/0x23 physical collection + 0xff15/0x02 64-bit timestamp */
    assert(buf[31] == 0x06 && buf[32] == 0x00 && buf[33] == 0xff && buf[34] == 0x09 && buf[35] == 0x23);
    assert(buf[38] == 0x06 && buf[39] == 0x15 && buf[40] == 0xff && buf[41] == 0x09 && buf[42] == 0x02);
    assert(buf[48] == 0x75 && buf[49] == 0x40 && buf[50] == 0x95 && buf[51] == 0x01);
    assert(buf[olen - 2u] == 0xc0 && buf[olen - 1u] == 0xc0);

    /* With keyboard prefix (73 bytes) */
    size_t ak = elden_sensor_hid_build_descriptor(ELDEN_SENSOR_HID_ACCEL, 1, buf, sizeof(buf));
    assert(ak == 73u + 38u);
    assert(buf[0] == 0x05 && buf[1] == 0x01 && buf[2] == 0x09 && buf[3] == 0x06);
    assert(buf[73] == 0x05 && buf[74] == 0x20 && buf[75] == 0x09 && buf[76] == 0x73);

    size_t ok = elden_sensor_hid_build_descriptor(ELDEN_SENSOR_HID_ORIENT, 1, buf, sizeof(buf));
    assert(ok == 73u + 56u);
    assert(buf[73] == 0x05 && buf[74] == 0x20 && buf[75] == 0x09 && buf[76] == 0x8a);

    /* Bounds / invalid kind checks */
    assert(elden_sensor_hid_build_descriptor(99u, 1, buf, sizeof(buf)) == 0u);
    assert(elden_sensor_hid_build_descriptor(ELDEN_SENSOR_HID_ORIENT, 1, buf, 10u) == 0u);
    printf("[PASS] test_descriptors\n");
}

static void test_report_encoding(void)
{
    int32_t accel_q16[3] = { Q16_ONE, -Q16_ONE, Q16_ONE / 2 };
    uint8_t rep7[7];
    assert(elden_sensor_hid_encode_accel(accel_q16, rep7) == 7u);
    assert(rep7[0] == ELDEN_SENSOR_REPORT_ID_ACCEL);
    assert(rd16le(rep7 + 1) == 1000);
    assert(rd16le(rep7 + 3) == -1000);
    assert(rd16le(rep7 + 5) == 500);

    int32_t gyro_q16[3] = { -1324, 129, 216 };
    assert(elden_sensor_hid_encode_gyro(gyro_q16, rep7) == 7u);
    assert(rep7[0] == ELDEN_SENSOR_REPORT_ID_GYRO);
    assert(rd16le(rep7 + 1) == -20);
    assert(rd16le(rep7 + 3) == 2);
    assert(rd16le(rep7 + 5) == 3);

    /* Saturation clamp */
    assert(elden_sensor_q16_to_milli(40 * Q16_ONE) == 32767);
    assert(elden_sensor_q16_to_milli(-40 * Q16_ONE) == -32768);

    /* Device Orientation Report 5 with 64-bit mach_absolute_time() */
    uint8_t orep[ELDEN_SENSOR_ORIENT_REPORT_BYTES];
    const uint64_t ts = 0x0123456789abcdefULL;
    assert(elden_sensor_hid_encode_orient(ELDEN_ORIENT_PORTRAIT, ts, orep) == 10u);
    assert(orep[0] == ELDEN_SENSOR_REPORT_ID_ORIENT);
    assert(orep[1] == (1u << ELDEN_ORIENT_PORTRAIT));
    assert(rd64le(orep + 2) == ts);

    /* Clear pulse (state = -1 -> flags = 0x00) */
    assert(elden_sensor_hid_encode_orient(-1, ts + 100ULL, orep) == 10u);
    assert(orep[0] == ELDEN_SENSOR_REPORT_ID_ORIENT);
    assert(orep[1] == 0x00u);
    assert(rd64le(orep + 2) == ts + 100ULL);

    /* Invalid state */
    assert(elden_sensor_hid_encode_orient(7, ts, orep) == 0u);
    printf("[PASS] test_report_encoding\n");
}

static void test_orientation_classifier(void)
{
    EldenOrientState st;
    elden_orient_init(&st);
    assert(st.state == ELDEN_ORIENT_UNKNOWN);

    /* 1. Portrait (-Y = -1g): must hold >= 250 ms before emitting */
    assert(elden_orient_update(&st, 0, -Q16_ONE, 0, 1000) == -1);
    assert(elden_orient_update(&st, 0, -Q16_ONE, 0, 1200) == -1);
    assert(elden_orient_update(&st, 0, -Q16_ONE, 0, 1250) == ELDEN_ORIENT_PORTRAIT);
    assert(st.state == ELDEN_ORIENT_PORTRAIT);

    /* 2. Diagonal 45 deg hysteresis: stays Portrait (no chatter) */
    const int32_t diag = 46341; /* ~0.707g */
    assert(elden_orient_update(&st, -diag, -diag, 0, 2000) == -1);
    assert(elden_orient_update(&st, -diag, -diag, 0, 2500) == -1);
    assert(st.state == ELDEN_ORIENT_PORTRAIT);

    /* 3. Landscape Left (-X = -1g) */
    assert(elden_orient_update(&st, -Q16_ONE, 0, 0, 3000) == -1);
    assert(elden_orient_update(&st, -Q16_ONE, 0, 0, 3250) == ELDEN_ORIENT_LANDSCAPE_LEFT);

    /* 4. Landscape Right (+X = +1g) */
    assert(elden_orient_update(&st, Q16_ONE, 0, 0, 4000) == -1);
    assert(elden_orient_update(&st, Q16_ONE, 0, 0, 4250) == ELDEN_ORIENT_LANDSCAPE_RIGHT);

    /* 5. Portrait Upside Down (+Y = +1g) */
    assert(elden_orient_update(&st, 0, Q16_ONE, 0, 5000) == -1);
    assert(elden_orient_update(&st, 0, Q16_ONE, 0, 5250) == ELDEN_ORIENT_UPSIDE_DOWN);

    /* 6. Face Up (-Z = -1g) */
    assert(elden_orient_update(&st, 0, 0, -Q16_ONE, 6000) == -1);
    assert(elden_orient_update(&st, 0, 0, -Q16_ONE, 6250) == ELDEN_ORIENT_FACE_UP);

    /* 7. Face Down (+Z = +1g) */
    assert(elden_orient_update(&st, 0, 0, Q16_ONE, 7000) == -1);
    assert(elden_orient_update(&st, 0, 0, Q16_ONE, 7250) == ELDEN_ORIENT_FACE_DOWN);

    /* 8. Free-fall / shake rejection (0g and 3g keep current state) */
    assert(elden_orient_update(&st, 0, 0, 0, 8000) == -1);
    assert(elden_orient_update(&st, 0, -3 * Q16_ONE, 0, 8500) == -1);
    assert(st.state == ELDEN_ORIENT_FACE_DOWN);

    /* 9. Real Wave 24 HA2A1PT2 desk pose (48348, -8930, -43257) -> Landscape Right */
    assert(elden_orient_update(&st, 48348, -8930, -43257, 9000) == -1);
    assert(elden_orient_update(&st, 48348, -8930, -43257, 9250) == ELDEN_ORIENT_LANDSCAPE_RIGHT);

    /* 10. Wave 28i handheld tilt (~27 deg from flat: y=-0.45g, z=-0.89g, az^2/len=0.796 < 0.85)
     * must classify as Portrait instead of being swallowed by FaceUp. */
    assert(elden_orient_update(&st, 0, -29491, -58327, 10000) == -1);
    assert(elden_orient_update(&st, 0, -29491, -58327, 10250) == ELDEN_ORIENT_PORTRAIT);
    /* Truly flat (~20 deg from flat: y=-0.35g, z=-0.94g, az^2/len=0.878 >= 0.85) -> FaceUp. */
    assert(elden_orient_update(&st, 0, -22938, -61604, 11000) == -1);
    assert(elden_orient_update(&st, 0, -22938, -61604, 11250) == ELDEN_ORIENT_FACE_UP);
    printf("[PASS] test_orientation_classifier\n");
}

int main(void)
{
    test_descriptors();
    test_report_encoding();
    test_orientation_classifier();
    printf("ALL WAVE 25 SENSOR PAGE HID HOST UNIT TESTS PASSED\n");
    return 0;
}
