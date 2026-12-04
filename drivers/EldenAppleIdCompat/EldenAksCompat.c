/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (SM8750 / 21H461) Clean-Room AppleKeyStore Selector Dispatch &
 * Pure-Scalar SHA-256 SM8750 Device Key Derivation.
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#include "EldenAksCompat.h"

/* ---- Compact FIPS 180-4 SHA-256 (pure scalar, zero external deps) ---- */
static const uint32_t kSha256K[64] = {
    0x428a2f98U, 0x71374491U, 0xb5c0fbcfU, 0xe9b5dba5U, 0x3956c25bU, 0x59f111f1U, 0x923f82a4U, 0xab1c5ed5U,
    0xd807aa98U, 0x12835b01U, 0x243185beU, 0x550c7dc3U, 0x72be5d74U, 0x80deb1feU, 0x9bdc06a7U, 0xc19bf174U,
    0xe49b69c1U, 0xefbe4786U, 0x0fc19dc6U, 0x240ca1ccU, 0x2de92c6fU, 0x4a7484aaU, 0x5cb0a9dcU, 0x76f988daU,
    0x983e5152U, 0xa831c66dU, 0xb00327c8U, 0xbf597fc7U, 0xc6e00bf3U, 0xd5a79147U, 0x06ca6351U, 0x14292967U,
    0x27b70a85U, 0x2e1b2138U, 0x4d2c6dfcU, 0x53380d13U, 0x650a7354U, 0x766a0abbU, 0x81c2c92eU, 0x92722c85U,
    0xa2bfe8a1U, 0xa81a664bU, 0xc24b8b70U, 0xc76c51a3U, 0xd192e819U, 0xd6990624U, 0xf40e3585U, 0x106aa070U,
    0x19a4c116U, 0x1e376c08U, 0x2748774cU, 0x34b0bcb5U, 0x391c0cb3U, 0x4ed8aa4aU, 0x5b9cca4fU, 0x682e6ff3U,
    0x748f82eeU, 0x78a5636fU, 0x84c87814U, 0x8cc70208U, 0x90befffaU, 0xa4506cebU, 0xbef9a3f7U, 0xc67178f2U,
};

static uint32_t rotr32(uint32_t x, uint32_t n) {
    return (x >> n) | (x << (32U - n));
}

typedef struct {
    uint32_t h[8];
    uint8_t  buf[64];
    uint64_t total_len;
    size_t   buf_len;
} Sha256Ctx;

static void sha256_compress(Sha256Ctx *ctx, const uint8_t block[64]) {
    uint32_t w[64];
    for (size_t i = 0U; i < 16U; ++i) {
        w[i] = ((uint32_t)block[i * 4U] << 24)
             | ((uint32_t)block[i * 4U + 1U] << 16)
             | ((uint32_t)block[i * 4U + 2U] << 8)
             | ((uint32_t)block[i * 4U + 3U]);
    }
    for (size_t i = 16U; i < 64U; ++i) {
        uint32_t s0 = rotr32(w[i - 15U], 7U) ^ rotr32(w[i - 15U], 18U) ^ (w[i - 15U] >> 3);
        uint32_t s1 = rotr32(w[i - 2U], 17U) ^ rotr32(w[i - 2U], 19U) ^ (w[i - 2U] >> 10);
        w[i] = w[i - 16U] + s0 + w[i - 7U] + s1;
    }

    uint32_t a = ctx->h[0], b = ctx->h[1], c = ctx->h[2], d = ctx->h[3];
    uint32_t e = ctx->h[4], f = ctx->h[5], g = ctx->h[6], h = ctx->h[7];

    for (size_t i = 0U; i < 64U; ++i) {
        uint32_t S1 = rotr32(e, 6U) ^ rotr32(e, 11U) ^ rotr32(e, 25U);
        uint32_t ch = (e & f) ^ ((~e) & g);
        uint32_t t1 = h + S1 + ch + kSha256K[i] + w[i];
        uint32_t S0 = rotr32(a, 2U) ^ rotr32(a, 13U) ^ rotr32(a, 22U);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t t2 = S0 + maj;

        h = g; g = f; f = e; e = d + t1;
        d = c; c = b; b = a; a = t1 + t2;
    }

    ctx->h[0] += a; ctx->h[1] += b; ctx->h[2] += c; ctx->h[3] += d;
    ctx->h[4] += e; ctx->h[5] += f; ctx->h[6] += g; ctx->h[7] += h;
}

static void sha256_init(Sha256Ctx *ctx) {
    ctx->h[0] = 0x6a09e667U; ctx->h[1] = 0xbb67ae85U;
    ctx->h[2] = 0x3c6ef372U; ctx->h[3] = 0xa54ff53aU;
    ctx->h[4] = 0x510e527fU; ctx->h[5] = 0x9b05688cU;
    ctx->h[6] = 0x1f83d9abU; ctx->h[7] = 0x5be0cd19U;
    ctx->total_len = 0ULL;
    ctx->buf_len = 0U;
}

static void sha256_update(Sha256Ctx *ctx, const uint8_t *data, size_t len) {
    ctx->total_len += (uint64_t)len;
    for (size_t i = 0U; i < len; ++i) {
        ctx->buf[ctx->buf_len++] = data[i];
        if (ctx->buf_len == 64U) {
            sha256_compress(ctx, ctx->buf);
            ctx->buf_len = 0U;
        }
    }
}

static void sha256_final(Sha256Ctx *ctx, uint8_t out[32]) {
    uint64_t total_bits = ctx->total_len * 8ULL;
    ctx->buf[ctx->buf_len++] = 0x80U;
    if (ctx->buf_len > 56U) {
        while (ctx->buf_len < 64U) {
            ctx->buf[ctx->buf_len++] = 0U;
        }
        sha256_compress(ctx, ctx->buf);
        ctx->buf_len = 0U;
    }
    while (ctx->buf_len < 56U) {
        ctx->buf[ctx->buf_len++] = 0U;
    }
    for (size_t i = 0U; i < 8U; ++i) {
        ctx->buf[56U + i] = (uint8_t)((total_bits >> (56U - i * 8U)) & 0xFFU);
    }
    sha256_compress(ctx, ctx->buf);

    for (size_t i = 0U; i < 8U; ++i) {
        out[i * 4U]      = (uint8_t)((ctx->h[i] >> 24) & 0xFFU);
        out[i * 4U + 1U] = (uint8_t)((ctx->h[i] >> 16) & 0xFFU);
        out[i * 4U + 2U] = (uint8_t)((ctx->h[i] >> 8) & 0xFFU);
        out[i * 4U + 3U] = (uint8_t)(ctx->h[i] & 0xFFU);
    }
}

/* ---- AKS 21H461 selector dispatch ---- */
EldenAksDispatchResult elden_aks_dispatch_selector(uint32_t selector,
                                                   uint32_t scalar_in_count,
                                                   uint32_t *scalar_out_count,
                                                   uint64_t *scalar_out,
                                                   uint32_t *notify_state) {
    EldenAksDispatchResult res = { true, ELDEN_AKS_RET_BAD_ARG };
    if (scalar_out_count == NULL || notify_state == NULL) {
        return res;
    }

    switch (selector) {
    case ELDEN_AKS_SEL_OPEN:
    case 4U:
    case 5U:
    case ELDEN_AKS_SEL_LOCK_DEVICE:
    case 9U:
    case 12U:
    case 13U:
    case 26U:
    case 27U:
    case ELDEN_AKS_SEL_LOCK_DEVICE_NOW:
    case 55U:
    case ELDEN_AKS_SEL_ASSERT_PROMOTE:
    case 101U:
    case ELDEN_AKS_SEL_PREWARM:
        *scalar_out_count = 0U;
        res.result = ELDEN_AKS_RET_SUCCESS;
        return res;

    case 2U:
    case 43U:
        *scalar_out_count = 0U;
        res.result = ELDEN_AKS_RET_NOT_READY;
        return res;

    case ELDEN_AKS_SEL_GET_CONFIG:
    case 57U:
    case 135U:
    case ELDEN_AKS_SEL_MEMENTO_STATE:
        *scalar_out_count = 0U;
        res.result = ELDEN_AKS_RET_NOT_FOUND;
        return res;

    case ELDEN_AKS_SEL_GENERATION:
        if (*scalar_out_count >= 1U) {
            if (scalar_out == NULL) {
                return res;
            }
            scalar_out[0] = 0ULL;
            *scalar_out_count = 1U;
        }
        res.result = ELDEN_AKS_RET_SUCCESS;
        return res;

    case ELDEN_AKS_SEL_NOTIFY_STATE_SET:
        __atomic_store_n(notify_state, 1U, __ATOMIC_RELEASE);
        *scalar_out_count = 0U;
        res.result = ELDEN_AKS_RET_SUCCESS;
        return res;

    case ELDEN_AKS_SEL_NOTIFY_STATE_IS_SET:
        if (*scalar_out_count < 1U || scalar_out == NULL) {
            return res;
        }
        scalar_out[0] = (uint64_t)__atomic_load_n(notify_state, __ATOMIC_ACQUIRE);
        *scalar_out_count = 1U;
        res.result = ELDEN_AKS_RET_SUCCESS;
        return res;

    case ELDEN_AKS_SEL_SE_SUPPORT_RECOVERY:
        if (scalar_in_count != 0U || *scalar_out_count != 1U || scalar_out == NULL) {
            return res;
        }
        scalar_out[0] = 0ULL;
        res.result = ELDEN_AKS_RET_SUCCESS;
        return res;

    default:
        res.handled = false;
        res.result = ELDEN_AKS_RET_UNSUPPORTED;
        return res;
    }
}

bool elden_aes_selector_is_uid_allowed(uint32_t key_selector) {
    /* Strict DMCA boundary: refuse all GID-class selectors (< 2000). */
    return key_selector >= ELDEN_AES_UID_SELECTOR_MIN;
}

int elden_aks_derive_sm8750_device_key(const uint8_t *hw_serial,
                                       size_t hw_serial_len,
                                       uint8_t out_key[ELDEN_AKS_DEVICE_KEY_BYTES]) {
    if (hw_serial == NULL || out_key == NULL || hw_serial_len < ELDEN_AKS_MIN_HW_SERIAL_BYTES) {
        return -22;
    }

    /* Hard guard: NEVER accept all-zero hardware serial (prevents Keychain wipe!). */
    uint8_t nonzero_acc = 0U;
    for (size_t i = 0U; i < hw_serial_len; ++i) {
        nonzero_acc |= hw_serial[i];
    }
    if (nonzero_acc == 0U) {
        for (size_t i = 0U; i < ELDEN_AKS_DEVICE_KEY_BYTES; ++i) {
            out_key[i] = 0U;
        }
        return -19;
    }

    static const char kDomain[] = "ELDEN-SM8750-AKS-UID-KEY-V1";
    Sha256Ctx ctx;
    sha256_init(&ctx);
    sha256_update(&ctx, (const uint8_t *)kDomain, sizeof(kDomain) - 1U);
    sha256_update(&ctx, hw_serial, hw_serial_len);
    sha256_final(&ctx, out_key);
    return 0;
}
