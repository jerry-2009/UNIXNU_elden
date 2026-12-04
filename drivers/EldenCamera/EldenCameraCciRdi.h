/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) Wave 36b-Cam (AG-4) Camera Safe Kernel Base:
 *   - S5KJNS (Rear, cci0@0x56, CSIPHY3) & GC08A8 (Front, cci1@0x31, CSIPHY4)
 *     CCI power/init/probe/stream/exposure state machine.
 *   - CSIPHY3/4 + CSID-980 + VFE-Gen4 RDI register planner & SMMU sid=0x1c00
 *     zero-fault capture ring buffer state machine.
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 * Does NOT touch drivers/EldenCamera/SharedBusSource.py.
 */
#ifndef ELDEN_CAMERA_CCI_RDI_H
#define ELDEN_CAMERA_CCI_RDI_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_CAM_SMMU_SID           0x1C00U
#define ELDEN_CAM_SMMU_BANK          8U
#define ELDEN_CAM_SMMU_SLOT          9U
#define ELDEN_CAM_IOVA_ALIGN         16U
#define ELDEN_CAM_RDI_RING_CAPACITY  8U
#define ELDEN_CAM_MIPI_DT_RAW10      0x2BU

/* Sensor identifiers */
typedef enum {
    EldenCamSensorRearS5kjns = 0,
    EldenCamSensorFrontGc08a8 = 1,
} EldenCamSensorId;

/* S5KJNS constants (upstream/s5kjns.c) */
#define S5KJNS_CCI_BUS               0U
#define S5KJNS_I2C_ADDR              0x56U
#define S5KJNS_CSIPHY_INDEX          3U
#define S5KJNS_MCLK_INDEX            3U
#define S5KJNS_MCLK_HZ               19200000U
#define S5KJNS_RESET_GPIO            11U
#define S5KJNS_REG_CHIP_ID           0x0000U
#define S5KJNS_EXPECTED_CHIP_ID      0x38EEU
#define S5KJNS_REG_STREAM_CTRL       0x0100U
#define S5KJNS_REG_EXPOSURE          0x0202U
#define S5KJNS_REG_ANALOG_GAIN       0x0204U
#define S5KJNS_REG_INDIRECT_PORT     0x6F12U /* MUST NOT auto-increment */
#define S5KJNS_WIDTH                 4080U
#define S5KJNS_HEIGHT                3072U
#define S5KJNS_HTS                   5840U
#define S5KJNS_VTS                   3184U
#define S5KJNS_EXPOSURE_MAX          3174U
#define S5KJNS_LINK_FREQ_HZ          672000000ULL

/* GC08A8 constants (upstream/gc08a8.c) */
#define GC08A8_CCI_BUS               1U
#define GC08A8_I2C_ADDR              0x31U
#define GC08A8_CSIPHY_INDEX          4U
#define GC08A8_MCLK_INDEX            4U
#define GC08A8_MCLK_HZ               19200000U
#define GC08A8_RESET_GPIO            7U
#define GC08A8_REG_CHIP_ID           0x03F0U
#define GC08A8_EXPECTED_CHIP_ID      0x08A8U
#define GC08A8_REG_STREAM_CTRL       0x0100U
#define GC08A8_REG_EXPOSURE          0x0202U
#define GC08A8_REG_ANALOG_GAIN       0x0204U
#define GC08A8_WIDTH                 3264U
#define GC08A8_HEIGHT                2448U
#define GC08A8_HTS                   3652U
#define GC08A8_VTS                   2548U
#define GC08A8_EXPOSURE_MAX          2532U
#define GC08A8_LINK_FREQ_HZ          336000000ULL

/* VFE-Gen4 Bus WM offsets (upstream/camss-vfe-gen4.c) */
#define VFE4_BUS_BASE_FULL           0x0800U
#define VFE4_BUS_BASE_LITE           0x0200U
#define VFE4_RDI_WM_BASE_FULL        0x17U
#define VFE4_RDI_WM_BASE_LITE        0x00U
#define VFE4_WM_STRIDE               0x0100U
#define VFE4_WM_CFG_OFF              0x0500U
#define VFE4_WM_IMAGE_ADDR_OFF       0x0504U
#define VFE4_WM_FRAME_INCR_OFF       0x0508U
#define VFE4_WM_IMAGE_CFG0_OFF       0x050CU
#define VFE4_WM_IMAGE_CFG2_OFF       0x0514U
#define VFE4_WM_PACKER_CFG_OFF       0x0518U
#define VFE4_WM_MMU_PREFETCH_OFF     0x0560U
#define VFE4_WM_MMU_MAX_OFFSET_OFF   0x0564U

enum {
    EldenCamOk             = 0,
    EldenCamErrBadArg      = -22,
    EldenCamErrBus         = -5,
    EldenCamErrWrongId     = -19,
    EldenCamErrState       = -16,
    EldenCamErrRingFull    = -105,
    EldenCamErrRingEmpty   = -11,
    EldenCamErrSmmuGuard   = -14,
};

typedef enum {
    EldenCamRailDovdd = 0,
    EldenCamRailDvdd  = 1,
    EldenCamRailAvdd  = 2,
    EldenCamRailMclk  = 3,
    EldenCamRailReset = 4, /* 1 = released (active-low high), 0 = asserted (low) */
} EldenCamPowerRail;

typedef struct {
    uint16_t reg;
    uint16_t val;
    uint8_t  width; /* 1 = 8-bit, 2 = 16-bit */
    uint8_t  no_auto_inc;
} EldenCamCciRegOp;

typedef struct {
    EldenCamSensorId id;
    uint8_t  cci_bus;
    uint8_t  i2c_addr;
    uint8_t  csiphy_index;
    uint8_t  mclk_index;
    uint8_t  reset_gpio;
    uint8_t  lanes;
    uint8_t  mipi_dt;
    uint8_t  bayer; /* 0 = GRBG, 1 = RGGB */
    uint16_t chip_id_reg;
    uint16_t expected_chip_id;
    uint16_t rotation_deg;
    uint32_t width;
    uint32_t height;
    uint32_t raw10_stride;
    uint32_t raw10_frame_bytes;
    uint32_t exposure_max;
    uint64_t link_freq_hz;
} EldenCamSensorProfile;

typedef struct {
    void *ctx;
    int (*set_rail)(void *ctx, EldenCamSensorId sensor, EldenCamPowerRail rail, bool enable);
    int (*cci_read)(void *ctx, uint8_t bus, uint8_t addr, uint16_t reg, uint8_t width, uint16_t *out);
    int (*cci_write)(void *ctx, uint8_t bus, uint8_t addr, uint16_t reg, uint8_t width, uint16_t val, bool no_auto_inc);
    void (*delay_us)(void *ctx, uint32_t us);
} EldenCamCciIo;

typedef struct {
    EldenCamSensorProfile profile;
    bool     powered;
    bool     probed;
    bool     streaming;
    uint16_t observed_chip_id;
    uint32_t cci_reads;
    uint32_t cci_writes;
    uint32_t exposure;
    uint32_t analog_gain;
} EldenCamSensorCtx;

/* VFE-Gen4 RDI WM planned register set for a single frame buffer */
typedef struct {
    uint32_t wm_index;
    uint32_t reg_cfg;
    uint32_t reg_image_addr;
    uint32_t reg_frame_incr;
    uint32_t reg_image_cfg0;
    uint32_t reg_image_cfg2;
    uint32_t reg_packer_cfg;
    uint32_t reg_mmu_prefetch;
    uint32_t reg_mmu_max_offset;
    uint32_t val_image_addr;
    uint32_t val_frame_incr;
    uint32_t val_image_cfg0;
    uint32_t val_image_cfg2;
    uint32_t val_packer_cfg;
    uint32_t val_mmu_max_offset;
} EldenVfe4RdiWmPlan;

typedef enum {
    EldenRdiSlotEmpty     = 0,
    EldenRdiSlotQueued    = 1,
    EldenRdiSlotActive    = 2,
    EldenRdiSlotCompleted = 3,
} EldenRdiSlotState;

typedef struct {
    uint64_t buffer_id;
    uint64_t iova;
    uint32_t bytes;
    uint32_t smmu_sid;
    uint64_t sequence;
    uint64_t timestamp_ns;
    EldenRdiSlotState state;
} EldenRdiSlot;

typedef struct {
    EldenCamSensorProfile profile;
    bool     vfe_is_lite;
    uint8_t  rdi_index; /* 0..2 */
    bool     streaming;
    bool     drained;
    uint64_t next_seq;
    uint32_t queued_count;
    uint32_t active_count;
    uint32_t completed_count;
    uint32_t dropped_frames;
    EldenRdiSlot slots[ELDEN_CAM_RDI_RING_CAPACITY];
} EldenRdiRing;

/* Profile & packed CSI-2 RAW10 geometry helpers */
int elden_cam_get_sensor_profile(EldenCamSensorId id, EldenCamSensorProfile *out);
uint32_t elden_cam_raw10_stride(uint32_t width);
uint32_t elden_cam_raw10_frame_bytes(uint32_t width, uint32_t height);

/* Sensor power/probe/init/stream/control lifecycle */
int elden_cam_sensor_init(EldenCamSensorCtx *ctx, EldenCamSensorId id);
int elden_cam_sensor_power_and_probe(EldenCamSensorCtx *ctx, const EldenCamCciIo *io);
int elden_cam_sensor_apply_init_seq(EldenCamSensorCtx *ctx, const EldenCamCciIo *io);
int elden_cam_sensor_set_exposure_gain(EldenCamSensorCtx *ctx, const EldenCamCciIo *io,
                                       uint32_t exposure, uint32_t analog_gain);
int elden_cam_sensor_set_stream(EldenCamSensorCtx *ctx, const EldenCamCciIo *io, bool enable);
int elden_cam_sensor_power_down(EldenCamSensorCtx *ctx, const EldenCamCciIo *io);

/* VFE-Gen4 RDI Write Master register planner + SMMU sid=0x1c00 guard */
int elden_cam_plan_vfe4_rdi_wm(const EldenCamSensorProfile *profile,
                               bool vfe_is_lite,
                               uint8_t rdi_index,
                               uint64_t iova,
                               uint32_t buffer_bytes,
                               uint32_t smmu_sid,
                               EldenVfe4RdiWmPlan *out);

/* Zero-fault RDI capture ring state machine */
int elden_cam_rdi_ring_init(EldenRdiRing *ring, EldenCamSensorId id, bool vfe_is_lite, uint8_t rdi_index);
int elden_cam_rdi_ring_queue(EldenRdiRing *ring, uint64_t buffer_id, uint64_t iova, uint32_t bytes, uint32_t smmu_sid);
int elden_cam_rdi_ring_arm_next(EldenRdiRing *ring, EldenVfe4RdiWmPlan *out_plan, uint64_t *out_buffer_id);
int elden_cam_rdi_ring_on_frame_done(EldenRdiRing *ring, uint64_t timestamp_ns);
int elden_cam_rdi_ring_dequeue(EldenRdiRing *ring, EldenRdiSlot *out_frame);
int elden_cam_rdi_ring_stop_and_drain(EldenRdiRing *ring, bool hw_idle_confirmed);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_CAMERA_CCI_RDI_H */
