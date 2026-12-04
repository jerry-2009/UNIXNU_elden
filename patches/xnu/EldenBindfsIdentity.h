/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-13: Y700 Elden (21H461) bindfs Overlay Volume Identity Inheritance.
 * Reference: brunostjohn/ios-on-switch-lmao commit c2f4a1e1d.
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 * Prevents 21H461 lsd (_LSServerCleanEphemeralMobileContainersForFirstBoot) from
 * wiping overlay-mounted /Applications apps across reboots:
 *   - statfs/getfsstat64 reports the covered host volume's fsid/flags when BINDM_FORCE_ROOT
 *     is set; stat() preserves the union mount's own dev/ino;
 *   - BINDM_INHERIT_DEVVP prevents mp->mnt_devvp == NULLVP sandbox rejections.
 */
#ifndef ELDEN_BINDFS_IDENTITY_H
#define ELDEN_BINDFS_IDENTITY_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_BINDM_FORCE_ROOT     (1U << 0)
#define ELDEN_BINDM_INHERIT_DEVVP  (1U << 1)

typedef struct {
    uint64_t fsid;
    uint32_t mnt_flags;
    uintptr_t devvp;
    uint32_t stat_dev;
} EldenVfsVolumeInfo;

typedef struct {
    uint64_t reported_statfs_fsid;
    uint32_t reported_statfs_flags;
    uintptr_t effective_devvp;
    uint32_t reported_stat_dev;
} EldenBindfsResolvedIdentity;

static inline void elden_bindfs_resolve_identity(uint32_t bind_flags,
                                                 const EldenVfsVolumeInfo *union_vol,
                                                 const EldenVfsVolumeInfo *host_vol,
                                                 EldenBindfsResolvedIdentity *out) {
    /* stat() ALWAYS keeps union's own dev/ino to preserve vnode uniqueness */
    out->reported_stat_dev = union_vol->stat_dev;

    if ((bind_flags & ELDEN_BINDM_FORCE_ROOT) != 0U && host_vol != 0) {
        out->reported_statfs_fsid  = host_vol->fsid;
        out->reported_statfs_flags = host_vol->mnt_flags;
    } else {
        out->reported_statfs_fsid  = union_vol->fsid;
        out->reported_statfs_flags = union_vol->mnt_flags;
    }

    if ((bind_flags & ELDEN_BINDM_INHERIT_DEVVP) != 0U && union_vol->devvp == 0U && host_vol != 0) {
        out->effective_devvp = host_vol->devvp;
    } else {
        out->effective_devvp = union_vol->devvp;
    }
}

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_BINDFS_IDENTITY_H */
