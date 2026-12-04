/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) WCD9395 Microphone Phase 1 Read-Only Probe API.
 *
 * Strict safety invariants:
 *   - Default dormant (elden-mic-probe=0): zero MMIO, zero PRM votes.
 *   - Level 1 (elden-mic-probe=1): TLMM GPIO 101 passive audit only; zero LPASS MMIO.
 *   - Level 2 (elden-mic-probe=2): Requires ADSP q6prm LPASS votes before touching
 *     lpass_txmacro / lpass_tlmm / swr2; reads ONLY the 7 whitelisted WCD9395 TX
 *     diagnostic/ID registers.
 *   - Zero speaker / AW88461 / Secondary MI2S / WCD9395 RX (swr1 / unique_id=4) access.
 *   - Pure scalar C99/C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_WCD9395_MIC_PROBE_H
#define ELDEN_WCD9395_MIC_PROBE_H

#include "Wcd9395MicHw.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    EldenWcdMicSpaceTlmm      = 0, /* Main TLMM (0x0f100000), offset = pin*0x1000 + {0,4} */
    EldenWcdMicSpaceTxMacro   = 1, /* LPASS TX macro (0x06ae0000) */
    EldenWcdMicSpaceSwr2      = 2, /* SoundWire TX master swr2 (0x07630000) */
    EldenWcdMicSpaceLpassTlmm = 3, /* LPASS LPI TLMM (0x07760000) */
} EldenWcdMicSpace;

typedef enum {
    EldenWcdMicLevelOff       = 0, /* Dormant: zero MMIO, zero PRM */
    EldenWcdMicLevelTlmmOnly  = 1, /* Passive TLMM 101 audit only */
    EldenWcdMicLevelFullProbe = 2, /* PRM-voted LPASS + swr2 + WCD9395 TX ID probe */
} EldenWcdMicProbeLevel;

enum {
    EldenWcdMicOk              = 0,
    EldenWcdMicErrBadArg       = -22,  /* EINVAL */
    EldenWcdMicErrNoVotes      = -19,  /* ENODEV: ADSP q6prm LPASS votes unavailable */
    EldenWcdMicErrBusFault     = -5,   /* EIO: 0xFFFFFFFF or bus fault */
    EldenWcdMicErrUnsupported  = -95,  /* EOPNOTSUPP: wrong SWRM version or master ID */
    EldenWcdMicErrLinkDown     = -11,  /* EAGAIN: swr2 frame generator not enabled */
    EldenWcdMicErrNoSlave      = -2,   /* ENOENT: WCD9395 TX (unique_id=3) not enumerated */
    EldenWcdMicErrFifo         = -110, /* ETIMEDOUT: Command FIFO underflow/mismatch */
    EldenWcdMicErrForeignPin   = -16,  /* EBUSY: TLMM 101 owned by LPI eGPIO */
    EldenWcdMicErrForbiddenReg = -1,   /* EPERM: non-whitelisted WCD register rejected */
};

typedef struct {
    void *context;
    uint32_t (*read32)(void *context, EldenWcdMicSpace space, uint32_t offset);
    void (*write32)(void *context, EldenWcdMicSpace space, uint32_t offset, uint32_t value);
    void (*delay_us)(void *context, uint32_t us);
    /*
     * Optional ADSP q6prm clock/power vote callbacks for Level 2.
     * acquire_lpass_clocks MUST hold LPASS_HW_MACRO_VOTE + LPASS_HW_DCODEC_VOTE
     * + LPASS_CLK_ID_TX_CORE_MCLK and return 0 on success. If NULL or non-zero,
     * Level 2 refuses all LPASS MMIO reads to prevent bus stall / SError.
     */
    int (*acquire_lpass_clocks)(void *context);
    void (*release_lpass_clocks)(void *context);
} EldenWcdMicIo;

typedef struct {
    EldenWcdMicProbeLevel level;
    /*
     * Default false: strictly passive read-only probe.
     * When true (Level 2 only), allows minimal swr2 v2.0+ link bring-up and
     * bounded AUTO_ENUM_FAILED restarts (max 5) if frame gen is off.
     */
    bool allow_bus_init;
    /*
     * Default false: never drive TLMM GPIO 101.
     * When true, allows a single 20 us active-low reset pulse on TLMM 101
     * (only if pin is not foreign eGPIO).
     */
    bool allow_reset_pulse;
} EldenWcdMicProbeConfig;

typedef struct {
    uint32_t ctl;
    uint32_t io;
    uint8_t  func;
    uint8_t  pull;
    uint8_t  drive_ma;
    bool     oe;
    bool     pad_high;
    bool     out_high;
    bool     in_reset;      /* active-low: reset asserted when low */
    bool     foreign_egpio;
    bool     valid;
} EldenTlmmPinSnapshot;

typedef struct {
    uint32_t mclk_ctl;
    uint32_t fs_cnt_ctl;
    uint32_t swr_ctl;
    uint32_t top_cfg0;
    uint32_t top_swr_ctrl;
    uint32_t lpi_pins_ctl[4]; /* gpio0, gpio1, gpio2, gpio14 */
    uint32_t lpi_pins_io[4];
    bool     valid;
} EldenTxMacroSnapshot;

typedef struct {
    uint32_t hw_version;
    uint32_t comp_params;
    uint32_t master_id;
    uint32_t link_status;
    uint32_t mcp_slv_status;
    uint32_t enum_status;
    uint32_t intr_status;
    uint8_t  din_ports;
    uint8_t  dout_ports;
    uint8_t  wr_fifo_depth;
    uint8_t  rd_fifo_depth;
    bool     frame_gen_enabled;
    bool     bus_init_performed;
    uint8_t  enum_restarts;
    uint8_t  attached_count;
    uint8_t  rx_rejected_count;
    uint8_t  other_slave_count;
    bool     tx_found;
    uint8_t  tx_dev_num;       /* 1..11 when tx_found == true */
    uint8_t  tx_slave_status;  /* SDW_SLAVE_ATTACHED or SDW_SLAVE_ALERT */
    EldenSdwSlaveId tx_id;
    bool     valid;
} EldenSwr2Snapshot;

typedef struct {
    uint8_t             chip_id[4];     /* 0x3401..0x3404 */
    uint8_t             ear_status_1;   /* 0x30ef */
    uint8_t             efuse_reg_0;    /* 0x34b0 */
    uint8_t             bias_vbg_adj;   /* 0x3029 */
    uint8_t             variant;        /* (efuse_reg_0 >> 1) & 0xF (0x5 = WCD9395) */
    bool                efuse_blown;
    EldenWcd939xVersion version;
    bool                trimmed;        /* true when version >= 1.1 && bias_vbg_adj == 0xa5 */
    bool                valid;
} EldenWcd9395IdSnapshot;

typedef struct {
    EldenWcdMicProbeLevel  level;
    int                    status;
    bool                   lpass_votes_acquired;
    bool                   lpass_votes_released;
    bool                   reset_pulse_performed;
    uint32_t               fifo_reads;
    uint32_t               fifo_retries;
    uint32_t               fifo_flushes;
    EldenTlmmPinSnapshot   reset_pin;
    EldenTxMacroSnapshot   tx_macro;
    EldenSwr2Snapshot      swr2;
    EldenWcd9395IdSnapshot wcd;
} EldenWcdMicProbeReport;

/* Parse boot-arg string value for "elden-mic-probe" ("0", "1", or "2"). */
bool elden_wcd_mic_parse_probe_arg(const char *text, EldenWcdMicProbeLevel *out_level);

/* Strictly whitelisted single-byte SoundWire Command FIFO read on swr2. */
int elden_wcd_mic_swr2_read_reg(const EldenWcdMicIo *io,
                                uint8_t wr_fifo_depth,
                                uint8_t dev_num,
                                uint16_t reg_addr,
                                uint8_t *rcmd_id,
                                uint8_t *out_val,
                                uint32_t *out_retries,
                                uint32_t *out_flushes);

/* Execute Phase 1 read-only probe according to cfg. Always fills *report. */
int elden_wcd_mic_run_probe(const EldenWcdMicIo *io,
                            const EldenWcdMicProbeConfig *cfg,
                            EldenWcdMicProbeReport *report);

/* Human-readable static string helpers (no allocation, pure scalar). */
const char *elden_wcd_version_name(EldenWcd939xVersion ver);
const char *elden_wcd_variant_name(uint8_t variant);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_WCD9395_MIC_PROBE_H */
