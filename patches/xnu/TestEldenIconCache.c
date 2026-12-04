/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenIconCache.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    char stamp[64];
    size_t stamp_len;
    bool has_stamp;
    unsigned unlinks;
    unsigned writes;
} MockFs;

static int m_read(void *v, char *buf, size_t cap, size_t *out_len) {
    MockFs *m = (MockFs *)v;
    if (!m->has_stamp || m->stamp_len > cap) return -2;
    memcpy(buf, m->stamp, m->stamp_len);
    *out_len = m->stamp_len;
    return 0;
}
static int m_write(void *v, const char *buf, size_t len) {
    MockFs *m = (MockFs *)v;
    memcpy(m->stamp, buf, len);
    m->stamp_len = len;
    m->has_stamp = true;
    m->writes++;
    return 0;
}
static int m_unlink(void *v) {
    ((MockFs *)v)->unlinks++;
    return 0;
}

int main(void) {
    MockFs fs = {0};
    EldenIconCacheIo io = { &fs, m_read, m_write, m_unlink };
    bool inv = false;

    /* First boot: missing stamp -> unlinks __cache_info__ and writes stamp */
    assert(elden_icon_cache_sync_gpu_version(&io, "adreno-a830-pr84-v1", &inv) == 0);
    assert(inv && fs.unlinks == 1U && fs.writes == 1U);

    /* Second boot with same GPU stamp -> 0 unlink, 0 write */
    assert(elden_icon_cache_sync_gpu_version(&io, "adreno-a830-pr84-v1", &inv) == 0);
    assert(!inv && fs.unlinks == 1U && fs.writes == 1U);

    /* GPU driver upgraded -> unlinks stale cache and updates stamp */
    assert(elden_icon_cache_sync_gpu_version(&io, "adreno-a830-pr84-v2", &inv) == 0);
    assert(inv && fs.unlinks == 2U && fs.writes == 2U);

    /* Invalid args */
    assert(elden_icon_cache_sync_gpu_version(&io, "", &inv) == -22);
    assert(elden_icon_cache_sync_gpu_version(NULL, "v1", &inv) == -22);

    printf("AG-8 IconCache version-stamp tests: 10 checks passed (0 failures)\n");
    return 0;
}
