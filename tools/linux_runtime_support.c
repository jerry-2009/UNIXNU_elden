/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Minimal pure-scalar ARM64 runtime stubs required when cross-linking the
 * UniXNU Mach-O kernel on Linux/WSL with LLVM/lld (omitted on native macOS
 * Xcode builds where Apple's kernel runtime provides or strips these symbols).
 *
 * Active Stage 7 object: linux-runtime-support.o (504 B)
 *   SHA256: f9b82c7a9484d06e6f7f010097457dd1a9d1fb19376b71a4d680db3677a77cd3
 *   Exports: ___cxa_atexit, ___llvm_profile_get_size_for_buffer_internal,
 *            ___llvm_profile_write_buffer_internal
 *   Constraints: 0 FP/SIMD, 0 __DATA,__mod_init_func, -mgeneral-regs-only.
 */

typedef unsigned long long u64;
typedef unsigned char u8;

int __cxa_atexit(void (*fn)(void *), void *arg, void *dso)
{
    (void)fn;
    (void)arg;
    (void)dso;
    return 0;
}

u64 __llvm_profile_get_size_for_buffer_internal(
    void *a, void *b, void *c, void *d, void *e)
{
    (void)a;
    (void)b;
    (void)c;
    (void)d;
    (void)e;
    return 0;
}

u64 __llvm_profile_write_buffer_internal(
    u8 *dst, void *a, void *b, void *c, void *d, void *e)
{
    (void)dst;
    (void)a;
    (void)b;
    (void)c;
    (void)d;
    (void)e;
    return 0;
}
