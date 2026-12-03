/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host unit test for Wave 30a cross-SKU SMMU-500 sCR0 key-bit mask validator. */
#include "EldenSmmuCr0Mask.h"
#include <assert.h>
#include <stdio.h>

int main(void) {
    /* 16GB baseline 0x00230406u -> PASS */
    assert(elden_smmu_cr0_valid(0x00230406u));
    /* 12GB SKU variant without VMIDPNE (bit 21 = 0) -> PASS */
    assert(elden_smmu_cr0_valid(0x00030406u));
    /* Variant with extra non-forbidden firmware bits -> PASS */
    assert(elden_smmu_cr0_valid(0x00230406u | (1u << 22)));
    /* CLIENTPD=1 (translation disabled) -> FAIL */
    assert(!elden_smmu_cr0_valid(0x00230407u));
    /* Bus abort / unmapped 0xFFFFFFFF -> FAIL */
    assert(!elden_smmu_cr0_valid(0xFFFFFFFFu));
    /* Missing any required bit -> FAIL */
    const unsigned req_bits[] = {1u, 2u, 10u, 16u, 17u};
    for (unsigned i = 0; i < sizeof(req_bits) / sizeof(req_bits[0]); ++i) {
        assert(!elden_smmu_cr0_valid(0x00230406u & ~(1u << req_bits[i])));
    }
    printf("ALL WAVE 30A SMMU CR0 MASK HOST UNIT TESTS PASSED\n");
    return 0;
}
