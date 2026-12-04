/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Host ASan/UBSan unit test suite for Track AG-5:
 *   - EldenCompatInject (7-daemon whitelist, AppStore container UUID, 3rd-party exclusion,
 *     boot-arg kill-switches, 21H461 AMFI syscall 90 flags 0x43, VFS FENCRYPTED strip).
 *   - EldenAksCompat (21H461 selector return codes, DMCA GID < 2000 refusal,
 *     SM8750 deterministic SHA-256 device key derivation & all-zero serial guard).
 */
#include "EldenCompatInject.h"
#include "EldenAksCompat.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static unsigned g_checks = 0U;
#define CHECK(expr) do { ++g_checks; if (!(expr)) { \
    fprintf(stderr, "FAIL at %s:%d: %s\n", __FILE__, __LINE__, #expr); \
    assert(expr); \
} } while (0)

static void test_compat_inject_whitelist_and_killswitches(void) {
    /* locationd -> libEldenLocation.dylib */
    CHECK(strcmp(elden_compat_library_for_path("/usr/libexec/locationd", false, false, false),
                 ELDEN_COMPAT_LOCATION_LIBRARY) == 0);
    /* Pretranslated prefix stripping */
    CHECK(strcmp(elden_compat_library_for_path(
                     "/private/var/Elden/pretranslated/usr/libexec/locationd", false, false, false),
                 ELDEN_COMPAT_LOCATION_LIBRARY) == 0);
    /* location kill-switch */
    CHECK(elden_compat_library_for_path("/usr/libexec/locationd", false, true, false) == NULL);

    /* mobileactivationd -> libEldenActivation.dylib */
    CHECK(strcmp(elden_compat_library_for_path("/usr/libexec/mobileactivationd", false, false, false),
                 ELDEN_COMPAT_ACTIVATION_LIBRARY) == 0);

    /* All 6 AppleID / AMS paths + AppStore container UUID */
    static const char *const kAppleIdTargets[] = {
        "/System/Library/PrivateFrameworks/AuthKit.framework/akd",
        "/System/Library/Frameworks/Accounts.framework/accountsd",
        "/System/Library/PrivateFrameworks/AppStoreDaemon.framework/Support/appstored",
        "/System/Library/PrivateFrameworks/iTunesStore.framework/Support/itunesstored",
        "/System/Library/PrivateFrameworks/AppleMediaServices.framework/amsaccountsd",
        "/Applications/AppStore.app/AppStore",
        "/private/var/containers/Bundle/Application/12345678-ABCD-1234-ABCD-1234567890AB/AppStore.app/AppStore",
        "/var/containers/Bundle/Application/ABCDEF01-2345-6789-ABCD-EF0123456789/AppStore.app/AppStore",
    };
    for (size_t i = 0U; i < sizeof(kAppleIdTargets) / sizeof(kAppleIdTargets[0]); ++i) {
        CHECK(strcmp(elden_compat_library_for_path(kAppleIdTargets[i], false, false, false),
                     ELDEN_COMPAT_APPLEID_LIBRARY) == 0);
        /* appleid kill-switch disables all of them */
        CHECK(elden_compat_library_for_path(kAppleIdTargets[i], false, false, true) == NULL);
        /* 3rd-party app code image ALWAYS skipped */
        CHECK(elden_compat_library_for_path(kAppleIdTargets[i], true, false, false) == NULL);
    }

    /* Path traversal & non-whitelisted paths MUST return NULL */
    CHECK(elden_compat_library_for_path("/private/var/containers/Bundle/Application/./AppStore.app/AppStore", false, false, false) == NULL);
    CHECK(elden_compat_library_for_path("/private/var/containers/Bundle/Application/../AppStore.app/AppStore", false, false, false) == NULL);
    CHECK(elden_compat_library_for_path("/private/var/containers/Bundle/Application//AppStore.app/AppStore", false, false, false) == NULL);
    CHECK(elden_compat_library_for_path("/usr/libexec/SpringBoard", false, false, false) == NULL);
    CHECK(elden_compat_library_for_path("/usr/sbin/fairplayd.H2", false, false, false) == NULL);
    CHECK(elden_compat_library_for_path("relative/path", false, false, false) == NULL);
    CHECK(elden_compat_library_for_path(NULL, false, false, false) == NULL);
}

static void test_amfi_syscall90_and_fencrypted_strip(void) {
    uint64_t flags = 0x100ULL;
    /* Only ELDEN_P_LCOMPAT + "AMFI" + call 90 + result 0 gets 0x43 ORed */
    CHECK(elden_compat_apply_amfi_dyld_flags(ELDEN_P_LCOMPAT, "AMFI", 90, 0, &flags));
    CHECK(flags == (0x100ULL | 0x43ULL));

    /* Without ELDEN_P_LCOMPAT -> untouched */
    flags = 0x100ULL;
    CHECK(!elden_compat_apply_amfi_dyld_flags(0U, "AMFI", 90, 0, &flags));
    CHECK(flags == 0x100ULL);

    /* Wrong policy / wrong call / non-zero result -> untouched */
    CHECK(!elden_compat_apply_amfi_dyld_flags(ELDEN_P_LCOMPAT, "Sandbox", 90, 0, &flags));
    CHECK(!elden_compat_apply_amfi_dyld_flags(ELDEN_P_LCOMPAT, "AMFI", 91, 0, &flags));
    CHECK(!elden_compat_apply_amfi_dyld_flags(ELDEN_P_LCOMPAT, "AMFI", 90, -1, &flags));
    CHECK(flags == 0x100ULL);

    /* VFS FENCRYPTED strip ONLY on Data mount */
    uint32_t mode = ELDEN_VFS_FENCRYPTED_MASK | 0x3U;
    CHECK(elden_vfs_strip_fencrypted_open_mode(true, mode) == 0x3U);
    CHECK(elden_vfs_strip_fencrypted_open_mode(false, mode) == mode);
}

static void test_aks_21h461_selectors_and_dmca_device_key(void) {
    uint32_t out_cnt = 1U;
    uint64_t out_val = 99ULL;
    uint32_t notify = 0U;

    /* Simple success selectors */
    EldenAksDispatchResult r = elden_aks_dispatch_selector(ELDEN_AKS_SEL_OPEN, 0U, &out_cnt, &out_val, &notify);
    CHECK(r.handled && r.result == ELDEN_AKS_RET_SUCCESS && out_cnt == 0U);

    /* sel 2 / 43 -> kAksNotReady (0xe00002d8) */
    r = elden_aks_dispatch_selector(2U, 0U, &out_cnt, &out_val, &notify);
    CHECK(r.handled && r.result == ELDEN_AKS_RET_NOT_READY);
    r = elden_aks_dispatch_selector(43U, 0U, &out_cnt, &out_val, &notify);
    CHECK(r.handled && r.result == ELDEN_AKS_RET_NOT_READY);

    /* sel 31 / 57 / 135 / 139 -> kAksNotFound (0xe00002f0) */
    const uint32_t not_found_sels[4] = { 31U, 57U, 135U, 139U };
    for (size_t i = 0U; i < 4U; ++i) {
        r = elden_aks_dispatch_selector(not_found_sels[i], 0U, &out_cnt, &out_val, &notify);
        CHECK(r.handled && r.result == ELDEN_AKS_RET_NOT_FOUND);
    }

    /* sel 102 / 103 NotifyStateSet & NotifyStateIsSet */
    r = elden_aks_dispatch_selector(ELDEN_AKS_SEL_NOTIFY_STATE_SET, 0U, &out_cnt, &out_val, &notify);
    CHECK(r.handled && r.result == ELDEN_AKS_RET_SUCCESS && notify == 1U);
    out_cnt = 1U;
    r = elden_aks_dispatch_selector(ELDEN_AKS_SEL_NOTIFY_STATE_IS_SET, 0U, &out_cnt, &out_val, &notify);
    CHECK(r.handled && r.result == ELDEN_AKS_RET_SUCCESS && out_cnt == 1U && out_val == 1ULL);

    /* sel 107 SeSupportInRecovery -> 0 */
    out_cnt = 1U; out_val = 77ULL;
    r = elden_aks_dispatch_selector(ELDEN_AKS_SEL_SE_SUPPORT_RECOVERY, 0U, &out_cnt, &out_val, &notify);
    CHECK(r.handled && r.result == ELDEN_AKS_RET_SUCCESS && out_val == 0ULL);

    /* DMCA GID-class (< 2000) hard refusal */
    CHECK(!elden_aes_selector_is_uid_allowed(0U));
    CHECK(!elden_aes_selector_is_uid_allowed(1U));
    CHECK(!elden_aes_selector_is_uid_allowed(1999U));
    CHECK(elden_aes_selector_is_uid_allowed(2000U));
    CHECK(elden_aes_selector_is_uid_allowed(2048U));

    /* SM8750 deterministic SHA-256 device key derivation */
    const uint8_t serial_a[8] = { 0x48, 0x41, 0x32, 0x41, 0x31, 0x50, 0x54, 0x32 }; /* HA2A1PT2 */
    const uint8_t serial_b[8] = { 0x48, 0x41, 0x32, 0x41, 0x31, 0x50, 0x54, 0x33 };
    const uint8_t zeros[8]    = { 0, 0, 0, 0, 0, 0, 0, 0 };
    uint8_t key1[32], key2[32], key3[32];

    CHECK(elden_aks_derive_sm8750_device_key(serial_a, sizeof(serial_a), key1) == 0);
    CHECK(elden_aks_derive_sm8750_device_key(serial_a, sizeof(serial_a), key2) == 0);
    CHECK(memcmp(key1, key2, 32U) == 0); /* Deterministic across reboots */

    CHECK(elden_aks_derive_sm8750_device_key(serial_b, sizeof(serial_b), key3) == 0);
    CHECK(memcmp(key1, key3, 32U) != 0); /* Unique per device */

    /* All-zero or short serial MUST fail (never wipe Keychain with zero key!) */
    CHECK(elden_aks_derive_sm8750_device_key(zeros, sizeof(zeros), key1) != 0);
    CHECK(elden_aks_derive_sm8750_device_key(serial_a, 4U, key1) != 0);
    CHECK(elden_aks_derive_sm8750_device_key(NULL, 8U, key1) != 0);
}

int main(void) {
    test_compat_inject_whitelist_and_killswitches();
    test_amfi_syscall90_and_fencrypted_strip();
    test_aks_21h461_selectors_and_dmca_device_key();
    printf("AppleID/Activation/AKS/CompatInject host tests: %u checks passed (0 failures)\n", g_checks);
    return 0;
}
