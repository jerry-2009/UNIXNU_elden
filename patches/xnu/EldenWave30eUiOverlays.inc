// SPDX-License-Identifier: MIT
// Wave 30e: Read-only bindfs static plist overlays (AG-3 Wallpaper.plist 'any',
// AG-8 empty AVCaptureSession.plist, AG-26 jetsamproperties.J317.plist).
// Pure-scalar ARM64, zero FP/SIMD, safe on both fresh RAM Data and persistent LUN0 Data.
#include "EldenWave30eUiPayload.h"

static int
elden_w30e_mkdir(proc_t p, user_addr_t scratch, const char *path, mount_t mount)
{
    int error = copyout(path, scratch, strlen(path) + 1);
    int32_t result = 0;
    if (error) return error;
    struct mkdir_args md = {.path = scratch, .mode = 0755};
    error = mkdir(p, &md, &result);
    if (error == EEXIST) error = 0;
    if (error) return error;
    vnode_t vp = NULLVP;
    vfs_context_t ctx = vfs_context_current();
    error = vnode_lookup(path, VNODE_LOOKUP_NOFOLLOW, &vp, ctx);
    if (!error && (vnode_vtype(vp) != VDIR || vnode_mount(vp) != mount)) error = EINVAL;
    if (vp) vnode_put(vp);
    return error;
}

static int
elden_w30e_write_file(const char *path, const uint8_t *bytes, size_t length, uint32_t mode, mount_t mount)
{
    if (!length || length > 262144) return EINVAL;
    vfs_context_t ctx = vfs_context_current();
    vnode_t vp = NULLVP;
    uint8_t *check = NULL;
    int error = vnode_open(path, O_CREAT | O_TRUNC | O_NOFOLLOW | FREAD | FWRITE, 0600, 0, &vp, ctx);
    int resid = 0;
    if (error) return error;
    if (vnode_vtype(vp) != VREG || vnode_mount(vp) != mount) { error = EINVAL; goto done; }
    error = vn_rdwr(UIO_WRITE, vp, (caddr_t)(uintptr_t)bytes, (int)length, 0, UIO_SYSSPACE,
        IO_NOAUTH | IO_UNIT, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
    if (error || resid) { if (!error) error = EIO; goto done; }
    struct vnode_attr va;
    VATTR_INIT(&va);
    VATTR_SET(&va, va_mode, mode);
    VATTR_SET(&va, va_uid, 0);
    VATTR_SET(&va, va_gid, 0);
    if ((error = vnode_setattr(vp, &va, ctx)) || (error = VNOP_FSYNC(vp, MNT_WAIT, ctx))) goto done;
    VATTR_INIT(&va);
    VATTR_WANTED(&va, va_data_size);
    VATTR_WANTED(&va, va_mode);
    VATTR_WANTED(&va, va_uid);
    VATTR_WANTED(&va, va_gid);
    if ((error = vnode_getattr(vp, &va, ctx))) goto done;
    if ((size_t)va.va_data_size != length || (va.va_mode & 07777) != mode || va.va_uid || va.va_gid) {
        error = EINVAL;
        goto done;
    }
    check = kalloc_data(length, Z_WAITOK);
    if (!check) { error = ENOMEM; goto done; }
    error = vn_rdwr(UIO_READ, vp, (caddr_t)check, (int)length, 0, UIO_SYSSPACE, IO_NOAUTH,
        vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
    if (!error && (resid || memcmp(check, bytes, length))) error = EIO;
done:
    if (check) kfree_data(check, length);
    if (vp) {
        int e = vnode_close(vp, FREAD | FWRITE, ctx);
        if (!error) error = e;
    }
    return error;
}

static int
elden_w30e_verify_bindfs_file(const char *path, size_t expected_len)
{
    vfs_context_t ctx = vfs_context_current();
    vnode_t vp = NULLVP;
    int error = vnode_open(path, FREAD | O_NOFOLLOW, 0, 0, &vp, ctx);
    if (error) return error;
    mount_t mount = vnode_mount(vp);
    if (vnode_vtype(vp) != VREG || strcmp(vfs_statfs(mount)->f_fstypename, "bindfs") ||
        (vfs_flags(mount) & (MNT_RDONLY | MNT_UNION)) != (MNT_RDONLY | MNT_UNION)) {
        error = EIO;
    }
    if (!error) {
        struct vnode_attr va;
        VATTR_INIT(&va);
        VATTR_WANTED(&va, va_data_size);
        VATTR_WANTED(&va, va_uid);
        VATTR_WANTED(&va, va_gid);
        error = vnode_getattr(vp, &va, ctx);
        if (!error && ((size_t)va.va_data_size != expected_len || va.va_uid || va.va_gid)) error = EINVAL;
    }
    int closed = vnode_close(vp, FREAD, ctx);
    return error ? error : closed;
}

static void
elden_wave30e_ui_overlays_prepare(proc_t p, user_addr_t scratch)
{
    vfs_context_t ctx = vfs_context_current();
    vnode_t data = NULLVP;
    int root_err = vnode_lookup("/private/var", VNODE_LOOKUP_NOFOLLOW, &data, ctx);
    if (root_err) {
        printf("ELDEN_W30E_OVERLAY root_lookup_err=%d\n", root_err);
        return;
    }
    mount_t data_mount = vnode_mount(data);
    if (vnode_vtype(data) != VDIR || (vfs_flags(data_mount) & MNT_RDONLY) ||
        strcmp(vfs_statfs(data_mount)->f_fstypename, "apfs")) {
        vnode_put(data);
        printf("ELDEN_W30E_OVERLAY root_mount_invalid=1\n");
        return;
    }
    int base_err = elden_w30e_mkdir(p, scratch, "/private/var/elden_ui_ov", data_mount);
    if (base_err) {
        vnode_put(data);
        printf("ELDEN_W30E_OVERLAY base_mkdir_err=%d\n", base_err);
        return;
    }

    /* 1. AG-3: 21H461 Wallpaper.plist 'any' screen-class read-only bindfs union */
    {
        static const char wp_src[] = "/private/var/elden_ui_ov/wallpaper";
        static const char wp_file[] = "/private/var/elden_ui_ov/wallpaper/Wallpaper.plist";
        static const char wp_point[] = ELDEN_W30E_WALLPAPER_POINT;
        static const char wp_lower[] = ELDEN_W30E_WALLPAPER_LOWER;
        static const char wp_own[] = ELDEN_W30E_WALLPAPER_OWN;
        volatile int m_stage = 0, m_status = -1;
        int err = elden_w30e_mkdir(p, scratch, wp_src, data_mount);
        if (!err) err = elden_w30e_write_file(wp_file, elden_w30e_wallpaper_plist, sizeof(elden_w30e_wallpaper_plist), 0644, data_mount);
        if (!err) {
            native_gpu_addon_mount(p, scratch, 0xb00, wp_src, sizeof(wp_src), wp_point, sizeof(wp_point),
                wp_lower, wp_own, &m_stage, &m_status);
            err = m_status;
            if (!err && m_stage != 5) err = EINVAL;
        }
        if (!err) err = elden_w30e_verify_bindfs_file(wp_own, sizeof(elden_w30e_wallpaper_plist));
        printf("ELDEN_W30E_OVERLAY name=wallpaper_any stage=%d error=%d bytes=%lu\n",
            m_stage, err, (unsigned long)sizeof(elden_w30e_wallpaper_plist));
    }

    /* 2. AG-8 Part 2: Empty AVCaptureSession.plist read-only bindfs union on CMCapture.framework */
    {
        static const char av_src[] = "/private/var/elden_ui_ov/cmcapture";
        static const char av_sub[] = "/private/var/elden_ui_ov/cmcapture/J317";
        static const char av_file[] = "/private/var/elden_ui_ov/cmcapture/J317/AVCaptureSession.plist";
        static const char av_point[] = ELDEN_W30E_AVCAPTURE_POINT;
        static const char av_lower[] = ELDEN_W30E_AVCAPTURE_LOWER;
        static const char av_own[] = ELDEN_W30E_AVCAPTURE_OWN;
        volatile int m_stage = 0, m_status = -1;
        int err = elden_w30e_mkdir(p, scratch, av_src, data_mount);
        if (!err) err = elden_w30e_mkdir(p, scratch, av_sub, data_mount);
        if (!err) err = elden_w30e_write_file(av_file, elden_w30e_avcapture_plist, sizeof(elden_w30e_avcapture_plist), 0644, data_mount);
        if (!err) {
            native_gpu_addon_mount(p, scratch, 0xb00, av_src, sizeof(av_src), av_point, sizeof(av_point),
                av_lower, av_own, &m_stage, &m_status);
            err = m_status;
            if (!err && m_stage != 5) err = EINVAL;
        }
        if (!err) err = elden_w30e_verify_bindfs_file(av_own, sizeof(elden_w30e_avcapture_plist));
        printf("ELDEN_W30E_OVERLAY name=avcapture_empty stage=%d error=%d bytes=%lu\n",
            m_stage, err, (unsigned long)sizeof(elden_w30e_avcapture_plist));
    }

    /* 3. AG-26 Part 3: Merged jetsamproperties.J317.plist exposed via existing LaunchDaemons bindfs union */
    {
        static const char js_file[] = "/private/var/ngpu/daemons/com.apple.jetsamproperties.J317.plist";
        static const char js_own[] = ELDEN_W30E_JETSAM_OWN;
        int err = elden_w30e_write_file(js_file, elden_w30e_jetsam_plist, sizeof(elden_w30e_jetsam_plist), 0644, data_mount);
        int stage = err ? 1 : 3;
        if (!err) {
            err = elden_w30e_verify_bindfs_file(js_own, sizeof(elden_w30e_jetsam_plist));
            if (!err) stage = 5;
        }
        printf("ELDEN_W30E_OVERLAY name=jetsam_j317 stage=%d error=%d bytes=%lu\n",
            stage, err, (unsigned long)sizeof(elden_w30e_jetsam_plist));
    }

    vnode_put(data);
}
