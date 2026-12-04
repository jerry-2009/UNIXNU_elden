/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (SM8750 / 21H461) Clean-Room AppleKeyStore Selector Dispatch &
 * SM8750 Stable Hardware Device Key Derivation (DMCA-Compliant).
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 *
 * DMCA & Safety redlines:
 *   - NEVER fabricates, extracts, or answers Apple GID-class (< 2000) selectors.
 *   - Only UID-class (>= 2000) key requests are permitted.
 *   - Device key is deterministically derived via SHA-256 from SM8750 QFPROM /
 *     SoC Serial Number; refuses all-zero or missing serial (NEVER falls back to
 *     zeros or random, preventing securityd from wiping Keychain).
 */
#ifndef ELDEN_AKS_COMPAT_H
#define ELDEN_AKS_COMPAT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* IOReturn-compatible AKS return codes for 21H461 */
#define ELDEN_AKS_RET_SUCCESS        0x00000000U
#define ELDEN_AKS_RET_BAD_ARG        0xE00002C2U /* kIOReturnBadArgument */
#define ELDEN_AKS_RET_UNSUPPORTED    0xE00002C7U /* kIOReturnUnsupported */
#define ELDEN_AKS_RET_NOT_READY      0xE00002D8U /* kAksNotReady (sel 2, 43) */
#define ELDEN_AKS_RET_NOT_FOUND      0xE00002F0U /* kAksNotFound (sel 31, 57, 135, 139) */
#define ELDEN_AKS_RET_FORBIDDEN_GID  0xE00002C1U /* kIOReturnNotPrivileged: GID < 2000 refused */

/* 21H461 AppleKeyStoreUserClient selector IDs */
#define ELDEN_AKS_SEL_OPEN                  0U
#define ELDEN_AKS_SEL_LOCK_STATE            7U
#define ELDEN_AKS_SEL_LOCK_DEVICE           8U
#define ELDEN_AKS_SEL_WRAP_KEY              10U
#define ELDEN_AKS_SEL_UNWRAP_KEY            11U
#define ELDEN_AKS_SEL_GET_SYSTEM            14U
#define ELDEN_AKS_SEL_DEVICE_STATE          17U
#define ELDEN_AKS_SEL_GET_BAG_UUID          23U
#define ELDEN_AKS_SEL_GET_CONFIG            31U
#define ELDEN_AKS_SEL_LOCK_DEVICE_NOW       32U
#define ELDEN_AKS_SEL_EXT_DEVICE_STATE      35U
#define ELDEN_AKS_SEL_GENERATION            40U
#define ELDEN_AKS_SEL_ASSERT_PROMOTE        100U
#define ELDEN_AKS_SEL_NOTIFY_STATE_SET      102U
#define ELDEN_AKS_SEL_NOTIFY_STATE_IS_SET   103U
#define ELDEN_AKS_SEL_SE_SUPPORT_RECOVERY   107U
#define ELDEN_AKS_SEL_PREWARM               115U
#define ELDEN_AKS_SEL_MEMENTO_STATE         139U

/* NativeAES DMCA boundary: GID < 2000 forbidden, UID >= 2000 allowed */
#define ELDEN_AES_UID_SELECTOR_MIN          2000U
#define ELDEN_AKS_DEVICE_KEY_BYTES          32U
#define ELDEN_AKS_MIN_HW_SERIAL_BYTES       8U

typedef struct {
    bool     handled;
    uint32_t result;
} EldenAksDispatchResult;

/* Dispatch simple 21H461 AppleKeyStoreUserClient selectors. */
EldenAksDispatchResult elden_aks_dispatch_selector(uint32_t selector,
                                                   uint32_t scalar_in_count,
                                                   uint32_t *scalar_out_count,
                                                   uint64_t *scalar_out,
                                                   uint32_t *notify_state);

/* DMCA gate: returns true ONLY for UID-class selectors (>= 2000); rejects GID (< 2000). */
bool elden_aes_selector_is_uid_allowed(uint32_t key_selector);

/*
 * Deterministically derive 256-bit device key from SM8750 QFPROM / SoC hardware serial
 * using pure-scalar SHA-256 with domain separation ("ELDEN-SM8750-AKS-UID-KEY-V1").
 * Returns 0 on success; non-zero if serial is NULL, < 8 bytes, or all-zero.
 */
int elden_aks_derive_sm8750_device_key(const uint8_t *hw_serial,
                                       size_t hw_serial_len,
                                       uint8_t out_key[ELDEN_AKS_DEVICE_KEY_BYTES]);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_AKS_COMPAT_H */
