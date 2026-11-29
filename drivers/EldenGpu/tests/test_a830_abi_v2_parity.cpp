/* SPDX-License-Identifier: MIT */
/* M3.1 Wave 3: A830 Kext ABI v2 Parity host unit test suite.
 * Covers all 5 test groups from lab/records/m3-1-abi-parity-blueprint.md:
 *   T1: Method 19 16B legacy vs 24B HasCpuTags dual-ABI dispatch + Method 20 stats
 *   T2: SurfaceGenTable 4-tuple (first_pa, mid_pa, last_pa, byte_len) & Partial-Alias guard
 *   T3: 'STAT' 64B seqlock snapshot, A830 single-ring parity & preemptDead keep-alive
 *   T4: Job::reset() trivial copyability & slot reuse invariants
 *   T5: A830 chip_id / vendor-id / ABI layout constants
 * Host/model evidence only; no device IO, no hardware claims. */
#include "XnuMemoryFixture.h"
#include "NativeAdrenoABI.h"
#include "NativeAdrenoGlobalImportIndex.h"
#include "NativeAdrenoPhysPageIndex.h"
#include "NativeAdrenoUserClient.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

extern "C" int proc_selfpid() { return 42; }
extern "C" volatile uint32_t native_adreno_io_coherent;
extern "C" volatile uint32_t native_adreno_method_stats[24][4];
extern "C" { volatile uint32_t native_gpu_dcvs[15]; }

static unsigned long iterations = 0;
static int failures = 0;
#define CHECK(c) do { ++iterations; if (!(c)) { \
    std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); ++failures; } } while (0)

/* ---- Host doubles for NativeAdrenoCpu / kernel hooks ---- */
IOReturn NativeAdrenoQueryCpu4K(NativeAdrenoCpuState *out)
{ if (!out) std::abort(); *out = {}; return kIOReturnSuccess; }
IOReturn NativeAdrenoMaintainOwnedPages(void *mapping, size_t bytes, NativeAdrenoCacheOperation op)
{
    if (!(mapping && bytes && !(((uintptr_t)mapping | bytes) & 4095))) std::abort();
    if (!(op == NativeAdrenoClean || op == NativeAdrenoCleanInvalidate || op == NativeAdrenoInvalidate)) std::abort();
    ++fixture.cache_calls;
    return fixture.cache_calls == fixture.cache_fail_call ? kIOReturnIOError : kIOReturnSuccess;
}
IOReturn NativeAdrenoSetPagesCacheMode(const NativeAdrenoPhysicalSpan *spans, size_t count, bool)
{ return spans && count ? kIOReturnSuccess : kIOReturnBadArgument; }
IOReturn NativeAdrenoReassertWriteCombined(const NativeAdrenoPhysicalSpan *spans, size_t count, uint32_t *reset)
{ return spans && count && reset ? kIOReturnSuccess : kIOReturnBadArgument; }
IOReturn NativeAdrenoMaintainPhysicalPages(uint64_t physical, size_t bytes, NativeAdrenoCacheOperation op)
{
    if (!physical || !bytes || ((physical | bytes) & 4095) || op > NativeAdrenoInvalidate) std::abort();
    ++fixture.physical_calls; fixture.physical_bytes += bytes; return kIOReturnSuccess;
}
void NativeAdrenoNotePhase(unsigned, size_t) {}
bool NativeAdrenoPagesUncached(const NativeAdrenoPhysicalSpan *, size_t) { return false; }
extern "C" int PE_parse_boot_argn(const char *, void *, int) { return 0; }
extern "C" unsigned int native_pmap_user_mappings(ppnum_t, void **, uint64_t *, char *) { return 0; }
extern "C" uint64_t native_adreno_now_us(void) { return 1000; }
extern "C" void native_gpu_trace_record(uint32_t, uint32_t, const uint64_t *, uint32_t) {}

/* ---- Software SMMU / CP peers ---- */
#define SMMU_BYTES 0x40000
#define CB 0x22000
static uint32_t mmio[SMMU_BYTES / 4];
static struct { unsigned calls, fail_call, after; } mf;
static ArmSmmu4KIo smmuio;
static ArmSmmu4KStreamState streams;
static ArmSmmu4KStream routes[2] = {{2, 0}, {4, 1}};
static ArmSmmu4KStreamResult route_result;
static ArmSmmu4KContextConfig context;
static ArmSmmu4KContextImage context_image;
static int mevent(void) { return ++mf.calls == mf.fail_call; }
static int mread32(void *c, size_t at, uint32_t *v)
{ if (!(c == &mf && at % 4 == 0 && at <= SMMU_BYTES - 4)) return 1; if (mevent()) return 1; *v = mmio[at / 4]; return 0; }
static int mread64(void *c, size_t at, uint64_t *v)
{ if (!(c == &mf && at % 8 == 0 && at <= SMMU_BYTES - 8)) return 1; if (mevent()) return 1; std::memcpy(v, mmio + at / 4, 8); return 0; }
static int mwrite32(void *c, size_t at, uint32_t v)
{ if (!(c == &mf && at % 4 == 0 && at <= SMMU_BYTES - 4)) return 1; int f = mevent(); if (f && !mf.after) return 1; mmio[at / 4] = v; return f; }
static int mwrite64(void *c, size_t at, uint64_t v)
{ if (!(c == &mf && at % 8 == 0 && at <= SMMU_BYTES - 8)) return 1; int f = mevent(); if (f && !mf.after) return 1; std::memcpy(mmio + at / 4, &v, 8); return f; }
static int mbarrier(void *c) { if (!(c == &mf)) return 1; return mevent(); }

struct CpPeer {
    std::vector<uint32_t> regs;
    unsigned publish = 0, acquire = 0, barriers = 0;
    CpPeer() : regs(0x10000, 0) {}
};
static CpPeer cp;
static uint64_t clock_us = 1000;
static int cwrite(void *c, uint32_t reg, uint32_t v)
{ if (!(c == &cp && reg < cp.regs.size())) return 1; cp.regs[reg] = v; return 0; }
static int cread(void *c, uint32_t reg, uint32_t *v)
{ if (!(c == &cp && v && reg < cp.regs.size())) return 1; *v = cp.regs[reg]; return 0; }
static int cbarrier(void *c) { if (!(c == &cp)) return 1; ++cp.barriers; return 0; }
static int cpublish(void *c, const volatile uint32_t *w, size_t bytes)
{ if (!(c == &cp && w && (bytes == 32768 || bytes == 4096))) return 1; ++cp.publish; return 0; }
static int cacquire(void *c, volatile uint32_t *w, size_t bytes)
{ if (!(c == &cp && w && bytes == 4096)) return 1; ++cp.acquire; return 0; }
static uint64_t cnow(void *c) { if (!(c == &cp)) return 0; return clock_us; }
static int cidle(void *c) { if (!(c == &cp)) return 1; clock_us += 1000; return 0; }

static uint32_t ringmem[8192], fencemem[1024];
static NativeAdrenoRingIo ringio{&cp, cwrite, cread, cbarrier, nullptr, nullptr};
static NativeAdrenoRingCache ringcache{&cp, cpublish, cacquire};
static NativeAdrenoRingClock ringclock{&cp, cnow, cidle};

struct Harness {
    NativeAdrenoTablePages tables;
    ArmSmmu4KLiveArena arena;
    ArmSmmu4KLiveState state{};
    ArmSmmu4KLiveVisibility visibility;
    NativeAdrenoVm vm;
    NativeAdrenoRing ring;
    NativeAdrenoSubmit execbuf;
    NativeAdrenoUserClient client;
};

static void smmuReset(void)
{
    std::memset(mmio, 0, sizeof(mmio)); mf = {}; streams = (ArmSmmu4KStreamState){};
    smmuio = (ArmSmmu4KIo){&mf, SMMU_BYTES, mread32, mread64, mwrite32, mwrite64, mbarrier};
    mmio[0x20/4] = (1u << 30) | (1u << 27) | (4u << 9) | 8;
    mmio[0x24/4] = 0x40000010; mmio[0x28/4] = 0x1433; mmio[0] = 0x436;
    for (unsigned i = 0; i < 8; ++i) mmio[(0xc00 + 4*i)/4] = 0x20000;
    mmio[0x800/4] = 1u << 31 | 9; mmio[0xc00/4] = 3;
}

static int setupHarness(Harness &h)
{
    smmuReset(); cp = CpPeer{}; clock_us = 1000;
    std::memset(ringmem, 0, sizeof(ringmem)); std::memset(fencemem, 0, sizeof(fencemem));
    if (NativeAdrenoPrepareSmmuMemory(&h.tables, 32, 40, 0x800000, 65536, 0, 16, &h.arena, &h.state, &h.visibility))
        return kIOReturnBadArgument;
    context = ArmSmmu4KContextConfig{};
    context.lower = &h.arena.config;
    context.lower_tables = &h.state.tables;
    context.id0 = mmio[0x20/4];
    context.id2 = mmio[0x28/4];
    context.asid = 1;
    context.coherent_walk = 1;
    context.stall_on_fault = 0;
    context.continue_after_fault = 1;
    ArmSmmu4KContextConfig actual = context;
    if (ArmSmmu4KEncodeContext(&actual, &context_image) != ArmSmmu4KSuccess) return kIOReturnBadArgument;
    mmio[0x1008/4] = context_image.cbar; mmio[0x1808/4] = context_image.cba2r;
    mmio[CB/4] = context_image.sctlr; mmio[(CB + 0x10)/4] = context_image.tcr2; mmio[(CB + 0x30)/4] = context_image.tcr;
    std::memcpy(mmio + (CB + 0x20)/4, &context_image.ttbr0, 8);
    std::memcpy(mmio + (CB + 0x28)/4, &context_image.ttbr1, 8);
    mmio[(CB + 0x38)/4] = context_image.mair0;
    if (ArmSmmu4KAttachStreams(&smmuio, &streams, routes, 2, 2, &context, &route_result)) return kIOReturnBadArgument;
    NativeAdrenoVmRegion lower = {&h.tables, &h.arena, &h.state};
    if (h.vm.attach(&smmuio, &context, &streams, &lower, nullptr, 32, 1000)) return kIOReturnBadArgument;
    if (h.ring.attach(&ringio, &ringcache, ringmem, sizeof(ringmem), 0x100000, fencemem, sizeof(fencemem), 0x108000))
        return kIOReturnBadArgument;
    if (h.execbuf.attach(&h.vm, &h.ring)) return kIOReturnBadArgument;
    return h.client.open(NativeAdrenoAbiVersion, &h.vm, &h.execbuf, &h.ring, 32, 40);
}

static uint64_t allocAndMap(Harness &h, uint64_t iova, uint64_t bytes)
{
    NativeAdrenoAbiBoAlloc a{bytes, 12, 0};
    NativeAdrenoAbiBoAllocReply ar{};
    CHECK(h.client.allocBo(&a, &ar) == kIOReturnSuccess);
    NativeAdrenoAbiBoMap m{ar.handle, iova, 3, 0, 3, 0};
    NativeAdrenoAbiBoMapReply mr{};
    CHECK(h.client.mapBo(&m, &mr) == kIOReturnSuccess);
    return ar.handle;
}

static uint64_t importAndMap(Harness &h, uint64_t user_va, uint64_t iova, uint64_t bytes)
{
    NativeAdrenoAbiBoImport imp{user_va, bytes};
    NativeAdrenoAbiBoAllocReply ar{};
    void *fake_task = reinterpret_cast<void *>(uintptr_t(0x1000));
    CHECK(h.client.importBo(&imp, fake_task, &ar) == kIOReturnSuccess);
    NativeAdrenoAbiBoMap m{ar.handle, iova, 3, 0, 3, 0};
    NativeAdrenoAbiBoMapReply mr{};
    CHECK(h.client.mapBo(&m, &mr) == kIOReturnSuccess);
    return ar.handle;
}

static void simulatePublishStatus(const NativeAdrenoSubmit &submit, bool ok, bool interrupts,
                                  bool wake_by_irq, uint32_t fault_epoch, uint32_t suspends,
                                  NativeAdrenoSharedStatus *line)
{
    uint32_t submitted = 0, global_retired = 0, ring_retired[2] = {0, 0};
    const bool got = ok && submit.softwareFenceStatus(&submitted, &global_retired, ring_retired);
    const bool poisoned = !got || submit.poisoned();
    uint32_t flags = 0;
    if (poisoned) flags |= NativeAdrenoStatusPoisoned;
    else if (interrupts && wake_by_irq) flags |= NativeAdrenoStatusIrqRetire;
    if (submit.preemption() && !submit.preemptDead()) flags |= NativeAdrenoStatusPreemption;
    const uint32_t s = __atomic_load_n(&line->seq, __ATOMIC_RELAXED);
    __atomic_store_n(&line->seq, s + 1u, __ATOMIC_RELAXED);
    __atomic_thread_fence(__ATOMIC_RELEASE);
    line->magic = NativeAdrenoStatusPageMagic;
    line->version = NativeAdrenoStatusPageVer;
    line->flags = flags;
    line->submitted = submitted;
    line->global_retired = global_retired;
    line->ring_retired[0] = ring_retired[0];
    line->ring_retired[1] = ring_retired[1];
    line->fault_epoch = fault_epoch;
    line->suspends = suspends;
    line->recovery_epoch = submit.recoveryEpoch();
    __atomic_store_n(&line->seq, s + 2u, __ATOMIC_RELEASE);
}

static IOReturn fakeRestart(void *, NativeAdrenoRing *ring, uint32_t completed)
{
    fencemem[1] = completed;
    return ring ? ring->restart(completed) : kIOReturnBadArgument;
}

/* ---- T1: Method 19 16B legacy vs 24B HasCpuTags + Method 20 stats ---- */
static void testT1_DualAbiManifest(void)
{
    static_assert(sizeof(NativeAdrenoAbiSubmitAccess) == 24, "24B access");
    static_assert(sizeof(NativeAdrenoAbiSubmitAccessLegacy) == 16, "16B legacy access");
    static_assert(sizeof(NativeAdrenoAbiSubmitManifest) == 4080, "4080B manifest");
    static_assert(sizeof(NativeAdrenoAbiSurfaceGenQuery) == 8, "8B query");
    static_assert(sizeof(NativeAdrenoAbiSurfaceGenReply) == 8, "8B reply");
    static_assert(sizeof(NativeAdrenoSharedStatus) == 64, "64B status");
    static_assert(sizeof(NativeAdrenoAbiSubmitAccessLegacy) * NativeAdrenoAbiMaxManifestLegacyAccesses ==
                  sizeof(NativeAdrenoAbiSubmitAccess) * NativeAdrenoAbiMaxManifestAccesses, "960B parity");

    Harness h;
    CHECK(setupHarness(h) == kIOReturnSuccess);
    uint64_t ib = allocAndMap(h, 0x800000, 4096);
    uint64_t surfA = importAndMap(h, 0x40000000ULL, 0x802000, 8192);
    uint64_t surfB = importAndMap(h, 0x40010000ULL, 0x804000, 8192);

    /* Query Method 20 baseline for surfB */
    NativeAdrenoAbiSurfaceGenQuery qB{surfB};
    NativeAdrenoAbiSurfaceGenReply rBefore{}, rAfter{};
    CHECK(h.client.dispatch(NativeAdrenoMethodGetSurfaceGen, &qB, sizeof(qB), &rBefore, sizeof(rBefore), &ringclock) == kIOReturnSuccess);

    /* Positive 1: Legacy 16B (HasCpuTags=0) with 2 entries where entry[1] is WRITE on surfB */
    NativeAdrenoAbiSubmitManifest man{};
    man.base.buffer_count = 1;
    man.base.buffers[0] = {ib, 0x800000, 16};
    man.manifest_flags = NativeAdrenoManifestFlagHasManifest | NativeAdrenoManifestFlagComplete;
    man.access_count = 2;
    man.manifest_seq = 1;
    NativeAdrenoAbiSubmitAccessLegacy leg[2] = {
        {surfA, 0, 2u | NativeAdrenoAccessFlagRead},
        {surfB, 0, 2u | NativeAdrenoAccessFlagWrite},
    };
    std::memcpy(man.accesses, leg, sizeof(leg));
    NativeAdrenoAbiSubmitReply rep{};
    CHECK(h.client.dispatch(NativeAdrenoMethodSubmitManifest, &man, sizeof(man), &rep, sizeof(rep), &ringclock) == kIOReturnSuccess);
    CHECK(rep.fence == 1);
    CHECK(h.client.dispatch(NativeAdrenoMethodGetSurfaceGen, &qB, sizeof(qB), &rAfter, sizeof(rAfter), &ringclock) == kIOReturnSuccess);
    CHECK((rAfter.gen & 0xffffffffu) > (rBefore.gen & 0xffffffffu));
    CHECK((rAfter.gen >> 32) == (rBefore.gen >> 32));
    fencemem[1] = uint32_t(rep.fence);
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess);

    /* Positive 2: Legacy 16B with 60 entries succeeds */
    std::memset(&man, 0, sizeof(man));
    man.base.buffer_count = 1;
    man.base.buffers[0] = {ib, 0x800000, 16};
    man.manifest_flags = NativeAdrenoManifestFlagHasManifest | NativeAdrenoManifestFlagComplete;
    man.access_count = 60;
    man.manifest_seq = 2;
    uint8_t *raw = reinterpret_cast<uint8_t *>(man.accesses);
    for (uint32_t i = 0; i < 60; ++i) {
        NativeAdrenoAbiSubmitAccessLegacy item{surfA, 0, 1u | NativeAdrenoAccessFlagRead};
        std::memcpy(raw + i * sizeof(item), &item, sizeof(item));
    }
    CHECK(h.client.dispatch(NativeAdrenoMethodSubmitManifest, &man, sizeof(man), &rep, sizeof(rep), &ringclock) == kIOReturnSuccess);
    fencemem[1] = uint32_t(rep.fence);
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess);

    /* Positive 3: 24B HasCpuTags=1 with 40 entries succeeds */
    std::memset(&man, 0, sizeof(man));
    man.base.buffer_count = 1;
    man.base.buffers[0] = {ib, 0x800000, 16};
    man.manifest_flags = NativeAdrenoManifestFlagHasManifest | NativeAdrenoManifestFlagComplete | NativeAdrenoManifestFlagHasCpuTags;
    man.access_count = 40;
    man.manifest_seq = 3;
    for (uint32_t i = 0; i < 40; ++i) {
        man.accesses[i] = {surfA, 0, 1u | NativeAdrenoAccessFlagRead, (UINT64_C(1) << 63) | (UINT64_C(7) << 32) | (i + 1)};
    }
    CHECK(h.client.dispatch(NativeAdrenoMethodSubmitManifest, &man, sizeof(man), &rep, sizeof(rep), &ringclock) == kIOReturnSuccess);
    fencemem[1] = uint32_t(rep.fence);
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess);

    /* Negative 1..5 */
    man.manifest_flags = NativeAdrenoManifestFlagHasManifest | NativeAdrenoManifestFlagComplete;
    man.access_count = 61;
    CHECK(h.client.dispatch(NativeAdrenoMethodSubmitManifest, &man, sizeof(man), &rep, sizeof(rep), &ringclock) == kIOReturnBadArgument);
    man.manifest_flags = NativeAdrenoManifestFlagHasManifest | NativeAdrenoManifestFlagComplete | NativeAdrenoManifestFlagHasCpuTags;
    man.access_count = 41;
    CHECK(h.client.dispatch(NativeAdrenoMethodSubmitManifest, &man, sizeof(man), &rep, sizeof(rep), &ringclock) == kIOReturnBadArgument);
    man.access_count = 1;
    man.manifest_flags = 1u << 31;
    CHECK(h.client.dispatch(NativeAdrenoMethodSubmitManifest, &man, sizeof(man), &rep, sizeof(rep), &ringclock) == kIOReturnBadArgument);
    man.manifest_flags = NativeAdrenoManifestFlagHasManifest;
    CHECK(h.client.dispatch(NativeAdrenoMethodSubmitManifest, &man, sizeof(man) - 1, &rep, sizeof(rep), &ringclock) == kIOReturnBadArgument);
    man.base.reserved = 1;
    CHECK(h.client.dispatch(NativeAdrenoMethodSubmitManifest, &man, sizeof(man), &rep, sizeof(rep), &ringclock) == kIOReturnBadArgument);
    man.base.reserved = 0;

    /* Negative 5: Invalid BO handle in manifest -> submit succeeds conservatively (bumps overflow_gen) */
    NativeAdrenoAbiSurfaceGenReply rPreInv{}, rPostInv{};
    CHECK(h.client.dispatch(NativeAdrenoMethodGetSurfaceGen, &qB, sizeof(qB), &rPreInv, sizeof(rPreInv), &ringclock) == kIOReturnSuccess);
    man.manifest_flags = NativeAdrenoManifestFlagHasManifest | NativeAdrenoManifestFlagComplete | NativeAdrenoManifestFlagHasCpuTags;
    man.access_count = 1;
    man.accesses[0] = {0xdeadbeefULL, 0, 1u | NativeAdrenoAccessFlagWrite, 0};
    CHECK(h.client.dispatch(NativeAdrenoMethodSubmitManifest, &man, sizeof(man), &rep, sizeof(rep), &ringclock) == kIOReturnSuccess);
    CHECK(h.client.dispatch(NativeAdrenoMethodGetSurfaceGen, &qB, sizeof(qB), &rPostInv, sizeof(rPostInv), &ringclock) == kIOReturnSuccess);
    CHECK((rPostInv.gen >> 32) > (rPreInv.gen >> 32));
    CHECK(native_adreno_method_stats[NativeAdrenoMethodSubmitManifest][0] > 0);
    CHECK(native_adreno_method_stats[NativeAdrenoMethodGetSurfaceGen][0] > 0);
    fencemem[1] = uint32_t(rep.fence);
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess);
}

/* ---- T2: SurfaceGenTable 4-tuple & Partial-Alias guard ---- */
static void testT2_SurfaceGenAndPartialAlias(void)
{
    Harness h;
    CHECK(setupHarness(h) == kIOReturnSuccess);
    uint64_t ib = allocAndMap(h, 0x800000, 4096);
    /* Whole surface 8 KiB imported twice (same physical range -> same 4-tuple) */
    const uint64_t shared_phys = fixture.next_physical;
    fixture.next_physical = shared_phys;
    uint64_t full1 = importAndMap(h, 0x50000000ULL, 0x802000, 8192);
    fixture.next_physical = shared_phys;
    uint64_t full2 = importAndMap(h, 0x50000000ULL, 0x804000, 8192);
    CHECK(!h.execbuf.hasPartialImportedAlias());
    CHECK(h.execbuf.partialImportedAliasPages() == 0);

    NativeAdrenoAbiSurfaceGenQuery qFull{full1};
    NativeAdrenoAbiSurfaceGenReply r0{}, r1{};
    CHECK(h.client.getSurfaceGen(&qFull, &r0) == kIOReturnSuccess);

    /* GPU WRITE to full1 increments low 32b entry_gen, keeps high 32b overflow_gen unchanged */
    NativeAdrenoAbiSubmitManifest man{};
    man.base.buffer_count = 1;
    man.base.buffers[0] = {ib, 0x800000, 16};
    man.manifest_flags = NativeAdrenoManifestFlagHasManifest | NativeAdrenoManifestFlagComplete | NativeAdrenoManifestFlagHasCpuTags;
    man.access_count = 1;
    man.accesses[0] = {full1, 0, 2u | NativeAdrenoAccessFlagWrite, 0};
    NativeAdrenoAbiSubmitReply rep{};
    CHECK(h.client.submitManifest(&man, &rep, &ringclock) == kIOReturnSuccess);
    CHECK(h.client.getSurfaceGen(&qFull, &r1) == kIOReturnSuccess);
    CHECK((r1.gen & 0xffffffffu) == (r0.gen & 0xffffffffu) + 1u);
    CHECK((r1.gen >> 32) == (r0.gen >> 32));
    fencemem[1] = uint32_t(rep.fence);
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess);

    /* Negative: Import 4 KiB sub-range of same physical pages -> partial alias detected */
    fixture.next_physical = shared_phys;
    uint64_t sub = importAndMap(h, 0x50000000ULL, 0x806000, 4096);
    CHECK(h.execbuf.hasPartialImportedAlias());
    CHECK(h.execbuf.partialImportedAliasPages() == 1);

    /* GPU WRITE to sub must bump high 32b overflow_gen observed by full1 */
    NativeAdrenoAbiSurfaceGenReply rBefore{}, rAfter{};
    CHECK(h.client.getSurfaceGen(&qFull, &rBefore) == kIOReturnSuccess);
    man.accesses[0] = {sub, 0, 1u | NativeAdrenoAccessFlagWrite, 0};
    CHECK(h.client.submitManifest(&man, &rep, &ringclock) == kIOReturnSuccess);
    CHECK(h.client.getSurfaceGen(&qFull, &rAfter) == kIOReturnSuccess);
    CHECK((rAfter.gen >> 32) > (rBefore.gen >> 32));
    fencemem[1] = uint32_t(rep.fence);
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess);

    /* Unmapped / non-imported handle returns gen == 0 */
    NativeAdrenoAbiSurfaceGenQuery qOwn{ib};
    NativeAdrenoAbiSurfaceGenReply rOwn{0xdeadbeefULL};
    CHECK(h.client.getSurfaceGen(&qOwn, &rOwn) == kIOReturnSuccess);
    CHECK(rOwn.gen == 0);

    /* Free all overlapping imports -> partialImportedAliasPages returns cleanly to 0 */
    NativeAdrenoAbiBoFree fr1{sub}, fr2{full2}, fr3{full1};
    CHECK(h.client.freeBo(&fr1) == kIOReturnSuccess);
    CHECK(h.client.freeBo(&fr2) == kIOReturnSuccess);
    CHECK(h.client.freeBo(&fr3) == kIOReturnSuccess);
    CHECK(!h.execbuf.hasPartialImportedAlias());
    CHECK(h.execbuf.partialImportedAliasPages() == 0);
}

/* ---- T3: 'STAT' 64B seqlock, A830 single-ring & preemptDead keep-alive ---- */
static void testT3_StatusPageAndSingleRing(void)
{
    Harness h;
    CHECK(setupHarness(h) == kIOReturnSuccess);
    uint64_t ib = allocAndMap(h, 0x800000, 4096);

    /* Toggle NativeAdrenoParamsStatusPage bit (32) in query() */
    NativeAdrenoAbiParams params{};
    NativeAdrenoUserClient::setStatusPageEnabled(false);
    CHECK(h.client.query(&params) == kIOReturnSuccess);
    CHECK((params.flags & NativeAdrenoParamsSubmitManifest) != 0);
    CHECK((params.flags & NativeAdrenoParamsSubmitManifestSeed) != 0);
    CHECK((params.flags & NativeAdrenoParamsStatusPage) == 0);
    NativeAdrenoUserClient::setStatusPageEnabled(true);
    CHECK(h.client.query(&params) == kIOReturnSuccess);
    CHECK((params.flags & NativeAdrenoParamsStatusPage) != 0);

    /* Submit hfA on A830 single-ring: hardware fence completes, retireCompleted NOT called yet */
    NativeAdrenoAbiSubmit sub{};
    sub.buffer_count = 1;
    sub.buffers[0] = {ib, 0x800000, 16};
    NativeAdrenoAbiSubmitReply rep{};
    CHECK(h.client.submit(&sub, &rep, &ringclock) == kIOReturnSuccess);
    const uint32_t hfA = uint32_t(rep.fence);
    fencemem[1] = hfA; /* hardware done, software NOT retired yet */

    uint32_t submitted = 0, g_ret = 0, r_ret[2] = {99, 99};
    CHECK(h.execbuf.softwareFenceStatus(&submitted, &g_ret, r_ret));
    CHECK(submitted == hfA);
    CHECK(g_ret == hfA - 1);
    CHECK(r_ret[0] == hfA - 1);
    CHECK(r_ret[1] == r_ret[0]);

    /* After retireCompleted(), software retired catches up to hfA */
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess);
    CHECK(h.execbuf.softwareFenceStatus(&submitted, &g_ret, r_ret));
    CHECK(g_ret == hfA);
    CHECK(r_ret[0] == hfA);
    CHECK(r_ret[1] == hfA);

    /* Seqlock snapshot & 67b1f32640 preemptDead keep-alive semantics */
    NativeAdrenoSharedStatus line{};
    simulatePublishStatus(h.execbuf, true, true, true, 0, 0, &line);
    CHECK(line.magic == NativeAdrenoStatusPageMagic);
    CHECK(line.version == NativeAdrenoStatusPageVer);
    CHECK((line.seq & 1u) == 0u && line.seq == 2u);
    CHECK((line.flags & NativeAdrenoStatusIrqRetire) != 0);
    CHECK((line.flags & NativeAdrenoStatusPoisoned) == 0);
    CHECK((line.flags & NativeAdrenoStatusPreemption) == 0); /* A830 single-ring */

    /* Poisoned snapshot clears IrqRetire and sets Poisoned */
    simulatePublishStatus(h.execbuf, false, true, true, 1, 0, &line);
    CHECK((line.flags & NativeAdrenoStatusPoisoned) != 0);
    CHECK((line.flags & NativeAdrenoStatusIrqRetire) == 0);

    /* recover() increments recoveryEpoch() by 1 */
    const uint32_t epoch0 = h.execbuf.recoveryEpoch();
    NativeAdrenoRecovery rec{};
    CHECK(h.execbuf.recover(fakeRestart, nullptr, &ringclock, &rec) == kIOReturnSuccess);
    CHECK(h.execbuf.recoveryEpoch() == epoch0 + 1u);
}

/* ---- T4 & T5: Job::reset() reuse & A830 chip_id constants ---- */
static void testT4_T5_ResetAndConstants(void)
{
    Harness h;
    CHECK(setupHarness(h) == kIOReturnSuccess);
    uint64_t ib = allocAndMap(h, 0x800000, 4096);
    for (unsigned round = 0; round < 32; ++round) {
        NativeAdrenoAbiSubmit sub{};
        sub.buffer_count = 1;
        sub.buffers[0] = {ib, 0x800000, 16};
        NativeAdrenoAbiSubmitReply rep{};
        CHECK(h.client.submit(&sub, &rep, &ringclock) == kIOReturnSuccess);
        fencemem[1] = uint32_t(rep.fence);
        CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess);
        CHECK(h.execbuf.outstanding() == 0);
    }
    CHECK(NativeAdrenoChipA830 == 0x44050001u);
    CHECK(NativeAdrenoStatusPageType == 0x53544154u);
    CHECK(NativeAdrenoStatusPageMagic == 0x41445253u);
    CHECK(sizeof(NativeAdrenoSurfaceFenceInfo) == 36);
}

/* ---- T6: OPT-E1 (a5304def45) per-surface producer fence tracking ---- */
static void testT6_OptE1SurfaceFence(void)
{
    Harness h;
    CHECK(setupHarness(h) == kIOReturnSuccess);
    uint64_t ib = allocAndMap(h, 0x800000, 4096);

    const uint64_t surfBase = fixture.next_physical;
    uint64_t surfS = importAndMap(h, 0x61000000ULL, 0x802000, 12288);
    const uint64_t appBase = fixture.next_physical;
    uint64_t appB = importAndMap(h, 0x62000000ULL, 0x806000, 12288);
    (void)appBase;

    NativeAdrenoWriteTarget wtS{};
    CHECK(h.vm.describeSurfaceTarget(surfS, &wtS));
    CHECK(wtS.first_pa == surfBase);

    /* Negative: null info pointer returns false */
    CHECK(!h.execbuf.surfaceFenceProgress(wtS.first_pa, wtS.mid_pa, wtS.last_pa, nullptr));

    /* 6a: Submit job writing unrelated appB -> surfS must NOT be matched */
    NativeAdrenoAbiSubmitManifest mApp{};
    mApp.base.buffer_count = 1;
    mApp.base.buffers[0] = {ib, 0x800000, 16};
    mApp.manifest_flags = NativeAdrenoManifestFlagHasManifest | NativeAdrenoManifestFlagComplete | NativeAdrenoManifestFlagHasCpuTags;
    mApp.manifest_seq = 1;
    mApp.access_count = 1;
    mApp.accesses[0] = {appB, 0, 3u | NativeAdrenoAccessFlagWrite, 0};
    NativeAdrenoAbiSubmitReply repApp{};
    CHECK(h.client.submitManifest(&mApp, &repApp, &ringclock) == kIOReturnSuccess);

    NativeAdrenoSurfaceFenceInfo sfi{};
    CHECK(h.execbuf.surfaceFenceProgress(wtS.first_pa, wtS.mid_pa, wtS.last_pa, &sfi));
    CHECK(sfi.global_submitted == uint32_t(repApp.fence));
    CHECK(sfi.surf_target[0] == 0 && sfi.surf_target[1] == 0);
    CHECK((sfi.flags & (1u << 0)) == 0); /* no fallback */
    CHECK((sfi.flags & (1u << 1)) == 0); /* not matched on ring 0 */
    CHECK((sfi.flags & (1u << 3)) == 0); /* A830 single-ring: preemption off */

    /* 6b: Read-only manifest access to surfS must NOT mark surf_target */
    NativeAdrenoAbiSubmitManifest mRead = mApp;
    mRead.manifest_seq = 2;
    mRead.accesses[0] = {surfS, 0, 3u | NativeAdrenoAccessFlagRead, 0};
    NativeAdrenoAbiSubmitReply repRead{};
    CHECK(h.client.submitManifest(&mRead, &repRead, &ringclock) == kIOReturnSuccess);
    CHECK(h.execbuf.surfaceFenceProgress(wtS.first_pa, wtS.mid_pa, wtS.last_pa, &sfi));
    CHECK(sfi.surf_target[0] == 0 && (sfi.flags & (1u << 1)) == 0);

    /* 6c: Write manifest to surfS -> exact match via first_pa, mid_pa, or last_pa */
    NativeAdrenoAbiSubmitManifest mWrite = mApp;
    mWrite.manifest_seq = 3;
    mWrite.accesses[0] = {surfS, 0, 3u | NativeAdrenoAccessFlagWrite, 0};
    NativeAdrenoAbiSubmitReply repWrite{};
    CHECK(h.client.submitManifest(&mWrite, &repWrite, &ringclock) == kIOReturnSuccess);
    CHECK(h.execbuf.surfaceFenceProgress(wtS.first_pa, wtS.mid_pa, wtS.last_pa, &sfi));
    CHECK(sfi.surf_target[0] == uint32_t(repWrite.fence) && sfi.surf_target[1] == 0);
    CHECK((sfi.flags & (1u << 0)) == 0 && (sfi.flags & (1u << 1)) != 0);
    /* Match via last_pa alone */
    CHECK(h.execbuf.surfaceFenceProgress(0x99999000ULL, 0ULL, wtS.last_pa, &sfi));
    CHECK(sfi.surf_target[0] == uint32_t(repWrite.fence) && (sfi.flags & (1u << 1)) != 0);
    /* Negative: first_pa == 0 forces conservative fallback */
    CHECK(h.execbuf.surfaceFenceProgress(0ULL, 0ULL, 0ULL, &sfi));
    CHECK(sfi.surf_target[0] == uint32_t(repWrite.fence) && (sfi.flags & (1u << 0)) != 0);

    /* Complete hardware fence -> surf_target drops to 0 */
    fencemem[1] = uint32_t(repWrite.fence);
    CHECK(h.execbuf.surfaceFenceProgress(wtS.first_pa, wtS.mid_pa, wtS.last_pa, &sfi));
    CHECK(sfi.ring_done[0] == uint32_t(repWrite.fence));
    CHECK(sfi.surf_target[0] == 0 && sfi.surf_target[1] == 0);
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess);

    /* 6d: Legacy submit without manifest -> conservative fallback matches any surface */
    NativeAdrenoAbiSubmit mLegacy{};
    mLegacy.buffer_count = 1;
    mLegacy.buffers[0] = {ib, 0x800000, 16};
    NativeAdrenoAbiSubmitReply repLegacy{};
    CHECK(h.client.submit(&mLegacy, &repLegacy, &ringclock) == kIOReturnSuccess);
    CHECK(h.execbuf.surfaceFenceProgress(0x77777000ULL, 0ULL, 0ULL, &sfi));
    CHECK(sfi.surf_target[0] == uint32_t(repLegacy.fence));
    CHECK((sfi.flags & (1u << 0)) != 0 && (sfi.flags & (1u << 1)) != 0);

    fencemem[1] = uint32_t(repLegacy.fence);
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess);
}

/* ---- T7: DisplayFenceWatch (e1cca22db7) + gop-surface-fence=0 compatibility ---- */
static void testT7_DisplayFenceWatch(void)
{
    struct WakeSpy { unsigned calls = 0; };
    auto wakeCb = [](void *ctx) { ++static_cast<WakeSpy *>(ctx)->calls; };
    WakeSpy spy;

    Harness h;
    CHECK(setupHarness(h) == kIOReturnSuccess);
    uint64_t ib = allocAndMap(h, 0x800000, 4096);

    native_adreno_register_display_wake(wakeCb, &spy);

    /* 7a: Per-surface watch (gop-surface-fence=1, useSurface=true) one-shot wake */
    NativeAdrenoAbiSubmit sub{};
    sub.buffer_count = 1;
    sub.buffers[0] = {ib, 0x800000, 16};
    NativeAdrenoAbiSubmitReply rep1{};
    CHECK(h.client.submit(&sub, &rep1, &ringclock) == kIOReturnSuccess);
    const uint32_t f1 = uint32_t(rep1.fence);
    NativeAdrenoSurfaceFenceInfo sfi{};
    CHECK(h.execbuf.surfaceFenceProgress(0, 0, 0, &sfi));
    native_adreno_arm_display_watch(f1, 0, f1, true);
    CHECK(spy.calls == 0);
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess && spy.calls == 0);
    fencemem[1] = f1;
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess && spy.calls == 1);
    /* One-shot: repeated retireCompleted does not fire again */
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess && spy.calls == 1);

    /* 7b: Dekker already-reached wake fires immediately once */
    native_adreno_arm_display_watch(f1, 0, f1, true);
    CHECK(spy.calls == 2);

    /* 7c: Global watch mode (gop-surface-fence=0, useSurface=false) */
    NativeAdrenoAbiSubmitReply rep2{};
    CHECK(h.client.submit(&sub, &rep2, &ringclock) == kIOReturnSuccess);
    const uint32_t f2 = uint32_t(rep2.fence);
    native_adreno_arm_display_watch(0, 0, f2, false);
    CHECK(spy.calls == 2);
    fencemem[1] = f2;
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess && spy.calls == 3);

    /* 7d: Disarm prevents firing on subsequent completion */
    NativeAdrenoAbiSubmitReply rep3{};
    CHECK(h.client.submit(&sub, &rep3, &ringclock) == kIOReturnSuccess);
    const uint32_t f3 = uint32_t(rep3.fence);
    native_adreno_arm_display_watch(f3, 0, f3, true);
    native_adreno_disarm_display_watch();
    fencemem[1] = f3;
    CHECK(h.execbuf.retireCompleted() == kIOReturnSuccess && spy.calls == 3);

    /* 7e: Recovery force-wakes armed watch even when fence has not retired */
    NativeAdrenoAbiSubmitReply rep4{};
    CHECK(h.client.submit(&sub, &rep4, &ringclock) == kIOReturnSuccess);
    const uint32_t f4 = uint32_t(rep4.fence);
    native_adreno_arm_display_watch(f4, 0, f4, true);
    CHECK(spy.calls == 3);
    NativeAdrenoRecovery rec{};
    CHECK(h.execbuf.recover(fakeRestart, nullptr, &ringclock, &rec) == kIOReturnSuccess);
    CHECK(spy.calls == 4);

    /* 7f: Negative — unregistered callback never fires */
    native_adreno_register_display_wake(nullptr, nullptr);
    native_adreno_arm_display_watch(f1, 0, f1, true);
    CHECK(spy.calls == 4);
    native_adreno_disarm_display_watch();
}

int main(void)
{
    testT1_DualAbiManifest();
    testT2_SurfaceGenAndPartialAlias();
    testT3_StatusPageAndSingleRing();
    testT4_T5_ResetAndConstants();
    testT6_OptE1SurfaceFence();
    testT7_DisplayFenceWatch();
    std::printf("ABI_V2_PARITY_RESULT {\"iterations\":%lu,\"failures\":%d}\n", iterations, failures);
    return failures ? 1 : 0;
}
