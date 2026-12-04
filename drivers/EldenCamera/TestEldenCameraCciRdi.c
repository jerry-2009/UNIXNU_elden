/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Host unit test suite for Wave 36b-Cam (AG-4) S5KJNS / GC08A8 CCI & VFE-Gen4 RDI Safe Kernel Base.
 */
#include "EldenCameraCciRdi.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static unsigned g_checks = 0U;
#define CHECK(expr) do { ++g_checks; if (!(expr)) { \
    fprintf(stderr, "FAIL at %s:%d: %s\n", __FILE__, __LINE__, #expr); \
    assert(expr); \
} } while (0)

typedef struct {
    bool     rails[2][5];
    int      fail_rail;
    uint16_t chip_id[2];
    bool     fail_cci_read;
    bool     fail_cci_write;
    unsigned indirect_6f12_writes;
    unsigned total_writes;
    unsigned rail_transitions;
    uint64_t total_delay_us;
    uint16_t last_reg;
    uint16_t last_val;
} MockCam;

static int mock_set_rail(void *v, EldenCamSensorId s, EldenCamPowerRail r, bool en) {
    MockCam *m = (MockCam *)v;
    if (en && (int)r == m->fail_rail) {
        return -5;
    }
    m->rails[s][r] = en;
    m->rail_transitions++;
    return 0;
}

static int mock_cci_read(void *v, uint8_t bus, uint8_t addr, uint16_t reg, uint8_t width, uint16_t *out) {
    MockCam *m = (MockCam *)v;
    CHECK(width == 2U);
    if (m->fail_cci_read) return -5;
    if (bus == S5KJNS_CCI_BUS && addr == S5KJNS_I2C_ADDR && reg == S5KJNS_REG_CHIP_ID) {
        *out = m->chip_id[0];
        return 0;
    }
    if (bus == GC08A8_CCI_BUS && addr == GC08A8_I2C_ADDR && reg == GC08A8_REG_CHIP_ID) {
        *out = m->chip_id[1];
        return 0;
    }
    CHECK(false && "Unexpected CCI read target");
    return -22;
}

static int mock_cci_write(void *v, uint8_t bus, uint8_t addr, uint16_t reg,
                          uint8_t width, uint16_t val, bool no_auto_inc) {
    MockCam *m = (MockCam *)v;
    (void)bus; (void)addr;
    CHECK(width == 1U || width == 2U);
    if (m->fail_cci_write) return -5;
    if (reg == S5KJNS_REG_INDIRECT_PORT) {
        CHECK(no_auto_inc);
        m->indirect_6f12_writes++;
    }
    m->total_writes++;
    m->last_reg = reg;
    m->last_val = val;
    return 0;
}

static void mock_delay(void *v, uint32_t us) {
    ((MockCam *)v)->total_delay_us += us;
}

static void init_mock(MockCam *m) {
    memset(m, 0, sizeof(*m));
    m->fail_rail = -1;
    m->chip_id[0] = S5KJNS_EXPECTED_CHIP_ID;
    m->chip_id[1] = GC08A8_EXPECTED_CHIP_ID;
}

static void test_profiles_and_raw10_geometry(void) {
    EldenCamSensorProfile rear, front;
    CHECK(elden_cam_get_sensor_profile(EldenCamSensorRearS5kjns, &rear) == EldenCamOk);
    CHECK(rear.cci_bus == 0U && rear.i2c_addr == 0x56U && rear.csiphy_index == 3U);
    CHECK(rear.width == 4080U && rear.height == 3072U);
    CHECK(rear.raw10_stride == 5104U && rear.raw10_frame_bytes == 15679488U);
    CHECK(rear.link_freq_hz == 672000000ULL && rear.rotation_deg == 90U);

    CHECK(elden_cam_get_sensor_profile(EldenCamSensorFrontGc08a8, &front) == EldenCamOk);
    CHECK(front.cci_bus == 1U && front.i2c_addr == 0x31U && front.csiphy_index == 4U);
    CHECK(front.width == 3264U && front.height == 2448U);
    CHECK(front.raw10_stride == 4080U && front.raw10_frame_bytes == 9987840U);
    CHECK(front.link_freq_hz == 336000000ULL && front.rotation_deg == 270U);

    CHECK(elden_cam_raw10_stride(0U) == 0U);
    CHECK(elden_cam_raw10_stride(4081U) == 0U);
}

static void test_s5kjns_and_gc08a8_cci_lifecycle(void) {
    MockCam m;
    init_mock(&m);
    EldenCamCciIo io = { &m, mock_set_rail, mock_cci_read, mock_cci_write, mock_delay };

    EldenCamSensorCtx rear;
    CHECK(elden_cam_sensor_init(&rear, EldenCamSensorRearS5kjns) == EldenCamOk);
    CHECK(elden_cam_sensor_power_and_probe(&rear, &io) == EldenCamOk);
    CHECK(rear.powered && rear.probed && rear.observed_chip_id == 0x38EEU);
    CHECK(m.total_delay_us >= 7000U);
    CHECK(elden_cam_sensor_apply_init_seq(&rear, &io) == EldenCamOk);
    CHECK(m.indirect_6f12_writes == 4U);
    CHECK(elden_cam_sensor_set_exposure_gain(&rear, &io, 99999U, 9999U) == EldenCamOk);
    CHECK(rear.exposure == S5KJNS_EXPOSURE_MAX && rear.analog_gain == 512U);
    CHECK(elden_cam_sensor_set_stream(&rear, &io, true) == EldenCamOk && rear.streaming);
    CHECK(m.last_reg == S5KJNS_REG_STREAM_CTRL && m.last_val == 0x0100U);
    CHECK(elden_cam_sensor_power_down(&rear, &io) == EldenCamOk);
    CHECK(!rear.powered && !rear.streaming);
    for (int r = 0; r < 5; ++r) CHECK(!m.rails[0][r]);

    init_mock(&m);
    EldenCamSensorCtx front;
    CHECK(elden_cam_sensor_init(&front, EldenCamSensorFrontGc08a8) == EldenCamOk);
    CHECK(elden_cam_sensor_power_and_probe(&front, &io) == EldenCamOk);
    CHECK(front.probed && front.observed_chip_id == 0x08A8U);
    CHECK(elden_cam_sensor_apply_init_seq(&front, &io) == EldenCamOk);
    CHECK(elden_cam_sensor_set_stream(&front, &io, true) == EldenCamOk);
    CHECK(m.last_reg == GC08A8_REG_STREAM_CTRL && m.last_val == 0x0001U);
    CHECK(elden_cam_sensor_power_down(&front, &io) == EldenCamOk);
    for (int r = 0; r < 5; ++r) CHECK(!m.rails[1][r]);

    init_mock(&m);
    m.chip_id[0] = 0xDEADU;
    CHECK(elden_cam_sensor_init(&rear, EldenCamSensorRearS5kjns) == EldenCamOk);
    CHECK(elden_cam_sensor_power_and_probe(&rear, &io) == EldenCamErrWrongId);
    CHECK(!rear.powered && !rear.probed);
    for (int r = 0; r < 5; ++r) CHECK(!m.rails[0][r]);

    init_mock(&m);
    m.fail_rail = (int)EldenCamRailAvdd;
    CHECK(elden_cam_sensor_init(&rear, EldenCamSensorRearS5kjns) == EldenCamOk);
    CHECK(elden_cam_sensor_power_and_probe(&rear, &io) == -5);
    for (int r = 0; r < 5; ++r) CHECK(!m.rails[0][r]);
}

static void test_vfe4_rdi_planner_and_smmu_guards(void) {
    EldenCamSensorProfile rear, front;
    CHECK(elden_cam_get_sensor_profile(EldenCamSensorRearS5kjns, &rear) == EldenCamOk);
    CHECK(elden_cam_get_sensor_profile(EldenCamSensorFrontGc08a8, &front) == EldenCamOk);

    EldenVfe4RdiWmPlan plan;
    CHECK(elden_cam_plan_vfe4_rdi_wm(&rear, false, 0U, 0x80000000ULL,
                                     rear.raw10_frame_bytes, ELDEN_CAM_SMMU_SID, &plan) == EldenCamOk);
    CHECK(plan.wm_index == 0x17U);
    CHECK(plan.reg_cfg == 0x2400U && plan.reg_image_addr == 0x2404U);
    CHECK(plan.val_image_addr == 0x80000000U && plan.val_frame_incr == 15679488U);
    CHECK(plan.val_image_cfg2 == 5104U && plan.val_packer_cfg == 0U);

    CHECK(elden_cam_plan_vfe4_rdi_wm(&front, true, 1U, 0x40000000ULL,
                                     front.raw10_frame_bytes, ELDEN_CAM_SMMU_SID, &plan) == EldenCamOk);
    CHECK(plan.wm_index == 1U && plan.reg_cfg == 0x0800U && plan.val_image_cfg2 == 4080U);

    CHECK(elden_cam_plan_vfe4_rdi_wm(&rear, false, 0U, 0x80000000ULL, rear.raw10_frame_bytes, 0x1234U, &plan) == EldenCamErrSmmuGuard);
    CHECK(elden_cam_plan_vfe4_rdi_wm(&rear, false, 0U, 0x80000008ULL, rear.raw10_frame_bytes, ELDEN_CAM_SMMU_SID, &plan) == EldenCamErrSmmuGuard);
    CHECK(elden_cam_plan_vfe4_rdi_wm(&rear, false, 0U, 0ULL, rear.raw10_frame_bytes, ELDEN_CAM_SMMU_SID, &plan) == EldenCamErrSmmuGuard);
    CHECK(elden_cam_plan_vfe4_rdi_wm(&rear, false, 0U, 0x80000000ULL, rear.raw10_frame_bytes - 1U, ELDEN_CAM_SMMU_SID, &plan) == EldenCamErrSmmuGuard);
    CHECK(elden_cam_plan_vfe4_rdi_wm(&rear, false, 0U, 0xFFF00000ULL, rear.raw10_frame_bytes, ELDEN_CAM_SMMU_SID, &plan) == EldenCamErrSmmuGuard);
}

static void test_rdi_ring_zero_fault_lifecycle(void) {
    EldenRdiRing ring;
    CHECK(elden_cam_rdi_ring_init(&ring, EldenCamSensorRearS5kjns, false, 0U) == EldenCamOk);
    uint32_t fsz = ring.profile.raw10_frame_bytes;

    CHECK(elden_cam_rdi_ring_queue(&ring, 101ULL, 0x20000000ULL, fsz, ELDEN_CAM_SMMU_SID) == EldenCamOk);
    CHECK(elden_cam_rdi_ring_queue(&ring, 101ULL, 0x22000000ULL, fsz, ELDEN_CAM_SMMU_SID) == EldenCamErrState);
    CHECK(elden_cam_rdi_ring_queue(&ring, 102ULL, 0x22000000ULL, fsz, ELDEN_CAM_SMMU_SID) == EldenCamOk);
    CHECK(ring.queued_count == 2U);

    EldenVfe4RdiWmPlan plan;
    uint64_t armed_id = 0ULL;
    CHECK(elden_cam_rdi_ring_arm_next(&ring, &plan, &armed_id) == EldenCamOk && armed_id == 101ULL);
    CHECK(ring.active_count == 1U && ring.queued_count == 1U);
    CHECK(elden_cam_rdi_ring_arm_next(&ring, &plan, &armed_id) == EldenCamErrState);

    CHECK(elden_cam_rdi_ring_stop_and_drain(&ring, false) == EldenCamErrState);

    CHECK(elden_cam_rdi_ring_on_frame_done(&ring, 123456789ULL) == EldenCamOk);
    EldenRdiSlot frame;
    CHECK(elden_cam_rdi_ring_dequeue(&ring, &frame) == EldenCamOk);
    CHECK(frame.buffer_id == 101ULL && frame.sequence == 0ULL && frame.timestamp_ns == 123456789ULL);

    CHECK(elden_cam_rdi_ring_arm_next(&ring, &plan, &armed_id) == EldenCamOk && armed_id == 102ULL);
    CHECK(elden_cam_rdi_ring_stop_and_drain(&ring, true) == EldenCamOk);
    CHECK(ring.drained && ring.active_count == 0U && ring.queued_count == 0U);
}

int main(void) {
    test_profiles_and_raw10_geometry();
    test_s5kjns_and_gc08a8_cci_lifecycle();
    test_vfe4_rdi_planner_and_smmu_guards();
    test_rdi_ring_zero_fault_lifecycle();
    printf("EldenCameraCciRdi host tests PASSED: %u checks (0 failures)\n", g_checks);
    return 0;
}
