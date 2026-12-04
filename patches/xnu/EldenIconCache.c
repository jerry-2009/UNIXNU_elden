/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenIconCache.h"

static size_t str_len_bounded(const char *s, size_t max_len) {
    size_t n = 0U;
    while (n < max_len && s[n] != '\0') {
        ++n;
    }
    return n;
}

static bool bytes_equal(const char *a, const char *b, size_t n) {
    for (size_t i = 0U; i < n; ++i) {
        if (a[i] != b[i]) {
            return false;
        }
    }
    return true;
}

int elden_icon_cache_sync_gpu_version(const EldenIconCacheIo *io,
                                      const char *current_gpu_stamp,
                                      bool *invalidated) {
    if (invalidated != NULL) {
        *invalidated = false;
    }
    if (io == NULL || io->read_stamp == NULL || io->write_stamp == NULL ||
        io->unlink_cache_info == NULL || current_gpu_stamp == NULL) {
        return -22;
    }

    size_t cur_len = str_len_bounded(current_gpu_stamp, ELDEN_ICON_CACHE_STAMP_MAX);
    if (cur_len == 0U || cur_len >= ELDEN_ICON_CACHE_STAMP_MAX) {
        return -22;
    }

    char saved[ELDEN_ICON_CACHE_STAMP_MAX];
    size_t saved_len = 0U;
    int rd_rc = io->read_stamp(io->ctx, saved, sizeof(saved), &saved_len);
    if (rd_rc == 0 && saved_len == cur_len && bytes_equal(saved, current_gpu_stamp, cur_len)) {
        return 0; /* Unchanged: zero unlink, fast cold boot */
    }

    int ul_rc = io->unlink_cache_info(io->ctx);
    if (ul_rc != 0) {
        return ul_rc;
    }
    int wr_rc = io->write_stamp(io->ctx, current_gpu_stamp, cur_len);
    if (wr_rc != 0) {
        return wr_rc;
    }
    if (invalidated != NULL) {
        *invalidated = true;
    }
    return 0;
}
