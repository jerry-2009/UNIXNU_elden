/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) Wave 36b-Cam (AG-4) Camera Safe Kernel Base Implementation.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#include "EldenCameraCciRdi.h"

static void elden_cam_zero_bytes(void *dst, size_t n) {
    uint8_t *p = (uint8_t *)dst;
    for (size_t i = 0U; i < n; ++i) {
        p[i] = 0U;
    }
}

uint32_t elden_cam_raw10_stride(uint32_t width) {
    if (width == 0U || (width & 3U) != 0U) {
        return 0U;
    }
    uint32_t packed = (width / 4U) * 5U;
    return (packed + (ELDEN_CAM_IOVA_ALIGN - 1U)) & ~(ELDEN_CAM_IOVA_ALIGN - 1U);
}

uint32_t elden_cam_raw10_frame_bytes(uint32_t width, uint32_t height) {
    uint32_t stride = elden_cam_raw10_stride(width);
    if (stride == 0U || height == 0U) {
        return 0U;
    }
    uint64_t total = (uint64_t)stride * (uint64_t)height;
    if (total > 0xFFFFFFFFULL) {
        return 0U;
    }
    return (uint32_t)total;
}

int elden_cam_get_sensor_profile(EldenCamSensorId id, EldenCamSensorProfile *out) {
    if (out == NULL) {
        return EldenCamErrBadArg;
    }
    elden_cam_zero_bytes(out, sizeof(*out));
    if (id == EldenCamSensorRearS5kjns) {
        out->id                = EldenCamSensorRearS5kjns;
        out->cci_bus           = S5KJNS_CCI_BUS;
        out->i2c_addr          = S5KJNS_I2C_ADDR;
        out->csiphy_index      = S5KJNS_CSIPHY_INDEX;
        out->mclk_index        = S5KJNS_MCLK_INDEX;
        out->reset_gpio        = S5KJNS_RESET_GPIO;
        out->lanes             = 4U;
        out->mipi_dt           = ELDEN_CAM_MIPI_DT_RAW10;
        out->bayer             = 0U; /* GRBG */
        out->chip_id_reg       = S5KJNS_REG_CHIP_ID;
        out->expected_chip_id  = S5KJNS_EXPECTED_CHIP_ID;
        out->rotation_deg      = 90U;
        out->width             = S5KJNS_WIDTH;
        out->height            = S5KJNS_HEIGHT;
        out->raw10_stride      = elden_cam_raw10_stride(S5KJNS_WIDTH);
        out->raw10_frame_bytes = elden_cam_raw10_frame_bytes(S5KJNS_WIDTH, S5KJNS_HEIGHT);
        out->exposure_max      = S5KJNS_EXPOSURE_MAX;
        out->link_freq_hz      = S5KJNS_LINK_FREQ_HZ;
        return EldenCamOk;
    }
    if (id == EldenCamSensorFrontGc08a8) {
        out->id                = EldenCamSensorFrontGc08a8;
        out->cci_bus           = GC08A8_CCI_BUS;
        out->i2c_addr          = GC08A8_I2C_ADDR;
        out->csiphy_index      = GC08A8_CSIPHY_INDEX;
        out->mclk_index        = GC08A8_MCLK_INDEX;
        out->reset_gpio        = GC08A8_RESET_GPIO;
        out->lanes             = 4U;
        out->mipi_dt           = ELDEN_CAM_MIPI_DT_RAW10;
        out->bayer             = 1U; /* RGGB */
        out->chip_id_reg       = GC08A8_REG_CHIP_ID;
        out->expected_chip_id  = GC08A8_EXPECTED_CHIP_ID;
        out->rotation_deg      = 270U;
        out->width             = GC08A8_WIDTH;
        out->height            = GC08A8_HEIGHT;
        out->raw10_stride      = elden_cam_raw10_stride(GC08A8_WIDTH);
        out->raw10_frame_bytes = elden_cam_raw10_frame_bytes(GC08A8_WIDTH, GC08A8_HEIGHT);
        out->exposure_max      = GC08A8_EXPOSURE_MAX;
        out->link_freq_hz      = GC08A8_LINK_FREQ_HZ;
        return EldenCamOk;
    }
    return EldenCamErrBadArg;
}

static const EldenCamCciRegOp kEldenS5kjnsInitSeq[] = {
    { 0x6028U, 0x4000U, 2U, 0U },
    { 0x602AU, 0x0000U, 2U, 0U },
    { S5KJNS_REG_INDIRECT_PORT, 0x1C80U, 2U, 1U },
    { S5KJNS_REG_INDIRECT_PORT, 0x0024U, 2U, 1U },
    { S5KJNS_REG_INDIRECT_PORT, 0xA88CU, 2U, 1U },
    { S5KJNS_REG_INDIRECT_PORT, 0x0024U, 2U, 1U },
    { 0x0340U, S5KJNS_VTS, 2U, 0U },
    { 0x0342U, S5KJNS_HTS, 2U, 0U },
    { 0x034CU, S5KJNS_WIDTH, 2U, 0U },
    { 0x034EU, S5KJNS_HEIGHT, 2U, 0U },
    { 0x0112U, 0x0A0AU, 2U, 0U }, /* RAW10 */
    { 0x0114U, 0x0300U, 2U, 0U }, /* 4-lane */
};

static const EldenCamCciRegOp kEldenGc08a8InitSeq[] = {
    { 0x031CU, 0x60U, 1U, 0U }, /* soft reset / clock init */
    { 0x0337U, 0x04U, 1U, 0U },
    { 0x0340U, (uint16_t)(GC08A8_VTS >> 8), 1U, 0U },
    { 0x0341U, (uint16_t)(GC08A8_VTS & 0xFFU), 1U, 0U },
    { 0x0342U, (uint16_t)(GC08A8_HTS >> 8), 1U, 0U },
    { 0x0343U, (uint16_t)(GC08A8_HTS & 0xFFU), 1U, 0U },
    { 0x034CU, (uint16_t)(GC08A8_WIDTH >> 8), 1U, 0U },
    { 0x034DU, (uint16_t)(GC08A8_WIDTH & 0xFFU), 1U, 0U },
    { 0x034EU, (uint16_t)(GC08A8_HEIGHT >> 8), 1U, 0U },
    { 0x034FU, (uint16_t)(GC08A8_HEIGHT & 0xFFU), 1U, 0U },
    { 0x0181U, 0x00U, 1U, 0U }, /* RAW10 4-lane */
};

static void elden_cam_do_delay(const EldenCamCciIo *io, uint32_t us) {
    if (io != NULL && io->delay_us != NULL && us > 0U) {
        io->delay_us(io->ctx, us);
    }
}

static void elden_cam_rollback_rails(EldenCamSensorCtx *ctx, const EldenCamCciIo *io, int up_to_rail) {
    static const EldenCamPowerRail kOrder[5] = {
        EldenCamRailDovdd,
        EldenCamRailDvdd,
        EldenCamRailAvdd,
        EldenCamRailMclk,
        EldenCamRailReset,
    };
    for (int i = up_to_rail; i >= 0; --i) {
        (void)io->set_rail(io->ctx, ctx->profile.id, kOrder[i], false);
    }
    ctx->powered = false;
    ctx->streaming = false;
}

int elden_cam_sensor_init(EldenCamSensorCtx *ctx, EldenCamSensorId id) {
    if (ctx == NULL) {
        return EldenCamErrBadArg;
    }
    elden_cam_zero_bytes(ctx, sizeof(*ctx));
    return elden_cam_get_sensor_profile(id, &ctx->profile);
}

int elden_cam_sensor_power_and_probe(EldenCamSensorCtx *ctx, const EldenCamCciIo *io) {
    if (ctx == NULL || io == NULL || io->set_rail == NULL || io->cci_read == NULL) {
        return EldenCamErrBadArg;
    }
    if (ctx->powered) {
        return EldenCamErrState;
    }

    static const EldenCamPowerRail kOrder[5] = {
        EldenCamRailDovdd,
        EldenCamRailDvdd,
        EldenCamRailAvdd,
        EldenCamRailMclk,
        EldenCamRailReset,
    };

    for (int i = 0; i < 5; ++i) {
        if (i == 4) {
            elden_cam_do_delay(io, 2000U); /* >= 2 ms before releasing reset */
        }
        int rc = io->set_rail(io->ctx, ctx->profile.id, kOrder[i], true);
        if (rc != 0) {
            elden_cam_rollback_rails(ctx, io, i - 1);
            return rc;
        }
    }
    elden_cam_do_delay(io, 5000U); /* >= 5 ms after reset release before CCI */
    ctx->powered = true;

    uint16_t chip_id = 0U;
    int rc = io->cci_read(io->ctx, ctx->profile.cci_bus, ctx->profile.i2c_addr,
                          ctx->profile.chip_id_reg, 2U, &chip_id);
    if (rc != 0) {
        elden_cam_rollback_rails(ctx, io, 4);
        return EldenCamErrBus;
    }
    ctx->cci_reads++;
    ctx->observed_chip_id = chip_id;

    if (chip_id != ctx->profile.expected_chip_id) {
        elden_cam_rollback_rails(ctx, io, 4);
        return EldenCamErrWrongId;
    }

    ctx->probed = true;
    return EldenCamOk;
}

int elden_cam_sensor_apply_init_seq(EldenCamSensorCtx *ctx, const EldenCamCciIo *io) {
    if (ctx == NULL || io == NULL || io->cci_write == NULL) {
        return EldenCamErrBadArg;
    }
    if (!ctx->powered || !ctx->probed || ctx->streaming) {
        return EldenCamErrState;
    }

    const EldenCamCciRegOp *seq = (ctx->profile.id == EldenCamSensorRearS5kjns)
        ? kEldenS5kjnsInitSeq : kEldenGc08a8InitSeq;
    size_t count = (ctx->profile.id == EldenCamSensorRearS5kjns)
        ? (sizeof(kEldenS5kjnsInitSeq) / sizeof(kEldenS5kjnsInitSeq[0]))
        : (sizeof(kEldenGc08a8InitSeq) / sizeof(kEldenGc08a8InitSeq[0]));

    for (size_t i = 0U; i < count; ++i) {
        int rc = io->cci_write(io->ctx, ctx->profile.cci_bus, ctx->profile.i2c_addr,
                               seq[i].reg, seq[i].width, seq[i].val, seq[i].no_auto_inc != 0U);
        if (rc != 0) {
            return EldenCamErrBus;
        }
        ctx->cci_writes++;
    }
    return EldenCamOk;
}

int elden_cam_sensor_set_exposure_gain(EldenCamSensorCtx *ctx, const EldenCamCciIo *io,
                                       uint32_t exposure, uint32_t analog_gain) {
    if (ctx == NULL || io == NULL || io->cci_write == NULL) {
        return EldenCamErrBadArg;
    }
    if (!ctx->powered || !ctx->probed) {
        return EldenCamErrState;
    }

    if (exposure < 1U) exposure = 1U;
    if (exposure > ctx->profile.exposure_max) exposure = ctx->profile.exposure_max;
    if (analog_gain < 32U) analog_gain = 32U;
    if (analog_gain > 512U) analog_gain = 512U;

    uint16_t exp_reg = (ctx->profile.id == EldenCamSensorRearS5kjns)
        ? S5KJNS_REG_EXPOSURE : GC08A8_REG_EXPOSURE;
    uint16_t gain_reg = (ctx->profile.id == EldenCamSensorRearS5kjns)
        ? S5KJNS_REG_ANALOG_GAIN : GC08A8_REG_ANALOG_GAIN;

    int rc = io->cci_write(io->ctx, ctx->profile.cci_bus, ctx->profile.i2c_addr,
                           exp_reg, 2U, (uint16_t)exposure, false);
    if (rc != 0) return EldenCamErrBus;
    ctx->cci_writes++;

    rc = io->cci_write(io->ctx, ctx->profile.cci_bus, ctx->profile.i2c_addr,
                       gain_reg, 2U, (uint16_t)analog_gain, false);
    if (rc != 0) return EldenCamErrBus;
    ctx->cci_writes++;

    ctx->exposure = exposure;
    ctx->analog_gain = analog_gain;
    return EldenCamOk;
}

int elden_cam_sensor_set_stream(EldenCamSensorCtx *ctx, const EldenCamCciIo *io, bool enable) {
    if (ctx == NULL || io == NULL || io->cci_write == NULL) {
        return EldenCamErrBadArg;
    }
    if (!ctx->powered || !ctx->probed) {
        return EldenCamErrState;
    }

    uint16_t reg = (ctx->profile.id == EldenCamSensorRearS5kjns)
        ? S5KJNS_REG_STREAM_CTRL : GC08A8_REG_STREAM_CTRL;
    uint8_t width = (ctx->profile.id == EldenCamSensorRearS5kjns) ? 2U : 1U;
    uint16_t val = (ctx->profile.id == EldenCamSensorRearS5kjns)
        ? (enable ? 0x0100U : 0x0000U)
        : (enable ? 0x0001U : 0x0000U);

    int rc = io->cci_write(io->ctx, ctx->profile.cci_bus, ctx->profile.i2c_addr,
                           reg, width, val, false);
    if (rc != 0) {
        return EldenCamErrBus;
    }
    ctx->cci_writes++;
    ctx->streaming = enable;
    return EldenCamOk;
}

int elden_cam_sensor_power_down(EldenCamSensorCtx *ctx, const EldenCamCciIo *io) {
    if (ctx == NULL || io == NULL || io->set_rail == NULL) {
        return EldenCamErrBadArg;
    }
    if (ctx->streaming) {
        (void)elden_cam_sensor_set_stream(ctx, io, false);
    }
    if (ctx->powered) {
        elden_cam_rollback_rails(ctx, io, 4);
    }
    return EldenCamOk;
}

int elden_cam_plan_vfe4_rdi_wm(const EldenCamSensorProfile *profile,
                               bool vfe_is_lite,
                               uint8_t rdi_index,
                               uint64_t iova,
                               uint32_t buffer_bytes,
                               uint32_t smmu_sid,
                               EldenVfe4RdiWmPlan *out) {
    if (profile == NULL || out == NULL || rdi_index > 2U) {
        return EldenCamErrBadArg;
    }
    if (profile->raw10_stride == 0U || profile->raw10_frame_bytes == 0U) {
        return EldenCamErrBadArg;
    }
    /* SMMU sid=0x1c00 zero-fault guardrails */
    if (smmu_sid != ELDEN_CAM_SMMU_SID || iova == 0ULL ||
        (iova & (ELDEN_CAM_IOVA_ALIGN - 1U)) != 0ULL ||
        buffer_bytes < profile->raw10_frame_bytes ||
        iova > 0x100000000ULL - (uint64_t)profile->raw10_frame_bytes) {
        return EldenCamErrSmmuGuard;
    }

    elden_cam_zero_bytes(out, sizeof(*out));
    uint32_t bus_base = vfe_is_lite ? VFE4_BUS_BASE_LITE : VFE4_BUS_BASE_FULL;
    uint32_t wm = (vfe_is_lite ? VFE4_RDI_WM_BASE_LITE : VFE4_RDI_WM_BASE_FULL) + (uint32_t)rdi_index;
    uint32_t wm_base = bus_base + wm * VFE4_WM_STRIDE;

    out->wm_index           = wm;
    out->reg_cfg            = wm_base + VFE4_WM_CFG_OFF;
    out->reg_image_addr     = wm_base + VFE4_WM_IMAGE_ADDR_OFF;
    out->reg_frame_incr     = wm_base + VFE4_WM_FRAME_INCR_OFF;
    out->reg_image_cfg0     = wm_base + VFE4_WM_IMAGE_CFG0_OFF;
    out->reg_image_cfg2     = wm_base + VFE4_WM_IMAGE_CFG2_OFF;
    out->reg_packer_cfg     = wm_base + VFE4_WM_PACKER_CFG_OFF;
    out->reg_mmu_prefetch   = wm_base + VFE4_WM_MMU_PREFETCH_OFF;
    out->reg_mmu_max_offset = wm_base + VFE4_WM_MMU_MAX_OFFSET_OFF;

    out->val_image_addr     = (uint32_t)iova;
    out->val_frame_incr     = profile->raw10_frame_bytes;
    out->val_image_cfg0     = ((profile->height & 0xFFFFU) << 16) | (profile->raw10_stride & 0xFFFFU);
    out->val_image_cfg2     = profile->raw10_stride;
    out->val_packer_cfg     = 0U; /* Plain packed MIPI CSI-2 RAW10 RDI */
    out->val_mmu_max_offset = profile->raw10_frame_bytes;
    return EldenCamOk;
}

int elden_cam_rdi_ring_init(EldenRdiRing *ring, EldenCamSensorId id, bool vfe_is_lite, uint8_t rdi_index) {
    if (ring == NULL || rdi_index > 2U) {
        return EldenCamErrBadArg;
    }
    elden_cam_zero_bytes(ring, sizeof(*ring));
    int rc = elden_cam_get_sensor_profile(id, &ring->profile);
    if (rc != EldenCamOk) {
        return rc;
    }
    ring->vfe_is_lite = vfe_is_lite;
    ring->rdi_index = rdi_index;
    ring->drained = true;
    return EldenCamOk;
}

int elden_cam_rdi_ring_queue(EldenRdiRing *ring, uint64_t buffer_id, uint64_t iova,
                             uint32_t bytes, uint32_t smmu_sid) {
    if (ring == NULL || buffer_id == 0ULL) {
        return EldenCamErrBadArg;
    }
    EldenVfe4RdiWmPlan check_plan;
    int rc = elden_cam_plan_vfe4_rdi_wm(&ring->profile, ring->vfe_is_lite, ring->rdi_index,
                                        iova, bytes, smmu_sid, &check_plan);
    if (rc != EldenCamOk) {
        return rc;
    }

    int free_idx = -1;
    for (uint32_t i = 0U; i < ELDEN_CAM_RDI_RING_CAPACITY; ++i) {
        if (ring->slots[i].state == EldenRdiSlotEmpty) {
            if (free_idx < 0) free_idx = (int)i;
        } else if (ring->slots[i].buffer_id == buffer_id) {
            return EldenCamErrState; /* Duplicate active buffer ID */
        }
    }
    if (free_idx < 0) {
        return EldenCamErrRingFull;
    }

    EldenRdiSlot *s = &ring->slots[free_idx];
    elden_cam_zero_bytes(s, sizeof(*s));
    s->buffer_id = buffer_id;
    s->iova      = iova;
    s->bytes     = bytes;
    s->smmu_sid  = smmu_sid;
    s->state     = EldenRdiSlotQueued;
    ring->queued_count++;
    return EldenCamOk;
}

int elden_cam_rdi_ring_arm_next(EldenRdiRing *ring, EldenVfe4RdiWmPlan *out_plan, uint64_t *out_buffer_id) {
    if (ring == NULL || out_plan == NULL || out_buffer_id == NULL) {
        return EldenCamErrBadArg;
    }
    if (ring->active_count > 0U) {
        return EldenCamErrState; /* One active RDI DMA target at a time */
    }
    for (uint32_t i = 0U; i < ELDEN_CAM_RDI_RING_CAPACITY; ++i) {
        EldenRdiSlot *s = &ring->slots[i];
        if (s->state == EldenRdiSlotQueued) {
            int rc = elden_cam_plan_vfe4_rdi_wm(&ring->profile, ring->vfe_is_lite, ring->rdi_index,
                                                s->iova, s->bytes, s->smmu_sid, out_plan);
            if (rc != EldenCamOk) {
                return rc;
            }
            s->state = EldenRdiSlotActive;
            ring->queued_count--;
            ring->active_count++;
            ring->streaming = true;
            ring->drained = false;
            *out_buffer_id = s->buffer_id;
            return EldenCamOk;
        }
    }
    return EldenCamErrRingEmpty;
}

int elden_cam_rdi_ring_on_frame_done(EldenRdiRing *ring, uint64_t timestamp_ns) {
    if (ring == NULL) {
        return EldenCamErrBadArg;
    }
    for (uint32_t i = 0U; i < ELDEN_CAM_RDI_RING_CAPACITY; ++i) {
        EldenRdiSlot *s = &ring->slots[i];
        if (s->state == EldenRdiSlotActive) {
            s->state = EldenRdiSlotCompleted;
            s->sequence = ring->next_seq++;
            s->timestamp_ns = timestamp_ns;
            ring->active_count--;
            ring->completed_count++;
            return EldenCamOk;
        }
    }
    ring->dropped_frames++;
    return EldenCamErrRingEmpty;
}

int elden_cam_rdi_ring_dequeue(EldenRdiRing *ring, EldenRdiSlot *out_frame) {
    if (ring == NULL || out_frame == NULL) {
        return EldenCamErrBadArg;
    }
    for (uint32_t i = 0U; i < ELDEN_CAM_RDI_RING_CAPACITY; ++i) {
        EldenRdiSlot *s = &ring->slots[i];
        if (s->state == EldenRdiSlotCompleted) {
            *out_frame = *s;
            elden_cam_zero_bytes(s, sizeof(*s));
            s->state = EldenRdiSlotEmpty;
            ring->completed_count--;
            return EldenCamOk;
        }
    }
    return EldenCamErrRingEmpty;
}

int elden_cam_rdi_ring_stop_and_drain(EldenRdiRing *ring, bool hw_idle_confirmed) {
    if (ring == NULL) {
        return EldenCamErrBadArg;
    }
    /* Zero-fault SMMU rule: NEVER reclaim an Active DMA buffer unless hardware idle is confirmed! */
    if (ring->active_count > 0U && !hw_idle_confirmed) {
        return EldenCamErrState;
    }
    for (uint32_t i = 0U; i < ELDEN_CAM_RDI_RING_CAPACITY; ++i) {
        elden_cam_zero_bytes(&ring->slots[i], sizeof(ring->slots[i]));
    }
    ring->queued_count = 0U;
    ring->active_count = 0U;
    ring->completed_count = 0U;
    ring->streaming = false;
    ring->drained = true;
    return EldenCamOk;
}
