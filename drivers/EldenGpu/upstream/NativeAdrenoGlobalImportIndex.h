/* SPDX-License-Identifier: MIT */
#ifndef NATIVE_ADRENO_GLOBAL_IMPORT_INDEX_H
#define NATIVE_ADRENO_GLOBAL_IMPORT_INDEX_H
#include "NativeAdrenoVm.h"
#include <IOKit/IOLib.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

/* Device-wide 16-byte open-addressing 4 KiB PFN hash table for imported
 * surfaces (ported from UniXNU/Adreno740 commit 4e2f2b48e3a7, M4.9 #767 Fix #4).
 *
 * Multiple processes importing the exact same whole IOSurface share the same
 * 4-tuple signature (first_pa, mid_pa, last_pa, byte_len) -> O(1) refcount+1
 * with partial_alias_pages_ == 0. A sub-range or differently-sized overlapping
 * import produces a different signature hash on the same PFN -> marks that PFN
 * cell's sig_hash = 0 and increments partial_alias_pages_. SurfaceGenTable
 * observes hasPartialAlias() and falls back to conservative overflow_gen bumps
 * so sub-range writes can never silently stale a full-surface reader. */
class NativeAdrenoGlobalImportIndex final {
    struct Cell {
        uint64_t pfn_and_count; /* [35:0] 4 KiB PFN, [63:56] refcount (0=empty, 255=saturated) */
        uint64_t sig_hash;      /* non-zero SplitMix64(4-tuple); 0 = partial-alias conflict */
    };
    static_assert(sizeof(Cell) == 16, "NativeAdrenoGlobalImportIndex::Cell layout");
    static constexpr uint64_t kPfnMask = (UINT64_C(1) << 36) - 1u;
    static constexpr unsigned kCountShift = 56;
    static constexpr uint32_t kCountMax = 254u;
    static constexpr uint32_t kCountSaturated = 255u;

    Cell *cells_ = nullptr;
    size_t capacity_ = 0;
    size_t used_ = 0;
    size_t partial_alias_pages_ = 0;
    bool degraded_ = false;

    static uint64_t splitMix64(uint64_t x) {
        x += UINT64_C(0x9e3779b97f4a7c15);
        x = (x ^ (x >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
        x = (x ^ (x >> 27)) * UINT64_C(0x94d049bb133111eb);
        return x ^ (x >> 31);
    }

    static uint32_t cellCount(const Cell &c) { return static_cast<uint32_t>(c.pfn_and_count >> kCountShift); }
    static uint64_t cellPfn(const Cell &c) { return c.pfn_and_count & kPfnMask; }

    bool grow() {
        const size_t next = capacity_ ? capacity_ * 2 : 256;
        if (next < capacity_) return false;
        Cell *fresh = IONewData(Cell, next);
        if (!fresh) return false;
        memset(fresh, 0, sizeof(Cell) * next);
        const size_t mask = next - 1;
        for (size_t i = 0; i < capacity_; ++i) {
            if (!cellCount(cells_[i])) continue;
            size_t idx = static_cast<size_t>(splitMix64(cellPfn(cells_[i]))) & mask;
            while (cellCount(fresh[idx])) idx = (idx + 1) & mask;
            fresh[idx] = cells_[i];
        }
        if (cells_) IODeleteData(cells_, Cell, capacity_);
        cells_ = fresh;
        capacity_ = next;
        return true;
    }

    void eraseAt(size_t pos) {
        const size_t mask = capacity_ - 1;
        size_t hole = pos;
        for (size_t cur = (hole + 1) & mask; cellCount(cells_[cur]); cur = (cur + 1) & mask) {
            const size_t ideal = static_cast<size_t>(splitMix64(cellPfn(cells_[cur]))) & mask;
            const size_t dist_cur = (cur - ideal) & mask;
            const size_t dist_hole = (hole - ideal) & mask;
            if (dist_hole < dist_cur) {
                cells_[hole] = cells_[cur];
                hole = cur;
            }
        }
        cells_[hole] = Cell{};
    }

    void insertPage(uint64_t pfn, uint64_t sig_hash) {
        pfn &= kPfnMask;
        if (!capacity_ || (used_ + 1) * 10 >= capacity_ * 7) {
            if (!grow()) { degraded_ = true; return; }
        }
        const size_t mask = capacity_ - 1;
        size_t idx = static_cast<size_t>(splitMix64(pfn)) & mask;
        for (;;) {
            Cell &c = cells_[idx];
            const uint32_t cnt = cellCount(c);
            if (!cnt) {
                c.pfn_and_count = pfn | (UINT64_C(1) << kCountShift);
                c.sig_hash = sig_hash;
                ++used_;
                return;
            }
            if (cellPfn(c) == pfn) {
                if (cnt >= kCountMax) {
                    c.pfn_and_count = pfn | (static_cast<uint64_t>(kCountSaturated) << kCountShift);
                    degraded_ = true;
                } else {
                    c.pfn_and_count = pfn | (static_cast<uint64_t>(cnt + 1) << kCountShift);
                }
                if (c.sig_hash != 0 && c.sig_hash != sig_hash) {
                    c.sig_hash = 0;
                    ++partial_alias_pages_;
                }
                return;
            }
            idx = (idx + 1) & mask;
        }
    }

    void erasePage(uint64_t pfn) {
        if (!cells_ || !capacity_) return;
        pfn &= kPfnMask;
        const size_t mask = capacity_ - 1;
        size_t idx = static_cast<size_t>(splitMix64(pfn)) & mask;
        for (;;) {
            Cell &c = cells_[idx];
            const uint32_t cnt = cellCount(c);
            if (!cnt) return;
            if (cellPfn(c) == pfn) {
                if (cnt == kCountSaturated) return;
                if (cnt > 1) {
                    c.pfn_and_count = pfn | (static_cast<uint64_t>(cnt - 1) << kCountShift);
                } else {
                    if (c.sig_hash == 0 && partial_alias_pages_ > 0) --partial_alias_pages_;
                    eraseAt(idx);
                    --used_;
                }
                return;
            }
            idx = (idx + 1) & mask;
        }
    }

public:
    NativeAdrenoGlobalImportIndex() = default;
    ~NativeAdrenoGlobalImportIndex() = default;
    NativeAdrenoGlobalImportIndex(const NativeAdrenoGlobalImportIndex &) = delete;
    NativeAdrenoGlobalImportIndex &operator=(const NativeAdrenoGlobalImportIndex &) = delete;

    static uint64_t signatureHash(const NativeAdrenoWriteTarget &t) {
        uint64_t h = splitMix64(t.first_pa);
        h = splitMix64(h ^ t.mid_pa);
        h = splitMix64(h ^ t.last_pa);
        h = splitMix64(h ^ t.byte_len);
        return h ? h : 1u;
    }

    void trackMap(const NativeAdrenoMemory *memory) {
        if (!memory || !memory->imported()) return;
        NativeAdrenoWriteTarget sig{};
        if (!NativeAdrenoVm::extractSurfaceTarget(memory, &sig)) return;
        const uint64_t h = signatureHash(sig);
        const NativeAdrenoPhysicalSpan *spans = memory->spans();
        const size_t count = memory->spanCount();
        for (size_t i = 0; i < count; ++i) {
            for (uint64_t off = 0; off < spans[i].bytes; off += 4096) {
                insertPage((spans[i].physical + off) >> 12, h);
            }
        }
    }

    void trackUnmap(const NativeAdrenoMemory *memory) {
        if (!memory || !memory->imported() || !cells_ || !capacity_) return;
        const NativeAdrenoPhysicalSpan *spans = memory->spans();
        const size_t count = memory->spanCount();
        for (size_t i = 0; i < count; ++i) {
            for (uint64_t off = 0; off < spans[i].bytes; off += 4096) {
                erasePage((spans[i].physical + off) >> 12);
            }
        }
    }

    bool hasPartialAlias() const { return degraded_ || partial_alias_pages_ != 0; }
    size_t partialAliasPages() const { return partial_alias_pages_; }
    bool degraded() const { return degraded_; }

    void release() {
        if (cells_) IODeleteData(cells_, Cell, capacity_);
        cells_ = nullptr;
        capacity_ = used_ = partial_alias_pages_ = 0;
        degraded_ = false;
    }
};
#endif
