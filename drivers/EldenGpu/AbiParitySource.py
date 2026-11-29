"""Post-derivation overlay for M3.1 A830 Kext ABI Parity (UniXNU/Adreno740#32).

Chained strictly AFTER RuntimeSource, MaintenanceSource, and SubmitSource in
tools/prepare_gpu_runtime.py so existing pins, hashes, and 30-phase offline
gates remain intact. Every anchor must match exactly once; drift fails loudly.

Aligned upgrades from UniXNU/Adreno740#32 (merge 18384cb4f5):
  1. Method 19 (SubmitManifest, 4080 B) 16B legacy vs 24B HasCpuTags dual-ABI
     dispatch + Method 20 (GetSurfaceGen, 8B/8B) + native_adreno_method_stats[24][4]
     + all 7 ABI static_asserts.
  2. NativeAdrenoGlobalImportIndex.h + NativeAdrenoPhysPageIndex.h + 256-slot
     SurfaceGenTable keyed by 4-tuple (first_pa, mid_pa, last_pa, byte_len) +
     hasPartialAlias() conservative overflow guard.
  3. Wave 3 R2-1 'STAT' 4 KiB RO shared status page + 64 B NativeAdrenoSharedStatus
     seqlock snapshot + A830 single-ring parity (ring_retired[1] == ring_retired[0])
     + 67b1f32640 preemptDead keep-alive semantics.
  4. 1876c27c67 Job::reset() + static_assert(__is_trivially_copyable(Job))
     eliminating 12 KiB kernel stack temporaries in submit/release/submitManifest.
  5. a79222db38 honest Qualcomm vendor-id (0x5143u) + A830 device-id fallback
     (NativeAdrenoChipA830 = 0x44050001u, never A740 0x43050a01u).
  6. R1-1 bool coherent=false zero-fill clean skip on descriptor path only
     (respecting A830's no-page-pool model).
  7. a5304def45 M4.6 OPT-E1 per-surface producer fence query
     (NativeAdrenoSurfaceFenceInfo, surfaceFenceProgress, native_adreno_surface_fence).
  8. e1cca22db7 M4.8 Component C lock-free one-shot DisplayFenceWatch hooks
     (native_adreno_{register_display_wake,arm_display_watch,disarm_display_watch}).

Explicitly skipped: 0da84071a6d0 (A740 dual-ring preemption idleStuck fix).
"""
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def once(source, anchor, replacement, label):
    count = source.count(anchor)
    if count != 1:
        raise ValueError(label + ' anchor count ' + str(count))
    return source.replace(anchor, replacement)


def pin():
    return json.loads((HERE / 'upstream/abi-parity-source.json').read_text())


def copy_additive_headers(out_dir):
    """Copy additive headers into derived dir and verify their pinned SHA-256."""
    out = Path(out_dir)
    spec = pin()
    copied = {}
    for name, expected_sha in spec['additive_headers'].items():
        src = HERE / 'upstream' / name
        data = src.read_bytes()
        actual_sha = hashlib.sha256(data).hexdigest()
        if actual_sha != expected_sha:
            raise ValueError('Additive header differs from pin: ' + name)
        (out / name).write_bytes(data)
        copied[name] = actual_sha
    return copied


def abi_h(text):
    text = once(text,
        '    NativeAdrenoMethodNote = 18,\n',
        '    NativeAdrenoMethodNote = 18,\n'
        '    NativeAdrenoMethodSubmitManifest = 19,\n'
        '    NativeAdrenoMethodGetSurfaceGen = 20,\n'
        '    NativeAdrenoAbiMaxManifestAccesses = 40,\n'
        '    NativeAdrenoAbiMaxManifestLegacyAccesses = 60,\n',
        'abi method enums')
    text = once(text,
        '    NativeAdrenoParamsMemoryPressure = 4   /* now: the system could not give the last user BO its memory; give cached BOs back */\n'
        '};\n',
        '    NativeAdrenoParamsMemoryPressure = 4,  /* now: the system could not give the last user BO its memory; give cached BOs back */\n'
        '    NativeAdrenoParamsSubmitManifest = 8,      /* Method 19 accepted for OBS-3 / OPT-A1 */\n'
        '    NativeAdrenoParamsSubmitManifestSeed = 16, /* Method 19 24 B cpu_tag (P0-B1) + Method 20 GetSurfaceGen (3D-4) */\n'
        '    NativeAdrenoParamsStatusPage = 32          /* M4.9 R2-1: RO shared fence/status page (\'STAT\') */\n'
        '};\n',
        'abi params flags')
    text = once(text,
        '#if defined(__cplusplus)\n',
        'enum {\n'
        '    NativeAdrenoManifestFlagHasManifest   = 1u << 0,\n'
        '    NativeAdrenoManifestFlagComplete      = 1u << 1,\n'
        '    NativeAdrenoManifestFlagHasCpuTags    = 1u << 2,\n'
        '    NativeAdrenoManifestFlagKnownMask     = 0x0000ff07u,\n'
        '    NativeAdrenoManifestReasonShift       = 8,\n'
        '    NativeAdrenoManifestReasonMask        = 0xffu,\n'
        '    NativeAdrenoAccessFlagRead            = 1u << 30,\n'
        '    NativeAdrenoAccessFlagWrite           = 1u << 31,\n'
        '    NativeAdrenoAccessPageCountMask       = 0x3fffffffu\n'
        '};\n'
        'struct NativeAdrenoAbiSubmitAccessLegacy {\n'
        '    uint64_t handle;          /* client BO handle from BoImport / BoAlloc */\n'
        '    uint32_t offset_pages;    /* 4 KiB page offset into BO */\n'
        '    uint32_t pages_and_flags; /* bits [29:0] page_count (>0), bit 30 READ, bit 31 WRITE */\n'
        '};\n'
        'struct NativeAdrenoAbiSubmitAccess {\n'
        '    uint64_t handle;          /* client BO handle from BoImport / BoAlloc */\n'
        '    uint32_t offset_pages;    /* 4 KiB page offset into BO */\n'
        '    uint32_t pages_and_flags; /* bits [29:0] page_count (>0), bit 30 READ, bit 31 WRITE */\n'
        '    uint64_t cpu_tag;         /* M4.8 P0-B1: 0 = untracked/no-skip; bit63=1 | ((cpu_gen & 0x7fffffff)<<32) | seed */\n'
        '};\n'
        'struct NativeAdrenoAbiSubmitManifest {\n'
        '    struct NativeAdrenoAbiSubmit       base;            /* 3,104 B (exact prefix) */\n'
        '    uint32_t                           manifest_flags;  /* bit0 HAS, bit1 COMPLETE, bit2 HAS_CPU_TAGS, bits[15:8] reasons */\n'
        '    uint32_t                           access_count;    /* 0..40 (HasCpuTags=1) or 0..60 (HasCpuTags=0) */\n'
        '    uint64_t                           manifest_seq;    /* monotonic per-client sequence */\n'
        '    struct NativeAdrenoAbiSubmitAccess accesses[NativeAdrenoAbiMaxManifestAccesses]; /* 40 * 24 = 960 B */\n'
        '};\n'
        'struct NativeAdrenoAbiSurfaceGenQuery {\n'
        '    uint64_t handle;          /* client BO handle from BoImport */\n'
        '};\n'
        'struct NativeAdrenoAbiSurfaceGenReply {\n'
        '    uint64_t gen;             /* ((uint64_t)overflow_gen << 32) | entry_gen; 0 if untracked/unmapped */\n'
        '};\n'
        'enum {\n'
        '    NativeAdrenoStatusPageType   = 0x53544154u, /* \'STAT\' for IOConnectMapMemory64 */\n'
        '    NativeAdrenoStatusPageMagic  = 0x41445253u, /* \'ADRS\' */\n'
        '    NativeAdrenoStatusPageVer    = 1u,\n'
        '    NativeAdrenoStatusIrqRetire  = 1u << 0,     /* GPU fence IRQ retirement active & !poisoned */\n'
        '    NativeAdrenoStatusPoisoned   = 1u << 1,     /* submit poisoned */\n'
        '    NativeAdrenoStatusPreemption = 1u << 2      /* dual-ring preemption enabled & !preemptDead */\n'
        '};\n'
        'struct NativeAdrenoSharedStatus {\n'
        '    uint32_t magic;           /* +0x00: NativeAdrenoStatusPageMagic (\'ADRS\') */\n'
        '    uint32_t version;         /* +0x04: NativeAdrenoStatusPageVer (1) */\n'
        '    uint32_t seq;             /* +0x08: seqlock (even=stable, odd=updating) */\n'
        '    uint32_t flags;           /* +0x0C: NativeAdrenoStatus* bits */\n'
        '    uint32_t submitted;       /* +0x10: latest issued fence */\n'
        '    uint32_t global_retired;  /* +0x14: max fence with ZERO active jobs <= global_retired */\n'
        '    uint32_t ring_retired[2]; /* +0x18: per-ring max fence; A830 single-ring ring_retired[1] == ring_retired[0] */\n'
        '    uint32_t fault_epoch;     /* +0x20: increments on ANY global OR per-VM fault */\n'
        '    uint32_t suspends;        /* +0x24: mirrors NativeAdrenoStatus::suspends() (low 32b) */\n'
        '    uint32_t recovery_epoch;  /* +0x28: mirrors NativeAdrenoSubmit::recovery_epoch_ */\n'
        '    uint32_t reserved[5];     /* +0x2C..0x3F: pad to 64 B */\n'
        '};\n'
        '#if defined(__cplusplus)\n',
        'abi structs')
    text = once(text,
        'static_assert(sizeof(NativeAdrenoAbiStatus) == 16, "ABI status layout");\n'
        '#endif\n',
        'static_assert(sizeof(NativeAdrenoAbiStatus) == 16, "ABI status layout");\n'
        'static_assert(sizeof(NativeAdrenoAbiSubmitAccess) == 24, "ABI manifest access layout");\n'
        'static_assert(sizeof(NativeAdrenoAbiSubmitManifest) == 4080, "ABI submit manifest layout");\n'
        'static_assert(sizeof(NativeAdrenoAbiSurfaceGenQuery) == 8, "ABI surface gen query layout");\n'
        'static_assert(sizeof(NativeAdrenoAbiSurfaceGenReply) == 8, "ABI surface gen reply layout");\n'
        'static_assert(sizeof(NativeAdrenoAbiSubmitAccessLegacy) == 16, "ABI legacy manifest access layout");\n'
        'static_assert(sizeof(NativeAdrenoAbiSubmitAccessLegacy) * NativeAdrenoAbiMaxManifestLegacyAccesses ==\n'
        '              sizeof(NativeAdrenoAbiSubmitAccess) * NativeAdrenoAbiMaxManifestAccesses, "manifest payload parity");\n'
        'static_assert(sizeof(NativeAdrenoSharedStatus) == 64, "ABI shared status line layout");\n'
        '#endif\n',
        'abi static_asserts')
    return text


def memory_h(text):
    text = once(text,
        '    IOReturn allocateSystem(size_t bytes,unsigned output_bits,size_t byte_budget,bool write_combined,\n'
        '        struct NativeAdrenoSystemPages *prepared=nullptr);\n',
        '    IOReturn allocateSystem(size_t bytes,unsigned output_bits,size_t byte_budget,bool write_combined,\n'
        '        struct NativeAdrenoSystemPages *prepared=nullptr,bool coherent=false);\n',
        'memory_h allocateSystem')
    text = once(text,
        '    static IOReturn prepareSystem(size_t bytes,bool write_combined,struct NativeAdrenoSystemPages *out);\n',
        '    static IOReturn prepareSystem(size_t bytes,bool write_combined,struct NativeAdrenoSystemPages *out,bool coherent=false);\n',
        'memory_h prepareSystem')
    return text


def memory_cpp(text):
    text = once(text,
        'IOReturn NativeAdrenoMemory::prepareSystem(size_t bytes,bool write_combined,NativeAdrenoSystemPages *out)\n',
        'IOReturn NativeAdrenoMemory::prepareSystem(size_t bytes,bool write_combined,NativeAdrenoSystemPages *out,bool coherent)\n',
        'memory_cpp prepareSystem sig')
    text = once(text,
        '    /* Default-attribute pages may still hold the zero fill in a CPU\'s cache: written back here, by physical runs, as allocateSystem would. */\n'
        '    if(!write_combined) {\n',
        '    /* Default-attribute pages may still hold the zero fill in a CPU\'s cache: written back here unless IO-coherent (R1-1). */\n'
        '    if(!write_combined && !coherent) {\n',
        'memory_cpp prepareSystem coherent')
    text = once(text,
        'IOReturn NativeAdrenoMemory::allocateSystem(size_t bytes,unsigned bits,size_t budget,bool write_combined,NativeAdrenoSystemPages *prepared)\n',
        'IOReturn NativeAdrenoMemory::allocateSystem(size_t bytes,unsigned bits,size_t budget,bool write_combined,NativeAdrenoSystemPages *prepared,bool coherent)\n',
        'memory_cpp allocateSystem sig')
    text = once(text,
        '        /* Default-attribute pages may still hold the zero fill in this CPU\'s cache: written back before the GPU reads them. */\n'
        '        if(status==kIOReturnSuccess && !write_combined && !cleaned) {\n',
        '        /* Default-attribute pages may still hold the zero fill in this CPU\'s cache: written back unless IO-coherent (R1-1). */\n'
        '        if(status==kIOReturnSuccess && !write_combined && !coherent && !cleaned) {\n',
        'memory_cpp allocateSystem coherent')
    return text


def vm_h(text):
    text = once(text,
        '#include "NativeAdrenoHandleIndex.h"\n',
        '#include "NativeAdrenoHandleIndex.h"\n'
        '#include "NativeAdrenoABI.h"\n'
        '#include "NativeAdrenoPhysPageIndex.h"\n',
        'vm_h includes')
    text = once(text,
        'extern "C" volatile uint32_t native_adreno_maint_all;\n',
        'extern "C" volatile uint32_t native_adreno_maint_all;\n'
        'extern "C" volatile uint32_t native_adreno_maint_scoped;\n'
        'extern "C" volatile uint32_t native_adreno_impw_seed_skip;\n'
        'extern "C" volatile uint64_t native_adreno_obs3_stats[2][26];\n'
        'struct NativeAdrenoManifestEntry {\n'
        '    uint64_t vm_handle;\n'
        '    uint32_t offset_pages;\n'
        '    uint32_t pages_and_flags;\n'
        '    uint64_t cpu_tag;\n'
        '};\n'
        'struct NativeAdrenoSubmitManifest {\n'
        '    uint32_t flags;\n'
        '    uint32_t count;\n'
        '    uint64_t seq;\n'
        '    bool kernel_invalid_handle;\n'
        '    NativeAdrenoManifestEntry entries[NativeAdrenoAbiMaxManifestLegacyAccesses];\n'
        '};\n'
        'struct NativeAdrenoWriteTarget {\n'
        '    uint64_t first_pa;\n'
        '    uint64_t mid_pa;\n'
        '    uint64_t last_pa;\n'
        '    uint64_t byte_len;\n'
        '};\n',
        'vm_h manifest structs')
    text = once(text,
        '        uint8_t kind=0,work=0;      /* NativeAdrenoMappingKind, and the Work bits it was counted with */\n'
        '    };\n',
        '        uint8_t kind=0,work=0;      /* NativeAdrenoMappingKind, and the Work bits it was counted with */\n'
        '        uint8_t alias_flags=0;\n'
        '        uint32_t alias_peers=0;\n'
        '        uint64_t phys_min=0,phys_max=0;\n'
        '        uint64_t last_cleaned_cpu_tag=0;\n'
        '    };\n',
        'vm_h mapping fields')
    text = once(text,
        '    IOReturn acquireImported();\n',
        '    IOReturn acquireImported();\n'
        '    IOReturn publishMappedScoped(const NativeAdrenoSubmitManifest &manifest,uint32_t stats_slot);\n'
        '    IOReturn acquireImportedScoped(const NativeAdrenoSubmitManifest &manifest,uint32_t stats_slot);\n'
        '    bool collectWriteTargets(const NativeAdrenoSubmitManifest &manifest,NativeAdrenoWriteTarget *out,uint8_t max_out,uint8_t *out_count) const;\n'
        '    bool describeSurfaceTarget(uint64_t handle,NativeAdrenoWriteTarget *out) const;\n'
        '    static bool extractSurfaceTarget(const NativeAdrenoMemory *memory,NativeAdrenoWriteTarget *out);\n',
        'vm_h scoped and target decls')
    return text


def vm_cpp(text):
    text = once(text,
        '    volatile uint32_t native_adreno_global_fault[4];}\n',
        '    volatile uint32_t native_adreno_global_fault[4];\n'
        '    volatile uint32_t native_adreno_maint_scoped=~0u;\n'
        '    volatile uint32_t native_adreno_impw_seed_skip=~0u;\n'
        '    volatile uint64_t native_adreno_obs3_stats[2][26];}\n',
        'vm_cpp scoped globals')
    text = once(text,
        'static bool synchronizedTrusted()',
        'static bool maintainScoped()\n'
        '{\n'
        '    if(maintainAll())return false;\n'
        '    if(native_adreno_maint_scoped==~0u) {\n'
        '        uint32_t on=0;PE_parse_boot_argn("gpu-maint-scoped",&on,sizeof on);\n'
        '        native_adreno_maint_scoped=on?1:0;\n'
        '    }\n'
        '    return native_adreno_maint_scoped!=0;\n'
        '}\n'
        'static bool impwSeedSkipEnabled()\n'
        '{\n'
        '    if(native_adreno_impw_seed_skip==~0u) {\n'
        '        uint32_t on=1;PE_parse_boot_argn("gpu-impw-seed-skip",&on,sizeof on);\n'
        '        native_adreno_impw_seed_skip=on?1:0;\n'
        '    }\n'
        '    return native_adreno_impw_seed_skip!=0;\n'
        '}\n'
        'static bool synchronizedTrusted()',
        'vm_cpp scoped helpers')
    text = once(text,
        'IOReturn NativeAdrenoVm::reassertWriteCombined(uint32_t *reset) const\n',
        'bool NativeAdrenoVm::extractSurfaceTarget(const NativeAdrenoMemory *memory,NativeAdrenoWriteTarget *out)\n'
        '{\n'
        '    if(!memory || !out)return false;\n'
        '    const size_t n=memory->spanCount();\n'
        '    const size_t bytes=memory->bytes();\n'
        '    if(!n || !bytes)return false;\n'
        '    const NativeAdrenoPhysicalSpan *spans=memory->spans();\n'
        '    const uint64_t first_pa=spans[0].physical;\n'
        '    const uint64_t mid_off=(bytes/2)&~size_t(4095);\n'
        '    const uint64_t last_off=bytes>=4096?(bytes-4096):0;\n'
        '    uint64_t mid_pa=first_pa,last_pa=first_pa;\n'
        '    for(size_t i=0;i<n;++i) {\n'
        '        const uint64_t lo=spans[i].offset,hi=lo+spans[i].bytes;\n'
        '        if(mid_off>=lo && mid_off<hi)mid_pa=spans[i].physical+(mid_off-lo);\n'
        '        if(last_off>=lo && last_off<hi)last_pa=spans[i].physical+(last_off-lo);\n'
        '    }\n'
        '    out->first_pa=first_pa;out->mid_pa=mid_pa;out->last_pa=last_pa;out->byte_len=bytes;\n'
        '    return true;\n'
        '}\n'
        'bool NativeAdrenoVm::describeSurfaceTarget(uint64_t handle,NativeAdrenoWriteTarget *out) const\n'
        '{\n'
        '    if(!out || !attached_ || poisoned_)return false;\n'
        '    const Mapping *m=find(handle);\n'
        '    if(!m || !m->memory || m->mapped_spans!=m->spans)return false;\n'
        '    return extractSurfaceTarget(m->memory,out);\n'
        '}\n'
        'bool NativeAdrenoVm::collectWriteTargets(const NativeAdrenoSubmitManifest &manifest,NativeAdrenoWriteTarget *out,uint8_t max_out,uint8_t *out_count) const\n'
        '{\n'
        '    if(out_count)*out_count=0;\n'
        '    if(!attached_ || poisoned_)return false;\n'
        '    if(!(manifest.flags&NativeAdrenoManifestFlagHasManifest) ||\n'
        '       !(manifest.flags&NativeAdrenoManifestFlagComplete) ||\n'
        '       manifest.kernel_invalid_handle)return false;\n'
        '    uint8_t count=0;\n'
        '    const uint32_t n=manifest.count<=NativeAdrenoAbiMaxManifestLegacyAccesses?manifest.count:NativeAdrenoAbiMaxManifestLegacyAccesses;\n'
        '    for(uint32_t i=0;i<n;++i) {\n'
        '        const NativeAdrenoManifestEntry &e=manifest.entries[i];\n'
        '        if(!(e.pages_and_flags&NativeAdrenoAccessFlagWrite))continue;\n'
        '        const Mapping *m=find(e.vm_handle);\n'
        '        if(!m || !m->memory)return false;\n'
        '        if(!m->memory->imported())continue;\n'
        '        NativeAdrenoWriteTarget t{};\n'
        '        if(!extractSurfaceTarget(m->memory,&t))return false;\n'
        '        bool dup=false;\n'
        '        for(uint8_t k=0;k<count;++k) {\n'
        '            if(out[k].first_pa==t.first_pa && out[k].mid_pa==t.mid_pa &&\n'
        '               out[k].last_pa==t.last_pa && out[k].byte_len==t.byte_len) {dup=true;break;}\n'
        '        }\n'
        '        if(dup)continue;\n'
        '        if(count>=max_out)return false;\n'
        '        out[count++]=t;\n'
        '    }\n'
        '    if(out_count)*out_count=count;\n'
        '    return true;\n'
        '}\n'
        'IOReturn NativeAdrenoVm::publishMappedScoped(const NativeAdrenoSubmitManifest &manifest,uint32_t stats_slot)\n'
        '{\n'
        '    const uint32_t row=stats_slot==0?0u:1u;\n'
        '    native_adreno_obs3_stats[row][0]=native_adreno_obs3_stats[row][0]+1;\n'
        '    const bool usable=(manifest.flags&NativeAdrenoManifestFlagHasManifest) &&\n'
        '                      (manifest.flags&NativeAdrenoManifestFlagComplete) &&\n'
        '                      !manifest.kernel_invalid_handle;\n'
        '    if(!usable || !maintainScoped()) {\n'
        '        if(manifest.kernel_invalid_handle)native_adreno_obs3_stats[row][2]=native_adreno_obs3_stats[row][2]+1;\n'
        '        return publishMapped();\n'
        '    }\n'
        '    if(!attached_ || poisoned_)return kIOReturnNotReady;\n'
        '    sync();\n'
        '    native_adreno_obs3_stats[row][1]=native_adreno_obs3_stats[row][1]+1;\n'
        '    const bool seed_skip=impwSeedSkipEnabled();\n'
        '    const uint32_t n=manifest.count<=NativeAdrenoAbiMaxManifestLegacyAccesses?manifest.count:NativeAdrenoAbiMaxManifestLegacyAccesses;\n'
        '    for(uint32_t i=0;i<n;++i) {\n'
        '        const NativeAdrenoManifestEntry &e=manifest.entries[i];\n'
        '        Mapping *m=find(e.vm_handle);\n'
        '        if(!m || !m->memory)continue;\n'
        '        if(!(m->work&WorkSubmit))continue;\n'
        '        if(seed_skip && e.cpu_tag && m->last_cleaned_cpu_tag==e.cpu_tag) {\n'
        '            native_adreno_obs3_stats[row][3]=native_adreno_obs3_stats[row][3]+1;\n'
        '            continue;\n'
        '        }\n'
        '        if(m->memory->publishForDevice(0,m->memory->bytes(),true,distrust_write_combined_,NativeAdrenoPhaseSubmit))\n'
        '            return fail(ArmSmmu4KIoError);\n'
        '        if(e.cpu_tag)m->last_cleaned_cpu_tag=e.cpu_tag;\n'
        '        noteKind(m->kind,m->memory->bytes());\n'
        '    }\n'
        '    return kIOReturnSuccess;\n'
        '}\n'
        'IOReturn NativeAdrenoVm::acquireImportedScoped(const NativeAdrenoSubmitManifest &manifest,uint32_t stats_slot)\n'
        '{\n'
        '    const uint32_t row=stats_slot==0?0u:1u;\n'
        '    const bool usable=(manifest.flags&NativeAdrenoManifestFlagHasManifest) &&\n'
        '                      (manifest.flags&NativeAdrenoManifestFlagComplete) &&\n'
        '                      !manifest.kernel_invalid_handle;\n'
        '    if(!usable || !maintainScoped())return acquireImported();\n'
        '    if(!attached_ || poisoned_)return kIOReturnNotReady;\n'
        '    sync();\n'
        '    native_adreno_obs3_stats[row][4]=native_adreno_obs3_stats[row][4]+1;\n'
        '    const uint32_t n=manifest.count<=NativeAdrenoAbiMaxManifestLegacyAccesses?manifest.count:NativeAdrenoAbiMaxManifestLegacyAccesses;\n'
        '    for(uint32_t i=0;i<n;++i) {\n'
        '        const NativeAdrenoManifestEntry &e=manifest.entries[i];\n'
        '        if(!(e.pages_and_flags&NativeAdrenoAccessFlagWrite))continue;\n'
        '        const Mapping *m=find(e.vm_handle);\n'
        '        if(!m || !m->memory || !(m->work&WorkComplete))continue;\n'
        '        if(m->memory->acquireDeviceWrites(0,m->memory->bytes(),NativeAdrenoPhaseComplete))\n'
        '            return fail(ArmSmmu4KIoError);\n'
        '    }\n'
        '    return kIOReturnSuccess;\n'
        '}\n'
        'IOReturn NativeAdrenoVm::reassertWriteCombined(uint32_t *reset) const\n',
        'vm_cpp scoped and targets')
    return text


def submit_h(text):
    text = once(text,
        '#include "NativeAdrenoVm.h"\n',
        '#include "NativeAdrenoVm.h"\n'
        '#include "NativeAdrenoGlobalImportIndex.h"\n'
        '#include <string.h>\n',
        'submit_h includes')
    text = once(text,
        '    size_t bytes;      /* Complete indirect-buffer range in bytes. */\n'
        '};\n',
        '    size_t bytes;      /* Complete indirect-buffer range in bytes. */\n'
        '};\n'
        '/* OPT-E1: per-surface producer fence query result for GopFramebuffer direct scanout. */\n'
        'struct NativeAdrenoSurfaceFenceInfo {\n'
        '    uint32_t global_submitted;\n'
        '    uint32_t global_retired;\n'
        '    uint32_t ring_done[2];\n'
        '    uint32_t surf_target[2];   /* highest pending fence per ring that may write surface (0 = none) */\n'
        '    uint32_t recovery_epoch;   /* increments on recover()/markPreemptDead() -> fallback to global */\n'
        '    uint32_t detail_state;     /* 0=notpub, 1=trylock_busy, 2=ok, 3=unknown */\n'
        '    uint32_t flags;            /* bit0=fallback_job, bit1=matched_r0, bit2=matched_r1, bit3=preemption_on */\n'
        '};\n'
        '/* M4.8 Component C: lock-free GPU fence-completion watch hooks for GopFramebuffer direct scanout. */\n'
        'extern "C" void native_adreno_register_display_wake(void (*cb)(void *ctx),void *ctx);\n'
        'extern "C" void native_adreno_arm_display_watch(uint32_t r0Target,uint32_t r1Target,uint32_t globalTarget,bool useSurface);\n'
        'extern "C" void native_adreno_disarm_display_watch(void);\n',
        'submit_h opt-e1 and display watch decls')
    text = once(text,
        '        uint32_t ib_bytes=0;          /* the bytes of its IBs (UINT32_MAX at most) */\n'
        '    };\n',
        '        uint32_t ib_bytes=0;          /* the bytes of its IBs (UINT32_MAX at most) */\n'
        '        NativeAdrenoSubmitManifest manifest{};\n'
        '        enum : uint8_t { JobWriteMax = 16 };\n'
        '        NativeAdrenoWriteTarget writes[JobWriteMax]{};\n'
        '        uint8_t write_count=0;\n'
        '        bool writes_complete=false;\n'
        '        uint32_t stats_slot=4;\n'
        '        void reset() { memset(this, 0, sizeof(*this)); priority = -1; }\n'
        '    };\n'
        '    static_assert(__is_trivially_copyable(Job), "Job::reset uses memset");\n',
        'submit_h job reset')
    text = once(text,
        '    void markPreemptDead(uint32_t reason);\n',
        '    void markPreemptDead(uint32_t reason);\n'
        '    void checkDisplayWatch(bool forceWake=false);\n',
        'submit_h checkDisplayWatch')
    text = once(text,
        '    NativeAdrenoRing *ring(unsigned index=0) {return index<ring_count_?rings_[index]:ring_;}\n',
        '    NativeAdrenoRing *ring(unsigned index=0) {return index<ring_count_?rings_[index]:ring_;}\n'
        '    const NativeAdrenoRing *ring(unsigned index=0) const {return index<ring_count_?rings_[index]:ring_;}\n'
        '    struct SurfaceGenEntry {\n'
        '        uint64_t first_pa=0,mid_pa=0,last_pa=0,byte_len=0;\n'
        '        uint32_t gen=0,lru=0;\n'
        '    };\n'
        '    enum : size_t { SurfaceGenSlots = 256 };\n'
        '    SurfaceGenEntry surface_gen_[SurfaceGenSlots]{};\n'
        '    uint32_t surface_gen_overflow_=1,surface_gen_lru_=0;\n'
        '    uint32_t recovery_epoch_=0;\n'
        '    NativeAdrenoGlobalImportIndex global_imports_{};\n'
        '    NativeAdrenoSubmitManifest pending_manifest_{};\n'
        '    uint32_t pending_stats_slot_=4;\n'
        '    void bumpSurfaceGenOverflow();\n'
        '    void resetSurfaceGenTable();\n'
        '    void recordSurfaceWrites(const NativeAdrenoWriteTarget *writes,uint8_t count,bool complete);\n',
        'submit_h surface gen members')
    text = once(text,
        '    ~NativeAdrenoSubmit()=default;\n',
        '    ~NativeAdrenoSubmit() { global_imports_.release(); }\n',
        'submit_h dtor')
    text = once(text,
        '    bool fenceProgress(uint32_t *submitted,uint32_t *retired,uint32_t *rings=nullptr);\n',
        '    bool fenceProgress(uint32_t *submitted,uint32_t *retired,uint32_t *rings=nullptr);\n'
        '    bool surfaceFenceProgress(uint64_t first_pa,uint64_t mid_pa,uint64_t last_pa,NativeAdrenoSurfaceFenceInfo *info);\n',
        'submit_h surfaceFenceProgress')
    text = once(text,
        '    NativeAdrenoSubmitStats stats() const {return stats_;}\n'
        '};\n',
        '    NativeAdrenoSubmitStats stats() const {return stats_;}\n'
        '    void setPendingManifest(const NativeAdrenoSubmitManifest *manifest,uint32_t stats_slot=4);\n'
        '    uint64_t querySurfaceGen(uint64_t first_pa,uint64_t mid_pa,uint64_t last_pa,uint64_t byte_len=0) const;\n'
        '    void trackImportedSurfaceMap(const NativeAdrenoMemory *memory) { global_imports_.trackMap(memory); }\n'
        '    void trackImportedSurfaceUnmap(const NativeAdrenoMemory *memory) { global_imports_.trackUnmap(memory); }\n'
        '    bool hasPartialImportedAlias() const { return global_imports_.hasPartialAlias(); }\n'
        '    size_t partialImportedAliasPages() const { return global_imports_.partialAliasPages(); }\n'
        '    bool softwareFenceStatus(uint32_t *submitted,uint32_t *global_retired,uint32_t ring_retired[2]) const;\n'
        '    uint32_t recoveryEpoch() const { return recovery_epoch_; }\n'
        '    bool preemptDead() const { return preempt_dead_; }\n'
        '};\n',
        'submit_h public api')
    return text


def submit_cpp(text):
    text = once(text,
        'IOReturn NativeAdrenoSubmit::attach(NativeAdrenoVm *vm,NativeAdrenoRing *ring)\n',
        '/* M4.8 Component C: lock-free one-shot display fence watch (GopFramebuffer <-> Adreno740/A830). */\n'
        'namespace {\n'
        'struct DisplayWatch {\n'
        '    void (*cb)(void *);\n'
        '    void *ctx;\n'
        '    uint32_t r0Target;\n'
        '    uint32_t r1Target;\n'
        '    uint32_t globalTarget;\n'
        '    uint32_t useSurface;\n'
        '    uint32_t armed;\n'
        '    uint32_t seq;\n'
        '    uint32_t inFlight;\n'
        '    uint32_t lastSeq;\n'
        '    uint32_t lastValid;\n'
        '    uint32_t lastRingDone[2];\n'
        '    uint32_t lastGlobalRetired;\n'
        '};\n'
        'DisplayWatch gDisplayWatch={};\n'
        '\n'
        'bool displayWatchReached(uint32_t r0Target,uint32_t r1Target,uint32_t globalTarget,bool useSurface,\n'
        '    const uint32_t ringDone[2],uint32_t globalRetired)\n'
        '{\n'
        '    if(useSurface) {\n'
        '        const bool r0=(r0Target==0) || (int32_t(ringDone[0]-r0Target)>=0);\n'
        '        const bool r1=(r1Target==0) || (int32_t(ringDone[1]-r1Target)>=0);\n'
        '        return r0 && r1;\n'
        '    }\n'
        '    return int32_t(globalRetired-globalTarget)>=0;\n'
        '}\n'
        '\n'
        'void publishDisplayProgress(const uint32_t ringDone[2],uint32_t globalRetired)\n'
        '{\n'
        '    __atomic_fetch_add(&gDisplayWatch.lastSeq,1u,__ATOMIC_ACQ_REL);\n'
        '    __atomic_store_n(&gDisplayWatch.lastRingDone[0],ringDone[0],__ATOMIC_RELAXED);\n'
        '    __atomic_store_n(&gDisplayWatch.lastRingDone[1],ringDone[1],__ATOMIC_RELAXED);\n'
        '    __atomic_store_n(&gDisplayWatch.lastGlobalRetired,globalRetired,__ATOMIC_RELAXED);\n'
        '    __atomic_store_n(&gDisplayWatch.lastValid,1u,__ATOMIC_RELAXED);\n'
        '    __atomic_fetch_add(&gDisplayWatch.lastSeq,1u,__ATOMIC_RELEASE);\n'
        '}\n'
        '\n'
        'void resetDisplayProgress()\n'
        '{\n'
        '    __atomic_fetch_add(&gDisplayWatch.lastSeq,1u,__ATOMIC_ACQ_REL);\n'
        '    __atomic_store_n(&gDisplayWatch.lastValid,0u,__ATOMIC_RELAXED);\n'
        '    __atomic_store_n(&gDisplayWatch.lastRingDone[0],0u,__ATOMIC_RELAXED);\n'
        '    __atomic_store_n(&gDisplayWatch.lastRingDone[1],0u,__ATOMIC_RELAXED);\n'
        '    __atomic_store_n(&gDisplayWatch.lastGlobalRetired,0u,__ATOMIC_RELAXED);\n'
        '    __atomic_fetch_add(&gDisplayWatch.lastSeq,1u,__ATOMIC_RELEASE);\n'
        '}\n'
        '\n'
        'void fireDisplayWatchIfClaimed()\n'
        '{\n'
        '    uint32_t expected=1u;\n'
        '    if(!__atomic_compare_exchange_n(&gDisplayWatch.armed,&expected,0u,false,__ATOMIC_ACQ_REL,__ATOMIC_RELAXED))\n'
        '        return;\n'
        '    __atomic_fetch_add(&gDisplayWatch.inFlight,1u,__ATOMIC_SEQ_CST);\n'
        '    void (*cb)(void *)=__atomic_load_n(&gDisplayWatch.cb,__ATOMIC_SEQ_CST);\n'
        '    void *ctx=__atomic_load_n(&gDisplayWatch.ctx,__ATOMIC_ACQUIRE);\n'
        '    if(cb)cb(ctx);\n'
        '    __atomic_fetch_sub(&gDisplayWatch.inFlight,1u,__ATOMIC_RELEASE);\n'
        '}\n'
        '}\n'
        'extern "C" void native_adreno_register_display_wake(void (*cb)(void *ctx),void *ctx)\n'
        '{\n'
        '    if(!cb) {\n'
        '        __atomic_store_n(&gDisplayWatch.armed,0u,__ATOMIC_SEQ_CST);\n'
        '        __atomic_store_n(&gDisplayWatch.cb,static_cast<void (*)(void *)>(nullptr),__ATOMIC_SEQ_CST);\n'
        '        while(__atomic_load_n(&gDisplayWatch.inFlight,__ATOMIC_SEQ_CST)!=0u) {}\n'
        '        __atomic_store_n(&gDisplayWatch.ctx,static_cast<void *>(nullptr),__ATOMIC_RELEASE);\n'
        '        return;\n'
        '    }\n'
        '    __atomic_store_n(&gDisplayWatch.armed,0u,__ATOMIC_RELEASE);\n'
        '    __atomic_store_n(&gDisplayWatch.ctx,ctx,__ATOMIC_RELEASE);\n'
        '    __atomic_store_n(&gDisplayWatch.cb,cb,__ATOMIC_RELEASE);\n'
        '}\n'
        'extern "C" void native_adreno_disarm_display_watch(void)\n'
        '{\n'
        '    __atomic_store_n(&gDisplayWatch.armed,0u,__ATOMIC_RELEASE);\n'
        '}\n'
        'extern "C" void native_adreno_arm_display_watch(uint32_t r0Target,uint32_t r1Target,uint32_t globalTarget,bool useSurface)\n'
        '{\n'
        '    __atomic_store_n(&gDisplayWatch.armed,0u,__ATOMIC_RELEASE);\n'
        '    __atomic_fetch_add(&gDisplayWatch.seq,1u,__ATOMIC_ACQ_REL);\n'
        '    __atomic_store_n(&gDisplayWatch.r0Target,r0Target,__ATOMIC_RELAXED);\n'
        '    __atomic_store_n(&gDisplayWatch.r1Target,r1Target,__ATOMIC_RELAXED);\n'
        '    __atomic_store_n(&gDisplayWatch.globalTarget,globalTarget,__ATOMIC_RELAXED);\n'
        '    __atomic_store_n(&gDisplayWatch.useSurface,useSurface?1u:0u,__ATOMIC_RELAXED);\n'
        '    __atomic_fetch_add(&gDisplayWatch.seq,1u,__ATOMIC_RELEASE);\n'
        '    __atomic_store_n(&gDisplayWatch.armed,1u,__ATOMIC_RELEASE);\n'
        '    __atomic_thread_fence(__ATOMIC_SEQ_CST);\n'
        '    for(unsigned attempt=0;attempt<4;++attempt) {\n'
        '        const uint32_t ls1=__atomic_load_n(&gDisplayWatch.lastSeq,__ATOMIC_ACQUIRE);\n'
        '        if(ls1&1u)continue;\n'
        '        if(!__atomic_load_n(&gDisplayWatch.lastValid,__ATOMIC_RELAXED))break;\n'
        '        const uint32_t done[2]={\n'
        '            __atomic_load_n(&gDisplayWatch.lastRingDone[0],__ATOMIC_RELAXED),\n'
        '            __atomic_load_n(&gDisplayWatch.lastRingDone[1],__ATOMIC_RELAXED),\n'
        '        };\n'
        '        const uint32_t retired=__atomic_load_n(&gDisplayWatch.lastGlobalRetired,__ATOMIC_RELAXED);\n'
        '        __atomic_thread_fence(__ATOMIC_ACQUIRE);\n'
        '        if(__atomic_load_n(&gDisplayWatch.lastSeq,__ATOMIC_ACQUIRE)!=ls1)continue;\n'
        '        if(displayWatchReached(r0Target,r1Target,globalTarget,useSurface,done,retired))\n'
        '            fireDisplayWatchIfClaimed();\n'
        '        break;\n'
        '    }\n'
        '}\n'
        'void NativeAdrenoSubmit::checkDisplayWatch(bool forceWake)\n'
        '{\n'
        '    if(!__atomic_load_n(&gDisplayWatch.cb,__ATOMIC_ACQUIRE))return;\n'
        '    uint32_t submitted=0,retired=0,done[2]={0,0};\n'
        '    const bool known=fenceProgress(&submitted,&retired,done);\n'
        '    if(known)publishDisplayProgress(done,retired);\n'
        '    __atomic_thread_fence(__ATOMIC_SEQ_CST);\n'
        '    if(!__atomic_load_n(&gDisplayWatch.armed,__ATOMIC_ACQUIRE))return;\n'
        '    if(forceWake) {\n'
        '        fireDisplayWatchIfClaimed();\n'
        '        return;\n'
        '    }\n'
        '    if(!known)return;\n'
        '    const uint32_t s1=__atomic_load_n(&gDisplayWatch.seq,__ATOMIC_ACQUIRE);\n'
        '    if(s1&1u)return;\n'
        '    const uint32_t r0Target=__atomic_load_n(&gDisplayWatch.r0Target,__ATOMIC_RELAXED);\n'
        '    const uint32_t r1Target=__atomic_load_n(&gDisplayWatch.r1Target,__ATOMIC_RELAXED);\n'
        '    const uint32_t globalTarget=__atomic_load_n(&gDisplayWatch.globalTarget,__ATOMIC_RELAXED);\n'
        '    const bool useSurface=__atomic_load_n(&gDisplayWatch.useSurface,__ATOMIC_RELAXED)!=0u;\n'
        '    __atomic_thread_fence(__ATOMIC_ACQUIRE);\n'
        '    if(__atomic_load_n(&gDisplayWatch.seq,__ATOMIC_ACQUIRE)!=s1)return;\n'
        '    if(displayWatchReached(r0Target,r1Target,globalTarget,useSurface,done,retired))\n'
        '        fireDisplayWatchIfClaimed();\n'
        '}\n'
        'IOReturn NativeAdrenoSubmit::attach(NativeAdrenoVm *vm,NativeAdrenoRing *ring)\n',
        'submit_cpp display watch impl')
    text = once(text,
        '    vm_=vm;ring_=ring;rings_[0]=ring;ring_count_=1;attached_=true;stats_={};table_vm_=vm;\n',
        '    vm_=vm;ring_=ring;rings_[0]=ring;ring_count_=1;attached_=true;stats_={};table_vm_=vm;\n'
        '    resetDisplayProgress();\n',
        'submit_cpp attach resetDisplayProgress')
    text = once(text,
        '    if(rings){rings[0]=done[0];rings[1]=done[1];}\n'
        '    *submitted=issued;*retired=prefix;return true;\n'
        '}\n',
        '    if(rings){rings[0]=done[0];rings[1]=done[1];}\n'
        '    *submitted=issued;*retired=prefix;return true;\n'
        '}\n'
        'bool NativeAdrenoSubmit::surfaceFenceProgress(uint64_t first_pa,uint64_t mid_pa,uint64_t last_pa,NativeAdrenoSurfaceFenceInfo *info)\n'
        '{\n'
        '    if(!info)return false;\n'
        '    *info={};\n'
        '    if(!fenceProgress(&info->global_submitted,&info->global_retired,info->ring_done))return false;\n'
        '    publishDisplayProgress(info->ring_done,info->global_retired);\n'
        '    info->recovery_epoch=recovery_epoch_;\n'
        '    if(preemption())info->flags|=(1u<<3);\n'
        '    for(const auto &job:jobs_) {\n'
        '        if(!job.active || job.ring>=2)continue;\n'
        '        if((int32_t)(job.fence-info->ring_done[job.ring])<=0)continue;\n'
        '        bool match=false;\n'
        '        if(!job.writes_complete || !first_pa) {\n'
        '            match=true;\n'
        '            info->flags|=(1u<<0);\n'
        '        } else {\n'
        '            for(uint8_t k=0;k<job.write_count;++k) {\n'
        '                const NativeAdrenoWriteTarget &w=job.writes[k];\n'
        '                if(w.first_pa==first_pa || (mid_pa && w.mid_pa==mid_pa) || (last_pa && w.last_pa==last_pa)) {\n'
        '                    match=true;\n'
        '                    break;\n'
        '                }\n'
        '            }\n'
        '        }\n'
        '        if(match) {\n'
        '            info->flags|=(job.ring==0?(1u<<1):(1u<<2));\n'
        '            uint32_t &t=info->surf_target[job.ring];\n'
        '            if(!t || (int32_t)(job.fence-t)>0)t=job.fence;\n'
        '        }\n'
        '    }\n'
        '    return true;\n'
        '}\n'
        'bool NativeAdrenoSubmit::softwareFenceStatus(uint32_t *submitted,uint32_t *global_retired,uint32_t ring_retired[2]) const\n'
        '{\n'
        '    if(!attached_ || !submitted || !global_retired || !ring_retired)return false;\n'
        '    uint32_t issued=fence_issued_;\n'
        '    const uint32_t r0=ring(0)?ring(0)->lastSubmitted():0;\n'
        '    const uint32_t r1=(ring_count_>1 && ring(1))?ring(1)->lastSubmitted():0;\n'
        '    if((int32_t)(r0-issued)>0)issued=r0;\n'
        '    if(ring_count_>1 && (int32_t)(r1-issued)>0)issued=r1;\n'
        '    uint32_t g_ret=issued;\n'
        '    uint32_t r_ret[2]={r0,ring_count_>1?r1:r0};\n'
        '    for(const auto &job:jobs_) {\n'
        '        if(!job.active)continue;\n'
        '        if((int32_t)((job.fence-1)-g_ret)<0)g_ret=job.fence-1;\n'
        '        const unsigned ri=job.ring<2?job.ring:0;\n'
        '        if((int32_t)((job.fence-1)-r_ret[ri])<0)r_ret[ri]=job.fence-1;\n'
        '    }\n'
        '    if(ring_count_<=1 || (ring_count_>1 && !r1))r_ret[1]=r_ret[0];\n'
        '    *submitted=issued;*global_retired=g_ret;ring_retired[0]=r_ret[0];ring_retired[1]=r_ret[1];\n'
        '    return true;\n'
        '}\n'
        'void NativeAdrenoSubmit::setPendingManifest(const NativeAdrenoSubmitManifest *manifest,uint32_t stats_slot)\n'
        '{\n'
        '    if(manifest) {\n'
        '        memcpy(&pending_manifest_,manifest,sizeof(pending_manifest_));\n'
        '        pending_stats_slot_=stats_slot;\n'
        '    } else {\n'
        '        memset(&pending_manifest_,0,sizeof(pending_manifest_));\n'
        '        pending_stats_slot_=4;\n'
        '    }\n'
        '}\n'
        'void NativeAdrenoSubmit::bumpSurfaceGenOverflow()\n'
        '{\n'
        '    ++surface_gen_overflow_;\n'
        '    if(!surface_gen_overflow_)surface_gen_overflow_=1;\n'
        '}\n'
        'void NativeAdrenoSubmit::resetSurfaceGenTable()\n'
        '{\n'
        '    memset(surface_gen_,0,sizeof(surface_gen_));\n'
        '    surface_gen_overflow_=1;surface_gen_lru_=0;\n'
        '}\n'
        'void NativeAdrenoSubmit::recordSurfaceWrites(const NativeAdrenoWriteTarget *writes,uint8_t count,bool complete)\n'
        '{\n'
        '    if(!complete || global_imports_.hasPartialAlias()) {\n'
        '        bumpSurfaceGenOverflow();\n'
        '        return;\n'
        '    }\n'
        '    for(uint8_t i=0;i<count;++i) {\n'
        '        const NativeAdrenoWriteTarget &t=writes[i];\n'
        '        if(!t.first_pa && !t.byte_len)continue;\n'
        '        size_t slot=SurfaceGenSlots,empty=SurfaceGenSlots,victim=0;\n'
        '        uint32_t oldest_lru=UINT32_MAX;\n'
        '        for(size_t k=0;k<SurfaceGenSlots;++k) {\n'
        '            const SurfaceGenEntry &e=surface_gen_[k];\n'
        '            if(e.gen && e.first_pa==t.first_pa && e.mid_pa==t.mid_pa && e.last_pa==t.last_pa && e.byte_len==t.byte_len) {\n'
        '                slot=k;break;\n'
        '            }\n'
        '            if(!e.gen && empty==SurfaceGenSlots)empty=k;\n'
        '            if(e.gen && e.lru<oldest_lru) {oldest_lru=e.lru;victim=k;}\n'
        '        }\n'
        '        const uint32_t tick=++surface_gen_lru_;\n'
        '        if(slot<SurfaceGenSlots) {\n'
        '            surface_gen_[slot].gen=surface_gen_[slot].gen+1;\n'
        '            if(!surface_gen_[slot].gen) {surface_gen_[slot].gen=1;bumpSurfaceGenOverflow();}\n'
        '            surface_gen_[slot].lru=tick;\n'
        '        } else if(empty<SurfaceGenSlots) {\n'
        '            surface_gen_[empty]={t.first_pa,t.mid_pa,t.last_pa,t.byte_len,1u,tick};\n'
        '        } else {\n'
        '            surface_gen_[victim]={t.first_pa,t.mid_pa,t.last_pa,t.byte_len,1u,tick};\n'
        '            bumpSurfaceGenOverflow();\n'
        '        }\n'
        '    }\n'
        '}\n'
        'uint64_t NativeAdrenoSubmit::querySurfaceGen(uint64_t first_pa,uint64_t mid_pa,uint64_t last_pa,uint64_t byte_len) const\n'
        '{\n'
        '    uint32_t entry_gen=0;\n'
        '    for(size_t k=0;k<SurfaceGenSlots;++k) {\n'
        '        const SurfaceGenEntry &e=surface_gen_[k];\n'
        '        if(e.gen && e.first_pa==first_pa && e.mid_pa==mid_pa && e.last_pa==last_pa &&\n'
        '           (byte_len==0 || e.byte_len==byte_len)) {\n'
        '            entry_gen=e.gen;break;\n'
        '        }\n'
        '    }\n'
        '    return (static_cast<uint64_t>(surface_gen_overflow_)<<32)|static_cast<uint64_t>(entry_gen);\n'
        '}\n',
        'submit_cpp softwareFenceStatus + SurfaceGen')
    text = once(text,
        '    if(vm->acquireImported())return poison();\n',
        '    if(vm->acquireImportedScoped(job.manifest,job.stats_slot))return poison();\n',
        'submit_cpp acquireImportedScoped')
    text = once(text,
        '    job={};return kIOReturnSuccess;\n',
        '    job.reset();return kIOReturnSuccess;\n',
        'submit_cpp release job.reset')
    text = once(text,
        '    attached_=false;vm_=nullptr;ring_=nullptr;return kIOReturnSuccess;\n',
        '    resetSurfaceGenTable();global_imports_.release();\n'
        '    resetDisplayProgress();\n'
        '    memset(&pending_manifest_,0,sizeof(pending_manifest_));pending_stats_slot_=4;\n'
        '    attached_=false;vm_=nullptr;ring_=nullptr;return kIOReturnSuccess;\n',
        'submit_cpp detach cleanup')
    text = once(text,
        '    IOReturn status=vm_->publishMapped();\n',
        '    IOReturn status=vm_->publishMappedScoped(pending_manifest_,pending_stats_slot_);\n',
        'submit_cpp publishMappedScoped')
    text = once(text,
        '        if(target->poisoned()) {\n'
        '            *job=Job{};++stats_.poisoned_jobs;\n',
        '        memset(&pending_manifest_,0,sizeof(pending_manifest_));pending_stats_slot_=4;\n'
        '        if(target->poisoned()) {\n'
        '            job->reset();++stats_.poisoned_jobs;\n',
        'submit_cpp submit job->reset')
    text = once(text,
        '    if(preemption()) {fence_issued_=value;noteFence(value,uint8_t(index));}\n',
        '    fence_issued_=value;\n'
        '    if(preemption()) {noteFence(value,uint8_t(index));}\n'
        '    memcpy(&job->manifest,&pending_manifest_,sizeof(job->manifest));\n'
        '    job->stats_slot=pending_stats_slot_;\n'
        '    memset(&pending_manifest_,0,sizeof(pending_manifest_));pending_stats_slot_=4;\n'
        '    job->writes_complete=vm_->collectWriteTargets(job->manifest,job->writes,Job::JobWriteMax,&job->write_count);\n'
        '    recordSurfaceWrites(job->writes,job->write_count,job->writes_complete);\n',
        'submit_cpp commit manifest and writes')
    text = once(text,
        '    IOReturn status=release(*job);\n'
        '    if(status)return status;\n'
        '    ++stats_.completed;\n'
        '    return kIOReturnSuccess;\n',
        '    IOReturn status=release(*job);\n'
        '    if(status)return status;\n'
        '    ++stats_.completed;\n'
        '    checkDisplayWatch(false);\n'
        '    return kIOReturnSuccess;\n',
        'submit_cpp wait checkDisplayWatch')
    text = once(text,
        '    /* A ring that went idle leaves the CP to the other ring\'s queued work (driveSwitch decides by priority). */\n'
        '    driveSwitch(nullptr);\n'
        '    return kIOReturnSuccess;\n',
        '    /* A ring that went idle leaves the CP to the other ring\'s queued work (driveSwitch decides by priority). */\n'
        '    driveSwitch(nullptr);\n'
        '    checkDisplayWatch(false);\n'
        '    return kIOReturnSuccess;\n',
        'submit_cpp retireCompleted checkDisplayWatch')
    text = once(text,
        '    ++stats_.restarts;\n'
        '    return kIOReturnSuccess;\n',
        '    ++stats_.restarts;\n'
        '    ++recovery_epoch_;bumpSurfaceGenOverflow();\n'
        '    checkDisplayWatch(true);\n'
        '    return kIOReturnSuccess;\n',
        'submit_cpp recover epoch')
    text = once(text,
        '    if(!preempt_dead_) {gpuTraceEvent(GpuTraceRecovery,0,1,reason,preempt_.loaded(),fence_issued_);preempt_dead_=true;dead_reason_=reason;}\n',
        '    if(!preempt_dead_) {gpuTraceEvent(GpuTraceRecovery,0,1,reason,preempt_.loaded(),fence_issued_);preempt_dead_=true;dead_reason_=reason;++recovery_epoch_;checkDisplayWatch(true);}\n',
        'submit_cpp markPreemptDead epoch and watch')
    return text


def userclient_h(text):
    text = once(text,
        '    NativeAdrenoAbiSubmit submit_request_{};   /* the submit request as copied in, for the same reason */\n',
        '    NativeAdrenoAbiSubmit submit_request_{};   /* the submit request as copied in, for the same reason */\n'
        '    NativeAdrenoAbiSubmitManifest submit_manifest_request_{};\n'
        '    NativeAdrenoSubmitManifest submit_manifest_snapshot_{};\n',
        'userclient_h manifest members')
    text = once(text,
        '    static bool systemWriteCombined();\n',
        '    static bool systemWriteCombined();\n'
        '    static bool ownedCoherent();\n'
        '    static bool statusPageEnabled();\n'
        '    static void setStatusPageEnabled(bool enabled);\n',
        'userclient_h static helpers')
    text = once(text,
        '    IOReturn submit(const NativeAdrenoAbiSubmit *,NativeAdrenoAbiSubmitReply *,\n'
        '        const NativeAdrenoRingClock *);\n',
        '    IOReturn submit(const NativeAdrenoAbiSubmit *,NativeAdrenoAbiSubmitReply *,\n'
        '        const NativeAdrenoRingClock *);\n'
        '    IOReturn submitManifest(const NativeAdrenoAbiSubmitManifest *,NativeAdrenoAbiSubmitReply *,\n'
        '        const NativeAdrenoRingClock *);\n'
        '    IOReturn getSurfaceGen(const NativeAdrenoAbiSurfaceGenQuery *,NativeAdrenoAbiSurfaceGenReply *);\n',
        'userclient_h method decls')
    return text


def userclient_cpp(text):
    text = once(text,
        'static bool ownedCoherent() {return native_adreno_owned_coherent && native_adreno_io_coherent;}\n'
        'bool NativeAdrenoUserClient::systemWriteCombined() {return native_adreno_wc_enabled && !ownedCoherent();}\n',
        'static volatile uint32_t g_status_page_enabled=0;\n'
        'bool NativeAdrenoUserClient::ownedCoherent() {return native_adreno_owned_coherent && native_adreno_io_coherent;}\n'
        'bool NativeAdrenoUserClient::statusPageEnabled() {return __atomic_load_n(&g_status_page_enabled,__ATOMIC_ACQUIRE)!=0;}\n'
        'void NativeAdrenoUserClient::setStatusPageEnabled(bool enabled) {__atomic_store_n(&g_status_page_enabled,enabled?1u:0u,__ATOMIC_RELEASE);}\n'
        'bool NativeAdrenoUserClient::systemWriteCombined() {return native_adreno_wc_enabled && !ownedCoherent();}\n',
        'userclient_cpp static helpers')
    text = once(text,
        'extern "C" {extern uint64_t (*native_adreno_vm_now_us)(void);volatile uint32_t native_adreno_method_stats[20][4];volatile uint32_t native_adreno_map_fail[7][2];}\n',
        'extern "C" {extern uint64_t (*native_adreno_vm_now_us)(void);volatile uint32_t native_adreno_method_stats[24][4];volatile uint32_t native_adreno_map_fail[7][2];}\n',
        'userclient_cpp method stats 24')
    text = once(text,
        '    params->flags=NativeAdrenoParamsHostImport|(ownedCoherent()?uint32_t(NativeAdrenoParamsOwnedCoherent):0u)|\n'
        '        (NativeAdrenoMemory::memoryPressure()?uint32_t(NativeAdrenoParamsMemoryPressure):0u);params->max_bo_bytes=maxBoBytes();\n',
        '    params->flags=NativeAdrenoParamsHostImport|(ownedCoherent()?uint32_t(NativeAdrenoParamsOwnedCoherent):0u)|\n'
        '        (NativeAdrenoMemory::memoryPressure()?uint32_t(NativeAdrenoParamsMemoryPressure):0u)|\n'
        '        uint32_t(NativeAdrenoParamsSubmitManifest)|uint32_t(NativeAdrenoParamsSubmitManifestSeed)|\n'
        '        (statusPageEnabled()?uint32_t(NativeAdrenoParamsStatusPage):0u);params->max_bo_bytes=maxBoBytes();\n',
        'userclient_cpp query flags')
    text = once(text,
        '    else status=entry->memory.allocateSystem((size_t)request->bytes,output_bits_,(size_t)request->bytes,write_combined,offered_pages_);\n',
        '    else status=entry->memory.allocateSystem((size_t)request->bytes,output_bits_,(size_t)request->bytes,write_combined,offered_pages_,ownedCoherent());\n',
        'userclient_cpp allocateSystem coherent')
    text = once(text,
        '    if(status)return status;\n'
        '    entry->mapped=handle;entry->iova=request->iova;entry->mapped_state=true;\n',
        '    if(status)return status;\n'
        '    if(entry->memory.imported())submit_->trackImportedSurfaceMap(&entry->memory);\n'
        '    entry->mapped=handle;entry->iova=request->iova;entry->mapped_state=true;\n',
        'userclient_cpp mapBo track')
    text = once(text,
        '        if(unmap) {noteFreeRefused(entry->imported,entry->handle,unmap);return unmap;}\n'
        '        entry->mapped_state=false;entry->mapped=0;entry->iova=0;\n',
        '        if(unmap) {noteFreeRefused(entry->imported,entry->handle,unmap);return unmap;}\n'
        '        if(entry->memory.imported())submit_->trackImportedSurfaceUnmap(&entry->memory);\n'
        '        entry->mapped_state=false;entry->mapped=0;entry->iova=0;\n',
        'userclient_cpp freeBo untrack')
    text = once(text,
        'IOReturn NativeAdrenoUserClient::attachTimer(const NativeAdrenoTimer *timer)\n',
        'IOReturn NativeAdrenoUserClient::submitManifest(const NativeAdrenoAbiSubmitManifest *request,\n'
        '    NativeAdrenoAbiSubmitReply *reply,const NativeAdrenoRingClock *clock)\n'
        '{\n'
        '    if(!request || !reply)return kIOReturnBadArgument;reply->fence=0;\n'
        '    if(!open_)return kIOReturnNotReady;\n'
        '    if(request->base.reserved)return kIOReturnBadArgument;\n'
        '    if(request->manifest_flags & ~uint32_t(NativeAdrenoManifestFlagKnownMask))return kIOReturnBadArgument;\n'
        '    const bool has_cpu_tags=(request->manifest_flags & NativeAdrenoManifestFlagHasCpuTags)!=0;\n'
        '    const uint32_t max_entries=has_cpu_tags?uint32_t(NativeAdrenoAbiMaxManifestAccesses):uint32_t(NativeAdrenoAbiMaxManifestLegacyAccesses);\n'
        '    if(request->access_count>max_entries)return kIOReturnBadArgument;\n'
        '    NativeAdrenoSubmitManifest &snap=submit_manifest_snapshot_;\n'
        '    memset(&snap,0,sizeof(snap));\n'
        '    snap.flags=request->manifest_flags;snap.seq=request->manifest_seq;\n'
        '    const uint8_t *raw_accesses=reinterpret_cast<const uint8_t *>(request->accesses);\n'
        '    for(uint32_t i=0;i<request->access_count;++i) {\n'
        '        uint64_t handle=0,cpu_tag=0;\n'
        '        uint32_t offset_pages=0,pages_and_flags=0;\n'
        '        if(has_cpu_tags) {\n'
        '            const NativeAdrenoAbiSubmitAccess &a=request->accesses[i];\n'
        '            handle=a.handle;offset_pages=a.offset_pages;pages_and_flags=a.pages_and_flags;cpu_tag=a.cpu_tag;\n'
        '        } else {\n'
        '            NativeAdrenoAbiSubmitAccessLegacy a{};\n'
        '            memcpy(&a,raw_accesses+size_t(i)*sizeof(a),sizeof(a));\n'
        '            handle=a.handle;offset_pages=a.offset_pages;pages_and_flags=a.pages_and_flags;cpu_tag=0;\n'
        '        }\n'
        '        const uint32_t page_count=pages_and_flags & NativeAdrenoAccessPageCountMask;\n'
        '        if(!page_count || !(pages_and_flags & (NativeAdrenoAccessFlagRead|NativeAdrenoAccessFlagWrite)))\n'
        '            return kIOReturnBadArgument;\n'
        '        Entry *e=find(handle);\n'
        '        if(!e || !e->mapped_state) {\n'
        '            snap.kernel_invalid_handle=true;\n'
        '            continue;\n'
        '        }\n'
        '        snap.entries[snap.count++]={e->mapped,offset_pages,pages_and_flags,cpu_tag};\n'
        '    }\n'
        '    submit_->setPendingManifest(&snap,stats_slot_);\n'
        '    const IOReturn st=submit(&request->base,reply,clock);\n'
        '    submit_->setPendingManifest(nullptr,4);\n'
        '    return st;\n'
        '}\n'
        'IOReturn NativeAdrenoUserClient::getSurfaceGen(const NativeAdrenoAbiSurfaceGenQuery *request,\n'
        '    NativeAdrenoAbiSurfaceGenReply *reply)\n'
        '{\n'
        '    if(!request || !reply)return kIOReturnBadArgument;reply->gen=0;\n'
        '    if(!open_)return kIOReturnNotReady;\n'
        '    Entry *e=find(request->handle);\n'
        '    if(!e || !e->mapped_state || !e->memory.imported())return kIOReturnSuccess;\n'
        '    NativeAdrenoWriteTarget target{};\n'
        '    if(!vm_->describeSurfaceTarget(e->mapped,&target))return kIOReturnSuccess;\n'
        '    reply->gen=submit_->querySurfaceGen(target.first_pa,target.mid_pa,target.last_pa,target.byte_len);\n'
        '    return kIOReturnSuccess;\n'
        '}\n'
        'IOReturn NativeAdrenoUserClient::attachTimer(const NativeAdrenoTimer *timer)\n',
        'userclient_cpp submitManifest + getSurfaceGen')
    text = once(text,
        '    case NativeAdrenoMethodWaitFence:return sizeof(NativeAdrenoAbiWaitFence);\n'
        '    default:return SIZE_MAX;\n',
        '    case NativeAdrenoMethodWaitFence:return sizeof(NativeAdrenoAbiWaitFence);\n'
        '    case NativeAdrenoMethodSubmitManifest:return sizeof(NativeAdrenoAbiSubmitManifest);\n'
        '    case NativeAdrenoMethodGetSurfaceGen:return sizeof(NativeAdrenoAbiSurfaceGenQuery);\n'
        '    default:return SIZE_MAX;\n',
        'userclient_cpp inputSize')
    text = once(text,
        '    case NativeAdrenoMethodBoImport:return sizeof(NativeAdrenoAbiBoAllocReply);\n'
        '    default:return SIZE_MAX;\n',
        '    case NativeAdrenoMethodBoImport:return sizeof(NativeAdrenoAbiBoAllocReply);\n'
        '    case NativeAdrenoMethodSubmitManifest:return sizeof(NativeAdrenoAbiSubmitReply);\n'
        '    case NativeAdrenoMethodGetSurfaceGen:return sizeof(NativeAdrenoAbiSurfaceGenReply);\n'
        '    default:return SIZE_MAX;\n',
        'userclient_cpp outputSize')
    text = once(text,
        '            if(method>=20)return;\n',
        '            if(method>=24)return;\n',
        'userclient_cpp tally bound 24')
    text = once(text,
        '    case NativeAdrenoMethodSubmit: {\n'
        '        NativeAdrenoAbiSubmit &request=submit_request_;\n'
        '        memcpy(&request,input,sizeof(request));\n'
        '        NativeAdrenoAbiSubmitReply reply{};\n'
        '        status=submit(&request,&reply,clock);\n'
        '        if(!status)memcpy(output,&reply,sizeof(reply));\n'
        '        break;\n'
        '    }\n',
        '    case NativeAdrenoMethodSubmit: {\n'
        '        NativeAdrenoAbiSubmit &request=submit_request_;\n'
        '        memcpy(&request,input,sizeof(request));\n'
        '        NativeAdrenoAbiSubmitReply reply{};\n'
        '        status=submit(&request,&reply,clock);\n'
        '        if(!status)memcpy(output,&reply,sizeof(reply));\n'
        '        break;\n'
        '    }\n'
        '    case NativeAdrenoMethodSubmitManifest: {\n'
        '        NativeAdrenoAbiSubmitManifest &request=submit_manifest_request_;\n'
        '        memcpy(&request,input,sizeof(request));\n'
        '        NativeAdrenoAbiSubmitReply reply{};\n'
        '        status=submitManifest(&request,&reply,clock);\n'
        '        if(!status)memcpy(output,&reply,sizeof(reply));\n'
        '        break;\n'
        '    }\n'
        '    case NativeAdrenoMethodGetSurfaceGen: {\n'
        '        NativeAdrenoAbiSurfaceGenQuery request{};\n'
        '        memcpy(&request,input,sizeof(request));\n'
        '        NativeAdrenoAbiSurfaceGenReply reply{};\n'
        '        status=getSurfaceGen(&request,&reply);\n'
        '        if(!status)memcpy(output,&reply,sizeof(reply));\n'
        '        break;\n'
        '    }\n',
        'userclient_cpp dispatch cases')
    return text


def publish_cpp(text):
    text = once(text,
        '#include <IOKit/IOUserClient.h>\n',
        '#include <IOKit/IOUserClient.h>\n'
        '#include <libkern/c++/OSData.h>\n',
        'publish_cpp OSData include')
    text = once(text,
        'volatile bool gPollerStarted=false;\n'
        '}\n',
        'volatile bool gPollerStarted=false;\n'
        'IOBufferMemoryDescriptor *gStatusPage=nullptr;\n'
        'NativeAdrenoSharedStatus *gStatusLine=nullptr;\n'
        'bool gStatusPageEnabled=false;\n'
        '}\n',
        'publish_cpp status page globals')
    text = once(text,
        '    NativeAdrenoRestart restart=nullptr;\n'
        '    void *restart_cookie=nullptr;\n'
        '} g;\n'
        '}\n',
        '    NativeAdrenoRestart restart=nullptr;\n'
        '    void *restart_cookie=nullptr;\n'
        '    uint32_t fault_epoch=0;\n'
        '    bool interrupts=false,wake_by_interrupt=false;\n'
        '} g;\n'
        'static void publishSharedStatus()\n'
        '{\n'
        '    if(!gStatusPageEnabled || !gStatusLine || !g.submit)return;\n'
        '    uint32_t submitted=0,global_retired=0,ring_retired[2]={0,0};\n'
        '    const bool ok=g.submit->softwareFenceStatus(&submitted,&global_retired,ring_retired);\n'
        '    const bool poisoned=!ok || g.submit->poisoned();\n'
        '    uint32_t flags=0;\n'
        '    if(poisoned)flags|=NativeAdrenoStatusPoisoned;\n'
        '    else if(g.interrupts && g.wake_by_interrupt)flags|=NativeAdrenoStatusIrqRetire;\n'
        '    if(g.submit->preemption() && !g.submit->preemptDead())flags|=NativeAdrenoStatusPreemption;\n'
        '    NativeAdrenoSharedStatus *p=gStatusLine;\n'
        '    const uint32_t s=__atomic_load_n(&p->seq,__ATOMIC_RELAXED);\n'
        '    __atomic_store_n(&p->seq,s+1u,__ATOMIC_RELAXED);\n'
        '    __atomic_thread_fence(__ATOMIC_RELEASE);\n'
        '    p->magic=NativeAdrenoStatusPageMagic;\n'
        '    p->version=NativeAdrenoStatusPageVer;\n'
        '    p->flags=flags;\n'
        '    p->submitted=submitted;\n'
        '    p->global_retired=global_retired;\n'
        '    p->ring_retired[0]=ring_retired[0];\n'
        '    p->ring_retired[1]=ring_retired[1];\n'
        '    p->fault_epoch=g.fault_epoch;\n'
        '    p->suspends=uint32_t(g.status.counts().suspends);\n'
        '    p->recovery_epoch=g.submit->recoveryEpoch();\n'
        '    __atomic_store_n(&p->seq,s+2u,__ATOMIC_RELEASE);\n'
        '}\n'
        '}\n',
        'publish_cpp publishSharedStatus')
    text = once(text,
        '                if(status)g.status.noteFault();\n'
        '                if(!status)g.status.noteSuspend();\n',
        '                if(status)g.status.noteFault();\n'
        '                if(!status)g.status.noteSuspend();\n'
        '                if(status || result.guilty)++g.fault_epoch;\n'
        '                publishSharedStatus();\n',
        'publish_cpp hangcheck publishSharedStatus')
    text = once(text,
        '        if(in_size<=0x700 && out_size<=0x700) {\n'
        '            uint8_t input[0x700],output[0x700];\n',
        '        if(in_size<=0x700 && out_size<=0x700) {\n'
        '            static uint8_t input[0x700],output[0x700];\n',
        'publish_cpp mailbox poller static buffers (<=2048B kernel stack frame)')
    text = once(text,
        '    if(type==NativeAdrenoMailboxType) {\n',
        '    if(type==NativeAdrenoStatusPageType) {\n'
        '        if(live_ && gStatusPageEnabled && gStatusPage) {\n'
        '            gStatusPage->retain();\n'
        '            *memory=gStatusPage;\n'
        '            *options=kIOMapAnywhere|kIOMapReadOnly;\n'
        '            return kIOReturnSuccess;\n'
        '        }\n'
        '        return kIOReturnNotReady;\n'
        '    }\n'
        '    if(type==NativeAdrenoMailboxType) {\n',
        'publish_cpp clientMemoryForType STAT')
    text = once(text,
        '            if(!request.contiguous && request.bytes && !(request.bytes&4095) && request.bytes<=limit)\n'
        '                (void)NativeAdrenoMemory::prepareSystem((size_t)request.bytes,NativeAdrenoUserClient::systemWriteCombined(),&pages);\n',
        '            if(!request.contiguous && request.bytes && !(request.bytes&4095) && request.bytes<=limit)\n'
        '                (void)NativeAdrenoMemory::prepareSystem((size_t)request.bytes,NativeAdrenoUserClient::systemWriteCombined(),&pages,NativeAdrenoUserClient::ownedCoherent());\n',
        'publish_cpp runCore prepareSystem coherent')
    text = once(text,
        '        spans=native_adreno_bo_memory[1]-spans;\n'
        '        dispatched=mach_absolute_time();\n'
        '        unlockTimed(lockWait);\n',
        '        publishSharedStatus();\n'
        '        spans=native_adreno_bo_memory[1]-spans;\n'
        '        dispatched=mach_absolute_time();\n'
        '        unlockTimed(lockWait);\n',
        'publish_cpp runCore publishSharedStatus')
    text = once(text,
        '        {&action,0,sizeof(NativeAdrenoAbiPriority),0,0},\n'
        '        {&action,0,sizeof(NativeAdrenoAbiNote),0,0}};\n',
        '        {&action,0,sizeof(NativeAdrenoAbiPriority),0,0},\n'
        '        {&action,0,sizeof(NativeAdrenoAbiNote),0,0},\n'
        '        {&action,0,sizeof(NativeAdrenoAbiSubmitManifest),0,sizeof(NativeAdrenoAbiSubmitReply)},\n'
        '        {&action,0,sizeof(NativeAdrenoAbiSurfaceGenQuery),0,sizeof(NativeAdrenoAbiSurfaceGenReply)}};\n',
        'publish_cpp externalMethod table 19/20')
    text = once(text,
        '    const bool done=g.submit->preemptIrq();\n'
        '    IOLockUnlock(g.lock);\n',
        '    const bool done=g.submit->preemptIrq();\n'
        '    publishSharedStatus();\n'
        '    IOLockUnlock(g.lock);\n',
        'publish_cpp preemptIrq publishSharedStatus')
    text = once(text,
        'extern "C" bool native_adreno_fences(uint32_t *submitted,uint32_t *retired)\n'
        '{\n'
        '    return native_adreno_fences_detail(submitted,retired,nullptr);\n'
        '}\n',
        'extern "C" bool native_adreno_fences(uint32_t *submitted,uint32_t *retired)\n'
        '{\n'
        '    return native_adreno_fences_detail(submitted,retired,nullptr);\n'
        '}\n'
        '/* OPT-E1: non-blocking per-surface producer fence query for GopFramebuffer direct scanout. */\n'
        'extern "C" bool native_adreno_surface_fence(uint64_t first_pa,uint64_t mid_pa,uint64_t last_pa,NativeAdrenoSurfaceFenceInfo *info)\n'
        '{\n'
        '    if(info)*info={};\n'
        '    if(!g.published || !g.submit || !info)return false;\n'
        '    if(!IOLockTryLock(g.lock)) {\n'
        '        info->detail_state=1;\n'
        '        return false;\n'
        '    }\n'
        '    const bool known=g.submit->surfaceFenceProgress(first_pa,mid_pa,last_pa,info);\n'
        '    info->detail_state=known?2u:3u;\n'
        '    IOLockUnlock(g.lock);\n'
        '    return known;\n'
        '}\n',
        'publish_cpp native_adreno_surface_fence')
    text = once(text,
        '    service->setName("NativeAdrenoGpu");\n'
        '    service->registerService();\n',
        '    {\n'
        '        uint32_t wantStatusPage=1;\n'
        '        PE_parse_boot_argn("gpu-status-page",&wantStatusPage,sizeof wantStatusPage);\n'
        '        if(wantStatusPage) {\n'
        '            IOBufferMemoryDescriptor *page=IOBufferMemoryDescriptor::inTaskWithOptions(\n'
        '                kernel_task,static_cast<IOOptionBits>(kIODirectionInOut)|static_cast<IOOptionBits>(kIOMemoryMapperNone),4096,4096);\n'
        '            if(page && page->prepare()==kIOReturnSuccess && page->getBytesNoCopy()) {\n'
        '                bzero(page->getBytesNoCopy(),4096);\n'
        '                gStatusPage=page;\n'
        '                gStatusLine=static_cast<NativeAdrenoSharedStatus *>(page->getBytesNoCopy());\n'
        '                gStatusLine->magic=NativeAdrenoStatusPageMagic;\n'
        '                gStatusLine->version=NativeAdrenoStatusPageVer;\n'
        '                gStatusPageEnabled=true;\n'
        '            } else if(page) {\n'
        '                page->release();\n'
        '            }\n'
        '        }\n'
        '        NativeAdrenoUserClient::setStatusPageEnabled(gStatusPageEnabled);\n'
        '        IOLockLock(g.lock);\n'
        '        publishSharedStatus();\n'
        '        IOLockUnlock(g.lock);\n'
        '    }\n'
        '    {\n'
        '        static constexpr uint32_t kQualcommVendorId=0x5143u;\n'
        '        const uint32_t deviceId=(info && info->chip_id)?info->chip_id:NativeAdrenoChipA830;\n'
        '        if(OSData *vd=OSData::withBytes(&kQualcommVendorId,sizeof(kQualcommVendorId))) {\n'
        '            service->setProperty("vendor-id",vd);vd->release();\n'
        '        }\n'
        '        if(OSData *dd=OSData::withBytes(&deviceId,sizeof(deviceId))) {\n'
        '            service->setProperty("device-id",dd);dd->release();\n'
        '        }\n'
        '    }\n'
        '    service->setName("NativeAdrenoGpu");\n'
        '    service->registerService();\n',
        'publish_cpp status page init + vendor-id/device-id')
    return text


def client_cpp(text):
    text = once(text,
        '#include <IOKit/IOReturn.h>\n'
        '#include <string.h>\n',
        '#include <IOKit/IOReturn.h>\n'
        '#if defined(KERNEL) || defined(NATIVE_ADRENO_HOST_TEST)\n'
        '#include <IOKit/IOLib.h>\n'
        '#else\n'
        '#include <stdlib.h>\n'
        '#endif\n'
        '#include <string.h>\n',
        'client_cpp allocator header')
    text = once(text,
        '    NativeAdrenoAbiSubmit request{};\n'
        '    request.buffer_count=(uint32_t)count;\n'
        '    request.queue=queue;\n'
        '    request.wait_fence=wait_fence;\n'
        '    request.wait_timeout_ns=wait_timeout_ns;\n'
        '    for(size_t i=0;i<count;++i)request.buffers[i]=buffers[i];\n'
        '    NativeAdrenoAbiSubmitReply reply{};\n'
        '    const IOReturn status=transport_.call(transport_.cookie,NativeAdrenoMethodSubmit,\n'
        '        &request,sizeof(request),&reply,sizeof(reply));\n'
        '    if(!status)*fence=reply.fence;\n'
        '    return status;\n',
        '#if defined(KERNEL) || defined(NATIVE_ADRENO_HOST_TEST)\n'
        '    NativeAdrenoAbiSubmit *request=static_cast<NativeAdrenoAbiSubmit *>(IOMallocZero(sizeof(*request)));\n'
        '#else\n'
        '    NativeAdrenoAbiSubmit *request=static_cast<NativeAdrenoAbiSubmit *>(calloc(1,sizeof(*request)));\n'
        '#endif\n'
        '    if(!request)return kIOReturnNoMemory;\n'
        '    request->buffer_count=(uint32_t)count;\n'
        '    request->queue=queue;\n'
        '    request->wait_fence=wait_fence;\n'
        '    request->wait_timeout_ns=wait_timeout_ns;\n'
        '    for(size_t i=0;i<count;++i)request->buffers[i]=buffers[i];\n'
        '    NativeAdrenoAbiSubmitReply reply{};\n'
        '    const IOReturn status=transport_.call(transport_.cookie,NativeAdrenoMethodSubmit,\n'
        '        request,sizeof(*request),&reply,sizeof(reply));\n'
        '#if defined(KERNEL) || defined(NATIVE_ADRENO_HOST_TEST)\n'
        '    IOFree(request,sizeof(*request));\n'
        '#else\n'
        '    free(request);\n'
        '#endif\n'
        '    if(!status)*fence=reply.fence;\n'
        '    return status;\n',
        'client_cpp submit heap request')
    return text


def hwinit_cpp(text):
    text = once(text,
        'IOReturn NativeAdrenoA830HwInit::restoreList(uint8_t *out,size_t capacity,size_t *written)\n'
        '{\n'
        '    constexpr size_t ni=sizeof(NativeAdrenoA830Ifpc)/sizeof(uint32_t);\n'
        '    constexpr size_t np=sizeof(NativeAdrenoA830Pwrup)/sizeof(uint32_t);\n'
        '    uint32_t ifpc[ni],preempt[np],dynamic[28*7*3];unsigned count=0;\n'
        '    if(!aperture(0))return kIOReturnIOError;\n'
        '    for(size_t i=0;i<ni;++i)if(!read(NativeAdrenoA830Ifpc[i],&ifpc[i]))return kIOReturnIOError;\n'
        '    for(size_t i=0;i<np;++i)if(!read(NativeAdrenoA830Pwrup[i],&preempt[i]))return kIOReturnIOError;\n'
        '    for(unsigned pipe=1;pipe<8;++pipe) {\n'
        '        if(!aperture(pipe))return kIOReturnIOError;\n'
        '        for(const auto &row:NativeAdrenoA830Dynamic)if(row[2]&(1u<<pipe)) {\n'
        '            dynamic[count*3]=pipe<<12;dynamic[count*3+1]=row[0];\n'
        '            if(!read(row[0],&dynamic[count*3+2]))return kIOReturnIOError;\n'
        '            ++count;\n'
        '        }\n'
        '    }\n'
        '    if(!aperture(0))return kIOReturnIOError;\n'
        '    const NativeAdrenoPwrupCounts counts={ni,np,count};\n'
        '    return NativeAdrenoPwrupList::pack(counts,NativeAdrenoA830Ifpc,ifpc,NativeAdrenoA830Pwrup,preempt,\n'
        '        dynamic,out,capacity,written);\n'
        '}\n',
        'IOReturn NativeAdrenoA830HwInit::restoreList(uint8_t *out,size_t capacity,size_t *written)\n'
        '{\n'
        '    if(!out || !written)return kIOReturnBadArgument;\n'
        '    *written=0;\n'
        '    constexpr size_t ni=sizeof(NativeAdrenoA830Ifpc)/sizeof(uint32_t);\n'
        '    constexpr size_t np=sizeof(NativeAdrenoA830Pwrup)/sizeof(uint32_t);\n'
        '    uint32_t count=0;\n'
        '    for(unsigned pipe=1;pipe<8;++pipe)\n'
        '        for(const auto &row:NativeAdrenoA830Dynamic)if(row[2]&(1u<<pipe))++count;\n'
        '    if(ni>0xff || np>0xff || count>0xffff)return kIOReturnBadArgument;\n'
        '    const NativeAdrenoPwrupCounts counts={static_cast<uint32_t>(ni),static_cast<uint32_t>(np),count};\n'
        '    const size_t needed=NativeAdrenoPwrupList::requiredBytes(counts);\n'
        '    if(capacity<needed)return kIOReturnNoResources;\n'
        '    uint32_t *hdr=reinterpret_cast<uint32_t *>(out);\n'
        '    hdr[0]=0;hdr[1]=0;hdr[2]=0;hdr[3]=0;\n'
        '    uint32_t *cursor=hdr+4;\n'
        '    auto clearOut=[&]() {for(size_t i=0;i<needed;++i)out[i]=0;};\n'
        '    if(!aperture(0)) {clearOut();return kIOReturnIOError;}\n'
        '    for(size_t i=0;i<ni;++i) {\n'
        '        uint32_t val=0;\n'
        '        if(!read(NativeAdrenoA830Ifpc[i],&val)) {clearOut();return kIOReturnIOError;}\n'
        '        *cursor++=NativeAdrenoA830Ifpc[i];*cursor++=val;\n'
        '    }\n'
        '    for(size_t i=0;i<np;++i) {\n'
        '        uint32_t val=0;\n'
        '        if(!read(NativeAdrenoA830Pwrup[i],&val)) {clearOut();return kIOReturnIOError;}\n'
        '        *cursor++=NativeAdrenoA830Pwrup[i];*cursor++=val;\n'
        '    }\n'
        '    for(unsigned pipe=1;pipe<8;++pipe) {\n'
        '        if(!aperture(pipe)) {clearOut();return kIOReturnIOError;}\n'
        '        for(const auto &row:NativeAdrenoA830Dynamic)if(row[2]&(1u<<pipe)) {\n'
        '            uint32_t val=0;\n'
        '            if(!read(row[0],&val)) {clearOut();return kIOReturnIOError;}\n'
        '            *cursor++=pipe<<12;*cursor++=row[0];*cursor++=val;\n'
        '        }\n'
        '    }\n'
        '    if(!aperture(0)) {clearOut();return kIOReturnIOError;}\n'
        '    out[12]=static_cast<uint8_t>(counts.ifpc);\n'
        '    out[13]=static_cast<uint8_t>(counts.preemption);\n'
        '    out[14]=static_cast<uint8_t>(counts.dynamic&0xff);\n'
        '    out[15]=static_cast<uint8_t>((counts.dynamic>>8)&0xff);\n'
        '    *written=needed;\n'
        '    return kIOReturnSuccess;\n'
        '}\n',
        'hwinit_cpp restoreList direct pack')
    return text


def derive(file, raw):
    text = raw.decode('utf-8').replace('\r\n', '\n')
    if file == 'NativeAdrenoABI.h':
        text = abi_h(text)
    elif file == 'NativeAdrenoMemory.h':
        text = memory_h(text)
    elif file == 'NativeAdrenoMemory.cpp':
        text = memory_cpp(text)
    elif file == 'NativeAdrenoVm.h':
        text = vm_h(text)
    elif file == 'NativeAdrenoVm.cpp':
        text = vm_cpp(text)
    elif file == 'NativeAdrenoSubmit.h':
        text = submit_h(text)
    elif file == 'NativeAdrenoSubmit.cpp':
        text = submit_cpp(text)
    elif file == 'NativeAdrenoUserClient.h':
        text = userclient_h(text)
    elif file == 'NativeAdrenoUserClient.cpp':
        text = userclient_cpp(text)
    elif file == 'NativeAdrenoPublish.cpp':
        text = publish_cpp(text)
    elif file == 'NativeAdrenoClient.cpp':
        text = client_cpp(text)
    elif file == 'NativeAdrenoA830HwInit.cpp':
        text = hwinit_cpp(text)
    else:
        raise ValueError('no ABI parity derivation for ' + file)
    return text.encode('utf-8')
