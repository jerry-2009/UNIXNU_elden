/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Host ASan/UBSan unit test suite for Elden WCD9395 Microphone Phase 1 Probe.
 * Verifies:
 *   1. Boot-arg parsing and Level 0 dormant mode (zero MMIO, zero PRM).
 *   2. Level 1 TLMM 101 passive audit (released, held-in-reset, foreign eGPIO, bus fault).
 *   3. Level 2 ADSP q6prm vote gate refusal (zero LPASS reads if votes not acquired).
 *   4. Level 2 happy path (swr2 v2.1.0 + WCD9395 v2.0 trimmed + 0 WCD writes + 0 RX touches).
 *   5. WCD9395 version/variant/trim matrix (v1.0, v1.1 trimmed/untrimmed, v2.0 trimmed/untrimmed, WCD9390).
 *   6. SoundWire 48-bit DevID decoding and strict RX (unique_id=4) / foreign slave rejection.
 *   7. Command FIFO cmd_id mismatch retry + flush recovery, retry exhaustion, underflow/overflow,
 *      and strict whitelist rejection (HPH/EAR/MICBIAS/speaker regs forbidden).
 *   8. Optional polled swr2 bring-up and Armada 0091 AUTO_ENUM_FAILED bounded restart (max 5).
 *   9. Optional TLMM 101 reset pulse timing & foreign eGPIO protection.
 *  10. Unclocked/unsupported controller rejection with guaranteed PRM vote release.
 */
#include "Wcd9395MicProbe.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static unsigned g_checks = 0U;
#define CHECK(expr) do { ++g_checks; if (!(expr)) { \
    fprintf(stderr, "FAIL at %s:%d: %s\n", __FILE__, __LINE__, #expr); \
    assert(expr); \
} } while (0)

typedef struct {
    /* Main TLMM GPIO 101 */
    uint32_t tlmm_ctl;
    uint32_t tlmm_io;

    /* LPASS TX Macro */
    uint32_t txmacro_mclk;
    uint32_t txmacro_fs_cnt;
    uint32_t txmacro_swr_ctl;
    uint32_t txmacro_top_cfg0;
    uint32_t txmacro_top_swr_ctrl;

    /* LPASS LPI TLMM pins 0, 1, 2, 14 */
    uint32_t lpi_ctl[16];
    uint32_t lpi_io[16];

    /* SWR2 controller state */
    uint32_t swr_hw_ver;
    uint32_t swr_comp_params;
    uint32_t swr_master_id;
    uint32_t swr_link_status;
    uint32_t swr_mcp_slv_status;
    uint32_t swr_mcp_cfg;
    uint32_t swr_enum_cfg;
    uint32_t swr_enum_status;
    uint32_t swr_intr_status;
    uint32_t swr_intr_cpu_en;
    uint32_t swr_comp_cfg;
    uint32_t swr_fifo_status;
    uint32_t swr_dev_id1[SWRM_MAX_DEVICES + 1U];
    uint32_t swr_dev_id2[SWRM_MAX_DEVICES + 1U];

    /* WCD9395 TX mock registers */
    uint8_t  wcd_chip_id[4];
    uint8_t  wcd_ear_status_1;
    uint8_t  wcd_efuse_reg_0;
    uint8_t  wcd_bias_vbg_adj;

    /* FIFO simulation knobs */
    uint32_t pending_rd_fifo;
    bool     rd_fifo_valid;
    unsigned corrupt_cmd_id_count;
    bool     force_rd_underflow;
    bool     force_wr_full;
    bool     bringup_enables_link;
    unsigned auto_enum_recover_after; /* 0 = never recover, N = recover on Nth restart */
    unsigned enum_restart_seen;
    uint8_t  recovered_tx_slot;

    /* PRM vote simulation */
    bool     prm_fail_acquire;
    bool     prm_held;
    unsigned prm_acquire_calls;
    unsigned prm_release_calls;

    /* Telemetry counters */
    unsigned tlmm_reads;
    unsigned tlmm_writes;
    unsigned lpass_reads;
    unsigned lpass_writes;
    unsigned swr_wr_cmd_writes; /* Must ALWAYS remain 0 in Phase 1! */
    unsigned swr_rd_cmd_writes;
    unsigned swr_flushes;
    uint64_t total_delay_us;
} MockHw;

static void encode_sdw_dev_id(uint8_t ver, uint8_t uid, uint16_t mfg,
                              uint16_t part, uint8_t cls,
                              uint32_t *out_id1, uint32_t *out_id2) {
    uint64_t addr = (((uint64_t)(ver & 0xFU)) << 44)
                  | (((uint64_t)(uid & 0xFU)) << 40)
                  | (((uint64_t)mfg) << 24)
                  | (((uint64_t)part) << 8)
                  | ((uint64_t)cls);

    uint32_t b1_0 = (uint32_t)((addr >> 40) & 0xFFU);
    uint32_t b1_1 = (uint32_t)((addr >> 32) & 0xFFU);
    uint32_t b1_2 = (uint32_t)((addr >> 24) & 0xFFU);
    uint32_t b1_3 = (uint32_t)((addr >> 16) & 0xFFU);
    uint32_t b2_0 = (uint32_t)((addr >> 8) & 0xFFU);
    uint32_t b2_1 = (uint32_t)(addr & 0xFFU);

    *out_id1 = b1_0 | (b1_1 << 8) | (b1_2 << 16) | (b1_3 << 24);
    *out_id2 = b2_0 | (b2_1 << 8);
}

static uint8_t mock_wcd_read_byte(const MockHw *hw, uint16_t reg) {
    switch (reg) {
    case WCD939X_DIGITAL_CHIP_ID0:    return hw->wcd_chip_id[0];
    case WCD939X_DIGITAL_CHIP_ID1:    return hw->wcd_chip_id[1];
    case WCD939X_DIGITAL_CHIP_ID2:    return hw->wcd_chip_id[2];
    case WCD939X_DIGITAL_CHIP_ID3:    return hw->wcd_chip_id[3];
    case WCD939X_EAR_STATUS_REG_1:    return hw->wcd_ear_status_1;
    case WCD939X_DIGITAL_EFUSE_REG_0: return hw->wcd_efuse_reg_0;
    case WCD939X_BIAS_VBG_FINE_ADJ:   return hw->wcd_bias_vbg_adj;
    default:
        CHECK(false && "Mock WCD read of non-whitelisted register!");
        return 0xFFU;
    }
}

static uint32_t mock_read32(void *ctx, EldenWcdMicSpace space, uint32_t off) {
    MockHw *hw = (MockHw *)ctx;
    if (space == EldenWcdMicSpaceTlmm) {
        uint32_t base = ELDEN_MIC_WCD_RESET_GPIO * ELDEN_MIC_TLMM_STRIDE;
        CHECK(off == base + ELDEN_TLMM_REG_CTL || off == base + ELDEN_TLMM_REG_IO);
        hw->tlmm_reads++;
        return (off == base + ELDEN_TLMM_REG_CTL) ? hw->tlmm_ctl : hw->tlmm_io;
    }

    /* Hard iron law: LPASS MMIO MUST NEVER be accessed without PRM votes held! */
    CHECK(hw->prm_held);
    hw->lpass_reads++;

    if (space == EldenWcdMicSpaceTxMacro) {
        switch (off) {
        case ELDEN_TXMACRO_MCLK_CTL:     return hw->txmacro_mclk;
        case ELDEN_TXMACRO_FS_CNT_CTL:   return hw->txmacro_fs_cnt;
        case ELDEN_TXMACRO_SWR_CTL:      return hw->txmacro_swr_ctl;
        case ELDEN_TXMACRO_TOP_CFG0:     return hw->txmacro_top_cfg0;
        case ELDEN_TXMACRO_TOP_SWR_CTRL: return hw->txmacro_top_swr_ctrl;
        default: CHECK(false && "Unexpected TxMacro read offset"); return 0U;
        }
    }

    if (space == EldenWcdMicSpaceLpassTlmm) {
        uint32_t pin = off / ELDEN_MIC_LPASS_TLMM_STRIDE;
        uint32_t reg = off % ELDEN_MIC_LPASS_TLMM_STRIDE;
        CHECK(pin < 16U && (reg == ELDEN_TLMM_REG_CTL || reg == ELDEN_TLMM_REG_IO));
        return (reg == ELDEN_TLMM_REG_CTL) ? hw->lpi_ctl[pin] : hw->lpi_io[pin];
    }

    if (space == EldenWcdMicSpaceSwr2) {
        if (off >= SWRM_ENUMERATOR_SLAVE_DEV_ID_1(1U) &&
            off <= SWRM_ENUMERATOR_SLAVE_DEV_ID_2(SWRM_MAX_DEVICES)) {
            uint32_t m = (off - 0x0530U) / 8U;
            CHECK(m >= 1U && m <= SWRM_MAX_DEVICES);
            return ((off & 4U) == 0U) ? hw->swr_dev_id1[m] : hw->swr_dev_id2[m];
        }
        switch (off) {
        case SWRM_COMP_HW_VERSION:       return hw->swr_hw_ver;
        case SWRM_COMP_PARAMS:           return hw->swr_comp_params;
        case SWRM_COMP_MASTER_ID:        return hw->swr_master_id;
        case SWRM_V2_0_LINK_STATUS:      return hw->swr_link_status;
        case SWRM_MCP_SLV_STATUS:        return hw->swr_mcp_slv_status;
        case SWRM_MCP_CFG_ADDR:          return hw->swr_mcp_cfg;
        case SWRM_ENUMERATOR_STATUS:     return hw->swr_enum_status;
        case SWRM_V2_0_INTERRUPT_STATUS: return hw->swr_intr_status;
        case SWRM_V2_0_CMD_FIFO_STATUS: {
            uint32_t wr_cnt = hw->force_wr_full ? 16U : 0U;
            uint32_t rd_cnt = (!hw->force_rd_underflow && hw->rd_fifo_valid) ? 1U : 0U;
            return (wr_cnt << SWRM_WR_CMD_FIFO_CNT_SHIFT) | (rd_cnt << SWRM_RD_CMD_FIFO_CNT_SHIFT);
        }
        case SWRM_V2_0_CMD_FIFO_RD_FIFO_ADDR: {
            CHECK(hw->rd_fifo_valid);
            hw->rd_fifo_valid = false;
            return hw->pending_rd_fifo;
        }
        default:
            CHECK(false && "Unexpected SWR2 read offset");
            return 0U;
        }
    }

    CHECK(false && "Unknown MMIO space");
    return 0xFFFFFFFFU;
}

static void mock_write32(void *ctx, EldenWcdMicSpace space, uint32_t off, uint32_t val) {
    MockHw *hw = (MockHw *)ctx;
    if (space == EldenWcdMicSpaceTlmm) {
        uint32_t base = ELDEN_MIC_WCD_RESET_GPIO * ELDEN_MIC_TLMM_STRIDE;
        CHECK(off == base + ELDEN_TLMM_REG_CTL || off == base + ELDEN_TLMM_REG_IO);
        hw->tlmm_writes++;
        if (off == base + ELDEN_TLMM_REG_CTL) {
            hw->tlmm_ctl = val;
        } else {
            hw->tlmm_io = val | ((val & ELDEN_TLMM_IO_OUT) ? ELDEN_TLMM_IO_IN : 0U);
        }
        return;
    }

    CHECK(hw->prm_held);
    hw->lpass_writes++;
    CHECK(space == EldenWcdMicSpaceSwr2);

    if (off == SWRM_V2_0_CMD_FIFO_WR_CMD) {
        hw->swr_wr_cmd_writes++;
        CHECK(false && "Phase 1 MUST NEVER write WCD9395 codec registers!");
        return;
    }

    switch (off) {
    case SWRM_V2_0_CMD_FIFO_RD_CMD: {
        hw->swr_rd_cmd_writes++;
        uint16_t reg = (uint16_t)(val & 0xFFFFU);
        uint8_t cmd_id = (uint8_t)((val >> 16) & 0xFU);
        uint8_t dev_num = (uint8_t)((val >> 20) & 0xFU);
        uint8_t len = (uint8_t)((val >> 24) & 0xFFU);
        CHECK(len == 1U);
        CHECK(dev_num >= 1U && dev_num <= SWRM_MAX_DEVICES);
        uint8_t byte_val = mock_wcd_read_byte(hw, reg);
        uint8_t reply_id = cmd_id;
        if (hw->corrupt_cmd_id_count > 0U) {
            hw->corrupt_cmd_id_count--;
            reply_id = (uint8_t)((cmd_id + 1U) & 0xFU);
        }
        hw->pending_rd_fifo = ((uint32_t)byte_val) | (((uint32_t)reply_id) << SWRM_RD_FIFO_CMD_ID_SHIFT);
        hw->rd_fifo_valid = true;
        break;
    }
    case SWRM_CMD_FIFO_CMD:
        CHECK(val == SWRM_CMD_FIFO_FLUSH);
        hw->swr_flushes++;
        hw->rd_fifo_valid = false;
        break;
    case SWRM_ENUMERATOR_CFG_ADDR: {
        uint32_t prev = hw->swr_enum_cfg;
        hw->swr_enum_cfg = val;
        if (val == 0U) {
            hw->swr_enum_status = 0U;
        } else if (val == 1U && prev == 0U && hw->swr_link_status != 0U) {
            hw->enum_restart_seen++;
            if (hw->auto_enum_recover_after > 0U &&
                hw->enum_restart_seen >= hw->auto_enum_recover_after) {
                uint8_t slot = hw->recovered_tx_slot ? hw->recovered_tx_slot : 2U;
                hw->swr_intr_status &= ~SWRM_INTERRUPT_STATUS_AUTO_ENUM_FAILED;
                hw->swr_mcp_slv_status = SDW_SLAVE_ATTACHED << (slot * 2U);
                encode_sdw_dev_id(2U, WCD939X_SDW_TX_UNIQUE_ID, WCD939X_SDW_MFG_ID,
                                  WCD939X_SDW_PART_ID, WCD939X_SDW_CLASS_ID,
                                  &hw->swr_dev_id1[slot], &hw->swr_dev_id2[slot]);
            } else {
                hw->swr_intr_status |= SWRM_INTERRUPT_STATUS_AUTO_ENUM_FAILED;
            }
        }
        break;
    }
    case SWRM_MCP_CFG_ADDR:
        hw->swr_mcp_cfg = val;
        break;
    case SWRM_LINK_MANAGER_EE:
        CHECK(val == SWRM_EE_CPU);
        break;
    case SWRM_V2_0_CLK_CTRL:
        CHECK(val == SWRM_V2_0_CLK_CTRL_CLK_START);
        break;
    case SWRM_CMD_FIFO_CFG_ADDR:
        break;
    case SWRM_V2_0_INTERRUPT_CPU_EN:
        hw->swr_intr_cpu_en = val;
        CHECK(val == 0U); /* Polled mode must keep CPU IRQ masked */
        break;
    case SWRM_V2_0_INTERRUPT_CLEAR:
        hw->swr_intr_status &= ~val;
        break;
    case SWRM_COMP_CFG_ADDR:
        hw->swr_comp_cfg = val;
        if (hw->bringup_enables_link && (val & SWRM_COMP_CFG_ENABLE_MSK) != 0U) {
            hw->swr_link_status |= SWRM_FRM_GEN_ENABLED;
            if (hw->swr_mcp_slv_status == 0U && hw->auto_enum_recover_after > 0U) {
                hw->swr_intr_status |= SWRM_INTERRUPT_STATUS_AUTO_ENUM_FAILED;
            }
        }
        break;
    default:
        CHECK(false && "Unexpected SWR2 write offset");
        break;
    }
}

static void mock_delay_us(void *ctx, uint32_t us) {
    ((MockHw *)ctx)->total_delay_us += us;
}

static int mock_prm_acquire(void *ctx) {
    MockHw *hw = (MockHw *)ctx;
    hw->prm_acquire_calls++;
    CHECK(!hw->prm_held);
    if (hw->prm_fail_acquire) {
        return -1;
    }
    hw->prm_held = true;
    return 0;
}

static void mock_prm_release(void *ctx) {
    MockHw *hw = (MockHw *)ctx;
    hw->prm_release_calls++;
    CHECK(hw->prm_held);
    hw->prm_held = false;
}

static void init_nominal_hw(MockHw *hw) {
    memset(hw, 0, sizeof(*hw));
    /* TLMM GPIO 101: func=0 (gpio), pull=0 (none), drive=7 (16mA), OE=1, IO=high (released) */
    hw->tlmm_ctl = (7U << ELDEN_TLMM_CTL_DRIVE_SHIFT) | ELDEN_TLMM_CTL_OE;
    hw->tlmm_io = ELDEN_TLMM_IO_IN | ELDEN_TLMM_IO_OUT;

    /* LPASS TX macro & LPI pins */
    hw->txmacro_mclk = ELDEN_TXMACRO_MCLK_EN;
    hw->txmacro_fs_cnt = ELDEN_TXMACRO_FS_CNT_EN;
    hw->txmacro_swr_ctl = ELDEN_TXMACRO_SWR_CLK_EN;
    hw->lpi_ctl[0] = (1U << 2);
    hw->lpi_ctl[1] = (1U << 2) | 2U;
    hw->lpi_ctl[2] = (1U << 2) | 2U;
    hw->lpi_ctl[14] = (1U << 2) | 2U;

    /* SWR2 v2.1.0 TX controller: 0 DOUT, 4 DIN, WR depth 16, RD depth 16 */
    hw->swr_hw_ver = SWRM_VERSION_2_1_0;
    hw->swr_master_id = SWRM_MASTER_ID_TX;
    hw->swr_comp_params = (0U)
                        | (4U << SWRM_COMP_PARAMS_DIN_SHIFT)
                        | (16U << SWRM_COMP_PARAMS_WR_FIFO_SHIFT)
                        | (16U << SWRM_COMP_PARAMS_RD_FIFO_SHIFT);
    hw->swr_link_status = SWRM_FRM_GEN_ENABLED;

    /* Enumerated WCD9395 TX at dev_num=1 (unique_id=3) */
    hw->swr_mcp_slv_status = SDW_SLAVE_ATTACHED << (1U * 2U);
    encode_sdw_dev_id(2U, WCD939X_SDW_TX_UNIQUE_ID, WCD939X_SDW_MFG_ID,
                      WCD939X_SDW_PART_ID, WCD939X_SDW_CLASS_ID,
                      &hw->swr_dev_id1[1], &hw->swr_dev_id2[1]);

    /* WCD9395 v2.0 trimmed power-on state */
    hw->wcd_chip_id[0] = 0x05U;
    hw->wcd_chip_id[1] = 0x01U; /* != 0 -> v2.0 */
    hw->wcd_chip_id[2] = 0x02U;
    hw->wcd_chip_id[3] = 0x03U;
    hw->wcd_ear_status_1 = 0x00U;
    hw->wcd_efuse_reg_0 = (WCD939X_VARIANT_WCD9395 << WCD939X_EFUSE_VARIANT_SHIFT) | WCD939X_EFUSE_BLOWN_MASK;
    hw->wcd_bias_vbg_adj = WCD939X_BIAS_VBG_TRIMMED_MARKER; /* 0xA5 */
}

static EldenWcdMicIo make_io(MockHw *hw) {
    EldenWcdMicIo io = {
        hw,
        mock_read32,
        mock_write32,
        mock_delay_us,
        mock_prm_acquire,
        mock_prm_release,
    };
    return io;
}

static void test_boot_args_and_dormant(void) {
    EldenWcdMicProbeLevel lvl = EldenWcdMicLevelFullProbe;
    CHECK(elden_wcd_mic_parse_probe_arg("0", &lvl) && lvl == EldenWcdMicLevelOff);
    CHECK(elden_wcd_mic_parse_probe_arg("1", &lvl) && lvl == EldenWcdMicLevelTlmmOnly);
    CHECK(elden_wcd_mic_parse_probe_arg("2", &lvl) && lvl == EldenWcdMicLevelFullProbe);
    CHECK(!elden_wcd_mic_parse_probe_arg("", &lvl));
    CHECK(!elden_wcd_mic_parse_probe_arg("3", &lvl));
    CHECK(!elden_wcd_mic_parse_probe_arg("-1", &lvl));
    CHECK(!elden_wcd_mic_parse_probe_arg("10", &lvl));
    CHECK(!elden_wcd_mic_parse_probe_arg(NULL, &lvl));
    CHECK(!elden_wcd_mic_parse_probe_arg("1", NULL));

    MockHw hw;
    init_nominal_hw(&hw);
    EldenWcdMicIo io = make_io(&hw);
    EldenWcdMicProbeConfig cfg = { EldenWcdMicLevelOff, false, false };
    EldenWcdMicProbeReport rep;

    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicOk);
    CHECK(hw.tlmm_reads == 0U && hw.tlmm_writes == 0U);
    CHECK(hw.lpass_reads == 0U && hw.lpass_writes == 0U);
    CHECK(hw.prm_acquire_calls == 0U && hw.prm_release_calls == 0U);
    CHECK(!rep.reset_pin.valid && !rep.swr2.valid && !rep.wcd.valid);
}

static void test_level1_tlmm_audit(void) {
    MockHw hw;
    init_nominal_hw(&hw);
    EldenWcdMicIo io = make_io(&hw);
    EldenWcdMicProbeConfig cfg = { EldenWcdMicLevelTlmmOnly, false, false };
    EldenWcdMicProbeReport rep;

    /* Normal released state */
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicOk);
    CHECK(rep.reset_pin.valid);
    CHECK(rep.reset_pin.func == 0U && rep.reset_pin.pull == 0U && rep.reset_pin.drive_ma == 16U);
    CHECK(rep.reset_pin.oe && rep.reset_pin.out_high && !rep.reset_pin.in_reset);
    CHECK(!rep.reset_pin.foreign_egpio);
    CHECK(hw.tlmm_reads == 2U && hw.tlmm_writes == 0U);
    CHECK(hw.lpass_reads == 0U && hw.prm_acquire_calls == 0U);

    /* Held in active-low reset */
    hw.tlmm_io = 0U;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicOk);
    CHECK(rep.reset_pin.valid && rep.reset_pin.in_reset);

    /* Foreign eGPIO detection */
    hw.tlmm_ctl |= ELDEN_TLMM_CTL_EGPIO_PRESENT;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicOk);
    CHECK(rep.reset_pin.foreign_egpio);

    /* Bus fault 0xFFFFFFFF */
    hw.tlmm_ctl = 0xFFFFFFFFU;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicErrBusFault);
    CHECK(!rep.reset_pin.valid);
}

static void test_level2_prm_gate_refusal(void) {
    MockHw hw;
    init_nominal_hw(&hw);
    hw.prm_fail_acquire = true;
    EldenWcdMicIo io = make_io(&hw);
    EldenWcdMicProbeConfig cfg = { EldenWcdMicLevelFullProbe, false, false };
    EldenWcdMicProbeReport rep;

    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicErrNoVotes);
    CHECK(rep.reset_pin.valid);
    CHECK(hw.prm_acquire_calls == 1U && hw.prm_release_calls == 0U);
    CHECK(hw.lpass_reads == 0U && hw.lpass_writes == 0U);

    /* Also verify NULL PRM callback is hard-refused */
    io.acquire_lpass_clocks = NULL;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicErrNoVotes);
    CHECK(hw.lpass_reads == 0U);
}

static void test_level2_happy_path(void) {
    MockHw hw;
    init_nominal_hw(&hw);
    EldenWcdMicIo io = make_io(&hw);
    EldenWcdMicProbeConfig cfg = { EldenWcdMicLevelFullProbe, false, false };
    EldenWcdMicProbeReport rep;

    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicOk);
    CHECK(rep.lpass_votes_acquired && rep.lpass_votes_released && !hw.prm_held);
    CHECK(rep.tx_macro.valid && rep.tx_macro.mclk_ctl == ELDEN_TXMACRO_MCLK_EN);
    CHECK(rep.swr2.valid && rep.swr2.hw_version == SWRM_VERSION_2_1_0);
    CHECK(rep.swr2.master_id == SWRM_MASTER_ID_TX);
    CHECK(rep.swr2.din_ports == 4U && rep.swr2.dout_ports == 0U);
    CHECK(rep.swr2.wr_fifo_depth == 16U && rep.swr2.rd_fifo_depth == 16U);
    CHECK(rep.swr2.frame_gen_enabled && !rep.swr2.bus_init_performed);
    CHECK(rep.swr2.tx_found && rep.swr2.tx_dev_num == 1U);
    CHECK(rep.swr2.tx_id.mfg_id == WCD939X_SDW_MFG_ID);
    CHECK(rep.swr2.tx_id.part_id == WCD939X_SDW_PART_ID);
    CHECK(rep.swr2.tx_id.unique_id == WCD939X_SDW_TX_UNIQUE_ID);
    CHECK(rep.swr2.rx_rejected_count == 0U);

    CHECK(rep.wcd.valid);
    CHECK(rep.wcd.chip_id[0] == 0x05U && rep.wcd.chip_id[1] == 0x01U);
    CHECK(rep.wcd.version == EldenWcdVersion2_0);
    CHECK(strcmp(elden_wcd_version_name(rep.wcd.version), "WCD939X_2_0") == 0);
    CHECK(rep.wcd.variant == WCD939X_VARIANT_WCD9395);
    CHECK(strcmp(elden_wcd_variant_name(rep.wcd.variant), "WCD9395") == 0);
    CHECK(rep.wcd.efuse_blown && rep.wcd.trimmed);
    CHECK(rep.fifo_reads == 7U && rep.fifo_retries == 0U && rep.fifo_flushes == 0U);
    CHECK(hw.swr_wr_cmd_writes == 0U && hw.tlmm_writes == 0U);
}

static void test_version_variant_trim_matrix(void) {
    MockHw hw;
    EldenWcdMicProbeConfig cfg = { EldenWcdMicLevelFullProbe, false, false };
    EldenWcdMicProbeReport rep;

    /* v1.0: ID1=0x00, EAR_STATUS_1=0x00 -> v1.0, trimmed=false even if 0xA5 (patch 0089) */
    init_nominal_hw(&hw);
    hw.wcd_chip_id[1] = 0x00U;
    hw.wcd_ear_status_1 = 0x00U;
    hw.wcd_bias_vbg_adj = WCD939X_BIAS_VBG_TRIMMED_MARKER;
    EldenWcdMicIo io = make_io(&hw);
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicOk);
    CHECK(rep.wcd.version == EldenWcdVersion1_0 && !rep.wcd.trimmed);

    /* v1.1 trimmed */
    init_nominal_hw(&hw);
    hw.wcd_chip_id[1] = 0x00U;
    hw.wcd_ear_status_1 = 0x01U;
    hw.wcd_bias_vbg_adj = WCD939X_BIAS_VBG_TRIMMED_MARKER;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicOk);
    CHECK(rep.wcd.version == EldenWcdVersion1_1 && rep.wcd.trimmed);

    /* v1.1 untrimmed (0x55) */
    init_nominal_hw(&hw);
    hw.wcd_chip_id[1] = 0x00U;
    hw.wcd_ear_status_1 = 0x02U;
    hw.wcd_bias_vbg_adj = WCD939X_BIAS_VBG_UNTRIMMED_MARKER;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicOk);
    CHECK(rep.wcd.version == EldenWcdVersion1_1 && !rep.wcd.trimmed);

    /* v2.0 untrimmed + WCD9390 variant */
    init_nominal_hw(&hw);
    hw.wcd_chip_id[1] = 0x02U;
    hw.wcd_bias_vbg_adj = WCD939X_BIAS_VBG_UNTRIMMED_MARKER;
    hw.wcd_efuse_reg_0 = (WCD939X_VARIANT_WCD9390 << WCD939X_EFUSE_VARIANT_SHIFT);
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicOk);
    CHECK(rep.wcd.version == EldenWcdVersion2_0 && !rep.wcd.trimmed);
    CHECK(rep.wcd.variant == WCD939X_VARIANT_WCD9390 && !rep.wcd.efuse_blown);
    CHECK(strcmp(elden_wcd_variant_name(rep.wcd.variant), "WCD9390") == 0);
}

static void test_rx_rejection_and_multislave_scan(void) {
    MockHw hw;
    init_nominal_hw(&hw);
    /* Slot 1 = WCD9395 RX (unique_id=4, FORBIDDEN!), Slot 2 = foreign amp, Slot 5 = WCD9395 TX (ALERT) */
    hw.swr_mcp_slv_status = (SDW_SLAVE_ATTACHED << (1U * 2U))
                          | (SDW_SLAVE_ATTACHED << (2U * 2U))
                          | (SDW_SLAVE_ALERT    << (5U * 2U));
    encode_sdw_dev_id(2U, WCD939X_SDW_RX_UNIQUE_ID, WCD939X_SDW_MFG_ID,
                      WCD939X_SDW_PART_ID, WCD939X_SDW_CLASS_ID,
                      &hw.swr_dev_id1[1], &hw.swr_dev_id2[1]);
    encode_sdw_dev_id(2U, 0x1U, 0x0123U, 0x9999U, 0x00U,
                      &hw.swr_dev_id1[2], &hw.swr_dev_id2[2]);
    encode_sdw_dev_id(2U, WCD939X_SDW_TX_UNIQUE_ID, WCD939X_SDW_MFG_ID,
                      WCD939X_SDW_PART_ID, WCD939X_SDW_CLASS_ID,
                      &hw.swr_dev_id1[5], &hw.swr_dev_id2[5]);

    EldenWcdMicIo io = make_io(&hw);
    EldenWcdMicProbeConfig cfg = { EldenWcdMicLevelFullProbe, false, false };
    EldenWcdMicProbeReport rep;

    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicOk);
    CHECK(rep.swr2.attached_count == 3U);
    CHECK(rep.swr2.rx_rejected_count == 1U);
    CHECK(rep.swr2.other_slave_count == 1U);
    CHECK(rep.swr2.tx_found && rep.swr2.tx_dev_num == 5U && rep.swr2.tx_slave_status == SDW_SLAVE_ALERT);

    /* RX-only bus must return NoSlave and perform 0 FIFO reads */
    hw.swr_mcp_slv_status = SDW_SLAVE_ATTACHED << (1U * 2U);
    hw.swr_rd_cmd_writes = 0U;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicErrNoSlave);
    CHECK(rep.swr2.rx_rejected_count == 1U && !rep.swr2.tx_found);
    CHECK(hw.swr_rd_cmd_writes == 0U && rep.lpass_votes_released);
}

static void test_fifo_retry_flush_and_whitelist(void) {
    MockHw hw;
    init_nominal_hw(&hw);
    EldenWcdMicIo io = make_io(&hw);
    EldenWcdMicProbeConfig cfg = { EldenWcdMicLevelFullProbe, false, false };
    EldenWcdMicProbeReport rep;

    /* Recoverable cmd_id mismatch (2 mismatches -> 2 flushes -> 3rd attempt succeeds) */
    hw.corrupt_cmd_id_count = 2U;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicOk);
    CHECK(rep.fifo_retries == 2U && rep.fifo_flushes == 2U && hw.swr_flushes == 2U);

    /* Unrecoverable cmd_id mismatch (3 mismatches -> fails with EldenWcdMicErrFifo) */
    init_nominal_hw(&hw);
    hw.corrupt_cmd_id_count = 5U;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicErrFifo);
    CHECK(rep.lpass_votes_released && !hw.prm_held);

    /* RD FIFO underflow */
    init_nominal_hw(&hw);
    hw.force_rd_underflow = true;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicErrFifo);
    CHECK(rep.lpass_votes_released);

    /* WR FIFO full */
    init_nominal_hw(&hw);
    hw.force_wr_full = true;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicErrFifo);
    CHECK(rep.lpass_votes_released);

    /* Strict whitelist enforcement: reject HPH, MICB1, EAR, arbitrary regs */
    uint8_t rcmd = 0U, out = 0U;
    hw.prm_held = true;
    CHECK(elden_wcd_mic_swr2_read_reg(&io, 16U, 1U, 0x3022U /* MICB1 */, &rcmd, &out, NULL, NULL) == EldenWcdMicErrForbiddenReg);
    CHECK(elden_wcd_mic_swr2_read_reg(&io, 16U, 1U, 0x3004U /* ANA_HPH */, &rcmd, &out, NULL, NULL) == EldenWcdMicErrForbiddenReg);
    CHECK(elden_wcd_mic_swr2_read_reg(&io, 16U, 1U, 0x3005U /* ANA_EAR */, &rcmd, &out, NULL, NULL) == EldenWcdMicErrForbiddenReg);
    CHECK(elden_wcd_mic_swr2_read_reg(&io, 16U, 0U, WCD939X_DIGITAL_CHIP_ID0, &rcmd, &out, NULL, NULL) == EldenWcdMicErrBadArg);
    CHECK(elden_wcd_mic_swr2_read_reg(&io, 16U, 12U, WCD939X_DIGITAL_CHIP_ID0, &rcmd, &out, NULL, NULL) == EldenWcdMicErrBadArg);
    hw.prm_held = false;
}

static void test_bus_init_and_auto_enum_restart(void) {
    MockHw hw;
    init_nominal_hw(&hw);
    hw.swr_link_status = 0U; /* Link initially down */
    EldenWcdMicIo io = make_io(&hw);
    EldenWcdMicProbeReport rep;

    /* With allow_bus_init=false: returns LinkDown without writing SWR2 */
    EldenWcdMicProbeConfig passive = { EldenWcdMicLevelFullProbe, false, false };
    CHECK(elden_wcd_mic_run_probe(&io, &passive, &rep) == EldenWcdMicErrLinkDown);
    CHECK(hw.lpass_writes == 0U && rep.lpass_votes_released);

    /* With allow_bus_init=true + AUTO_ENUM_FAILED recovering on 2nd restart */
    init_nominal_hw(&hw);
    hw.swr_link_status = 0U;
    hw.bringup_enables_link = true;
    hw.swr_mcp_slv_status = 0U;
    hw.swr_intr_status = SWRM_INTERRUPT_STATUS_AUTO_ENUM_FAILED;
    hw.auto_enum_recover_after = 2U;
    hw.recovered_tx_slot = 3U;

    EldenWcdMicProbeConfig active = { EldenWcdMicLevelFullProbe, true, false };
    CHECK(elden_wcd_mic_run_probe(&io, &active, &rep) == EldenWcdMicOk);
    CHECK(rep.swr2.bus_init_performed && rep.swr2.frame_gen_enabled);
    CHECK(rep.swr2.enum_restarts == 2U);
    CHECK(rep.swr2.tx_found && rep.swr2.tx_dev_num == 3U && rep.wcd.valid);
    CHECK(hw.swr_wr_cmd_writes == 0U && rep.lpass_votes_released);

    /* Persistent AUTO_ENUM_FAILED stops strictly at SWRM_ENUM_MAX_RESTARTS (5) */
    init_nominal_hw(&hw);
    hw.swr_mcp_slv_status = 0U;
    hw.swr_intr_status = SWRM_INTERRUPT_STATUS_AUTO_ENUM_FAILED;
    hw.auto_enum_recover_after = 0U;
    CHECK(elden_wcd_mic_run_probe(&io, &active, &rep) == EldenWcdMicErrNoSlave);
    CHECK(rep.swr2.enum_restarts == SWRM_ENUM_MAX_RESTARTS);
    CHECK(rep.lpass_votes_released);
}

static void test_tlmm_reset_pulse_and_guards(void) {
    MockHw hw;
    init_nominal_hw(&hw);
    EldenWcdMicIo io = make_io(&hw);
    EldenWcdMicProbeReport rep;

    /* allow_reset_pulse=true pulses GPIO 101 (>= 50 us total) and leaves released */
    EldenWcdMicProbeConfig cfg = { EldenWcdMicLevelTlmmOnly, false, true };
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicOk);
    CHECK(rep.reset_pulse_performed && !rep.reset_pin.in_reset);
    CHECK(hw.tlmm_writes == 3U && hw.total_delay_us >= 50U);

    /* Foreign eGPIO pin refuses reset pulse with 0 TLMM writes */
    init_nominal_hw(&hw);
    hw.tlmm_ctl |= ELDEN_TLMM_CTL_EGPIO_PRESENT;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicErrForeignPin);
    CHECK(!rep.reset_pulse_performed && hw.tlmm_writes == 0U);
}

static void test_unsupported_and_fault_paths(void) {
    MockHw hw;
    EldenWcdMicIo io = make_io(&hw);
    EldenWcdMicProbeConfig cfg = { EldenWcdMicLevelFullProbe, false, false };
    EldenWcdMicProbeReport rep;

    /* Older v1.3 controller rejected */
    init_nominal_hw(&hw);
    hw.swr_hw_ver = 0x01030000U;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicErrUnsupported);
    CHECK(rep.lpass_votes_released);

    /* Wrong master ID (RX=2 instead of TX=3) rejected */
    init_nominal_hw(&hw);
    hw.swr_master_id = SWRM_MASTER_ID_RX;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicErrUnsupported);
    CHECK(rep.lpass_votes_released);

    /* Unclocked / dead SWR2 (0xFFFFFFFF) rejected */
    init_nominal_hw(&hw);
    hw.swr_hw_ver = 0xFFFFFFFFU;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicErrBusFault);
    CHECK(rep.lpass_votes_released);

    /* Dead TX macro (0xFFFFFFFF) rejected */
    init_nominal_hw(&hw);
    hw.txmacro_mclk = 0xFFFFFFFFU;
    hw.txmacro_swr_ctl = 0xFFFFFFFFU;
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, &rep) == EldenWcdMicErrBusFault);
    CHECK(rep.lpass_votes_released);

    /* NULL args */
    CHECK(elden_wcd_mic_run_probe(NULL, &cfg, &rep) == EldenWcdMicErrBadArg);
    CHECK(elden_wcd_mic_run_probe(&io, NULL, &rep) == EldenWcdMicErrBadArg);
    CHECK(elden_wcd_mic_run_probe(&io, &cfg, NULL) == EldenWcdMicErrBadArg);
}

int main(void) {
    test_boot_args_and_dormant();
    test_level1_tlmm_audit();
    test_level2_prm_gate_refusal();
    test_level2_happy_path();
    test_version_variant_trim_matrix();
    test_rx_rejection_and_multislave_scan();
    test_fifo_retry_flush_and_whitelist();
    test_bus_init_and_auto_enum_restart();
    test_tlmm_reset_pulse_and_guards();
    test_unsupported_and_fault_paths();

    printf("WCD9395 Mic Phase 1 Probe host tests: %u checks passed (0 failures, 0 WCD writes)\n",
           g_checks);
    return 0;
}
