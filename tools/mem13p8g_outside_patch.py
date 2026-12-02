"""Deterministic XNU 23.6.0 source deriver combining Route B KVA tuning (316a063a)
with upstream window-outside-memory-adoption (7 XNU files) for 13.822 GiB RAM.

Route B KVA preserved intact:
  - ZONE_MAP_VA_SIZE = 16 GiB (down from 24 GiB)
  - compressor_pool_max_size <= 6 GiB
  - BOOTSTRAP_TABLE_SIZE = 36 pages (147,456 B)
  - T1SZ_BOOT = 25, gVirtBase = 0xfffffff00427c000 unchanged

Upstream window-outside-memory-adoption (7 files, 5 XNU 23.6.0 conflict hunks resolved):
  1. osfmk/vm/pmap.h: declare pmap_adopt_outside_page(ppnum_t pn)
  2. osfmk/arm/pmap/pmap_data.h: outside range globals, pa_valid(), pa_index(), pai_to_pa()
  3. osfmk/arm/pmap/pmap.c: outside range globals, pai_to_pa(), 2-arg _vm_object_allocate()
     [Conflict #1], pmap_remove_options() aperture guard, pmap_has_managed_page(),
     pmap_adopt_outside_page() with ml_memory_probe()
  4. osfmk/arm/pmap/pmap_data.c: const npages + outside_pages [Conflict #2], vm_outside_valid
     bitmap allocation, pmap_object offset via pa_index(), pmap_flush_noncoherent_page(pai_to_pa)
     [Conflict #3]
  5. osfmk/arm64/arm_vm_init.c: Route B BOOTSTRAP_TABLE_SIZE fix + arm_vm_outside_range_t
     [Conflict #4], /chosen/darwinboot-memory-outside (+ kept) parser, memory-outside=0
     kill-switch, ptov_table entry, arm_vm_outside_va placed below gVirtBase
  6. osfmk/arm64/machine_routines.c: ml_memory_probe_fault(), ml_memory_probe(),
     ml_adopt_outside_memory() (STARTUP EARLY_BOOT) using XNU 23.6.0 vm_page_create(pn, pn+1)
  7. osfmk/arm64/sleh.c: PLAT_ERR_SRC_SYNC probe-read skip in arm64_platform_error(),
     arm_vm_outside_va fault panic guard before static_memory_end check [Conflict #5]
"""
import hashlib
from mem12g_kva_patch import (
    BOOTSTRAP_PAGES_12G,
    BOOTSTRAP_BYTES_12G,
    ZONE_MAP_VA_GIB,
    COMPRESSOR_MAX_GIB,
    derive as derive_kva_only,
)

OUTSIDE_HASHES = {
    "vm_pmap.h": "55b335cc0887eedd378297777bd677719a7cba52df47b8e4fb15cb8a776e9455",
    "pmap_data.h": "50f8cdf2472f2ce8c74c922188cbe099201633df37fc5a13dd8b191e0f22b292",
    "pmap.c": "e9c9caaffb8df5dfa3f840ef113fc159a0497fdddef9150bdaf4b9df44986653",
    "pmap_data.c": "d8f49737617307a97e9b5c2586c16448e9183e06905176a6139c443eb164151e",
    "arm_vm_init.c": "372d0449a312dc4391aa1e6b5adee35dd2a87b4c7beb0000954a3d84808493e3",
    "machine_routines.c": "5d0fa1800ca6e65851006bcb276d858c79c07172b4da63570ab7e81a800e544a",
    "sleh.c": "0f86b5dc14184bff2a136cc149db6fd6c2b85bc4b2e3d235272919ad5eae2499",
}


def _replace_once(data: bytes, old: bytes, new: bytes, label: str) -> bytes:
    cnt = data.count(old)
    if cnt != 1:
        raise ValueError(f"{label}: expected 1 match, got {cnt}")
    return data.replace(old, new, 1)


def derive_outside(name: str, data: bytes, bootstrap_pages: int = BOOTSTRAP_PAGES_12G) -> bytes:
    if name in ("pmap.h", "assym.s", "zalloc.c", "vm_compressor.c"):
        return derive_kva_only(name, data, bootstrap_pages)

    if name in OUTSIDE_HASHES and name != "pmap_data.c":
        got = hashlib.sha256(data).hexdigest()
        if got != OUTSIDE_HASHES[name]:
            raise ValueError(f"Unexpected input SHA256 for {name}: {got}")

    if name == "vm_pmap.h":
        old = b"extern boolean_t pmap_has_managed_page(ppnum_t first, ppnum_t last);\n"
        new = (
            b"extern boolean_t pmap_has_managed_page(ppnum_t first, ppnum_t last);\n"
            b"#if defined(__arm64__)\n"
            b"/* A page of DRAM outside the managed span becomes a managed page, mapped in the physical aperture. */\n"
            b"extern kern_return_t pmap_adopt_outside_page(ppnum_t pn);\n"
            b"#endif /* defined(__arm64__) */\n"
        )
        return _replace_once(data, old, new, "vm_pmap.h:pmap_adopt_outside_page")

    if name == "pmap_data.h":
        data = _replace_once(
            data,
            b"extern pmap_paddr_t vm_first_phys, vm_last_phys;\n",
            (
                b"extern pmap_paddr_t vm_first_phys, vm_last_phys;\n\n"
                b"/**\n"
                b" * Memory outside the managed span (arm_vm_init.c, arm_vm_outside_base): a second\n"
                b" * range [vm_outside_first_phys, vm_outside_last_phys) below vm_first_phys whose\n"
                b" * pages become kernel-managed one by one as they are adopted. A bit in\n"
                b" * vm_outside_valid marks an adopted page; its entries in the per-page tables\n"
                b" * follow those of the span, from index vm_outside_first_index.\n"
                b" */\n"
                b"extern pmap_paddr_t vm_outside_first_phys, vm_outside_last_phys;\n"
                b"extern unsigned int vm_outside_first_index;\n"
                b"extern uint64_t *vm_outside_valid;\n"
            ),
            "pmap_data.h:globals",
        )
        data = _replace_once(
            data,
            b"static inline bool\npa_valid(pmap_paddr_t pa)\n{\n\treturn (pa >= vm_first_phys) && (pa < vm_last_phys);\n}\n",
            (
                b"static inline bool\npa_valid(pmap_paddr_t pa)\n{\n"
                b"\tif (__probable(pa >= vm_first_phys)) {\n"
                b"\t\treturn pa < vm_last_phys;\n"
                b"\t}\n"
                b"\tif ((pa < vm_outside_first_phys) || (pa >= vm_outside_last_phys)) {\n"
                b"\t\treturn false;\n"
                b"\t}\n"
                b"\tconst unsigned int page = (unsigned int)atop(pa - vm_outside_first_phys);\n"
                b"\treturn (os_atomic_load(&vm_outside_valid[page / 64], relaxed) >> (page % 64)) & 1;\n"
                b"}\n"
            ),
            "pmap_data.h:pa_valid",
        )
        data = _replace_once(
            data,
            b"static inline unsigned int\npa_index(pmap_paddr_t pa)\n{\n\treturn (unsigned int)atop(pa - vm_first_phys);\n}\n",
            (
                b"static inline unsigned int\npa_index(pmap_paddr_t pa)\n{\n"
                b"\tif (__probable(pa >= vm_first_phys)) {\n"
                b"\t\treturn (unsigned int)atop(pa - vm_first_phys);\n"
                b"\t}\n"
                b"\treturn vm_outside_first_index + (unsigned int)atop(pa - vm_outside_first_phys);\n"
                b"}\n\n"
                b"/**\n"
                b" * The physical address of the page a physical address index stands for.\n"
                b" *\n"
                b" * @param pai The index returned by pa_index() for the page.\n"
                b" */\n"
                b"static inline pmap_paddr_t\npai_to_pa(unsigned int pai)\n{\n"
                b"\tif (__probable(pai < vm_outside_first_index)) {\n"
                b"\t\treturn vm_first_phys + ((pmap_paddr_t)pai << PAGE_SHIFT);\n"
                b"\t}\n"
                b"\treturn vm_outside_first_phys + ((pmap_paddr_t)(pai - vm_outside_first_index) << PAGE_SHIFT);\n"
                b"}\n"
            ),
            "pmap_data.h:pa_index_and_pai_to_pa",
        )
        return data

    if name == "pmap.c":
        data = _replace_once(
            data,
            (
                b"SECURITY_READ_ONLY_LATE(pmap_paddr_t)   vm_first_phys = (pmap_paddr_t) 0;\n"
                b"SECURITY_READ_ONLY_LATE(pmap_paddr_t)   vm_last_phys = (pmap_paddr_t) 0;\n"
            ),
            (
                b"SECURITY_READ_ONLY_LATE(pmap_paddr_t)   vm_first_phys = (pmap_paddr_t) 0;\n"
                b"SECURITY_READ_ONLY_LATE(pmap_paddr_t)   vm_last_phys = (pmap_paddr_t) 0;\n"
                b"/* Memory outside the managed span (pmap_data.h): its range, the index of its first page's entries, its adopted pages. */\n"
                b"SECURITY_READ_ONLY_LATE(pmap_paddr_t)   vm_outside_first_phys = (pmap_paddr_t) 0;\n"
                b"SECURITY_READ_ONLY_LATE(pmap_paddr_t)   vm_outside_last_phys = (pmap_paddr_t) 0;\n"
                b"SECURITY_READ_ONLY_LATE(unsigned int)   vm_outside_first_index = UINT_MAX;\n"
                b"SECURITY_READ_ONLY_LATE(uint64_t *)     vm_outside_valid = NULL;\n"
            ),
            "pmap.c:globals",
        )
        data = _replace_once(
            data,
            b"\tconst vm_offset_t kva = phystokv(vm_first_phys + (pmap_paddr_t)ptoa(pai));\n",
            b"\tconst vm_offset_t kva = phystokv(pai_to_pa(pai));\n",
            "pmap.c:pai_to_pa_1",
        )
        # Conflict #1: XNU 23.6.0 _vm_object_allocate takes 2 arguments (no VM_MAP_SERIAL_SPECIAL)
        data = _replace_once(
            data,
            b"\t_vm_object_allocate(mem_size, pmap_object);\n",
            (
                b"\t/* A page's offset in the object is its index in the per-page tables: the span's pages, then those outside it. */\n"
                b"\t_vm_object_allocate(mem_size + (vm_outside_last_phys - vm_outside_first_phys), pmap_object);\n"
            ),
            "pmap.c:vm_object_allocate",
        )
        data = _replace_once(
            data,
            b"\tvm_offset_t kva = phystokv(vm_first_phys + (pmap_paddr_t)ptoa(pai));\n",
            b"\tvm_offset_t kva = phystokv(pai_to_pa(pai));\n",
            "pmap.c:pai_to_pa_2",
        )
        data = _replace_once(
            data,
            (
                b"\tif (__improbable((pmap == kernel_pmap) && (va >= physmap_base) && (va < physmap_end))) {\n"
                b"\t\tpanic(\"%s: attempt to remove mappings from the physical aperture for va: %p\", __func__, (const void *) va);\n"
                b"\t}\n"
            ),
            (
                b"\tif (__improbable((pmap == kernel_pmap) && (va >= physmap_base) && (va < physmap_end))) {\n"
                b"\t\tpanic(\"%s: attempt to remove mappings from the physical aperture for va: %p\", __func__, (const void *) va);\n"
                b"\t}\n"
                b"\t/* The aperture's addresses of the memory outside the managed span (arm_vm_init.c) likewise. */\n"
                b"\textern const vm_map_address_t arm_vm_outside_va, arm_vm_outside_va_end;\n"
                b"\tif (__improbable((pmap == kernel_pmap) && (va >= arm_vm_outside_va) && (va < arm_vm_outside_va_end))) {\n"
                b"\t\tpanic(\"%s: attempt to remove mappings from the physical aperture for va: %p\", __func__, (const void *) va);\n"
                b"\t}\n"
            ),
            "pmap.c:remove_guard",
        )
        data = _replace_once(
            data,
            (
                b"\tif (ptoa(last) < vm_first_phys) {\n"
                b"\t\treturn FALSE;\n"
                b"\t}\n\n"
                b"\treturn TRUE;\n"
                b"}\n"
            ),
            (
                b"\tif (ptoa(last) < vm_first_phys) {\n"
                b"\t\t/* Below the span only the adopted pages of the memory outside it are managed. */\n"
                b"\t\tfor (ppnum_t pn = first; pn <= last; pn++) {\n"
                b"\t\t\tif (ptoa(pn) >= vm_outside_last_phys) {\n"
                b"\t\t\t\tbreak;\n"
                b"\t\t\t}\n"
                b"\t\t\tif (pa_valid(ptoa(pn))) {\n"
                b"\t\t\t\treturn TRUE;\n"
                b"\t\t\t}\n"
                b"\t\t}\n"
                b"\t\treturn FALSE;\n"
                b"\t}\n\n"
                b"\treturn TRUE;\n"
                b"}\n\n"
                b"/*\n"
                b" * Make one page of the memory outside the managed span a kernel-managed page: map it in the physical aperture, as\n"
                b" * the span's own pages are (kernel read-write, never executable), then mark it. The caller owns the page: nothing\n"
                b" * maps it, and it is not handed to the VM before this returns. Not for pages the firmware keeps.\n"
                b" */\n"
                b"kern_return_t\n"
                b"pmap_adopt_outside_page(ppnum_t pn)\n"
                b"{\n"
                b"\tconst pmap_paddr_t pa = ptoa(pn);\n\n"
                b"\tif ((pa < vm_outside_first_phys) || (pa >= vm_outside_last_phys)) {\n"
                b"\t\treturn KERN_INVALID_ARGUMENT;\n"
                b"\t}\n"
                b"\tconst unsigned int page = (unsigned int)atop(pa - vm_outside_first_phys);\n"
                b"\tconst uint64_t bit = 1ULL << (page % 64);\n"
                b"\tif (os_atomic_load(&vm_outside_valid[page / 64], relaxed) & bit) {\n"
                b"\t\treturn KERN_ALREADY_IN_SET;\n"
                b"\t}\n\n"
                b"\tconst vm_map_address_t va = phystokv(pa);\n"
                b"\tconst pt_attr_t * const pt_attr = pmap_get_pt_attr(kernel_pmap);\n"
                b"\tpt_entry_t *ptep;\n\n"
                b"\twhile ((ptep = pmap_pte(kernel_pmap, va)) == PT_ENTRY_NULL) {\n"
                b"\t\tconst kern_return_t kr = pmap_expand(kernel_pmap, va, 0, pt_attr_leaf_level(pt_attr));\n"
                b"\t\tif (kr != KERN_SUCCESS) {\n"
                b"\t\t\treturn kr;\n"
                b"\t\t}\n"
                b"\t}\n"
                b"\tif (__improbable(*ptep != ARM_PTE_EMPTY)) {\n"
                b"\t\tpanic(\"%s: aperture address %p of page 0x%x is mapped: 0x%llx\", __func__, (void *)va, pn, (unsigned long long)*ptep);\n"
                b"\t}\n"
                b"\tpt_entry_t pte = pa_to_pte(pa) | ARM_PTE_TYPE_VALID | ARM_PTE_AF | ARM_PTE_SH(SH_OUTER_MEMORY) |\n"
                b"\t    ARM_PTE_ATTRINDX(CACHE_ATTRINDX_DEFAULT) | ARM_PTE_AP(AP_RWNA) | ARM_PTE_NX | ARM_PTE_PNX;\n"
                b"#if __ARM_KERNEL_PROTECT__\n"
                b"\tpte |= ARM_PTE_NG;\n"
                b"#endif /* __ARM_KERNEL_PROTECT__ */\n"
                b"\twrite_pte_strong(ptep, pte);\n"
                b"\t/* The loader's map called the page free; a load the system refuses says it is another owner's. */\n"
                b"\textern bool ml_memory_probe(vm_offset_t va);\n"
                b"\tif (!ml_memory_probe(va)) {\n"
                b"\t\twrite_pte_strong(ptep, ARM_PTE_EMPTY);\n"
                b"\t\tflush_mmu_tlb_region(va, PAGE_SIZE);\n"
                b"\t\treturn KERN_PROTECTION_FAILURE;\n"
                b"\t}\n"
                b"\tos_atomic_or(&vm_outside_valid[page / 64], bit, release);\n"
                b"\treturn KERN_SUCCESS;\n"
                b"}\n"
            ),
            "pmap.c:adopt_outside_page",
        )
        return data

    if name == "pmap_data.c":
        # Conflict #2: XNU 23.6.0 declares `const unsigned int npages`
        data = _replace_once(
            data,
            (
                b"\t/* Number of VM pages that span all of kernel-managed memory. */\n"
                b"\tconst unsigned int npages = (unsigned int)atop(mem_size);\n"
            ),
            (
                b"\t/* Number of VM pages that span all of kernel-managed memory, then those of the memory outside the span. */\n"
                b"\textern pmap_paddr_t arm_vm_outside_base, arm_vm_outside_end;\n"
                b"\tconst unsigned int outside_pages = (unsigned int)atop(arm_vm_outside_end - arm_vm_outside_base);\n"
                b"\tconst unsigned int npages = (unsigned int)atop(mem_size) + outside_pages;\n"
                b"\tconst vm_size_t outside_valid_size = ((outside_pages + 63) / 64) * sizeof(uint64_t);\n"
            ),
            "pmap_data.c:npages",
        )
        data = _replace_once(
            data,
            (
                b"\tpp_attr_table = (pp_attr_t *)phystokv(avail_start);\n"
                b"\tavail_start = PMAP_ALIGN(avail_start + pp_attr_table_size, __alignof(pmap_io_range_t));\n"
            ),
            (
                b"\tpp_attr_table = (pp_attr_t *)phystokv(avail_start);\n"
                b"\tavail_start = PMAP_ALIGN(avail_start + pp_attr_table_size, __alignof(uint64_t));\n\n"
                b"\t/* One bit a page of the memory outside the span: set when the page is adopted. Cleared with the tables below. */\n"
                b"\tif (outside_pages != 0) {\n"
                b"\t\tvm_outside_valid = (uint64_t *)phystokv(avail_start);\n"
                b"\t\tvm_outside_first_phys = arm_vm_outside_base;\n"
                b"\t\tvm_outside_last_phys = arm_vm_outside_end;\n"
                b"\t\tvm_outside_first_index = (unsigned int)atop(mem_size);\n"
                b"\t}\n"
                b"\tavail_start = PMAP_ALIGN(avail_start + outside_valid_size, __alignof(pmap_io_range_t));\n"
            ),
            "pmap_data.c:outside_valid_bitmap",
        )
        data = _replace_once(
            data,
            b"\t\t    (vm_object_offset_t) ((ptoa(VM_PAGE_GET_PHYS_PAGE(mem))) - gPhysBase);\n",
            b"\t\t    (vm_object_offset_t) ptoa_64(pa_index(ptoa(VM_PAGE_GET_PHYS_PAGE(mem))));\n",
            "pmap_data.c:pmap_object_insert_offset",
        )
        data = _replace_once(
            data,
            b"\t\tmem = vm_page_lookup(pmap_object, (pa - gPhysBase));\n",
            b"\t\tmem = vm_page_lookup(pmap_object, (vm_object_offset_t)ptoa_64(pa_index(pa)));\n",
            "pmap_data.c:pmap_object_lookup_offset",
        )
        # Conflict #3: pmap_flush_noncoherent_page with pai_to_pa(pai)
        data = _replace_once(
            data,
            b"\t\tpmap_flush_noncoherent_page((pmap_paddr_t)ptoa(pai) + vm_first_phys);\n",
            b"\t\tpmap_flush_noncoherent_page(pai_to_pa(pai));\n",
            "pmap_data.c:flush_noncoherent",
        )
        return data

    if name == "arm_vm_init.c":
        # First apply Route B KVA BOOTSTRAP_TABLE_SIZE fix
        data = derive_kva_only("arm_vm_init.c", data, bootstrap_pages)
        # Conflict #4: XNU 23.6.0 does not define arm_vm_excluded_range_t; define arm_vm_outside_range_t locally
        data = _replace_once(
            data,
            b"SECURITY_READ_ONLY_LATE(vm_map_address_t) physmap_end = (vm_map_address_t)0;\n",
            (
                b"SECURITY_READ_ONLY_LATE(vm_map_address_t) physmap_end = (vm_map_address_t)0;\n\n"
                b"/*\n"
                b" * Memory outside the managed span: DRAM below gPhysBase too far from the managed span\n"
                b" * for the linear page array. Loader lists free runs in /chosen/darwinboot-memory-outside;\n"
                b" * /chosen/darwinboot-memory-outside-kept lists firmware-kept exclusions. memory-outside=0 disables.\n"
                b" */\n"
                b"#define ARM_VM_OUTSIDE_RANGES 16\n"
                b"typedef struct {\n"
                b"\tpmap_paddr_t base;\n"
                b"\tpmap_paddr_t end;\n"
                b"} arm_vm_outside_range_t;\n"
                b"SECURITY_READ_ONLY_LATE(pmap_paddr_t)                arm_vm_outside_base;\n"
                b"SECURITY_READ_ONLY_LATE(pmap_paddr_t)                arm_vm_outside_end;\n"
                b"SECURITY_READ_ONLY_LATE(vm_map_address_t)            arm_vm_outside_va;\n"
                b"SECURITY_READ_ONLY_LATE(vm_map_address_t)            arm_vm_outside_va_end;\n"
                b"SECURITY_READ_ONLY_LATE(static arm_vm_outside_range_t) arm_vm_outside_table[ARM_VM_OUTSIDE_RANGES];\n"
                b"SECURITY_READ_ONLY_LATE(static unsigned int)         arm_vm_outside_count;\n"
            ),
            "arm_vm_init.c:outside_globals",
        )
        data = _replace_once(
            data,
            b"/* allocate a page for a page table: we support static and dynamic mappings.\n",
            (
                b"extern uint64_t gDramBase;\n\n"
                b"/* One (base, size) pair of a device tree property; false past its end. */\n"
                b"static bool\n"
                b"arm_vm_outside_pair(const uint8_t *pairs, unsigned int pairs_size, unsigned int index, uint64_t *base, uint64_t *end)\n"
                b"{\n"
                b"\tconst unsigned int offset = index * 2 * sizeof(uint64_t);\n"
                b"\tuint64_t size;\n\n"
                b"\tif (pairs == NULL || offset + 2 * sizeof(uint64_t) > pairs_size) {\n"
                b"\t\treturn false;\n"
                b"\t}\n"
                b"\tmemcpy(base, pairs + offset, sizeof(*base));\n"
                b"\tmemcpy(&size, pairs + offset + sizeof(*base), sizeof(size));\n"
                b"\t*end = *base + size;\n"
                b"\treturn true;\n"
                b"}\n\n"
                b"/* Add [base, end) to the table of runs, less the reserved ranges from `from` on. */\n"
                b"static void\n"
                b"arm_vm_outside_add(uint64_t base, uint64_t end, const uint8_t *reserved, unsigned int reserved_size, unsigned int from)\n"
                b"{\n"
                b"\tuint64_t r_base, r_end;\n\n"
                b"\tfor (unsigned int i = from; arm_vm_outside_pair(reserved, reserved_size, i, &r_base, &r_end); i++) {\n"
                b"\t\tif (r_end <= r_base || r_end <= base || r_base >= end) {\n"
                b"\t\t\tcontinue;\n"
                b"\t\t}\n"
                b"\t\tif (base < r_base) {\n"
                b"\t\t\tarm_vm_outside_add(base, r_base, reserved, reserved_size, i + 1);\n"
                b"\t\t}\n"
                b"\t\tif (end > r_end) {\n"
                b"\t\t\tarm_vm_outside_add(r_end, end, reserved, reserved_size, i + 1);\n"
                b"\t\t}\n"
                b"\t\treturn;\n"
                b"\t}\n"
                b"\t/* Whole pages only; a page partly outside the run is not the kernel's. */\n"
                b"\tbase = (base + PAGE_MASK) & ~((uint64_t)PAGE_MASK);\n"
                b"\tend &= ~((uint64_t)PAGE_MASK);\n"
                b"\tif (base >= end || arm_vm_outside_count >= ARM_VM_OUTSIDE_RANGES) {\n"
                b"\t\treturn;\n"
                b"\t}\n"
                b"\tarm_vm_outside_table[arm_vm_outside_count].base = base;\n"
                b"\tarm_vm_outside_table[arm_vm_outside_count].end = end;\n"
                b"\tarm_vm_outside_count++;\n"
                b"}\n\n"
                b"/*\n"
                b" * Read the loader's runs of free memory outside the span. Only memory below the span and inside the DRAM the\n"
                b" * device tree names counts: the page numbers of such pages lie between pmap_first_pnum and the page array.\n"
                b" */\n"
                b"static void\n"
                b"arm_vm_outside_init(void)\n"
                b"{\n"
                b"\tDTEntry chosen;\n"
                b"\tconst uint8_t *pairs, *reserved = NULL;\n"
                b"\tunsigned int pairs_size, reserved_size = 0;\n"
                b"\tuint32_t wanted = 1;\n"
                b"\tuint64_t base, end;\n"
                b"\tpmap_paddr_t low = ~(pmap_paddr_t)0, high = 0;\n\n"
                b"\tPE_parse_boot_argn(\"memory-outside\", &wanted, sizeof(wanted));\n"
                b"\tif (!wanted || SecureDTLookupEntry(NULL, \"/chosen\", &chosen) != kSuccess ||\n"
                b"\t    SecureDTGetProperty(chosen, \"darwinboot-memory-outside\", (void const **)&pairs, &pairs_size) != kSuccess) {\n"
                b"\t\treturn;\n"
                b"\t}\n"
                b"\tif (SecureDTGetProperty(chosen, \"darwinboot-memory-outside-kept\", (void const **)&reserved, &reserved_size) != kSuccess) {\n"
                b"\t\treserved = NULL;\n"
                b"\t\treserved_size = 0;\n"
                b"\t}\n"
                b"\tfor (unsigned int i = 0; arm_vm_outside_pair(pairs, pairs_size, i, &base, &end); i++) {\n"
                b"\t\tif (end <= base || base < gDramBase || end > gPhysBase) {\n"
                b"\t\t\tcontinue;\n"
                b"\t\t}\n"
                b"\t\tarm_vm_outside_add(base, end, reserved, reserved_size, 0);\n"
                b"\t}\n"
                b"\tfor (unsigned int i = 0; i < arm_vm_outside_count; i++) {\n"
                b"\t\tlow = MIN(low, arm_vm_outside_table[i].base);\n"
                b"\t\thigh = MAX(high, arm_vm_outside_table[i].end);\n"
                b"\t}\n"
                b"\tif (arm_vm_outside_count == 0) {\n"
                b"\t\treturn;\n"
                b"\t}\n"
                b"\tlow &= ~((pmap_paddr_t)ARM_TT_TWIG_OFFMASK);\n"
                b"\thigh = (high + ARM_TT_TWIG_OFFMASK) & ~((pmap_paddr_t)ARM_TT_TWIG_OFFMASK);\n"
                b"\tif (high > gPhysBase) {\n"
                b"\t\thigh = gPhysBase & ~((pmap_paddr_t)ARM_TT_TWIG_OFFMASK);\n"
                b"\t}\n"
                b"\t/* The aperture's addresses for the span come out of the kernel's address space: no more than 4 GiB of it. */\n"
                b"\tif (high <= low || high - low > ((pmap_paddr_t)4 << 30)) {\n"
                b"\t\tarm_vm_outside_count = 0;\n"
                b"\t\treturn;\n"
                b"\t}\n"
                b"\tarm_vm_outside_base = low;\n"
                b"\tarm_vm_outside_end = high;\n"
                b"}\n\n"
                b"/* The runs of memory outside the span, in the order the loader listed them; false past the last. */\n"
                b"bool\n"
                b"arm_vm_outside_range(unsigned int index, pmap_paddr_t *base, pmap_paddr_t *end)\n"
                b"{\n"
                b"\tif (index >= arm_vm_outside_count) {\n"
                b"\t\treturn false;\n"
                b"\t}\n"
                b"\t*base = arm_vm_outside_table[index].base;\n"
                b"\t*end = arm_vm_outside_table[index].end;\n"
                b"\treturn true;\n"
                b"}\n\n"
                b"/* allocate a page for a page table: we support static and dynamic mappings.\n"
            ),
            "arm_vm_init.c:outside_funcs",
        )
        data = _replace_once(
            data,
            (
                b"\tassert((temp_ptov_table[ptov_index - 1].va + temp_ptov_table[ptov_index - 1].len) <= physmap_end);\n\n"
                b"\t// Sort in descending order of segment length.  LUT traversal is linear, so largest (most likely used)\n"
                b"\t// segments should be placed earliest in the table to optimize lookup performance.\n"
                b"\tqsort(temp_ptov_table, PTOV_TABLE_SIZE, sizeof(temp_ptov_table[0]), cmp_ptov_entries);\n\n"
                b"\tmemcpy(ptov_table, temp_ptov_table, sizeof(ptov_table));\n"
                b"}\n\n"
                b"#endif // XNU_MONITOR\n"
            ),
            (
                b"\tassert((temp_ptov_table[ptov_index - 1].va + temp_ptov_table[ptov_index - 1].len) <= physmap_end);\n\n"
                b"\tif (arm_vm_outside_end != 0) {\n"
                b"\t\t/* The span of memory outside: translated, mapped page by page when its pages are adopted. */\n"
                b"\t\tif (__improbable(ptov_index >= PTOV_TABLE_SIZE)) {\n"
                b"\t\t\tpanic(\"%s: PTOV table limit exceeded by the memory outside the span\", __func__);\n"
                b"\t\t}\n"
                b"\t\ttemp_ptov_table[ptov_index].pa = arm_vm_outside_base;\n"
                b"\t\ttemp_ptov_table[ptov_index].va = arm_vm_outside_va;\n"
                b"\t\ttemp_ptov_table[ptov_index].len = arm_vm_outside_end - arm_vm_outside_base;\n"
                b"\t\t++ptov_index;\n"
                b"\t}\n\n"
                b"\t// Sort in descending order of segment length.  LUT traversal is linear, so largest (most likely used)\n"
                b"\t// segments should be placed earliest in the table to optimize lookup performance.\n"
                b"\tqsort(temp_ptov_table, PTOV_TABLE_SIZE, sizeof(temp_ptov_table[0]), cmp_ptov_entries);\n\n"
                b"\tmemcpy(ptov_table, temp_ptov_table, sizeof(ptov_table));\n"
                b"}\n\n"
                b"#endif // XNU_MONITOR\n"
            ),
            "arm_vm_init.c:ptov_table",
        )
        data = _replace_once(
            data,
            (
                b"\tstatic_memory_end = physmap_base + mem_size + (PTOV_TABLE_SIZE * ARM_TT_TWIG_SIZE); // worst possible case for block alignment\n"
                b"\tphysmap_end = physmap_base + real_phys_size + (PTOV_TABLE_SIZE * ARM_TT_TWIG_SIZE);\n"
            ),
            (
                b"\tstatic_memory_end = physmap_base + mem_size + (PTOV_TABLE_SIZE * ARM_TT_TWIG_SIZE); // worst possible case for block alignment\n"
                b"\tphysmap_end = physmap_base + real_phys_size + (PTOV_TABLE_SIZE * ARM_TT_TWIG_SIZE);\n"
                b"\tarm_vm_outside_init();\n"
                b"\tif (arm_vm_outside_end != 0) {\n"
                b"\t\t/*\n"
                b"\t\t * The aperture's addresses for the memory outside the span: below the static region, 4 GiB and the\n"
                b"\t\t * span's own length (to a whole L1 entry) under it, far above the low globals' alias at the bottom.\n"
                b"\t\t */\n"
                b"\t\tconst vm_map_address_t under = (gVirtBase & ~((vm_map_address_t)ARM_TT_L1_OFFMASK)) - ((vm_map_address_t)4 << 30);\n"
                b"\t\tconst vm_map_size_t length = arm_vm_outside_end - arm_vm_outside_base;\n\n"
                b"\t\tarm_vm_outside_va = under - ROUND_L1(length);\n"
                b"\t\tarm_vm_outside_va_end = arm_vm_outside_va + length;\n"
                b"\t\tif (arm_vm_outside_va < VM_MIN_KERNEL_AND_KEXT_ADDRESS + ((vm_map_address_t)4 << 30) || arm_vm_outside_va >= under) {\n"
                b"\t\t\tpanic(\"%s: no addresses below the static region for the memory outside the span\", __func__);\n"
                b"\t\t}\n"
                b"\t}\n"
            ),
            "arm_vm_init.c:arm_vm_outside_va",
        )
        return data

    if name == "machine_routines.c":
        old = b"/*\n *	Routine:        ml_static_mfree\n *	Function:\n */\n"
        new = (
            b"/*\n"
            b" * The free memory outside the managed span (arm_vm_init.c, arm_vm_outside_base: a DRAM bank below the span) becomes\n"
            b" * VM pages, as pages below the page array do when ml_static_mfree returns them: each is mapped in the physical\n"
            b" * aperture and marked managed in the pmap, then gets a vm_page and goes to the free list.\n"
            b" */\n"
            b"uint32_t ml_outside_memory_pages;\n"
            b"uint32_t ml_outside_memory_refused;\n\n"
            b"static volatile uint32_t ml_memory_probe_cpu;        /* the probing CPU's number plus one */\n"
            b"static volatile uint32_t ml_memory_probe_faulted;\n\n"
            b"bool\n"
            b"ml_memory_probe_fault(void)\n"
            b"{\n"
            b"\tif (ml_memory_probe_cpu != (uint32_t)cpu_number() + 1) {\n"
            b"\t\treturn false;\n"
            b"\t}\n"
            b"\tml_memory_probe_faulted = 1;\n"
            b"\treturn true;\n"
            b"}\n\n"
            b"bool\n"
            b"ml_memory_probe(vm_offset_t va)\n"
            b"{\n"
            b"\tstatic SIMPLE_LOCK_DECLARE(probe_lock, 0);\n"
            b"\tbool readable;\n\n"
            b"\tsimple_lock(&probe_lock, LCK_GRP_NULL);     /* preemption is off until the unlock */\n"
            b"\tml_memory_probe_faulted = 0;\n"
            b"\tml_memory_probe_cpu = (uint32_t)cpu_number() + 1;\n"
            b"\t__asm__ volatile (\"ldr x9, [%0]\\n\\tdsb sy\" : : \"r\"(va) : \"x9\", \"memory\");\n"
            b"\t__builtin_arm_isb(ISB_SY);\n"
            b"\tml_memory_probe_cpu = 0;\n"
            b"\treadable = !ml_memory_probe_faulted;\n"
            b"\tsimple_unlock(&probe_lock);\n"
            b"\treturn readable;\n"
            b"}\n\n"
            b"extern bool arm_vm_outside_range(unsigned int index, pmap_paddr_t *base, pmap_paddr_t *end);\n"
            b"extern uint64_t max_mem;\n"
            b"extern uint64_t max_mem_actual;\n"
            b"extern uint64_t mem_actual;\n"
            b"extern uint64_t sane_size;\n\n"
            b"__startup_func\n"
            b"static void\n"
            b"ml_adopt_outside_memory(void)\n"
            b"{\n"
            b"\tpmap_paddr_t base, end;\n"
            b"\tuint32_t adopted = 0, refused = 0;\n\n"
            b"\tfor (unsigned int i = 0; arm_vm_outside_range(i, &base, &end); i++) {\n"
            b"\t\tfor (pmap_paddr_t pa = base; pa < end; pa += PAGE_SIZE) {\n"
            b"\t\t\tconst ppnum_t pn = (ppnum_t)atop(pa);\n"
            b"\t\t\tconst kern_return_t kr = pmap_adopt_outside_page(pn);\n\n"
            b"\t\t\tif (kr == KERN_PROTECTION_FAILURE) {\n"
            b"\t\t\t\t/* Another owner's memory: the rest of the run is left alone, so a run costs one refused load. */\n"
            b"\t\t\t\trefused += (uint32_t)atop(end - pa);\n"
            b"\t\t\t\tbreak;\n"
            b"\t\t\t}\n"
            b"\t\t\tif (kr != KERN_SUCCESS) {\n"
            b"\t\t\t\trefused++;\n"
            b"\t\t\t\tcontinue;\n"
            b"\t\t\t}\n"
            b"\t\t\tvm_page_create(pn, pn + 1);\n"
            b"\t\t\tadopted++;\n"
            b"\t\t}\n"
            b"\t}\n"
            b"\tif (adopted != 0) {\n"
            b"\t\tconst uint64_t bytes = ptoa_64(adopted);\n\n"
            b"\t\tmax_mem += bytes;\n"
            b"\t\tmax_mem_actual += bytes;\n"
            b"\t\tmem_actual += bytes;\n"
            b"\t\tsane_size += bytes;\n"
            b"\t\tmachine_info.max_mem += bytes;\n"
            b"\t}\n"
            b"\tml_outside_memory_pages = adopted;\n"
            b"\tml_outside_memory_refused = refused;\n"
            b"\tprintf(\"memory outside the span: %u pages adopted, %u refused\\n\", adopted, refused);\n"
            b"}\n"
            b"STARTUP(EARLY_BOOT, STARTUP_RANK_MIDDLE, ml_adopt_outside_memory);\n\n"
            b"/*\n *	Routine:        ml_static_mfree\n *	Function:\n */\n"
        )
        return _replace_once(data, old, new, "machine_routines.c:ml_adopt_outside_memory")

    if name == "sleh.c":
        data = _replace_once(
            data,
            (
                b"#if CONFIG_KERNEL_INTEGRITY\n"
                b"\tkernel_integrity_error_handler(esr, far);\n"
                b"#endif\n\n"
                b"\t(void)source;\n"
            ),
            (
                b"#if CONFIG_KERNEL_INTEGRITY\n"
                b"\tkernel_integrity_error_handler(esr, far);\n"
                b"#endif\n\n"
                b"\t/*\n"
                b"\t * A probe of memory that may not be the kernel's (ml_memory_probe): the refused load is skipped and\n"
                b"\t * the probe reports it (guards both PLAT_ERR_SRC_SYNC and PLAT_ERR_SRC_ASYNC / SError).\n"
                b"\t */\n"
                b"\textern bool ml_memory_probe_fault(void);\n"
                b"\tif ((source == PLAT_ERR_SRC_SYNC || source == PLAT_ERR_SRC_ASYNC) && ml_memory_probe_fault()) {\n"
                b"\t\tif (source == PLAT_ERR_SRC_SYNC) {\n"
                b"\t\t\tadd_saved_state_pc(state, 4);\n"
                b"\t\t}\n"
                b"\t\treturn;\n"
                b"\t}\n\n"
                b"\t(void)source;\n"
            ),
            "sleh.c:probe_fault_skip",
        )
        # Conflict #5: XNU 23.6.0 sleh.c checks static_memory_end directly (no physmap_base guard);
        # guard arm_vm_outside_va right before the kernel static region check in data abort handler.
        old_fault = (
            b"\t\tif (fault_addr >= gVirtBase && fault_addr < static_memory_end) {\n"
            b"\t\t\tpanic_with_thread_kernel_state(\"Unexpected fault in kernel static region\\n\", state);\n"
            b"\t\t}\n\n"
            b"\t\t/* check to see if it is just a pmap ref/modify fault */\n"
        )
        new_fault = (
            b"\t\t/* The aperture's addresses of the memory outside the managed span (arm_vm_init.c). */\n"
            b"\t\textern const vm_map_address_t arm_vm_outside_va, arm_vm_outside_va_end;\n"
            b"\t\tif (__improbable(fault_addr >= arm_vm_outside_va) && (fault_addr < arm_vm_outside_va_end)) {\n"
            b"\t\t\tpanic_with_thread_kernel_state(\"Unexpected fault in kernel physical aperture (memory outside)\", state);\n"
            b"\t\t}\n"
            b"\t\tif (fault_addr >= gVirtBase && fault_addr < static_memory_end) {\n"
            b"\t\t\tpanic_with_thread_kernel_state(\"Unexpected fault in kernel static region\\n\", state);\n"
            b"\t\t}\n\n"
            b"\t\t/* check to see if it is just a pmap ref/modify fault */\n"
        )
        data = _replace_once(data, old_fault, new_fault, "sleh.c:outside_aperture_fault_guard")
        return data

    raise KeyError(f"Unknown file: {name}")
