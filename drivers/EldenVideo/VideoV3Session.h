// SPDX-License-Identifier: BSD-2-Clause-Patent
// EldenVideo V3: Portable SM8750 Iris VPU 3.5 HFI Gen2 H.264 single-frame IDR
// hardware decode kernel self-test & NV12 pixel verification engine.
//
// Cross-checked against SM8750 Iris VPU 3.5 HFI Gen2 reference (PianoVideo/VideoSession.h,
// VideoBuffers.h, VideoArena.h, VideoFixture.h). Pure scalar integer math (zero FP/SIMD).
#pragma once

#include <stddef.h>
#include <stdint.h>
#include "VideoV2Core.h"

namespace eldenvideo {
namespace v3 {

using namespace eldenvideo::v2;

// ---------------------------------------------------------------------------
// Embedded 320x240 Constrained-Baseline H.264 Annex-B IDR (SPS + PPS + IDR)
// Constant Y=64, Cb(U)=96, Cr(V)=160, 288 bytes.
// Active NV12 (320x240 Y + 320x120 UV = 115200 bytes) SHA256 = kGoldenSha256.
// ---------------------------------------------------------------------------
constexpr uint8_t kAccessUnit[] = {
    0x00, 0x00, 0x00, 0x01, 0x67, 0x42, 0xc0, 0x0d, 0xdc, 0x14, 0x1f, 0xa1, 0x00, 0x00, 0x03, 0x00,
    0x01, 0x00, 0x00, 0x03, 0x00, 0x02, 0x0f, 0x14, 0x2b, 0x80, 0x00, 0x00, 0x00, 0x01, 0x68, 0xce,
    0x06, 0xcb, 0x20, 0x00, 0x00, 0x01, 0x65, 0x88, 0x84, 0x3f, 0x11, 0x8a, 0x00, 0x02, 0x34, 0xf1,
    0xc0, 0x00, 0x41, 0xc6, 0x38, 0x00, 0x08, 0x37, 0x49, 0xc9, 0xc9, 0xc9, 0xc9, 0xc9, 0xc9, 0xc9,
    0xc9, 0xc9, 0xc9, 0xc9, 0xc9, 0xc9, 0xc9, 0xc9, 0xc9, 0xc9, 0xc9, 0xd7, 0x5d, 0x75, 0xd7, 0x5d,
    0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75,
    0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7,
    0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d,
    0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75,
    0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7,
    0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d,
    0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75,
    0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7,
    0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d,
    0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75,
    0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7,
    0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d,
    0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xd7, 0x5d, 0x75, 0xe0,
};
constexpr char kAuSha256[] = "ed63e8ee3deeb819b059f5c8346f66da0592b1922eec0198a47a6efa33f96923";
constexpr char kGoldenSha256[] = "bd230ec4a9cd22c274831d1b526c43d3ceb39a089257c3cb4114fbea0a8102dc";

constexpr uint32_t kWidth = 320u;
constexpr uint32_t kHeight = 240u;
constexpr uint32_t kStride = 384u;
constexpr uint32_t kScanlines = 256u;
constexpr uint32_t kUvOffset = 98304u; // 384 * 256
constexpr uint32_t kActiveNv12Bytes = kWidth * kHeight * 3u / 2u; // 115200

// ---------------------------------------------------------------------------
// HFI Gen2 session command / property constants
// ---------------------------------------------------------------------------
constexpr uint32_t kCmdOpen = 0x01000003u;
constexpr uint32_t kCmdClose = 0x01000004u;
constexpr uint32_t kCmdStart = 0x01000005u;
constexpr uint32_t kCmdStop = 0x01000006u;
constexpr uint32_t kCmdDrain = 0x01000007u;
constexpr uint32_t kCmdResume = 0x01000008u;
constexpr uint32_t kCmdBuffers = 0x01000009u;
constexpr uint32_t kCmdSubscribe = 0x0100000bu;
constexpr uint32_t kCmdSettings = 0x0100000cu;

constexpr uint32_t kSessionId = 0x45563301u; // "EV3\x01"
constexpr uint64_t kTimestamp = 1000000ull;

constexpr uint32_t kPscIds[10] = {
    0x0300015bu, 0x03000103u, 0x03000105u, 0x0300010fu, 0x03000120u,
    0x03000124u, 0x03000128u, 0x03000107u, 0x03000108u, 0x03000155u,
};

// ---------------------------------------------------------------------------
// Compact 32 MiB session arena layout (IOVA 0x80400000..0x82400000)
// ---------------------------------------------------------------------------
constexpr uint32_t kArenaBase = kIovaBase + kUcRegionBytes;          // 0x80400000
constexpr uint32_t kArenaBytes = vsmmu::kArenaL3Pages * 2u * 1024u * 1024u; // 32 MiB
constexpr unsigned kArenaPages = kArenaBytes / 4096u;                // 8192 pages
constexpr unsigned kMaxN = 16u;
constexpr unsigned kMaxSlots = 48u;

constexpr uint32_t kInputBytes = 7077888u;
constexpr uint32_t kPersistBytes = 498176u;
constexpr uint32_t kRawBytes = 147456u;
constexpr uint32_t kDpbBytes = 155648u;

enum BufferType : uint32_t {
    kBufBitstream = 1u,
    kBufRaw = 2u,
    kBufPartial = 5u,
    kBufDpb = 6u,
    kBufBin = 7u,
    kBufLine = 8u,
    kBufComv = 10u,
    kBufNonComv = 11u,
    kBufPersist = 12u,
};

constexpr uint32_t kScratchType[5] = {kBufBin, kBufComv, kBufNonComv, kBufLine, kBufPartial};

constexpr uint32_t comvBytes(unsigned n) { return 43008u * n + 512u; }

constexpr uint32_t scratchBytes(unsigned i, unsigned n) {
    return i == 0u ? 5652480u
         : i == 1u ? comvBytes(n)
         : i == 2u ? 557056u
         : i == 3u ? 685824u
         : i == 4u ? 196608u
                   : 0u;
}

struct Buffer {
    uint32_t type = 0u, index = 0u, off = 0u, capacity = 0u, size = 0u, port = 0u;
    bool queued = false, pendingRelease = false, readonly = false, released = false;
    uint32_t iova() const { return kArenaBase + off; }
};

struct ArenaLayout {
    Buffer buf[kMaxSlots] = {};
    unsigned used = 0u;
    uint32_t bytes = 0u;

    bool add(uint32_t type, unsigned index, uint32_t capacity, uint32_t port) {
        const uint64_t off = (static_cast<uint64_t>(bytes) + 16383ull) & ~16383ull;
        const uint64_t end = off + ((static_cast<uint64_t>(capacity) + 16383ull) & ~16383ull) + 16384ull;
        if (!capacity || used >= kMaxSlots || end > kArenaBytes) return false;
        Buffer &b = buf[used++];
        b = Buffer{};
        b.type = type;
        b.index = index;
        b.off = static_cast<uint32_t>(off);
        b.capacity = capacity;
        b.size = capacity;
        b.port = port;
        bytes = static_cast<uint32_t>(end);
        return true;
    }

    bool init() {
        used = 0u;
        bytes = 0u;
        if (!add(kBufBitstream, 0u, kInputBytes, 1u) || !add(kBufPersist, 0u, kPersistBytes, 0u)) return false;
        for (unsigned set = 0u; set < 2u; ++set) {
            for (unsigned i = 0u; i < 5u; ++i) {
                if (!add(kScratchType[i], set, scratchBytes(i, kMaxN), 1u)) return false;
            }
        }
        for (unsigned i = 0u; i < kMaxN; ++i) {
            if (!add(kBufDpb, i, kDpbBytes, 2u) || !add(kBufRaw, i, kRawBytes, 2u)) return false;
        }
        return used == 2u + 10u + 2u * kMaxN;
    }

    Buffer *find(uint32_t type, uint32_t index) {
        for (unsigned i = 0u; i < used; ++i) {
            if (buf[i].type == type && buf[i].index == index) return &buf[i];
        }
        return nullptr;
    }

    bool mapped(unsigned page) const {
        if (page >= kArenaPages) return false;
        const uint32_t off = page * 4096u;
        for (unsigned i = 0u; i < used; ++i) {
            if (off >= buf[i].off && off - buf[i].off < ((static_cast<uint64_t>(buf[i].capacity) + 4095ull) & ~4095ull)) {
                return true;
            }
        }
        return false;
    }
};

// ---------------------------------------------------------------------------
// SMMU arena page-table map & unmap (inside existing bank, after UC 4 MiB)
// ---------------------------------------------------------------------------
inline bool buildArenaTables(vsmmu::Tables &t, const ArenaLayout &layout, const uint64_t *pages) {
    if (!t.cpu || t.pageCount != vsmmu::kSessionTablePages || !pages || layout.bytes > kArenaBytes) return false;
    static_assert(((kArenaBase >> 21) & 511u) + vsmmu::kArenaL3Pages <= 512u, "arena fits in L2");
    for (unsigned i = 0u; i < kArenaPages; ++i) {
        if (!layout.mapped(i)) continue;
        if ((pages[i] & 0xfffu) || pages[i] < kXnuDramBase || pages[i] >= kXnuDramEnd) return false;
    }
    uint64_t *l2 = t.cpu + 512u;
    for (unsigned i = 0u; i < vsmmu::kArenaL3Pages; ++i) {
        l2[((kArenaBase >> 21) & 511u) + i] = vsmmu::tableDesc(t.pa + static_cast<uint64_t>(vsmmu::kTablePages + i) * 4096u);
    }
    for (unsigned i = 0u; i < kArenaPages; ++i) {
        t.cpu[vsmmu::kTablePages * 512u + i] = layout.mapped(i) ? vsmmu::pageDesc(pages[i]) : 0u;
    }
    for (unsigned i = 0u; i < kArenaPages; ++i) {
        const uint64_t want = layout.mapped(i) ? pages[i] : 0u;
        if (vsmmu::walk(t, kArenaBase + 4096u * i) != want) return false;
    }
    return vsmmu::walk(t, kArenaBase + kArenaBytes) == 0u;
}

inline void clearArenaTables(vsmmu::Tables &t) {
    if (!t.cpu || t.pageCount != vsmmu::kSessionTablePages) return;
    uint64_t *l2 = t.cpu + 512u;
    for (unsigned i = 0u; i < vsmmu::kArenaL3Pages; ++i) {
        l2[((kArenaBase >> 21) & 511u) + i] = 0u;
    }
    for (unsigned i = 0u; i < kArenaPages; ++i) {
        t.cpu[vsmmu::kTablePages * 512u + i] = 0u;
    }
}

// ---------------------------------------------------------------------------
// Pure-scalar NV12 active-pixel traversal, CRC32 & stats
// ---------------------------------------------------------------------------
template <class Update>
inline void traverseActiveNv12(const volatile uint8_t *base, Update update) {
    uint8_t row[kWidth];
    for (unsigned plane = 0u; plane < 2u; ++plane) {
        const unsigned rows = plane ? (kHeight / 2u) : kHeight;
        const uint32_t planeOff = plane ? kUvOffset : 0u;
        for (unsigned y = 0u; y < rows; ++y) {
            const uint32_t off = planeOff + kStride * y;
            for (unsigned x = 0u; x < kWidth; ++x) row[x] = base[off + x];
            update(row, kWidth);
        }
    }
}

inline uint32_t crc32Update(uint32_t crc, const uint8_t *data, uint32_t len) {
    crc = ~crc;
    for (uint32_t i = 0u; i < len; ++i) {
        crc ^= data[i];
        for (unsigned b = 0u; b < 8u; ++b) {
            crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1u)));
        }
    }
    return ~crc;
}

inline void hexDigest(const uint8_t digest[32], char text[65]) {
    const char hex[] = "0123456789abcdef";
    for (unsigned i = 0u; i < 32u; ++i) {
        text[2u * i] = hex[digest[i] >> 4];
        text[2u * i + 1u] = hex[digest[i] & 15u];
    }
    text[64] = '\0';
}

inline bool sameText64(const char *a, const char *b) {
    for (unsigned i = 0u; i < 65u; ++i) {
        if (a[i] != b[i]) return false;
    }
    return true;
}

struct Nv12Stats {
    uint8_t yMin = 255u, yMax = 0u, yMean = 0u;
    uint8_t uMin = 255u, uMax = 0u, uMean = 0u;
    uint8_t vMin = 255u, vMax = 0u, vMean = 0u;
    uint32_t crc32 = 0u;
    char sha256[65] = {};
    bool goldenMatch = false;
    bool pixelValid = false;
};

inline Nv12Stats analyzeNv12(const volatile uint8_t *base) {
    Nv12Stats st{};
    uint64_t ySum = 0u, uSum = 0u, vSum = 0u;
    uint32_t crc = 0u;
    uint8_t row[kWidth];
    for (unsigned y = 0u; y < kHeight; ++y) {
        const uint32_t off = kStride * y;
        for (unsigned x = 0u; x < kWidth; ++x) {
            const uint8_t v = base[off + x];
            row[x] = v;
            if (v < st.yMin) st.yMin = v;
            if (v > st.yMax) st.yMax = v;
            ySum += v;
        }
        crc = crc32Update(crc, row, kWidth);
    }
    for (unsigned y = 0u; y < kHeight / 2u; ++y) {
        const uint32_t off = kUvOffset + kStride * y;
        for (unsigned x = 0u; x < kWidth; x += 2u) {
            const uint8_t u = base[off + x];
            const uint8_t v = base[off + x + 1u];
            row[x] = u;
            row[x + 1u] = v;
            if (u < st.uMin) st.uMin = u;
            if (u > st.uMax) st.uMax = u;
            if (v < st.vMin) st.vMin = v;
            if (v > st.vMax) st.vMax = v;
            uSum += u;
            vSum += v;
        }
        crc = crc32Update(crc, row, kWidth);
    }
    st.yMean = static_cast<uint8_t>(ySum / (kWidth * kHeight));
    st.uMean = static_cast<uint8_t>(uSum / ((kWidth / 2u) * (kHeight / 2u)));
    st.vMean = static_cast<uint8_t>(vSum / ((kWidth / 2u) * (kHeight / 2u)));
    st.crc32 = crc;
    // Valid non-zero pixels matching our constant Y=64, U=96, V=160 test vector (within +-2 tolerance, or exact)
    st.pixelValid = (st.yMean >= 62u && st.yMean <= 66u) &&
                    (st.uMean >= 94u && st.uMean <= 98u) &&
                    (st.vMean >= 158u && st.vMean <= 162u) &&
                    (st.yMax > 0u);
    return st;
}

// ---------------------------------------------------------------------------
// PSC & V3 Decode Report
// ---------------------------------------------------------------------------
struct Psc {
    uint32_t resolution = 0x014000f0u;
    uint32_t crop[2] = {0u, 0u};
    uint32_t depth = 0x00080008u;
    uint32_t coded = 1u;
    uint32_t n = 4u;
    uint32_t poc = 0u;
    uint32_t profile = 4u;
    uint32_t level = 18u;
    uint32_t color = 0x14000003u;
    uint32_t returned = 0u;

    uint32_t value(unsigned i) const {
        switch (i) {
        case 1u: return resolution;
        case 2u: return crop[0];
        case 3u: return depth;
        case 4u: return coded;
        case 5u: return n;
        case 6u: return poc;
        case 7u: return profile;
        case 8u: return level;
        case 9u: return color;
        default: return 0u;
        }
    }

    bool supported() const {
        return resolution == 0x014000f0u && crop[0] == 0u && crop[1] == 0u &&
               depth == 0x00080008u && coded == 1u && n >= 1u && n <= kMaxN &&
               (!(returned & (1u << 6)) || poc == 2u) &&
               (!(returned & (1u << 7)) || profile <= 1u) &&
               (!(returned & (1u << 8)) || level == 4u);
    }
};

struct DecodeReport {
    int rc = kOk;
    int closeRc = kOk;
    const char *failedStage = "none";
    uint32_t sessionId = kSessionId;
    Psc psc{};
    unsigned pscCount = 0u, etb = 0u, ebd = 0u, decoded = 0u, releases = 0u, rawReturns = 0u;
    uint32_t rawIndex = ~0u, filledLen = 0u;
    uint32_t errorType = 0u, errorFlags = 0u, errorPort = 0u;
    uint32_t smmuFsr = 0u, watchdog = 0u;
    uint64_t decodeUs = 0u;
    bool drainAck = false, last = false, stopRaw = false, stopInput = false, closed = false;
    bool arenaUnmapped = false, arenaFreed = false;
    Nv12Stats nv12{};
};

// ---------------------------------------------------------------------------
// HFI Gen2 H.264 Single-Frame Decode Self-Test Engine
// ---------------------------------------------------------------------------
template <class Bringup>
class SessionV3 {
public:
    Bringup &b;
    ArenaLayout layout{};
    DecodeReport rep{};
    volatile uint8_t *arena = nullptr;
    uint64_t *arenaPages = nullptr;

    explicit SessionV3(Bringup &bringup) : b(bringup) {}

    int run() {
        rep = DecodeReport{};
        if (!layout.init()) return fail("layout_init", kErrArgument);
        if (!b.hw.arenaAlloc(kArenaBytes, &arena, &arenaPages) || !arena || !arenaPages) {
            return fail("arena_alloc", kErrNoMemory);
        }
        if (!buildArenaTables(b.tables, layout, arenaPages)) {
            b.hw.arenaFree();
            arena = nullptr;
            arenaPages = nullptr;
            return fail("arena_tables", kErrSmmu);
        }
        b.hw.cleanToPoc(b.tables.cpu, static_cast<uint64_t>(b.tables.pageCount) * 4096u);
        if (!vsmmu::tlbSync(b.ops, b.plan.cb())) {
            clearArenaTables(b.tables);
            b.hw.cleanToPoc(b.tables.cpu, static_cast<uint64_t>(b.tables.pageCount) * 4096u);
            b.hw.arenaFree();
            arena = nullptr;
            arenaPages = nullptr;
            return fail("arena_tlbsync", kErrSmmu);
        }

        const uint64_t tStart = b.hw.nowUs();
        const int txRc = runTransaction();
        rep.decodeUs = b.hw.nowUs() - tStart;
        rep.psc = psc;
        const int clRc = runShutdown();
        rep.closeRc = clRc;

        // Unmap arena from SMMU & release DMA pages ONLY when SESSION_CLOSE ACKed cleanly
        if (rep.closed && clRc == kOk) {
            clearArenaTables(b.tables);
            b.hw.cleanToPoc(b.tables.cpu, static_cast<uint64_t>(b.tables.pageCount) * 4096u);
            if (vsmmu::tlbSync(b.ops, b.plan.cb())) {
                rep.arenaUnmapped = true;
                b.hw.arenaFree();
                arena = nullptr;
                arenaPages = nullptr;
                rep.arenaFreed = true;
            }
        }

        const vsmmu::Fault flt = vsmmu::readFault(b.plan, b.ops);
        rep.smmuFsr |= flt.fsr & vsmmu::kFsrFaults;
        if (rep.smmuFsr != 0u && rep.rc == kOk) {
            fail("smmu_fault", kErrFault);
        }
        if (rep.rc == kOk && txRc != kOk) rep.rc = txRc;
        if (rep.rc == kOk && clRc != kOk) {
            rep.rc = clRc;
            rep.failedStage = "session_close";
        }
        return rep.rc;
    }

private:
    Psc psc{};
    bool openSent = false, inputStarted = false, rawStarted = false, drainSent = false, closeSent = false, cleanup = false;
    uint32_t stopPending = 0u, picture = 0u;
    bool frameError = false;
    uint64_t deadline = 0u;
    const char *curStage = "init";

    int fail(const char *stage, int rc, uint32_t type = 0u, uint32_t flags = 0u, uint32_t port = 0u) {
        if (rep.rc == kOk) {
            rep.rc = rc;
            rep.failedStage = stage;
            rep.errorType = type;
            rep.errorFlags = flags;
            rep.errorPort = port;
        }
        return rc;
    }

    int tx(uint32_t type, uint32_t flags, uint32_t port, uint32_t payload,
           const uint32_t *data = nullptr, unsigned words = 0u, bool systemOpen = false) {
        if (words > hfi::kBufferWords - 16u) return fail(curStage, kErrHfi, type, flags, port);
        hfi::beginHeader(b.tx, systemOpen ? 0u : kSessionId, b.ids);
        hfi::addPacket(b.tx, type, flags, payload, data, words, b.ids, port);
        const int rc = b.sendHfi(b.tx[0]);
        return rc ? fail(curStage, rc, type, flags, port) : kOk;
    }

    int prop(uint32_t id, uint32_t val, uint32_t port, uint32_t payload = 1u) {
        return tx(id, 0u, port, payload, &val, 1u);
    }

    int propPair(uint32_t id, uint32_t a, uint32_t c, uint32_t port) {
        const uint32_t v[2] = {a, c};
        return tx(id, 0u, port, 13u, v, 2u);
    }

    int subscribe(unsigned port, bool properties) {
        uint32_t v[12] = {properties ? 2u : 1u};
        unsigned count = 1u;
        if (properties) {
            v[count++] = (port == 1u) ? 0x0300016au : 0x03000162u;
            if (port == 2u) v[count++] = 0x03000121u;
        } else {
            for (unsigned i = 0u; i < 10u; ++i) v[count++] = kPscIds[i];
        }
        return tx(kCmdSubscribe, 3u, port, 11u, v, count);
    }

    int queueBuffer(Buffer &buf, bool release = false, uint32_t dataSize = 0u) {
        if (!buf.size || buf.size > buf.capacity || buf.off > kArenaBytes - buf.capacity || dataSize > buf.size ||
            (release ? (!buf.queued || buf.pendingRelease || buf.readonly)
                     : (buf.queued || buf.pendingRelease || buf.readonly))) {
            return fail(curStage, kErrHfi, kCmdBuffers, 0u, buf.port);
        }
        uint32_t v[16] = {
            buf.type, buf.index, buf.iova(), 0u,
            0u, buf.size, 0u, dataSize,
            dataSize ? static_cast<uint32_t>(kTimestamp) : 0u,
            dataSize ? static_cast<uint32_t>(kTimestamp >> 32) : 0u,
            release ? 0x201u : 0x200u, 0u,
            0u, 0u, 0u, 0u,
        };
        if (release) buf.pendingRelease = true;
        else { buf.queued = true; buf.released = false; }
        const int rc = tx(kCmdBuffers, release ? 3u : 1u, buf.port, 5u, v, 16u);
        if (rc != kOk) {
            if (release) buf.pendingRelease = false;
            else buf.queued = false;
        }
        return rc;
    }

    int queueScratch(unsigned set, unsigned n) {
        if (!n || n > kMaxN || prop(0x03000193u, n, 1u) != kOk) {
            return rep.rc ? rep.rc : fail(curStage, kErrHfi);
        }
        for (unsigned i = 0u; i < 5u; ++i) {
            Buffer *sb = layout.find(kScratchType[i], set);
            if (!sb) return fail(curStage, kErrHfi);
            sb->size = scratchBytes(i, n);
            if (!sb->size || sb->size > sb->capacity) return fail(curStage, kErrHfi);
            if (queueBuffer(*sb) != kOk) return rep.rc;
        }
        return kOk;
    }

    bool validateRx(const uint32_t *pkt, uint32_t bytes) {
        if (!hfi::validFraming(pkt, bytes)) return false;
        uint32_t at = kHfiHeaderBytes;
        for (unsigned i = 0u; i < pkt[7]; ++i) {
            const uint32_t *p = pkt + at / 4u;
            if (p[4] > 2u) return false;
            if (p[1] == kCmdBuffers && (p[3] != 5u || p[0] < 96u)) return false;
            at += p[0];
        }
        return at == bytes;
    }

    void handleCompletion(const uint32_t *p) {
        const uint32_t *v = p + 8u;
        Buffer *buf = layout.find(v[0], v[1]);
        if (!buf || !buf->queued || buf->port != p[4] || v[2] != buf->iova() || v[3] || v[4] ||
            v[5] > buf->size || v[6] > v[5] || v[7] > v[5] - v[6]) {
            fail(curStage, kErrHfi, kCmdBuffers, p[2], p[4]);
            return;
        }
        if (buf->pendingRelease) {
            if (!(v[10] & 1u) || (v[10] & 0x10u)) {
                fail(curStage, kErrHfi, kCmdBuffers, v[10], p[4]);
                return;
            }
            buf->pendingRelease = false;
            buf->queued = false;
            buf->released = true;
            buf->readonly = false;
            ++rep.releases;
            return;
        }
        if (v[10] & 1u) {
            fail(curStage, kErrHfi, kCmdBuffers, v[10], p[4]);
            return;
        }
        buf->readonly = (v[10] & 0x10u) != 0u;
        if (buf->type == kBufBitstream) {
            if (++rep.ebd != 1u) {
                fail(curStage, kErrHfi, kCmdBuffers, v[10], p[4]);
                return;
            }
            buf->queued = false;
            return;
        }
        if (buf->type != kBufRaw) return;

        buf->queued = false;
        ++rep.rawReturns;
        if (v[10] & 0x20000000u) {
            fail(curStage, kErrHfi, kCmdBuffers, v[10], p[4]);
            return;
        }
        if (v[10] & 0x10000000u) {
            if (!drainSent) {
                fail(curStage, kErrHfi, kCmdBuffers, v[10], p[4]);
                return;
            }
            rep.last = true;
        }
        if (v[7] == 0u) {
            if (!(v[10] & 0x10000000u) && !cleanup) fail(curStage, kErrHfi, kCmdBuffers, v[10], p[4]);
            return;
        }
        if (cleanup || !rawStarted || v[6] != 0u ||
            v[8] != static_cast<uint32_t>(kTimestamp) || v[9] != static_cast<uint32_t>(kTimestamp >> 32) ||
            frameError || !(picture & 1u) || (picture & 0x40u) || ++rep.decoded != 1u) {
            fail(curStage, kErrHfi, kCmdBuffers, v[10], p[4]);
            return;
        }
        b.hw.barrier();
        rep.rawIndex = buf->index;
        rep.filledLen = v[7];
        rep.nv12 = analyzeNv12(arena + buf->off);
        b.hw.hashActiveNv12(arena + buf->off, rep.nv12.sha256);
        rep.nv12.goldenMatch = sameText64(rep.nv12.sha256, kGoldenSha256);
        if (!rep.nv12.goldenMatch || !rep.nv12.pixelValid) {
            fail("nv12_verify", kErrHfi, kCmdBuffers, v[10], p[4]);
        }
    }

    int receive(const uint32_t *pkt, uint32_t bytes) {
        if (!validateRx(pkt, bytes)) return fail(curStage, kErrHfi);
        for (uint32_t at = kHfiHeaderBytes; at < bytes; at += pkt[at / 4u]) {
            const uint32_t *p = pkt + at / 4u;
            if ((p[2] & kHfiFwSystemError) || (p[1] > kHfiSysErrorBegin && p[1] < kHfiSysErrorEnd)) {
                return fail(curStage, kErrSysError, p[1], p[2], p[4]);
            }
        }
        if (pkt[1] == 0u) {
            for (uint32_t at = kHfiHeaderBytes; at < bytes; at += pkt[at / 4u]) {
                const uint32_t *p = pkt + at / 4u;
                if (p[2] & 4u) return fail(curStage, kErrHfi, p[1], p[2], p[4]);
            }
            return kOk;
        }
        if (pkt[1] != kSessionId || rep.closed) return fail(curStage, kErrHfi, 0u, pkt[1], 0u);

        bool hasPsc = false;
        for (uint32_t at = kHfiHeaderBytes; at < bytes; at += pkt[at / 4u]) {
            if (pkt[at / 4u + 1u] == kCmdSettings && pkt[at / 4u + 4u] == 1u) hasPsc = true;
        }
        if (hasPsc) {
            if (rep.pscCount > 0u) return fail(curStage, kErrHfi, kCmdSettings, 0u, 1u);
            psc = Psc{};
        }
        picture = 0u;
        frameError = false;

        for (uint32_t at = kHfiHeaderBytes; at < bytes; at += pkt[at / 4u]) {
            const uint32_t *p = pkt + at / 4u;
            if (p[1] > 0x04000000u && p[1] < 0x04ffffffu) fail(curStage, kErrHfi, p[1], p[2], p[4]);
        }

        for (unsigned pass = 0u; pass < 4u; ++pass) {
            for (uint32_t at = kHfiHeaderBytes; at < bytes; at += pkt[at / 4u]) {
                const uint32_t *p = pkt + at / 4u;
                const uint32_t type = p[1], flags = p[2], port = p[4];
                if (pass == 0u) {
                    if (flags & 4u) fail(curStage, kErrHfi, type, flags, port);
                    continue;
                }
                const bool kind = (pass == 1u) ? (type > 0x06000000u && type < 0x06ffffffu)
                                : (pass == 2u) ? (type > 0x03000000u && type < 0x03ffffffu)
                                               : (type > 0x01000000u && type < 0x01ffffffu);
                if (!kind) continue;
                if (pass == 1u) {
                    if (type == 0x06000001u || type == 0x06000002u || type == 0x06000004u) {
                        frameError = true;
                        fail(curStage, kErrHfi, type, flags, port);
                    } else if (type == 0x06000006u) {
                        if (!drainSent) fail(curStage, kErrHfi, type, flags, port);
                        else rep.last = true;
                    } else if (type == 0x06000007u) {
                        fail(curStage, kErrHfi, type, flags, port);
                    }
                } else if (pass == 2u) {
                    if (flags & 2u) continue;
                    if (p[0] < 36u) { fail(curStage, kErrHfi, type, flags, port); continue; }
                    if (hasPsc && port == 1u) {
                        for (unsigned i = 1u; i < 10u; ++i) {
                            if (type != kPscIds[i]) continue;
                            if (i == 2u && p[0] < 40u) { fail(curStage, kErrHfi, type, flags, port); break; }
                            psc.returned |= 1u << i;
                            switch (i) {
                            case 1u: psc.resolution = p[8]; break;
                            case 2u: psc.crop[0] = p[8]; psc.crop[1] = p[9]; break;
                            case 3u: psc.depth = p[8]; break;
                            case 4u: psc.coded = p[8]; break;
                            case 5u: psc.n = p[8]; break;
                            case 6u: psc.poc = p[8]; break;
                            case 7u: psc.profile = p[8]; break;
                            case 8u: psc.level = p[8]; break;
                            case 9u: psc.color = p[8]; break;
                            }
                        }
                    }
                    if (type == 0x03000162u && port == 2u) picture = p[8];
                } else {
                    if (rep.rc != kOk && !cleanup) continue;
                    if (type == kCmdSettings) {
                        if (port != 1u || rep.pscCount > 0u || !psc.supported()) {
                            fail("psc_validate", kErrHfi, type, flags, port);
                            continue;
                        }
                        ++rep.pscCount;
                    } else if (type == kCmdBuffers) {
                        handleCompletion(p);
                    } else if (type == kCmdDrain) {
                        if (!drainSent || port != 1u || !(flags & 1u)) fail(curStage, kErrHfi, type, flags, port);
                        else rep.drainAck = true;
                    } else if (type == kCmdStop) {
                        if (stopPending != port || !port || !(flags & 1u)) {
                            fail(curStage, kErrHfi, type, flags, port);
                        } else {
                            if (port == 2u) rep.stopRaw = true;
                            else rep.stopInput = true;
                            stopPending = 0u;
                        }
                    } else if (type == kCmdClose) {
                        if (!closeSent || port != 0u || !(flags & 1u)) fail(curStage, kErrHfi, type, flags, port);
                        else rep.closed = true;
                    }
                }
            }
        }
        return rep.rc;
    }

    int pump() {
        int rc = kOk;
        for (unsigned n = 0u; n < 64u; ++n) {
            uint32_t bytes = 0u;
            const int rrc = hfi::readPacket(b.mem, hfi::kMsgq, b.rx, sizeof(b.rx), &bytes, [this] { b.hw.barrier(); });
            if (rrc == 1) break;
            if (rrc != 0) {
                rc = fail(curStage, kErrHfi);
                break;
            }
            const int got = receive(b.rx, bytes);
            if (got != kOk) rc = got;
        }
        b.drainDebug();
        if (b.power.controllerReadable()) {
            const uint32_t irq = b.ops.rd(kIrisBase + kWrapperIntrStatus);
            if (irq & (1u << 3)) {
                rep.watchdog = 1u;
                rc = fail(curStage, kErrWatchdog);
            }
        }
        const vsmmu::Fault flt = vsmmu::readFault(b.plan, b.ops);
        rep.smmuFsr |= flt.fsr & vsmmu::kFsrFaults;
        if (flt.fsr & vsmmu::kFsrFaults) rc = fail(curStage, kErrFault);
        if (!cleanup && b.hw.nowUs() >= deadline) rc = fail(curStage, kErrHfiTimeout);
        return rc;
    }

    template <class Done>
    int waitUntil(Done done, unsigned timeoutMs = 1500u) {
        const uint64_t until = b.hw.nowUs() + static_cast<uint64_t>(timeoutMs) * 1000ull;
        for (;;) {
            const int rc = pump();
            if (rc != kOk && !cleanup) return rc;
            if (done()) return kOk;
            if (b.hw.nowUs() >= until) return fail(curStage, kErrHfiTimeout);
            b.hw.sleepMs(1);
        }
    }

    int waitConsumed() {
        const uint32_t target = b.mem.ld(hfi::qhdr(hfi::kCmdq) + hfi::kQWrite);
        return waitUntil([this, target] { return b.mem.ld(hfi::qhdr(hfi::kCmdq) + hfi::kQRead) == target; }, 1000u);
    }

    int runTransaction() {
        deadline = b.hw.nowUs() + 8000000ull; // 8s total bounded budget
        curStage = "session_open";
        const uint32_t sid = kSessionId;
        if (tx(kCmdOpen, 3u, 0u, 1u, &sid, 1u, true) != kOk) return rep.rc;
        openSent = true;
        if (waitConsumed() != kOk) return rep.rc;

        curStage = "input_config";
        if (prop(0x03000100u, 1u, 0u, 9u) != kOk || prop(0x03000168u, 0u, 1u) != kOk) return rep.rc;
        for (unsigned i = 1u; i < 10u; ++i) {
            if (i == 2u) {
                if (propPair(kPscIds[i], psc.crop[0], psc.crop[1], 1u) != kOk) return rep.rc;
            } else {
                const uint32_t pl = (i == 7u || i == 8u) ? 9u : (i == 9u ? 10u : 1u);
                if (prop(kPscIds[i], psc.value(i), 1u, pl) != kOk) return rep.rc;
            }
        }
        if (prop(0x03000107u, 4u, 2u, 9u) != kOk || prop(0x03000108u, 18u, 2u, 9u) != kOk ||
            prop(0x03000169u, 1u, 1u) != kOk || prop(0x03000123u, 64u, 1u) != kOk ||
            prop(0x0300010au, 1u, 0u) != kOk || prop(0x0300010bu, 4u, 0u) != kOk ||
            queueBuffer(*layout.find(kBufPersist, 0u)) != kOk ||
            queueScratch(0u, 4u) != kOk ||
            subscribe(1u, false) != kOk || subscribe(1u, true) != kOk) {
            return rep.rc;
        }

        curStage = "input_start";
        inputStarted = true;
        if (tx(kCmdStart, 3u, 1u, 0u) != kOk || waitConsumed() != kOk) return rep.rc;

        curStage = "first_psc";
        Buffer *input = layout.find(kBufBitstream, 0u);
        for (unsigned i = 0u; i < sizeof(kAccessUnit); ++i) arena[input->off + i] = kAccessUnit[i];
        b.hw.barrier();
        ++rep.etb;
        if (queueBuffer(*input, false, static_cast<uint32_t>(sizeof(kAccessUnit))) != kOk ||
            waitUntil([this] { return rep.pscCount == 1u; }, 2000u) != kOk) {
            return rep.rc;
        }

        curStage = "output_reconfig";
        if (prop(0x03000184u, 1u, 2u) != kOk ||
            prop(0x03000101u, 1u, 2u, 9u) != kOk ||
            propPair(0x03000104u, (kStride << 16) | kScanlines, (kStride << 16) | ((kScanlines / 2u + 15u) & ~15u), 2u) != kOk) {
            return rep.rc;
        }
        for (unsigned i = 0u; i < 5u; ++i) {
            if (queueBuffer(*layout.find(kScratchType[i], 0u), true) != kOk) return rep.rc;
        }
        if (queueScratch(1u, psc.n) != kOk || prop(0x0300010au, 1u, 0u) != kOk || prop(0x0300010bu, 4u, 0u) != kOk) {
            return rep.rc;
        }
        const uint32_t cause = kCmdSettings;
        if (tx(kCmdResume, 3u, 1u, 1u, &cause, 1u) != kOk || subscribe(2u, false) != kOk) return rep.rc;
        for (unsigned i = 1u; i < 10u; ++i) {
            if (i == 2u) {
                if (propPair(kPscIds[i], psc.crop[0], psc.crop[1], 2u) != kOk) return rep.rc;
            } else if (prop(kPscIds[i], psc.value(i), 2u) != kOk) {
                return rep.rc;
            }
        }
        if (subscribe(2u, true) != kOk) return rep.rc;

        curStage = "output_start";
        rawStarted = true;
        if (tx(kCmdStart, 3u, 2u, 0u) != kOk || waitConsumed() != kOk) return rep.rc;

        const unsigned rawCount = (psc.n < 2u) ? 2u : psc.n;
        for (unsigned i = 0u; i < psc.n; ++i) {
            if (queueBuffer(*layout.find(kBufDpb, i)) != kOk) return rep.rc;
        }
        for (unsigned i = 0u; i < rawCount; ++i) {
            Buffer *rb = layout.find(kBufRaw, i);
            for (uint32_t j = 0u; j < kRawBytes; ++j) arena[rb->off + j] = 0xa5u;
            b.hw.barrier();
            if (queueBuffer(*rb) != kOk) return rep.rc;
        }

        curStage = "drain_wait";
        drainSent = true;
        if (tx(kCmdDrain, 7u, 1u, 0u) != kOk ||
            waitUntil([this] {
                return rep.decoded == 1u && rep.nv12.goldenMatch && rep.ebd == 1u &&
                       rep.drainAck && rep.last && rep.releases == 5u;
            }, 5000u) != kOk) {
            return rep.rc;
        }
        return kOk;
    }

    int runShutdown() {
        cleanup = true;
        int rc = kOk;
        if (rawStarted) {
            curStage = "stop_raw";
            stopPending = 2u;
            int got = tx(kCmdStop, 7u, 2u, 0u);
            if (got == kOk) got = waitUntil([this] { return rep.stopRaw; }, 1000u);
            if (got != kOk && rc == kOk) rc = got;
        }
        if (inputStarted) {
            curStage = "stop_input";
            stopPending = 1u;
            int got = tx(kCmdStop, 7u, 1u, 0u);
            if (got == kOk) got = waitUntil([this] { return rep.stopInput; }, 1000u);
            if (got != kOk && rc == kOk) rc = got;
        }
        if (openSent) {
            curStage = "session_close";
            closeSent = true;
            int got = tx(kCmdClose, 7u, 0u, 0u);
            if (got == kOk) got = waitUntil([this] { return rep.closed; }, 1000u);
            if (got != kOk && rc == kOk) rc = got;
        }
        const int late = pump();
        if (late != kOk && rc == kOk) rc = late;
        return rc;
    }
};

} // namespace v3
} // namespace eldenvideo
