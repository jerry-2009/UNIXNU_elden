/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (SM8750 / iPadOS 17 21H461) Clean-Room Apple ID / Activation / locationd
 * Kernel Compatibility Injection, AMFI Syscall 90 Policy, and VFS FENCRYPTED Strip.
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 * Reference: brunostjohn/ios-on-switch-lmao commit 9f681c335 (21H461 ABI).
 *
 * Security & DMCA boundaries:
 *   - Zero global AMFI weakening: ONLY processes tagged ELDEN_P_LCOMPAT via the
 *     exact 7-daemon vnode path whitelist receive AMFI syscall 90 flags (0x43).
 *   - 3rd-party app code images are unconditionally skipped.
 *   - Explicit boot-arg kill-switches: elden-no-location-fix, elden-no-appleid-fix.
 */
#ifndef ELDEN_COMPAT_INJECT_H
#define ELDEN_COMPAT_INJECT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Dedicated p_lflag bit (must be _Static_assert verified against XNU p_lflag mask on integration). */
#define ELDEN_P_LCOMPAT                   0x02000000U

/* Target userspace clean-room compatibility libraries (installed in static Trust Cache category 0). */
#define ELDEN_COMPAT_LOCATION_LIBRARY     "/usr/lib/libEldenLocation.dylib"
#define ELDEN_COMPAT_ACTIVATION_LIBRARY   "/usr/lib/libEldenActivation.dylib"
#define ELDEN_COMPAT_APPLEID_LIBRARY      "/usr/lib/libEldenAppleID.dylib"
#define ELDEN_COMPAT_PRETRANSLATED_PREFIX "/private/var/Elden/pretranslated"

/* Exact iPadOS 17 (21H461 / xnu-10063.141.1) AMFI dyld policy syscall contract. */
#define ELDEN_AMFI_DYLD_CALL_21H461       90
#define ELDEN_AMFI_DYLD_FLAGS_21H461      ((UINT64_C(1) << 0) | (UINT64_C(1) << 1) | (UINT64_C(1) << 6)) /* 0x43 */

/* XNU VFS open mode bit for DataProtect encrypted open (sys/fcntl.h FENCRYPTED = 0x20000000). */
#define ELDEN_VFS_FENCRYPTED_MASK         0x20000000U

/* Returns true iff path is a valid AppStore.app container executable (rejects '.' / '..'). */
bool elden_compat_is_appstore_container(const char *path);

/*
 * Resolve which clean-room dylib (if any) should be injected at execve for `path`.
 * Returns NULL if:
 *   - is_third_party_app == true,
 *   - path is not in the exact 7-daemon + AppStore whitelist, or
 *   - the corresponding boot-arg kill-switch is set.
 */
const char *elden_compat_library_for_path(const char *path,
                                          bool is_third_party_app,
                                          bool location_disabled,
                                          bool appleid_disabled);

/*
 * Apply 21H461 AMFI syscall 90 dyld flags (0x43) ONLY when:
 *   - result == 0,
 *   - (p_lflag & ELDEN_P_LCOMPAT) != 0,
 *   - policy == "AMFI", and
 *   - call == 90.
 * Returns true if *inout_flags was modified, false otherwise.
 */
bool elden_compat_apply_amfi_dyld_flags(uint32_t p_lflag,
                                        const char *policy,
                                        int call,
                                        int orig_result,
                                        uint64_t *inout_flags);

/*
 * Strip FENCRYPTED from open() fmode ONLY on the Data mount (prevents ENOTSUP
 * in securityd/akd/accountsd open_dprotected_np on emulated MNT_CPROTECT volumes).
 */
uint32_t elden_vfs_strip_fencrypted_open_mode(bool is_data_mount, uint32_t fmode);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_COMPAT_INJECT_H */
