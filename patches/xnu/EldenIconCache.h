/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-8: Y700 Elden (21H461) Cold-Boot Icon Cache Version Stamp Invalidator.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 * Reference: brunostjohn/ios-on-switch-lmao kernel/switch/boot/icon_cache.c.
 *
 * On 21H461 (SWITCH_ICON_CACHE_SALTED=0), unlinks
 * /private/var/containers/Shared/SystemGroup/.../com.apple.IconsCache/__cache_info__
 * ONLY when GPU driver version stamp changes, avoiding stale icons without slowing
 * normal cold boots.
 */
#ifndef ELDEN_ICON_CACHE_H
#define ELDEN_ICON_CACHE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_ICON_CACHE_INFO_NAME  "__cache_info__"
#define ELDEN_ICON_CACHE_STAMP_MAX  64U

typedef struct {
    void *ctx;
    int (*read_stamp)(void *ctx, char *buf, size_t cap, size_t *out_len);
    int (*write_stamp)(void *ctx, const char *buf, size_t len);
    int (*unlink_cache_info)(void *ctx);
} EldenIconCacheIo;

/*
 * Compares persisted GPU driver stamp with `current_gpu_stamp`.
 * If unchanged: does nothing (*invalidated=false), 0 cold-boot penalty.
 * If missing or changed: unlinks __cache_info__ and persists `current_gpu_stamp` (*invalidated=true).
 */
int elden_icon_cache_sync_gpu_version(const EldenIconCacheIo *io,
                                      const char *current_gpu_stamp,
                                      bool *invalidated);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_ICON_CACHE_H */
