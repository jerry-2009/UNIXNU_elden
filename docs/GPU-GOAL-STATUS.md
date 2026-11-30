# Complete offline GPU build — delivered

The Y700 SM8750/A830 offline chain completed on 2026-11-16 at source revision
`9fca00698102d4631941a5a5d3743fbf2d212b66`. Native C++, the Elden board adapter,
Rust bridge, Turnip, Metal plugin, full native/prelink and entry preparation all
passed. The final source-built baseline is fixed at a13e5087; its28 kernel stages
completed from a new output. GPU sources and outputs share one consolidated tree.

[Build instructions](GPU-BUILD.md), [merge/activation boundaries](GPU-MERGE.md),
[complete evidence](evidence/gpu-complete-20261116.json), and
[delivery receipt](evidence/gpu-delivery-20261116.json) are authoritative.
Earlier `GPU-OFFLINE.md` and progress evidence describe the component milestones.
The next agent's offline optimization plan, CiscoMac worktrees, and mainline
acceptance order are in [GPU-OPTIMIZATION-HANDOFF.md](GPU-OPTIMIZATION-HANDOFF.md).

## Results

| Item | Evidence |
| --- | --- |
| Native driver | 27 core C++ units plus runtime/framebuffer/votes/firmware providers; complete link with30 original Apple execution regions preserved |
| Board integration | Exact-source SM8750 adapter; Elden14GPU/3GMU OPPs; GPUCC0x9800, ACTLR0x303, shared RPMh owner, opt-in startup and bounded recovery drain |
| GPU ABI checks | Original IOGPU entry hashes and C2/D2 targets,136-byte instance,168-slot vtable/seven owned overrides, late initializers and required providers checked |
| Lifetime tests | Actual call gate, drain, runtime and presenter methods; concurrency, cancellation, owner replacement, mapping failure and retained-resource behavior |
| Rust | ARM64/iOS17 static archive222474240B, SHA e9f16c670b28…; all26 UniXNU patches and frozen Cargo dependencies |
| Turnip | ARM64/iOS17 dylib17945576B, SHA a6b44b1c5ba4…; exact Mesa pin and23 patches |
| Metal | A830 six-SP frontend and probe linked; bundle, Turnip and probe pass strict4KiB signatures and entitlement readback |
| Kernel | Entry-ready image54935656B, SHA6107140d70e7… |
| Delivery | 87270508B archive,37 files read back against hashes; Windows transfer SHA cef8999016da9aeb3ff69c0ca73043ad839814b58a3dfcaa352374e8069da1f1 |

The archive is at
`D:\Desktop\Git\Patch\Y700-Elden\edl_work\gpu-complete-20261116\elden-a830-offline.tar.gz`.
Full records are in the corresponding workbench `lab/records/gpu-complete-20261116`.
Mac source/outputs remain isolated in `UniXNU_elden-gpu-offline/lab/gpu-goal-20261115`;
`complete-3` is the accepted consolidated build. All build jobs are terminal.

## Wave 10 full-asset offline closure (2026-11-30)

A full fresh 20-stage rebuild (`resumed_userspace: false`, `full_asset_source_closure: true`)
and 31-phase offline verification suite completed on `CiscoMac.local` under
`lab/gpu-goal-20261115/wave10-closure-20261130-v3` (build source revision
`182b45a40518b2f92cad57c06335b5aef9d0cd87`, `verify-v2` suite revision
`08d41f25a5be8021296ba7def00fe5a566232465`):

| Item | Wave 10 Verified Evidence (`full_asset_source_closure: true`) |
| --- | --- |
| Build chain | 20/20 `BUILD_GPU_COMPLETE` stages `rc=0`, `resumed_userspace: false`; ABI v2 + OPT-E1 / `DisplayFenceWatch` hooks included; 136B instance / 168 vtable slots / `[0,1,7,39,40,41,140]` / 30 Apple execution regions preserved |
| Kernel & native | `entry/kernel.macho` `54,952,040 B` (`4c665b55cafb5097de5b1d546fd715244cecc8de4f4ece51db3cb8ace5413329`); `linked/kernel.macho` (`85dfdcbc6acacf3cbf99c348df329554e9d20f49507c754b7f6ba1d19f9b0560`); `linked/native.macho` `22,108,576 B` (`5867746feeb9a832c19f4c2c8ccc3ca2fa81ea4f7a85da87fcde526060482400`); `linked/libEldenGpu.a` `3,450,224 B` (`ec0f989a770685723a6f03f89c825db865f7c60748744b08a685800cfce41203`) |
| Userspace & 4K codesign | `libadreno_metal_bridge.a` `302,944,264 B` (`93988e2c73f83b3da8e22dcf0a0f56e7685a58642b596a63956ad0167534c596`); `NativeAdrenoMetal` `25,410,480 B` (`19897f09...`, 4K CDHash `04666ace7c8c43f74be28cf85a52ee412105a443`); `libvulkan_freedreno.dylib` `17,362,048 B` (`d6eb5dd4...`, 4K CDHash `6ea4ae317acb8b13408e022764fb4088911fba70`); `adrenoprobed` `127,584 B` (`78d5ccfc...`, 4K CDHash `055910cc060a57d8445f94fae2e5fe41100b0a1a`) |
| Offline package | `elden-a830-offline.tar.gz` `111,550,664 B`, 37 files, SHA-256 `6da0be44153d5c4ec96fbab72b0cc4f677af3ac933acca1f36766f2befcbb766`, `archive_readback_passed: true`, `default_enabled: false` |
| Verification gate | `verify-v2/offline-verification.json` (`420393dfd1bfe325374ffe087cb0c68984142f04b145b5b44971a02b261031af`): **31/31 phases `rc=0` PASS**, **17/17 guardrails `true`** (`a830-abi-v2-parity` 52 pos + 5 neg / 308 iters / `frame_check_passed: true`) |
| Readiness dossier | `verify-v2/bringup-readiness-dossier/bringup-readiness-dossier.json` (`065b498fec5c56bf13999f780a3cc65787612efbfe8b13945379919f9caebb96`, schema `elden-gpu-bringup-readiness-dossier/1`): `prewarm_key_sha256` `15e6de84363c2656af20a3b2d74f87af30ce5439fa0e8754929c186aaaa38451` (translator `779eb522b45615ab7a2e96f823502715238e472b`); matrix `327` pos + `185` neg / `43,576` iters; `merge_hygiene` `eldengpu_present: true`, `gpu_tools_count: 54`, `host_path_hits: 0`, `unpinned_refs: 0` |

All qualification boundaries below remain strictly unchanged: `hardware_qualified`,
`device_access`, `boot_image_packaged`, `default_enabled`, and
`live_policy_selected` remain `false`, and all 10 `HARDWARE_PENDING` items remain
open for physical `TB322FC` bringup.

## Qualification boundary

The supplementary **GPU-specific** ABI audit passes. The legacy prelinker's
`abi_qualified`, `loadable`, `runtime_qualified`, and
`instruction_relocation_complete` remain false; no global or hardware
qualification is inferred or relabeled. This is an offline build deliverable,
not a flashable or hardware-qualified boot image. No tablet access, deployment,
or mainline merge occurred.

GPU startup is disabled by default. The publication marker is outside the Data
overlay. Full merged boot arguments, Data/union loading, trust integration and
AVB still belong to the next coordinated hardware candidate. Cmd-db/route/chip
checks and real ZAP authentication must succeed on hardware before rendering can
be claimed. Power-off, soft restart, suspend/resume, dynamic power management,
frame rate and battery behavior remain unqualified. Shutdown retains allocations,
mappings and shared votes until reset.

Warnings remain explicit:14 reviewed core warnings; runtime3 publisher/1 memory
and5 inherited display warnings;26 baseline recovery warnings. New board runtime,
frame bridge, presenter, votes and firmware compile without warnings. Userland
Turnip retains its upstream legacy dyld representation and the recorded linker
warnings; no chained-fixup success is fabricated.

## Reproduction and corrections

The first complete attempt required explicit baseline resume; later attempts
exposed a missing LLVM PATH and Mesa selecting Apple's old Bison. Corrected
Bison3.8 selection is a private executable wrapper because `find_program` ignores
BISON. Failed directories/logs are retained. The accepted run resumes its own
hash-checked native and Rust stages; it imports no old GPU objects from another
build. The final source and build-driver hash match the published revision.

Windows Git archive/autocrlf, not published patch blobs, caused the earlier CRLF
problem. Export now reads raw Git objects and records raw/output hashes. User
confirmed the desired source is `steelbrain/metal2vulkan` **development**; the
qualified pin624bab+26 patches stays paired with UniXNU95c6788 tooling. Current
development is observed for updates but not substituted independently. The update
reviewer now covers all native/frontend/support/runtime entries and produces an
unaccepted proposal. Records are in `lab/reference-reviews/20261115-gpu-complete-review`.

The complete offline objective is fulfilled. Future hardware and mainline work
must use the handoff boundaries above; they are not included in this completion.
