/* SPDX-License-Identifier: MIT */
#ifndef NATIVE_ADRENO_PHYS_PAGE_INDEX_H
#define NATIVE_ADRENO_PHYS_PAGE_INDEX_H
#include <IOKit/IOLib.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

/* Zero-cap 4 KiB physical page alias index for NativeAdrenoVm (ported from
 * UniXNU/Adreno740 commit e2537d2894e7). Tracks mapped 4 KiB PFNs inside a VM
 * so OPT-A1 scoped maintenance can detect intra-VM physical aliases in O(1). */
class NativeAdrenoPhysPageIndex final {
public:
    struct AliasEdge {
        uint64_t pfn;
        uint32_t slot_a;
        uint32_t slot_b;
    };
private:
    struct Cell {
        uint64_t pfn_and_count; /* [35:0] 4 KiB PFN, [63:56] refcount (0 = empty, 255 = saturated) */
        uint32_t first_slot;    /* first mapping slot holding this PFN */
        uint32_t reserved;
    };
    static_assert(sizeof(Cell) == 16, "NativeAdrenoPhysPageIndex::Cell layout");
    static constexpr uint64_t kPfnMask = (UINT64_C(1) << 36) - 1u;
    static constexpr unsigned kCountShift = 56;
    static constexpr uint32_t kCountMax = 254u;
    static constexpr uint32_t kCountSaturated = 255u;

    Cell *cells_ = nullptr;
    size_t capacity_ = 0;
    size_t used_ = 0;
    size_t aliased_pages_ = 0;
    bool degraded_ = false;

    static uint64_t mix64(uint64_t x) {
        x ^= x >> 30;
        x *= UINT64_C(0xbf58476d1ce4e5b9);
        x ^= x >> 27;
        x *= UINT64_C(0x94d049bb133111eb);
        x ^= x >> 31;
        return x;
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
            size_t idx = static_cast<size_t>(mix64(cellPfn(cells_[i]))) & mask;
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
            const size_t ideal = static_cast<size_t>(mix64(cellPfn(cells_[cur]))) & mask;
            const size_t dist_cur = (cur - ideal) & mask;
            const size_t dist_hole = (hole - ideal) & mask;
            if (dist_hole < dist_cur) {
                cells_[hole] = cells_[cur];
                hole = cur;
            }
        }
        cells_[hole] = Cell{};
    }

public:
    NativeAdrenoPhysPageIndex() = default;
    ~NativeAdrenoPhysPageIndex() = default;
    NativeAdrenoPhysPageIndex(const NativeAdrenoPhysPageIndex &) = delete;
    NativeAdrenoPhysPageIndex &operator=(const NativeAdrenoPhysPageIndex &) = delete;

    bool insert(uint64_t pfn, uint32_t slot, uint32_t *existing_slot = nullptr) {
        pfn &= kPfnMask;
        if (!capacity_ || (used_ + 1) * 10 >= capacity_ * 7) {
            if (!grow()) { degraded_ = true; return false; }
        }
        const size_t mask = capacity_ - 1;
        size_t idx = static_cast<size_t>(mix64(pfn)) & mask;
        for (;;) {
            Cell &c = cells_[idx];
            const uint32_t cnt = cellCount(c);
            if (!cnt) {
                c.pfn_and_count = pfn | (UINT64_C(1) << kCountShift);
                c.first_slot = slot;
                c.reserved = 0;
                ++used_;
                return true;
            }
            if (cellPfn(c) == pfn) {
                if (existing_slot) *existing_slot = c.first_slot;
                if (cnt == 1) ++aliased_pages_;
                if (cnt >= kCountMax) {
                    c.pfn_and_count = pfn | (static_cast<uint64_t>(kCountSaturated) << kCountShift);
                    degraded_ = true;
                } else {
                    c.pfn_and_count = pfn | (static_cast<uint64_t>(cnt + 1) << kCountShift);
                }
                return true;
            }
            idx = (idx + 1) & mask;
        }
    }

    void erase(uint64_t pfn) {
        if (!cells_ || !capacity_) return;
        pfn &= kPfnMask;
        const size_t mask = capacity_ - 1;
        size_t idx = static_cast<size_t>(mix64(pfn)) & mask;
        for (;;) {
            Cell &c = cells_[idx];
            const uint32_t cnt = cellCount(c);
            if (!cnt) return;
            if (cellPfn(c) == pfn) {
                if (cnt == kCountSaturated) return;
                if (cnt == 2 && aliased_pages_) --aliased_pages_;
                if (cnt > 1) {
                    c.pfn_and_count = pfn | (static_cast<uint64_t>(cnt - 1) << kCountShift);
                } else {
                    eraseAt(idx);
                    --used_;
                }
                return;
            }
            idx = (idx + 1) & mask;
        }
    }

    uint32_t refCount(uint64_t pfn) const {
        if (!cells_ || !capacity_) return 0;
        pfn &= kPfnMask;
        const size_t mask = capacity_ - 1;
        size_t idx = static_cast<size_t>(mix64(pfn)) & mask;
        for (;;) {
            const Cell &c = cells_[idx];
            const uint32_t cnt = cellCount(c);
            if (!cnt) return 0;
            if (cellPfn(c) == pfn) return cnt;
            idx = (idx + 1) & mask;
        }
    }

    bool hasAlias() const { return degraded_ || aliased_pages_ != 0; }
    size_t aliasedPages() const { return aliased_pages_; }
    bool degraded() const { return degraded_; }

    void release() {
        if (cells_) IODeleteData(cells_, Cell, capacity_);
        cells_ = nullptr;
        capacity_ = used_ = aliased_pages_ = 0;
        degraded_ = false;
    }
};
#endif
