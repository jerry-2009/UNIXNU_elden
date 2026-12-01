// SPDX-License-Identifier: BSD-2-Clause-Patent
// EldenVideo V2: Portable Qualcomm signed ELF32/ELF64 MDT/MBN parser and strict
// 0x9c300000..0x9cb00000 (8 MiB) carveout boundary verifier.
// Pure scalar, zero allocation, zero hardware dependency.
#pragma once

#include <stddef.h>
#include <stdint.h>
#include "VideoHw.h"

namespace eldenvideo {
namespace mdt {

constexpr unsigned kMaxSegments = 64u;
constexpr uint32_t kPtLoad = 1u;
constexpr uint32_t kTypeMask = 7u << 24;
constexpr uint32_t kTypeHash = 2u << 24;
constexpr uint32_t kRelocatable = 1u << 27;

enum Status : int {
    kOk = 0,
    kBadArg = -1,
    kTooSmall = -2,
    kNotElf = -3,
    kBadHeaders = -4,
    kTooMany = -5,
    kNoHash = -6,
    kNoSegments = -7,
    kOutside = -8,
};

struct Segment {
    uint64_t fileOffset = 0;
    uint64_t fileSize = 0;
    uint64_t memSize = 0;
    uint64_t paddr = 0;
    uint32_t flags = 0;
    uint8_t load = 0;
};

struct Image {
    uint8_t elf64 = 0;
    uint8_t relocatable = 0;
    uint32_t count = 0;
    int hashIndex = -1;
    uint64_t headerSize = 0;
    uint64_t hashFileOffset = 0;
    uint64_t minAddress = 0;
    uint64_t maxAddress = 0;
    uint64_t fileSize = 0;
    unsigned loadableCount = 0;
    uint64_t totalFileBytes = 0;
    Segment segments[kMaxSegments] = {};
};

inline uint16_t le16(const uint8_t *p) {
    return static_cast<uint16_t>(p[0] | (static_cast<uint16_t>(p[1]) << 8));
}
inline uint32_t le32(const uint8_t *p) {
    return static_cast<uint32_t>(le16(p)) | (static_cast<uint32_t>(le16(p + 2)) << 16);
}
inline uint64_t le64(const uint8_t *p) {
    return static_cast<uint64_t>(le32(p)) | (static_cast<uint64_t>(le32(p + 4)) << 32);
}
inline bool fits(uint64_t at, uint64_t len, uint64_t cap) {
    return at <= cap && len <= cap - at;
}

inline uint64_t metadataSize(const Image &img) {
    if (img.hashIndex < 0 || static_cast<uint32_t>(img.hashIndex) >= img.count) return 0u;
    return img.headerSize + img.segments[img.hashIndex].fileSize;
}

inline uint64_t spanBytes(const Image &img) {
    if (img.maxAddress < img.minAddress || img.maxAddress > UINT64_MAX - 0xfffu) return 0u;
    return ((img.maxAddress + 0xfffu) & ~0xfffull) - img.minAddress;
}

inline int place(const Image &img, unsigned index, uint64_t regionBase, uint64_t regionSize, uint64_t *offsetOut) {
    if (!offsetOut || index >= img.count || !img.segments[index].load) return kOutside;
    const Segment &s = img.segments[index];
    uint64_t at = 0u;
    if (img.relocatable) {
        if (s.paddr < img.minAddress) return kOutside;
        at = s.paddr - img.minAddress;
    } else {
        if (s.paddr < regionBase) return kOutside;
        at = s.paddr - regionBase;
    }
    if (!fits(at, s.memSize, regionSize)) return kOutside;
    if (s.fileSize && !fits(s.fileOffset, s.fileSize, img.fileSize)) return kOutside;
    *offsetOut = at;
    return kOk;
}

inline int parse(const uint8_t *bytes, uint64_t fileSize, Image *out) {
    if (!bytes || !out) return kBadArg;
    *out = Image{};
    out->fileSize = fileSize;
    if (fileSize < 52u) return kTooSmall;
    if (bytes[0] != 0x7fu || bytes[1] != 'E' || bytes[2] != 'L' || bytes[3] != 'F' || bytes[5] != 1u) {
        return kNotElf;
    }
    const bool elf64 = (bytes[4] == 2u);
    if (!elf64 && bytes[4] != 1u) return kNotElf;
    if (elf64 && fileSize < 64u) return kTooSmall;

    const uint64_t phoff = elf64 ? le64(bytes + 32) : le32(bytes + 28);
    const unsigned phentsize = elf64 ? le16(bytes + 54) : le16(bytes + 42);
    const unsigned phnum = elf64 ? le16(bytes + 56) : le16(bytes + 44);
    if (phentsize != (elf64 ? 56u : 32u) || phnum == 0u) return kBadHeaders;
    if (phnum > kMaxSegments) return kTooMany;
    if (!fits(phoff, static_cast<uint64_t>(phentsize) * phnum, fileSize)) return kBadHeaders;

    out->elf64 = elf64 ? 1u : 0u;
    out->count = phnum;

    uint64_t lo = UINT64_MAX;
    uint64_t hi = 0u;
    for (unsigned i = 0; i < phnum; ++i) {
        const uint8_t *p = bytes + phoff + static_cast<uint64_t>(i) * phentsize;
        Segment &s = out->segments[i];
        const uint32_t type = le32(p);
        if (elf64) {
            s.flags = le32(p + 4);
            s.fileOffset = le64(p + 8);
            s.paddr = le64(p + 24);
            s.fileSize = le64(p + 32);
            s.memSize = le64(p + 40);
        } else {
            s.fileOffset = le32(p + 4);
            s.paddr = le32(p + 12);
            s.fileSize = le32(p + 16);
            s.memSize = le32(p + 20);
            s.flags = le32(p + 24);
        }
        if ((s.flags & kTypeMask) == kTypeHash) {
            if (out->hashIndex < 0) out->hashIndex = static_cast<int>(i);
            continue;
        }
        if (type != kPtLoad || s.memSize == 0u) continue;
        if (s.fileSize > s.memSize) return kBadHeaders;
        if (s.paddr + s.memSize < s.paddr) return kBadHeaders;
        s.load = 1u;
        ++out->loadableCount;
        out->totalFileBytes += s.fileSize;
        if (s.flags & kRelocatable) out->relocatable = 1u;
        if (s.paddr < lo) lo = s.paddr;
        if (s.paddr + s.memSize > hi) hi = s.paddr + s.memSize;
    }
    if (out->hashIndex < 0) return kNoHash;
    if (out->loadableCount == 0u || hi == 0u) return kNoSegments;
    out->headerSize = out->segments[0].fileSize;
    if (out->headerSize == 0u ||
        !fits(0u, out->headerSize, fileSize) ||
        out->headerSize < phoff + static_cast<uint64_t>(phentsize) * phnum) {
        return kBadHeaders;
    }
    if (hi > UINT64_MAX - 0xfffu) return kBadHeaders;

    const Segment &hashSeg = out->segments[out->hashIndex];
    if (!fits(out->headerSize, hashSeg.fileSize, fileSize)) return kOutside;
    const uint64_t hashOff = (hashSeg.fileSize == fileSize - out->headerSize)
                                 ? out->headerSize
                                 : hashSeg.fileOffset;
    if (!fits(hashOff, hashSeg.fileSize, fileSize)) return kOutside;
    out->hashFileOffset = hashOff;
    out->minAddress = lo;
    out->maxAddress = hi;
    return kOk;
}

inline int validateCarveout(const Image &img, uint64_t regionBase = kCarveoutBase,
                            uint64_t regionSize = kCarveoutBytes) {
    if (img.loadableCount == 0u) return kNoSegments;
    if (img.relocatable) {
        const uint64_t span = spanBytes(img);
        if (span == 0u || span > regionSize) return kOutside;
    }
    for (unsigned i = 0; i < img.count; ++i) {
        if (!img.segments[i].load) continue;
        uint64_t off = 0u;
        if (place(img, i, regionBase, regionSize, &off) != kOk) return kOutside;
    }
    return kOk;
}

inline int extractMetadata(const Image &img, const uint8_t *bytes, uint64_t fileSize,
                           uint8_t *dst, uint64_t dstCap) {
    if (!bytes || !dst || img.hashIndex < 0 || static_cast<uint32_t>(img.hashIndex) >= img.count) {
        return kBadArg;
    }
    const uint64_t need = metadataSize(img);
    if (need == 0u || dstCap < need) return kTooSmall;
    const Segment &hashSeg = img.segments[img.hashIndex];
    if (!fits(0u, img.headerSize, fileSize) || !fits(img.hashFileOffset, hashSeg.fileSize, fileSize)) {
        return kOutside;
    }
    for (uint64_t i = 0; i < img.headerSize; ++i) dst[i] = bytes[i];
    for (uint64_t i = 0; i < hashSeg.fileSize; ++i) dst[img.headerSize + i] = bytes[img.hashFileOffset + i];
    return kOk;
}

} // namespace mdt
} // namespace eldenvideo
