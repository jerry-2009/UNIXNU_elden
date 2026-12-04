/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) WCD9395 Microphone Phase 1 Hardware Definitions.
 *
 * Pure scalar C definitions (zero FP/SIMD, zero speaker/RX MMIO addresses).
 * Sources:
 *   - sm8750-lenovo-elden.dts (L486-560, L2089-2117)
 *   - sm8750.dtsi (L2487-2648, L4093-4106)
 *   - tb322fc-linux-kernel drivers/soundwire/qcom.c, include/linux/soundwire/sdw.h
 *   - tb322fc-linux-kernel sound/soc/codecs/wcd939x.h, wcd939x.c, lpass-tx-macro.c
 *   - PianoAudio/AudioHw.h, AudioPins.h & ShengAudioReach.h
 */
#ifndef ELDEN_WCD9395_MIC_HW_H
#define ELDEN_WCD9395_MIC_HW_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ---- Physical MMIO bases (SM8750; RX swr1/wsamacro/MI2S intentionally omitted) ---- */
#define ELDEN_MIC_TLMM_PA             0x0f100000ULL
#define ELDEN_MIC_TLMM_SIZE           0x00102000U
#define ELDEN_MIC_TLMM_STRIDE         0x00001000U
#define ELDEN_MIC_WCD_RESET_GPIO      101U /* active-low, drive-strength 16 mA, bias-disable */

#define ELDEN_MIC_LPASS_TXMACRO_PA    0x06ae0000ULL
#define ELDEN_MIC_LPASS_TXMACRO_SIZE  0x00001000U

#define ELDEN_MIC_SWR2_PA             0x07630000ULL
#define ELDEN_MIC_SWR2_SIZE           0x00010000U
#define ELDEN_MIC_SWR2_CORE_SPI_IRQ   761U
#define ELDEN_MIC_SWR2_WAKE_SPI_IRQ   785U

#define ELDEN_MIC_LPASS_TLMM_PA       0x07760000ULL
#define ELDEN_MIC_LPASS_TLMM_SIZE     0x00020000U
#define ELDEN_MIC_LPASS_TLMM_STRIDE   0x00001000U

/* LPASS LPI pins for tx_swr_active (sm8750.dtsi:2632-2648) */
#define ELDEN_MIC_LPI_PIN_SWR_TX_CLK   0U
#define ELDEN_MIC_LPI_PIN_SWR_TX_DAT0  1U
#define ELDEN_MIC_LPI_PIN_SWR_TX_DAT1  2U
#define ELDEN_MIC_LPI_PIN_SWR_TX_DAT2  14U

/* ADSP q6prm resource IDs required before ANY LPASS MMIO access */
#define ELDEN_MIC_PRM_HW_MACRO_VOTE    1U      /* LPASS_HW_MACRO_VOTE */
#define ELDEN_MIC_PRM_HW_DCODEC_VOTE   2U      /* LPASS_HW_DCODEC_VOTE */
#define ELDEN_MIC_PRM_CLK_TX_MCLK_ID   0x30cU  /* PRM clock ID (ShengAudioReach.h:87) */
#define ELDEN_MIC_SWR_DEFAULT_CLK_HZ   9600000U

/* ---- Main TLMM & LPI TLMM pin register layout ---- */
#define ELDEN_TLMM_REG_CTL            0x00U
#define ELDEN_TLMM_REG_IO             0x04U
#define ELDEN_TLMM_CTL_PULL_MASK      0x00000003U
#define ELDEN_TLMM_CTL_FUNC_SHIFT     2U
#define ELDEN_TLMM_CTL_FUNC_MASK      (0xFU << 2)
#define ELDEN_TLMM_CTL_DRIVE_SHIFT    6U
#define ELDEN_TLMM_CTL_DRIVE_MASK     (0x7U << 6)
#define ELDEN_TLMM_CTL_OE             (1U << 9)
#define ELDEN_TLMM_CTL_EGPIO_PRESENT  (1U << 11)
#define ELDEN_TLMM_CTL_EGPIO_ENABLE   (1U << 12)
#define ELDEN_TLMM_IO_IN              (1U << 0)
#define ELDEN_TLMM_IO_OUT             (1U << 1)

/* ---- LPASS TX Macro read-only snapshot registers (0x06ae0000) ---- */
#define ELDEN_TXMACRO_MCLK_CTL        0x0000U
#define ELDEN_TXMACRO_MCLK_EN         (1U << 0)
#define ELDEN_TXMACRO_FS_CNT_CTL      0x0004U
#define ELDEN_TXMACRO_FS_CNT_EN       (1U << 0)
#define ELDEN_TXMACRO_SWR_CTL         0x0008U
#define ELDEN_TXMACRO_SWR_CLK_EN      (1U << 0)
#define ELDEN_TXMACRO_SWR_RESET       (1U << 1)
#define ELDEN_TXMACRO_TOP_CFG0        0x0080U
#define ELDEN_TXMACRO_TOP_SWR_CTRL    0x0088U

/* ---- Qualcomm SoundWire Master v2.x registers (swr2 @ 0x07630000) ---- */
#define SWRM_COMP_HW_VERSION                0x0000U
#define SWRM_COMP_CFG_ADDR                  0x0004U
#define SWRM_COMP_CFG_ENABLE_MSK            (1U << 0)
#define SWRM_COMP_CFG_IRQ_LEVEL_OR_PULSE    (1U << 1)
#define SWRM_COMP_SW_RESET                  0x0008U
#define SWRM_COMP_STATUS                    0x0014U
#define SWRM_LINK_MANAGER_EE                0x0018U
#define SWRM_EE_CPU                         1U

#define SWRM_VERSION_2_0_0                  0x02000000U
#define SWRM_VERSION_2_1_0                  0x02010000U
#define SWRM_VERSION_3_1_0                  0x03010000U

#define SWRM_COMP_PARAMS                    0x0100U
#define SWRM_COMP_PARAMS_DOUT_MASK          0x0000001FU
#define SWRM_COMP_PARAMS_DIN_SHIFT          5U
#define SWRM_COMP_PARAMS_DIN_MASK           0x0000001FU
#define SWRM_COMP_PARAMS_WR_FIFO_SHIFT      10U
#define SWRM_COMP_PARAMS_WR_FIFO_MASK       0x0000001FU
#define SWRM_COMP_PARAMS_RD_FIFO_SHIFT      15U
#define SWRM_COMP_PARAMS_RD_FIFO_MASK       0x0000001FU
#define SWRM_V3_COMP_PARAMS_WR_FIFO_MASK    0x000000FFU
#define SWRM_V3_COMP_PARAMS_RD_FIFO_SHIFT   18U
#define SWRM_V3_COMP_PARAMS_RD_FIFO_MASK    0x0000003FU

#define SWRM_COMP_MASTER_ID                 0x0104U
#define SWRM_MASTER_ID_WSA                  1U
#define SWRM_MASTER_ID_RX                   2U
#define SWRM_MASTER_ID_TX                   3U

#define SWRM_CMD_FIFO_CMD                   0x0308U
#define SWRM_CMD_FIFO_FLUSH                 0x00000001U
#define SWRM_CMD_FIFO_CFG_ADDR              0x0314U
#define SWRM_CONTINUE_EXEC_ON_CMD_IGNORE    (1U << 31)
#define SWRM_RD_WR_CMD_RETRIES              0x7U

#define SWRM_ENUMERATOR_CFG_ADDR            0x0500U
#define SWRM_ENUMERATOR_STATUS              0x0504U
#define SWRM_ENUMERATOR_SLAVE_DEV_ID_1(m)   (0x0530U + 8U * (m))
#define SWRM_ENUMERATOR_SLAVE_DEV_ID_2(m)   (0x0534U + 8U * (m))

#define SWRM_MCP_FRAME_CTRL_BANK_ADDR(m)    (0x101CU + 0x40U * (m))
#define SWRM_MCP_CFG_ADDR                   0x1048U
#define SWRM_MCP_CFG_NO_PINGS_SHIFT         17U
#define SWRM_MCP_CFG_NO_PINGS_MASK          (0x1FU << 17)
#define SWRM_DEF_CMD_NO_PINGS               0x1FU
#define SWRM_MCP_STATUS                     0x104CU
#define SWRM_MCP_SLV_STATUS                 0x1090U
#define SWRM_MCP_SLV_STATUS_MASK            0x3U
#define SWRM_MCP_SLV_STATUS_SZ              2U

#define SWRM_V2_0_INTERRUPT_STATUS          0x5000U
#define SWRM_V2_0_INTERRUPT_CPU_EN          0x5004U
#define SWRM_V2_0_INTERRUPT_CLEAR           0x5008U
#define SWRM_INTERRUPT_STATUS_AUTO_ENUM_FAILED (1U << 11)

#define SWRM_V2_0_CMD_FIFO_WR_CMD           0x5020U
#define SWRM_V2_0_CMD_FIFO_RD_CMD           0x5024U
#define SWRM_V2_0_CMD_FIFO_RD_FIFO_ADDR     0x5040U
#define SWRM_RD_FIFO_CMD_ID_SHIFT           8U
#define SWRM_RD_FIFO_CMD_ID_MASK            0xFU
#define SWRM_V2_0_CMD_FIFO_STATUS           0x5050U
#define SWRM_WR_CMD_FIFO_CNT_SHIFT          8U
#define SWRM_WR_CMD_FIFO_CNT_MASK           0x1FU
#define SWRM_RD_CMD_FIFO_CNT_SHIFT          16U
#define SWRM_RD_CMD_FIFO_CNT_MASK           0x1FU
#define SWRM_V2_0_CLK_CTRL                  0x5060U
#define SWRM_V2_0_CLK_CTRL_CLK_START        (1U << 0)
#define SWRM_V2_0_LINK_STATUS               0x5064U
#define SWRM_FRM_GEN_ENABLED                (1U << 0)

#define SWRM_MAX_DEVICES                    11U
#define SWRM_MAX_CMD_ID                     14U
#define SWRM_MAX_FIFO_RD_RETRY              3U
#define SWRM_OVERFLOW_RETRY_COUNT           30U
#define SWRM_LINK_STATUS_RETRY_CNT          100U
#define SWRM_ENUM_IDLE_RETRIES              5U
#define SWRM_ENUM_MAX_RESTARTS              5U

/* MIPI SoundWire slave status values (2 bits per device in SWRM_MCP_SLV_STATUS) */
#define SDW_SLAVE_UNATTACHED                0U
#define SDW_SLAVE_ATTACHED                  1U
#define SDW_SLAVE_ALERT                     2U
#define SDW_SLAVE_RESERVED                  3U

/* Target WCD9395 TX MIPI SoundWire Device ID (sm8750-lenovo-elden.dts:2093-2095) */
#define WCD939X_SDW_MFG_ID                  0x0217U
#define WCD939X_SDW_PART_ID                 0x010EU
#define WCD939X_SDW_CLASS_ID                0x00U
#define WCD939X_SDW_TX_UNIQUE_ID            0x3U
#define WCD939X_SDW_RX_UNIQUE_ID            0x4U /* Forbidden in Phase 1 mic driver */

/* ---- WCD9395 Phase 1 strictly read-only whitelisted registers ---- */
#define WCD939X_BIAS_VBG_FINE_ADJ           0x3029U
#define WCD939X_BIAS_VBG_TRIMMED_MARKER     0xA5U
#define WCD939X_BIAS_VBG_UNTRIMMED_MARKER   0x55U

#define WCD939X_EAR_STATUS_REG_1            0x30EFU
#define WCD939X_DIGITAL_CHIP_ID0            0x3401U
#define WCD939X_DIGITAL_CHIP_ID1            0x3402U
#define WCD939X_DIGITAL_CHIP_ID2            0x3403U
#define WCD939X_DIGITAL_CHIP_ID3            0x3404U
#define WCD939X_DIGITAL_EFUSE_REG_0         0x34B0U
#define WCD939X_EFUSE_BLOWN_MASK            (1U << 0)
#define WCD939X_EFUSE_VARIANT_SHIFT         1U
#define WCD939X_EFUSE_VARIANT_MASK          0xFU

#define WCD939X_VARIANT_WCD9390             0x0U
#define WCD939X_VARIANT_WCD9395             0x5U

#define CHIPID_WCD939X_VER_MAJOR_1          0x00U
#define CHIPID_WCD939X_VER_MINOR_1          0x03U

typedef enum {
    EldenWcdVersionUnknown = 0,
    EldenWcdVersion1_0     = 1,
    EldenWcdVersion1_1     = 2,
    EldenWcdVersion2_0     = 3,
} EldenWcd939xVersion;

typedef struct {
    uint8_t  sdw_version;
    uint8_t  unique_id;
    uint16_t mfg_id;
    uint16_t part_id;
    uint8_t  class_id;
    uint64_t raw_addr;
} EldenSdwSlaveId;

static inline bool elden_wcd9395_reg_is_readonly_whitelisted(uint16_t reg) {
    switch (reg) {
    case WCD939X_BIAS_VBG_FINE_ADJ:
    case WCD939X_EAR_STATUS_REG_1:
    case WCD939X_DIGITAL_CHIP_ID0:
    case WCD939X_DIGITAL_CHIP_ID1:
    case WCD939X_DIGITAL_CHIP_ID2:
    case WCD939X_DIGITAL_CHIP_ID3:
    case WCD939X_DIGITAL_EFUSE_REG_0:
        return true;
    default:
        return false;
    }
}

/*
 * Decode 48-bit MIPI SoundWire Device ID from SWRM_ENUMERATOR_SLAVE_DEV_ID_1/2.
 * Matches drivers/soundwire/qcom.c (little-endian byte order on ARM64/x86_64)
 * and include/linux/soundwire/sdw.h bitfields.
 */
static inline void elden_sdw_decode_dev_id(uint32_t dev_id_1,
                                           uint32_t dev_id_2,
                                           EldenSdwSlaveId *out) {
    uint64_t b1_0 = (uint64_t)(dev_id_1 & 0xFFU);
    uint64_t b1_1 = (uint64_t)((dev_id_1 >> 8) & 0xFFU);
    uint64_t b1_2 = (uint64_t)((dev_id_1 >> 16) & 0xFFU);
    uint64_t b1_3 = (uint64_t)((dev_id_1 >> 24) & 0xFFU);
    uint64_t b2_0 = (uint64_t)(dev_id_2 & 0xFFU);
    uint64_t b2_1 = (uint64_t)((dev_id_2 >> 8) & 0xFFU);

    uint64_t addr = b2_1
                  | (b2_0 << 8)
                  | (b1_3 << 16)
                  | (b1_2 << 24)
                  | (b1_1 << 32)
                  | (b1_0 << 40);

    out->raw_addr    = addr;
    out->sdw_version = (uint8_t)((addr >> 44) & 0xFU);
    out->unique_id   = (uint8_t)((addr >> 40) & 0xFU);
    out->mfg_id      = (uint16_t)((addr >> 24) & 0xFFFFU);
    out->part_id     = (uint16_t)((addr >> 8) & 0xFFFFU);
    out->class_id    = (uint8_t)(addr & 0xFFU);
}

static inline bool elden_sdw_is_wcd9395_tx(const EldenSdwSlaveId *id) {
    return id->mfg_id == WCD939X_SDW_MFG_ID &&
           id->part_id == WCD939X_SDW_PART_ID &&
           id->class_id == WCD939X_SDW_CLASS_ID &&
           id->unique_id == WCD939X_SDW_TX_UNIQUE_ID;
}

static inline bool elden_sdw_is_wcd9395_rx(const EldenSdwSlaveId *id) {
    return id->mfg_id == WCD939X_SDW_MFG_ID &&
           id->part_id == WCD939X_SDW_PART_ID &&
           id->unique_id == WCD939X_SDW_RX_UNIQUE_ID;
}

static inline uint32_t elden_swrm_pack_cmd(uint8_t data_or_len,
                                           uint8_t dev_num,
                                           uint8_t cmd_id,
                                           uint16_t reg_addr) {
    return ((uint32_t)reg_addr)
         | (((uint32_t)(cmd_id & 0xFU)) << 16)
         | (((uint32_t)(dev_num & 0xFU)) << 20)
         | (((uint32_t)data_or_len) << 24);
}

static inline bool elden_tlmm_is_foreign_egpio(uint32_t ctl) {
    return ((ctl & ELDEN_TLMM_CTL_EGPIO_PRESENT) != 0U) &&
           ((ctl & ELDEN_TLMM_CTL_EGPIO_ENABLE) == 0U);
}

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_WCD9395_MIC_HW_H */
