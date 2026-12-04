/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (SM8750 / 21H461) Clean-Room Compat Inject, AMFI-90, and VFS FENCRYPTED Core.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#include "EldenCompatInject.h"

static size_t cstr_len(const char *s) {
    size_t n = 0U;
    while (s[n] != '\0') {
        ++n;
    }
    return n;
}

static bool cstr_eq(const char *a, const char *b) {
    if (a == NULL || b == NULL) {
        return false;
    }
    size_t i = 0U;
    while (a[i] != '\0' && b[i] != '\0') {
        if (a[i] != b[i]) {
            return false;
        }
        ++i;
    }
    return a[i] == b[i];
}

static bool cstr_starts_with(const char *s, const char *prefix, size_t prefix_len) {
    for (size_t i = 0U; i < prefix_len; ++i) {
        if (s[i] != prefix[i]) {
            return false;
        }
    }
    return true;
}

bool elden_compat_is_appstore_container(const char *path) {
    static const char *const kRoots[2] = {
        "/private/var/containers/Bundle/Application/",
        "/var/containers/Bundle/Application/",
    };
    static const char kSuffix[] = "/AppStore.app/AppStore";

    if (path == NULL) {
        return false;
    }
    for (size_t i = 0U; i < 2U; ++i) {
        size_t root_len = cstr_len(kRoots[i]);
        if (!cstr_starts_with(path, kRoots[i], root_len)) {
            continue;
        }
        const char *uuid = path + root_len;
        const char *slash = uuid;
        while (*slash != '\0' && *slash != '/') {
            ++slash;
        }
        if (*slash != '/' || slash == uuid) {
            return false;
        }
        size_t uuid_len = (size_t)(slash - uuid);
        if ((uuid_len == 1U && uuid[0] == '.') ||
            (uuid_len == 2U && uuid[0] == '.' && uuid[1] == '.')) {
            return false;
        }
        return cstr_eq(slash, kSuffix);
    }
    return false;
}

const char *elden_compat_library_for_path(const char *path,
                                          bool is_third_party_app,
                                          bool location_disabled,
                                          bool appleid_disabled) {
    if (is_third_party_app || path == NULL || path[0] != '/') {
        return NULL;
    }

    const size_t pre_len = sizeof(ELDEN_COMPAT_PRETRANSLATED_PREFIX) - 1U;
    if (cstr_starts_with(path, ELDEN_COMPAT_PRETRANSLATED_PREFIX, pre_len) &&
        path[pre_len] == '/') {
        path += pre_len;
    }

    if (!location_disabled && cstr_eq(path, "/usr/libexec/locationd")) {
        return ELDEN_COMPAT_LOCATION_LIBRARY;
    }
    if (appleid_disabled) {
        return NULL;
    }
    if (cstr_eq(path, "/usr/libexec/mobileactivationd")) {
        return ELDEN_COMPAT_ACTIVATION_LIBRARY;
    }

    static const char *const kAppleIdPaths[6] = {
        "/System/Library/PrivateFrameworks/AuthKit.framework/akd",
        "/System/Library/Frameworks/Accounts.framework/accountsd",
        "/System/Library/PrivateFrameworks/AppStoreDaemon.framework/Support/appstored",
        "/System/Library/PrivateFrameworks/iTunesStore.framework/Support/itunesstored",
        "/System/Library/PrivateFrameworks/AppleMediaServices.framework/amsaccountsd",
        "/Applications/AppStore.app/AppStore",
    };
    for (size_t i = 0U; i < 6U; ++i) {
        if (cstr_eq(path, kAppleIdPaths[i])) {
            return ELDEN_COMPAT_APPLEID_LIBRARY;
        }
    }
    return elden_compat_is_appstore_container(path) ? ELDEN_COMPAT_APPLEID_LIBRARY : NULL;
}

bool elden_compat_apply_amfi_dyld_flags(uint32_t p_lflag,
                                        const char *policy,
                                        int call,
                                        int orig_result,
                                        uint64_t *inout_flags) {
    if (orig_result != 0 || inout_flags == NULL || policy == NULL) {
        return false;
    }
    if ((p_lflag & ELDEN_P_LCOMPAT) == 0U) {
        return false;
    }
    if (call != ELDEN_AMFI_DYLD_CALL_21H461 || !cstr_eq(policy, "AMFI")) {
        return false;
    }
    *inout_flags |= ELDEN_AMFI_DYLD_FLAGS_21H461;
    return true;
}

uint32_t elden_vfs_strip_fencrypted_open_mode(bool is_data_mount, uint32_t fmode) {
    if (is_data_mount && ((fmode & ELDEN_VFS_FENCRYPTED_MASK) != 0U)) {
        return fmode & ~ELDEN_VFS_FENCRYPTED_MASK;
    }
    return fmode;
}
