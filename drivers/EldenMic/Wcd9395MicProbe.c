/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) WCD9395 Microphone Phase 1 Read-Only Probe.
 *
 * Pure scalar ARM64-safe C implementation (-mgeneral-regs-only).
 * Never writes WCD9395 codec registers, never touches swr0/swr1/RX/speakers.
 */
#include "Wcd9395MicProbe.h"
#include <stddef.h>

static void zero_bytes(void *dst, size_t n) {
    uint8_t *p = (uint8_t *)dst;
    for (size_t i = 0; i < n; ++i) {
        p[i] = 0U;
    }
}

static uint32_t rd32(const EldenWcdMicIo *io, EldenWcdMicSpace space, uint32_t off) {
    return io->read32(io->context, space, off);
}

static void wr32(const EldenWcdMicIo *io, EldenWcdMicSpace space, uint32_t off, uint32_t val) {
    io->write32(io->context, space, off, val);
}

static void delay_us(const EldenWcdMicIo *io, uint32_t us) {
    if (io->delay_us != NULL && us > 0U) {
        io->delay_us(io->context, us);
    }
}

bool elden_wcd_mic_parse_probe_arg(const char *text, EldenWcdMicProbeLevel *out_level) {
    if (text == NULL || out_level == NULL) {
        return false;
    }
    if (text[0] == '0' && text[1] == '\0') {
        *out_level = EldenWcdMicLevelOff;
        return true;
    }
    if (text[0] == '1' && text[1] == '\0') {
        *out_level = EldenWcdMicLevelTlmmOnly;
        return true;
    }
    if (text[0] == '2' && text[1] == '\0') {
        *out_level = EldenWcdMicLevelFullProbe;
        return true;
    }
    return false;
}

const char *elden_wcd_version_name(EldenWcd939xVersion ver) {
    switch (ver) {
    case EldenWcdVersion1_0: return "WCD939X_1_0";
    case EldenWcdVersion1_1: return "WCD939X_1_1";
    case EldenWcdVersion2_0: return "WCD939X_2_0";
    default:                 return "UNKNOWN";
    }
}

const char *elden_wcd_variant_name(uint8_t variant) {
    if (variant == WCD939X_VARIANT_WCD9395) {
        return "WCD9395";
    }
    if (variant == WCD939X_VARIANT_WCD9390) {
        return "WCD9390";
    }
    return "OTHER";
}

static int audit_tlmm_reset_pin(const EldenWcdMicIo *io, EldenTlmmPinSnapshot *snap) {
    uint32_t base = ELDEN_MIC_WCD_RESET_GPIO * ELDEN_MIC_TLMM_STRIDE;
    uint32_t ctl = rd32(io, EldenWcdMicSpaceTlmm, base + ELDEN_TLMM_REG_CTL);
    uint32_t io_val = rd32(io, EldenWcdMicSpaceTlmm, base + ELDEN_TLMM_REG_IO);

    snap->ctl = ctl;
    snap->io = io_val;
    if (ctl == 0xFFFFFFFFU || io_val == 0xFFFFFFFFU) {
        snap->valid = false;
        return EldenWcdMicErrBusFault;
    }

    snap->pull = (uint8_t)(ctl & ELDEN_TLMM_CTL_PULL_MASK);
    snap->func = (uint8_t)((ctl & ELDEN_TLMM_CTL_FUNC_MASK) >> ELDEN_TLMM_CTL_FUNC_SHIFT);
    snap->drive_ma = (uint8_t)((((ctl & ELDEN_TLMM_CTL_DRIVE_MASK) >> ELDEN_TLMM_CTL_DRIVE_SHIFT) + 1U) * 2U);
    snap->oe = (ctl & ELDEN_TLMM_CTL_OE) != 0U;
    snap->pad_high = (io_val & ELDEN_TLMM_IO_IN) != 0U;
    snap->out_high = (io_val & ELDEN_TLMM_IO_OUT) != 0U;
    snap->foreign_egpio = elden_tlmm_is_foreign_egpio(ctl);
    /* Active-low reset-gpios = <&tlmm 101 GPIO_ACTIVE_LOW>: low means held in reset */
    snap->in_reset = snap->oe ? !snap->out_high : !snap->pad_high;
    snap->valid = true;
    return EldenWcdMicOk;
}

static int pulse_tlmm_reset_pin(const EldenWcdMicIo *io, EldenTlmmPinSnapshot *snap) {
    if (io->write32 == NULL) {
        return EldenWcdMicErrBadArg;
    }
    if (snap->foreign_egpio) {
        return EldenWcdMicErrForeignPin;
    }

    uint32_t base = ELDEN_MIC_WCD_RESET_GPIO * ELDEN_MIC_TLMM_STRIDE;
    uint32_t orig_ctl = snap->ctl;
    uint32_t drv_ctl = (orig_ctl & ~(ELDEN_TLMM_CTL_FUNC_MASK | ELDEN_TLMM_CTL_OE)) | ELDEN_TLMM_CTL_OE;
    if ((orig_ctl & ELDEN_TLMM_CTL_EGPIO_PRESENT) != 0U) {
        drv_ctl |= ELDEN_TLMM_CTL_EGPIO_ENABLE;
    }

    /* Drive low (reset asserted) first to avoid glitch, hold >= 20 us, then release high >= 20 us. */
    wr32(io, EldenWcdMicSpaceTlmm, base + ELDEN_TLMM_REG_IO, 0U);
    wr32(io, EldenWcdMicSpaceTlmm, base + ELDEN_TLMM_REG_CTL, drv_ctl);
    delay_us(io, 25U);

    wr32(io, EldenWcdMicSpaceTlmm, base + ELDEN_TLMM_REG_IO, ELDEN_TLMM_IO_OUT);
    delay_us(io, 25U);

    return audit_tlmm_reset_pin(io, snap);
}

static int snapshot_tx_macro_and_lpi(const EldenWcdMicIo *io, EldenTxMacroSnapshot *snap) {
    static const uint32_t kLpiPins[4] = {
        ELDEN_MIC_LPI_PIN_SWR_TX_CLK,
        ELDEN_MIC_LPI_PIN_SWR_TX_DAT0,
        ELDEN_MIC_LPI_PIN_SWR_TX_DAT1,
        ELDEN_MIC_LPI_PIN_SWR_TX_DAT2,
    };

    snap->mclk_ctl = rd32(io, EldenWcdMicSpaceTxMacro, ELDEN_TXMACRO_MCLK_CTL);
    snap->fs_cnt_ctl = rd32(io, EldenWcdMicSpaceTxMacro, ELDEN_TXMACRO_FS_CNT_CTL);
    snap->swr_ctl = rd32(io, EldenWcdMicSpaceTxMacro, ELDEN_TXMACRO_SWR_CTL);
    snap->top_cfg0 = rd32(io, EldenWcdMicSpaceTxMacro, ELDEN_TXMACRO_TOP_CFG0);
    snap->top_swr_ctrl = rd32(io, EldenWcdMicSpaceTxMacro, ELDEN_TXMACRO_TOP_SWR_CTRL);

    if (snap->mclk_ctl == 0xFFFFFFFFU && snap->swr_ctl == 0xFFFFFFFFU) {
        snap->valid = false;
        return EldenWcdMicErrBusFault;
    }

    for (uint32_t i = 0U; i < 4U; ++i) {
        uint32_t off = kLpiPins[i] * ELDEN_MIC_LPASS_TLMM_STRIDE;
        snap->lpi_pins_ctl[i] = rd32(io, EldenWcdMicSpaceLpassTlmm, off + ELDEN_TLMM_REG_CTL);
        snap->lpi_pins_io[i] = rd32(io, EldenWcdMicSpaceLpassTlmm, off + ELDEN_TLMM_REG_IO);
    }

    snap->valid = true;
    return EldenWcdMicOk;
}

static bool swr2_wait_frame_gen(const EldenWcdMicIo *io, uint32_t *out_link_status) {
    uint32_t sts = 0U;
    for (uint32_t i = 0U; i <= SWRM_LINK_STATUS_RETRY_CNT; ++i) {
        sts = rd32(io, EldenWcdMicSpaceSwr2, SWRM_V2_0_LINK_STATUS);
        if (sts == 0xFFFFFFFFU) {
            break;
        }
        if ((sts & SWRM_FRM_GEN_ENABLED) != 0U) {
            *out_link_status = sts;
            return true;
        }
        delay_us(io, 500U);
    }
    *out_link_status = sts;
    return false;
}

/*
 * Bounded AUTO_ENUM_FAILED recovery (Armada patch 0091):
 * Clear interrupt, disable enumerator, wait up to 5x100 us for idle, re-enable.
 * Never exceeds SWRM_ENUM_MAX_RESTARTS (5).
 */
static bool swr2_try_restart_enum(const EldenWcdMicIo *io, EldenSwr2Snapshot *swr) {
    if (io->write32 == NULL || swr->enum_restarts >= SWRM_ENUM_MAX_RESTARTS) {
        return false;
    }
    swr->enum_restarts++;
    wr32(io, EldenWcdMicSpaceSwr2, SWRM_V2_0_INTERRUPT_CLEAR,
         SWRM_INTERRUPT_STATUS_AUTO_ENUM_FAILED);
    wr32(io, EldenWcdMicSpaceSwr2, SWRM_ENUMERATOR_CFG_ADDR, 0U);

    for (uint32_t r = 0U; r < SWRM_ENUM_IDLE_RETRIES; ++r) {
        uint32_t st = rd32(io, EldenWcdMicSpaceSwr2, SWRM_ENUMERATOR_STATUS);
        if (st == 0U) {
            break;
        }
        delay_us(io, 100U);
    }

    wr32(io, EldenWcdMicSpaceSwr2, SWRM_ENUMERATOR_CFG_ADDR, 1U);
    delay_us(io, 500U);
    return true;
}

/*
 * Optional minimal swr2 v2.0+ bring-up (mirrors qcom_swrm_init, keeping CPU IRQ masked
 * for safe polled Phase 1 probing). Only invoked if cfg->allow_bus_init == true.
 */
static int swr2_bringup_polled(const EldenWcdMicIo *io, EldenSwr2Snapshot *swr) {
    if (io->write32 == NULL) {
        return EldenWcdMicErrBadArg;
    }

    /* v2.0+ default 50 rows / 16 cols -> encoded as index 0x0 / 0x0 or preserved if non-zero */
    wr32(io, EldenWcdMicSpaceSwr2, SWRM_ENUMERATOR_CFG_ADDR, 1U);

    uint32_t mcp_cfg = rd32(io, EldenWcdMicSpaceSwr2, SWRM_MCP_CFG_ADDR);
    if (mcp_cfg == 0xFFFFFFFFU) {
        return EldenWcdMicErrBusFault;
    }
    mcp_cfg = (mcp_cfg & ~SWRM_MCP_CFG_NO_PINGS_MASK)
            | (SWRM_DEF_CMD_NO_PINGS << SWRM_MCP_CFG_NO_PINGS_SHIFT);
    wr32(io, EldenWcdMicSpaceSwr2, SWRM_MCP_CFG_ADDR, mcp_cfg);

    wr32(io, EldenWcdMicSpaceSwr2, SWRM_LINK_MANAGER_EE, SWRM_EE_CPU);
    wr32(io, EldenWcdMicSpaceSwr2, SWRM_V2_0_CLK_CTRL, SWRM_V2_0_CLK_CTRL_CLK_START);
    wr32(io, EldenWcdMicSpaceSwr2, SWRM_CMD_FIFO_CFG_ADDR,
         SWRM_RD_WR_CMD_RETRIES | SWRM_CONTINUE_EXEC_ON_CMD_IGNORE);

    /* Keep CPU IRQ output masked during polled Phase 1 probe to prevent unhandled level IRQs */
    wr32(io, EldenWcdMicSpaceSwr2, SWRM_V2_0_INTERRUPT_CPU_EN, 0U);
    wr32(io, EldenWcdMicSpaceSwr2, SWRM_V2_0_INTERRUPT_CLEAR, 0xFFFFFFFFU);
    wr32(io, EldenWcdMicSpaceSwr2, SWRM_COMP_CFG_ADDR,
         SWRM_COMP_CFG_IRQ_LEVEL_OR_PULSE | SWRM_COMP_CFG_ENABLE_MSK);

    swr->bus_init_performed = true;
    swr->frame_gen_enabled = swr2_wait_frame_gen(io, &swr->link_status);
    return swr->frame_gen_enabled ? EldenWcdMicOk : EldenWcdMicErrLinkDown;
}

static bool swr2_wait_wr_fifo_avail(const EldenWcdMicIo *io, uint8_t wr_fifo_depth) {
    uint8_t depth = wr_fifo_depth > 0U ? wr_fifo_depth : 1U;
    for (uint32_t i = 0U; i <= SWRM_OVERFLOW_RETRY_COUNT; ++i) {
        uint32_t val = rd32(io, EldenWcdMicSpaceSwr2, SWRM_V2_0_CMD_FIFO_STATUS);
        if (val == 0xFFFFFFFFU) {
            return false;
        }
        uint32_t cnt = (val >> SWRM_WR_CMD_FIFO_CNT_SHIFT) & SWRM_WR_CMD_FIFO_CNT_MASK;
        if (cnt < (uint32_t)depth) {
            return true;
        }
        delay_us(io, 500U);
    }
    return false;
}

static bool swr2_wait_rd_fifo_avail(const EldenWcdMicIo *io) {
    for (uint32_t i = 0U; i <= SWRM_OVERFLOW_RETRY_COUNT; ++i) {
        uint32_t val = rd32(io, EldenWcdMicSpaceSwr2, SWRM_V2_0_CMD_FIFO_STATUS);
        if (val == 0xFFFFFFFFU) {
            return false;
        }
        uint32_t cnt = (val >> SWRM_RD_CMD_FIFO_CNT_SHIFT) & SWRM_RD_CMD_FIFO_CNT_MASK;
        if (cnt > 0U) {
            return true;
        }
        delay_us(io, 500U);
    }
    return false;
}

int elden_wcd_mic_swr2_read_reg(const EldenWcdMicIo *io,
                                uint8_t wr_fifo_depth,
                                uint8_t dev_num,
                                uint16_t reg_addr,
                                uint8_t *rcmd_id,
                                uint8_t *out_val,
                                uint32_t *out_retries,
                                uint32_t *out_flushes) {
    if (io == NULL || io->read32 == NULL || io->write32 == NULL ||
        rcmd_id == NULL || out_val == NULL) {
        return EldenWcdMicErrBadArg;
    }
    if (dev_num < 1U || dev_num > SWRM_MAX_DEVICES) {
        return EldenWcdMicErrBadArg;
    }
    if (!elden_wcd9395_reg_is_readonly_whitelisted(reg_addr)) {
        return EldenWcdMicErrForbiddenReg;
    }

    uint8_t id = *rcmd_id;
    id = (id < SWRM_MAX_CMD_ID) ? (uint8_t)(id + 1U) : 0U;
    *rcmd_id = id;

    uint32_t packed = elden_swrm_pack_cmd(1U /* len=1 byte */, dev_num, id, reg_addr);

    if (!swr2_wait_wr_fifo_avail(io, wr_fifo_depth)) {
        return EldenWcdMicErrFifo;
    }

    delay_us(io, 100U);
    wr32(io, EldenWcdMicSpaceSwr2, SWRM_V2_0_CMD_FIFO_RD_CMD, packed);
    delay_us(io, 250U);

    if (!swr2_wait_rd_fifo_avail(io)) {
        return EldenWcdMicErrFifo;
    }

    for (uint32_t attempt = 0U; attempt < SWRM_MAX_FIFO_RD_RETRY; ++attempt) {
        uint32_t cmd_data = rd32(io, EldenWcdMicSpaceSwr2, SWRM_V2_0_CMD_FIFO_RD_FIFO_ADDR);
        if (cmd_data == 0xFFFFFFFFU) {
            return EldenWcdMicErrBusFault;
        }
        uint8_t got_id = (uint8_t)((cmd_data >> SWRM_RD_FIFO_CMD_ID_SHIFT) & SWRM_RD_FIFO_CMD_ID_MASK);
        if (got_id == id) {
            *out_val = (uint8_t)(cmd_data & 0xFFU);
            return EldenWcdMicOk;
        }

        if (out_retries != NULL) {
            (*out_retries)++;
        }
        if (attempt + 1U < SWRM_MAX_FIFO_RD_RETRY) {
            delay_us(io, 500U);
            wr32(io, EldenWcdMicSpaceSwr2, SWRM_CMD_FIFO_CMD, SWRM_CMD_FIFO_FLUSH);
            if (out_flushes != NULL) {
                (*out_flushes)++;
            }
            wr32(io, EldenWcdMicSpaceSwr2, SWRM_V2_0_CMD_FIFO_RD_CMD, packed);
            if (!swr2_wait_rd_fifo_avail(io)) {
                return EldenWcdMicErrFifo;
            }
        }
    }

    return EldenWcdMicErrFifo;
}

static void scan_swr2_slaves(const EldenWcdMicIo *io, EldenSwr2Snapshot *swr) {
    swr->attached_count = 0U;
    swr->rx_rejected_count = 0U;
    swr->other_slave_count = 0U;
    swr->tx_found = false;
    swr->tx_dev_num = 0U;
    swr->tx_slave_status = SDW_SLAVE_UNATTACHED;
    zero_bytes(&swr->tx_id, sizeof(swr->tx_id));

    swr->mcp_slv_status = rd32(io, EldenWcdMicSpaceSwr2, SWRM_MCP_SLV_STATUS);
    if (swr->mcp_slv_status == 0xFFFFFFFFU) {
        return;
    }

    for (uint8_t dev = 1U; dev <= SWRM_MAX_DEVICES; ++dev) {
        uint32_t shift = (uint32_t)dev * SWRM_MCP_SLV_STATUS_SZ;
        uint8_t st = (uint8_t)((swr->mcp_slv_status >> shift) & SWRM_MCP_SLV_STATUS_MASK);
        if (st != SDW_SLAVE_ATTACHED && st != SDW_SLAVE_ALERT) {
            continue;
        }

        uint32_t id1 = rd32(io, EldenWcdMicSpaceSwr2, SWRM_ENUMERATOR_SLAVE_DEV_ID_1(dev));
        uint32_t id2 = rd32(io, EldenWcdMicSpaceSwr2, SWRM_ENUMERATOR_SLAVE_DEV_ID_2(dev));
        if ((id1 == 0U && id2 == 0U) || id1 == 0xFFFFFFFFU || id2 == 0xFFFFFFFFU) {
            continue;
        }

        swr->attached_count++;
        EldenSdwSlaveId sid;
        elden_sdw_decode_dev_id(id1, id2, &sid);

        if (elden_sdw_is_wcd9395_rx(&sid)) {
            /* Hard safety boundary: never address WCD9395 RX (unique_id=4) */
            swr->rx_rejected_count++;
            continue;
        }
        if (elden_sdw_is_wcd9395_tx(&sid) && !swr->tx_found) {
            swr->tx_found = true;
            swr->tx_dev_num = dev;
            swr->tx_slave_status = st;
            swr->tx_id = sid;
        } else {
            swr->other_slave_count++;
        }
    }
}

static int probe_wcd9395_ids(const EldenWcdMicIo *io,
                             const EldenSwr2Snapshot *swr,
                             EldenWcdMicProbeReport *report) {
    static const uint16_t kChipIdRegs[4] = {
        WCD939X_DIGITAL_CHIP_ID0,
        WCD939X_DIGITAL_CHIP_ID1,
        WCD939X_DIGITAL_CHIP_ID2,
        WCD939X_DIGITAL_CHIP_ID3,
    };

    uint8_t rcmd_id = 0U;
    EldenWcd9395IdSnapshot *wcd = &report->wcd;

    for (uint32_t i = 0U; i < 4U; ++i) {
        int rc = elden_wcd_mic_swr2_read_reg(io, swr->wr_fifo_depth, swr->tx_dev_num,
                                             kChipIdRegs[i], &rcmd_id, &wcd->chip_id[i],
                                             &report->fifo_retries, &report->fifo_flushes);
        if (rc != EldenWcdMicOk) {
            return rc;
        }
        report->fifo_reads++;
    }

    int rc = elden_wcd_mic_swr2_read_reg(io, swr->wr_fifo_depth, swr->tx_dev_num,
                                         WCD939X_EAR_STATUS_REG_1, &rcmd_id, &wcd->ear_status_1,
                                         &report->fifo_retries, &report->fifo_flushes);
    if (rc != EldenWcdMicOk) {
        return rc;
    }
    report->fifo_reads++;

    rc = elden_wcd_mic_swr2_read_reg(io, swr->wr_fifo_depth, swr->tx_dev_num,
                                     WCD939X_DIGITAL_EFUSE_REG_0, &rcmd_id, &wcd->efuse_reg_0,
                                     &report->fifo_retries, &report->fifo_flushes);
    if (rc != EldenWcdMicOk) {
        return rc;
    }
    report->fifo_reads++;

    rc = elden_wcd_mic_swr2_read_reg(io, swr->wr_fifo_depth, swr->tx_dev_num,
                                     WCD939X_BIAS_VBG_FINE_ADJ, &rcmd_id, &wcd->bias_vbg_adj,
                                     &report->fifo_retries, &report->fifo_flushes);
    if (rc != EldenWcdMicOk) {
        return rc;
    }
    report->fifo_reads++;

    /* Decode version per Armada patch 0087 (only valid after TX enumeration). */
    if (wcd->chip_id[1] != CHIPID_WCD939X_VER_MAJOR_1) {
        wcd->version = EldenWcdVersion2_0;
    } else if ((wcd->ear_status_1 & CHIPID_WCD939X_VER_MINOR_1) != 0U) {
        wcd->version = EldenWcdVersion1_1;
    } else {
        wcd->version = EldenWcdVersion1_0;
    }

    wcd->efuse_blown = (wcd->efuse_reg_0 & WCD939X_EFUSE_BLOWN_MASK) != 0U;
    wcd->variant = (uint8_t)((wcd->efuse_reg_0 >> WCD939X_EFUSE_VARIANT_SHIFT) &
                             WCD939X_EFUSE_VARIANT_MASK);

    /* Trim state per Armada patch 0089: v1.0 has no marker; v1.1+/v2.0 expect 0xA5. */
    wcd->trimmed = (wcd->version >= EldenWcdVersion1_1) &&
                   (wcd->bias_vbg_adj == WCD939X_BIAS_VBG_TRIMMED_MARKER);
    wcd->valid = true;
    return EldenWcdMicOk;
}

int elden_wcd_mic_run_probe(const EldenWcdMicIo *io,
                            const EldenWcdMicProbeConfig *cfg,
                            EldenWcdMicProbeReport *report) {
    if (report == NULL) {
        return EldenWcdMicErrBadArg;
    }
    zero_bytes(report, sizeof(*report));

    if (io == NULL || cfg == NULL) {
        report->status = EldenWcdMicErrBadArg;
        return report->status;
    }
    report->level = cfg->level;

    /* Level 0: strictly dormant — zero MMIO reads/writes, zero PRM votes. */
    if (cfg->level == EldenWcdMicLevelOff) {
        report->status = EldenWcdMicOk;
        return EldenWcdMicOk;
    }
    if (io->read32 == NULL) {
        report->status = EldenWcdMicErrBadArg;
        return report->status;
    }

    /* Step 1: Audit Main TLMM GPIO 101 (safe without LPASS clocks). */
    int rc = audit_tlmm_reset_pin(io, &report->reset_pin);
    if (rc != EldenWcdMicOk) {
        report->status = rc;
        return rc;
    }

    if (cfg->allow_reset_pulse) {
        rc = pulse_tlmm_reset_pin(io, &report->reset_pin);
        if (rc != EldenWcdMicOk) {
            report->status = rc;
            return rc;
        }
        report->reset_pulse_performed = true;
    }

    /* Level 1 finishes here: zero LPASS MMIO access. */
    if (cfg->level == EldenWcdMicLevelTlmmOnly) {
        report->status = EldenWcdMicOk;
        return EldenWcdMicOk;
    }
    if (cfg->level != EldenWcdMicLevelFullProbe) {
        report->status = EldenWcdMicErrBadArg;
        return report->status;
    }

    /* Step 2: Hard PRM vote gate before touching ANY LPASS MMIO block. */
    if (io->acquire_lpass_clocks == NULL || io->release_lpass_clocks == NULL) {
        report->status = EldenWcdMicErrNoVotes;
        return report->status;
    }
    if (io->acquire_lpass_clocks(io->context) != 0) {
        report->status = EldenWcdMicErrNoVotes;
        return report->status;
    }
    report->lpass_votes_acquired = true;
    EldenSwr2Snapshot *swr = &report->swr2;

    /* Step 3: Snapshot lpass_txmacro and lpass_tlmm (tx_swr_active pins). */
    rc = snapshot_tx_macro_and_lpi(io, &report->tx_macro);
    if (rc != EldenWcdMicOk) {
        goto out_release;
    }

    /* Step 4: Inspect swr2 (qcom,soundwire-v2.1.0) controller identity & state. */
    swr->hw_version = rd32(io, EldenWcdMicSpaceSwr2, SWRM_COMP_HW_VERSION);
    if (swr->hw_version == 0xFFFFFFFFU) {
        rc = EldenWcdMicErrBusFault;
        goto out_release;
    }
    if (swr->hw_version < SWRM_VERSION_2_0_0) {
        rc = EldenWcdMicErrUnsupported;
        goto out_release;
    }

    swr->master_id = rd32(io, EldenWcdMicSpaceSwr2, SWRM_COMP_MASTER_ID);
    if (swr->master_id != SWRM_MASTER_ID_TX) {
        rc = EldenWcdMicErrUnsupported;
        goto out_release;
    }

    swr->comp_params = rd32(io, EldenWcdMicSpaceSwr2, SWRM_COMP_PARAMS);
    swr->dout_ports = (uint8_t)(swr->comp_params & SWRM_COMP_PARAMS_DOUT_MASK);
    swr->din_ports = (uint8_t)((swr->comp_params >> SWRM_COMP_PARAMS_DIN_SHIFT) &
                               SWRM_COMP_PARAMS_DIN_MASK);
    if (swr->hw_version >= SWRM_VERSION_3_1_0) {
        swr->wr_fifo_depth = (uint8_t)((swr->comp_params >> SWRM_COMP_PARAMS_WR_FIFO_SHIFT) &
                                       SWRM_V3_COMP_PARAMS_WR_FIFO_MASK);
        swr->rd_fifo_depth = (uint8_t)((swr->comp_params >> SWRM_V3_COMP_PARAMS_RD_FIFO_SHIFT) &
                                       SWRM_V3_COMP_PARAMS_RD_FIFO_MASK);
    } else {
        swr->wr_fifo_depth = (uint8_t)((swr->comp_params >> SWRM_COMP_PARAMS_WR_FIFO_SHIFT) &
                                       SWRM_COMP_PARAMS_WR_FIFO_MASK);
        swr->rd_fifo_depth = (uint8_t)((swr->comp_params >> SWRM_COMP_PARAMS_RD_FIFO_SHIFT) &
                                       SWRM_COMP_PARAMS_RD_FIFO_MASK);
    }

    swr->link_status = rd32(io, EldenWcdMicSpaceSwr2, SWRM_V2_0_LINK_STATUS);
    swr->frame_gen_enabled = (swr->link_status != 0xFFFFFFFFU) &&
                             ((swr->link_status & SWRM_FRM_GEN_ENABLED) != 0U);
    swr->enum_status = rd32(io, EldenWcdMicSpaceSwr2, SWRM_ENUMERATOR_STATUS);
    swr->intr_status = rd32(io, EldenWcdMicSpaceSwr2, SWRM_V2_0_INTERRUPT_STATUS);
    swr->valid = true;

    if (!swr->frame_gen_enabled && cfg->allow_bus_init) {
        rc = swr2_bringup_polled(io, swr);
        if (rc != EldenWcdMicOk) {
            goto out_release;
        }
    }
    if (!swr->frame_gen_enabled) {
        rc = EldenWcdMicErrLinkDown;
        goto out_release;
    }

    /* Step 5: Scan enumerated slaves; handle bounded AUTO_ENUM_FAILED if allowed. */
    for (;;) {
        scan_swr2_slaves(io, swr);
        if (swr->tx_found) {
            break;
        }
        swr->intr_status = rd32(io, EldenWcdMicSpaceSwr2, SWRM_V2_0_INTERRUPT_STATUS);
        if (cfg->allow_bus_init &&
            (swr->intr_status & SWRM_INTERRUPT_STATUS_AUTO_ENUM_FAILED) != 0U &&
            swr2_try_restart_enum(io, swr)) {
            continue;
        }
        rc = EldenWcdMicErrNoSlave;
        goto out_release;
    }

    /* Step 6: Whitelisted read-only WCD9395 TX Chip ID / version / variant / trim probe. */
    rc = probe_wcd9395_ids(io, swr, report);

out_release:
    io->release_lpass_clocks(io->context);
    report->lpass_votes_released = true;
    report->status = rc;
    return rc;
}
