"""Stage 7 GPU Phase 1.5 (p15-r3) headless adrenoprobed /usr/libexec bindfs overlay,
launchd job-cache (ProcessType=Background), AMFI exact-CDHash owner-launch exception,
and kern_exec serial telemetry."""
import copy, hashlib, plistlib, struct

ADRENOPROBED_JOB_KEY = "/System/Library/LaunchDaemons/org.blu-sharky.adrenoprobed.plist"
ADRENOPROBED_PATH = "/usr/libexec/adrenoprobed"
ADRENOPROBED_CDHASH = "20b6ecc79b11401c77d3f7cf7c8362f9d5e7b42e"
ADRENOPROBED_COMPAT_CDHASHES = (
    ADRENOPROBED_CDHASH,  # m2v-pr84 wave27 (PR #77/#79/#84)
    "ec3715eca7debc48bc8e5805e1b4e5775b62b4f9",  # m2v-new 7494126 wave13-26b
    "caebbe1c673a1a0435eb94fdb3ac7b6b8744fe6d",  # m2v-new 7494126 wave12
    "d129b4ab5c4c4af3e77db0d63abdf3e7e87026d0",  # m2v-new 7494126 wave10/11
    "ed96a1042a199f3498f969958061e33c9ec78887",  # m2v-new 7494126 wave9
    "dfc71d67541c96a52a60310b69360978ff574a72",  # m2v-new 7494126 wave8
    "564d0f15170a55bb19f8244ce33eb096cb7bc163",  # m2v-new 7494126 wave7
    "77b445c6a11f103014e22be6052222955dcf62e1",  # m2v-new 7494126 wave6
    "b1bdad82540148ec5a8dc1cf589ffb0f61b8780d",  # opt2 8f90243
)
CACHE_SIGN_IDENT = "org.unixnu.elden.gpu.launchd-cache"


def sign_detached_adhoc(data: bytes, identifier: str) -> tuple[bytes, str]:
    """Produce a bit-exact Apple 4K-page SHA256 ad-hoc detached CodeSignature SuperBlob."""
    ident = identifier.encode("ascii") + b"\0"
    b1 = struct.pack(">III", 0xFADE0C01, 12, 0)  # empty Requirements
    b2 = struct.pack(">II", 0xFADE0B01, 8)  # empty CMS blob (ad-hoc)
    b3 = struct.pack(">II", 0xFADE0B01, 28) + hashlib.sha1(data).digest()  # CSSLOT_IDENTIFICATIONSLOT
    pages = [hashlib.sha256(data[i:i + 4096]).digest() for i in range(0, len(data), 4096)]
    special = hashlib.sha256(b1).digest() + bytes(32)  # slot -2 = reqs, slot -1 = zero
    hash_off = 48 + len(ident) + len(special)
    cd_len = hash_off + len(pages) * 32
    cd = (
        struct.pack(
            ">IIIIIIIIIBBBBII",
            0xFADE0C02, cd_len, 0x20100, 2,
            hash_off, 48, 2, len(pages), len(data),
            32, 2, 0, 12, 0, 0,
        )
        + ident
        + special
        + b"".join(pages)
    )
    hdr_len = 12 + 4 * 8
    off0 = hdr_len
    off1 = off0 + len(cd)
    off2 = off1 + len(b1)
    off3 = off2 + len(b2)
    sb_len = off3 + len(b3)
    sb = (
        struct.pack(">III", 0xFADE0CC0, sb_len, 4)
        + struct.pack(">IIIIIIII", 0, off0, 2, off1, 0x10000, off2, 0x10001, off3)
        + cd
        + b1
        + b2
        + b3
    )
    cdhash = hashlib.sha256(cd).hexdigest()[:40]
    return sb, cdhash


def normalize_adrenoprobed_job_plist(job_plist: bytes) -> bytes:
    """Rewrite org.blu-sharky.adrenoprobed.plist to run /usr/libexec/adrenoprobed
    with ProcessType=Background (matching /usr/libexec/unixnu-wpa_supplicant)."""
    job = plistlib.loads(job_plist)
    assert job.get("Label") == "org.blu-sharky.adrenoprobed"
    job["ProgramArguments"] = [ADRENOPROBED_PATH]
    job["ProcessType"] = "Background"
    return plistlib.dumps(job, fmt=plistlib.FMT_XML)


def add_adrenoprobed_job(base_launchd_plist: bytes, job_plist: bytes) -> bytes:
    """Add org.blu-sharky.adrenoprobed to the signed launchd.plist binary1 job cache."""
    before = plistlib.loads(base_launchd_plist)
    job = plistlib.loads(normalize_adrenoprobed_job_plist(job_plist))
    assert job.get("Label") == "org.blu-sharky.adrenoprobed"
    assert job.get("ProgramArguments") == [ADRENOPROBED_PATH]
    assert job.get("ProcessType") == "Background"
    assert ADRENOPROBED_JOB_KEY not in before["LaunchDaemons"], "adrenoprobed already in launchd.plist"
    after = copy.deepcopy(before)
    after["LaunchDaemons"][ADRENOPROBED_JOB_KEY] = job
    out = plistlib.dumps(after, fmt=plistlib.FMT_BINARY)
    decoded = plistlib.loads(out)
    assert decoded["LaunchDaemons"].pop(ADRENOPROBED_JOB_KEY) == job
    assert decoded == before
    return out


def patch_bt_runtime_cache_refresh(bt_runtime_inc: str) -> str:
    """Allow Stage 3 persistent Data (native_data_persist_state==2) to refresh
    /private/var/root/elden-bt-runtime/xpc/launchd.plist{,.sig} when content changes."""
    beg = bt_runtime_inc.index("/* CACHE_FILE_BEGIN */")
    end = bt_runtime_inc.index("/* CACHE_FILE_END */", beg)
    section = bt_runtime_inc[beg:end]
    old = '    if(error==EEXIST){extern volatile uint32_t native_data_persist_state;if(native_data_persist_state==2)return 0;}'
    assert section.count(old) == 1, "Expected unique EEXIST fast-return in elden_bt_cache_file"
    new = (
        '    if(error==EEXIST){\n'
        '        extern volatile uint32_t native_data_persist_state;\n'
        '        if(native_data_persist_state==2){\n'
        '            error=vnode_open(path,O_NOFOLLOW|FREAD|FWRITE,0600,0,&vp,ctx);\n'
        '            if(error)return error;\n'
        '            if(vnode_vtype(vp)!=VREG || vnode_mount(vp)!=data_mount || (vfs_flags(data_mount)&MNT_RDONLY)){error=EINVAL;goto done;}\n'
        '            if(native_gpu_addon_equal(vp,bytes,length,0444,ctx))goto done;\n'
        '            struct vnode_attr va0;VATTR_INIT(&va0);\n'
        '            VATTR_SET(&va0,va_mode,0600);VATTR_SET(&va0,va_data_size,0);\n'
        '            if((error=vnode_setattr(vp,&va0,ctx)))goto done;\n'
        '        }\n'
        '    }'
    )
    return bt_runtime_inc[:beg] + section.replace(old, new, 1) + bt_runtime_inc[end:]


def patch_owner_launch_for_adrenoprobed(icon_common_inc: str) -> str:
    """Add exact-CDHash AMFI category6-volume-only owner-launch exception for
    /usr/libexec/adrenoprobed, matching ELDEN_WIFI_OWNER_LAUNCH / ELDEN_BT_OWNER_LAUNCH."""
    marker = "static int elden_icon_cpu_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)\n{"
    assert icon_common_inc.count(marker) == 1, "Expected unique elden_icon_cpu_owner_launch marker"
    cd_new_bytes = ",".join("0x" + ADRENOPROBED_COMPAT_CDHASHES[0][i:i + 2] for i in range(0, 40, 2))
    cd_old_bytes = ",".join("0x" + ADRENOPROBED_COMPAT_CDHASHES[1][i:i + 2] for i in range(0, 40, 2))
    helper = (
        "static int elden_gpu_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)\n"
        "{\n"
        "    if(!p || !imgp ||\n"
        "       error!=EPERM || !reason || reason->osr_namespace!=OS_REASON_CODESIGNING ||\n"
        "       reason->osr_code!=CODESIGNING_EXIT_REASON_LAUNCH_CONSTRAINT_VIOLATION ||\n"
        "       imgp->ip_mac_return || !imgp->ip_vp || !imgp->ip_px_sa ||\n"
        "       ((struct _posix_spawnattr *)imgp->ip_px_sa)->psa_launch_type!=1 ||\n"
        "       (imgp->ip_csflags&(CS_VALID|CS_SIGNED))!=(CS_VALID|CS_SIGNED))return 0;\n"
        "    int mode=0;PE_parse_boot_argn(\"sheng-gpu-addon\",&mode,sizeof(mode));\n"
        "    if(mode!=1)return 0;\n"
        "    mount_t mount=vnode_mount(imgp->ip_vp);\n"
        "    if(!mount || vnode_vtype(imgp->ip_vp)!=VREG)return 0;\n"
        "    const char *fstype=vfs_statfs(mount)->f_fstypename;\n"
        "    if(strcmp(fstype,\"apfs\") && strcmp(fstype,\"bindfs\"))return 0;\n"
        "    char path[MAXPATHLEN];int length=sizeof(path);\n"
        "    if(vn_getpath(imgp->ip_vp,path,&length) || strcmp(path,\"" + ADRENOPROBED_PATH + "\"))return 0;\n"
        "    static const unsigned char expected_new[20]={" + cd_new_bytes + "};\n"
        "    static const unsigned char expected_old[20]={" + cd_old_bytes + "};\n"
        "    unsigned char actual[20];\n"
        "    if(proc_getcdhash(p,actual) ||\n"
        "       (memcmp(actual,expected_new,sizeof(expected_new)) && memcmp(actual,expected_old,sizeof(expected_old))))return 0;\n"
        "    char *message=exit_reason_get_string_desc(reason);\n"
        "    if(!message || strnlen(message,1024)>=1024 ||\n"
        "       !strnstr(message,\"c[8]p[1]m[1]e[6], (Constraint not matched)\",1024)){\n"
        "        printf(\"ELDEN_GPU_OWNER_LAUNCH inspect pid=%d fs=%s msg=%s\\n\",proc_pid(p),fstype,message?message:\"(null)\");\n"
        "        return 0;\n"
        "    }\n"
        "    printf(\"ELDEN_GPU_OWNER_LAUNCH accepted pid=%d exact-cdhash=1 fs=%s category6-volume-only\\n\",proc_pid(p),fstype);\n"
        "    return 1;\n"
        "}\n"
    )
    return icon_common_inc.replace(
        marker,
        helper + "\n" + marker + "\n    if(elden_gpu_owner_launch(p,imgp,error,reason))return 1;",
        1,
    )


def build_backboardd_prefs_plist() -> bytes:
    """Build binary1 com.apple.backboardd.plist disabling 10-bit 'b3a8' deep
    framebuffer and Apple framebuffer/IOSurface compression so backboardd
    allocates single-plane linear BGRA (NGP_BGRX8888) when Metal is published."""
    return plistlib.dumps({
        "CAEnableDeepFramebuffer": False,
        "CAEnableFramebufferCompression": False,
        "CAEnableIOSurfaceCompression": False,
    }, fmt=plistlib.FMT_BINARY)


def patch_kern_exec_addon_log(kern_exec_c: str) -> str:
    """Mount /private/var/ngpu/bin onto /usr/libexec (bindfs MNT_RDONLY|MNT_UNION)
    to expose /usr/libexec/adrenoprobed and emit concise USB serial console telemetry."""
    anchor = (
        "\t    \"/Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/Wallpapers/7570.iPadOS_17_Flat-1024w-1366h@2x~ipad.wallpaper/\"\n"
        "\t    \"7570.iPadOS_17_Flat_Background-1024w-1366h@2x~ipad.ca/J120.png\", &native_gpu_addon3_stage, &native_gpu_addon3_status);\n"
        "}"
    )
    assert kern_exec_c.count(anchor) == 1, "Expected unique end of native_gpu_addon_prepare()"
    prep_anchor = "static void\nnative_gpu_addon_prepare(proc_t p, user_addr_t scratch)"
    assert kern_exec_c.count(prep_anchor) == 1, "Expected unique native_gpu_addon_prepare() header"
    prefs_helper = (
        "static int\n"
        "native_gpu_prefs_write_one(proc_t p, user_addr_t scratch, const char *path, const uint8_t *data, uint64_t size, uid_t uid, gid_t gid, vfs_context_t ctx, int *sa_out, int64_t *old_sz_out)\n"
        "{\n"
        "\tif (sa_out) *sa_out = -99;\n"
        "\tif (old_sz_out) *old_sz_out = -1;\n"
        "\tchar parent[192];\n"
        "\tstrlcpy(parent, path, sizeof(parent));\n"
        "\tfor (size_t i = sizeof(\"/private/var\") - 1; parent[i]; ++i) {\n"
        "\t\tif (parent[i] != '/') continue;\n"
        "\t\tparent[i] = 0;\n"
        "\t\tstruct mkdir_args req = {.path = scratch + 0xc00, .mode = 0755};\n"
        "\t\tint32_t res = 0;\n"
        "\t\tint err = copyout(parent, req.path, i + 1);\n"
        "\t\tif (!err) err = mkdir(p, &req, &res);\n"
        "\t\tparent[i] = '/';\n"
        "\t\tif (err && err != EEXIST) return err;\n"
        "\t}\n"
        "\tvnode_t vp = NULLVP;\n"
        "\tint oerr = vnode_open(path, FREAD | O_NOFOLLOW, 0, 0, &vp, ctx);\n"
        "\tif (!oerr) {\n"
        "\t\tstruct vnode_attr va_old;\n"
        "\t\tVATTR_INIT(&va_old);\n"
        "\t\tVATTR_WANTED(&va_old, va_data_size);\n"
        "\t\tVATTR_WANTED(&va_old, va_uid);\n"
        "\t\tVATTR_WANTED(&va_old, va_gid);\n"
        "\t\tint gerr = vnode_getattr(vp, &va_old, ctx);\n"
        "\t\tif (!gerr && old_sz_out) *old_sz_out = (int64_t)va_old.va_data_size;\n"
        "\t\tint eq = (!gerr && va_old.va_uid == uid && va_old.va_gid == gid && native_gpu_addon_equal(vp, data, size, 0644, ctx));\n"
        "\t\tvnode_close(vp, FREAD, ctx);\n"
        "\t\tvp = NULLVP;\n"
        "\t\tif (eq) {\n"
        "\t\t\tif (sa_out) *sa_out = 0;\n"
        "\t\t\treturn -1;\n"
        "\t\t}\n"
        "\t}\n"
        "\tint err = vnode_open(path, O_CREAT | FREAD | FWRITE | O_NOFOLLOW, 0644, 0, &vp, ctx);\n"
        "\tif (err) return err;\n"
        "\tstruct vnode_attr va0;\n"
        "\tVATTR_INIT(&va0);\n"
        "\tVATTR_SET(&va0, va_data_size, 0);\n"
        "\terr = vnode_setattr(vp, &va0, ctx);\n"
        "\tif (!err) {\n"
        "\t\tint resid = 0;\n"
        "\t\terr = vn_rdwr(UIO_WRITE, vp, (caddr_t)(uintptr_t)data, (int)size, 0, UIO_SYSSPACE, IO_NOAUTH | IO_UNIT, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));\n"
        "\t\tif (!err && resid) err = EIO;\n"
        "\t}\n"
        "\tint sa = -98;\n"
        "\tif (!err) {\n"
        "\t\tstruct vnode_attr va;\n"
        "\t\tVATTR_INIT(&va);\n"
        "\t\tVATTR_SET(&va, va_uid, uid);\n"
        "\t\tVATTR_SET(&va, va_gid, gid);\n"
        "\t\tVATTR_SET(&va, va_mode, 0644);\n"
        "\t\tVATTR_SET(&va, va_data_size, size);\n"
        "\t\tsa = vnode_setattr(vp, &va, ctx);\n"
        "\t\tif (!err) err = sa;\n"
        "\t}\n"
        "\tif (!err) (void)VNOP_FSYNC(vp, MNT_WAIT, ctx);\n"
        "\tint cerr = vnode_close(vp, FREAD | FWRITE, ctx);\n"
        "\tif (sa_out) *sa_out = sa;\n"
        "\treturn err ? err : cerr;\n"
        "}\n"
        "static void\n"
        "native_gpu_prefs_install(proc_t p, user_addr_t scratch)\n"
        "{\n"
        "\tvfs_context_t ctx = vfs_context_current();\n"
        "\tvnode_t pub = NULLVP;\n"
        "\tif (vnode_open(\"/private/var/ngpu/addons/NativeAdrenoMetal.publish\", FREAD | O_NOFOLLOW, 0, 0, &pub, ctx)) return;\n"
        "\tvnode_close(pub, FREAD, ctx);\n"
        "\tvnode_t src = NULLVP;\n"
        "\tif (vnode_open(\"/private/var/ngpu/prefs/com.apple.backboardd.plist\", FREAD | O_NOFOLLOW, 0, 0, &src, ctx)) return;\n"
        "\tstruct vnode_attr va;\n"
        "\tVATTR_INIT(&va);\n"
        "\tVATTR_WANTED(&va, va_data_size);\n"
        "\tint err = vnode_getattr(src, &va, ctx);\n"
        "\tuint64_t sz = err ? 0 : va.va_data_size;\n"
        "\tuint8_t *buf = (!err && sz > 0 && sz <= 4096) ? kalloc_data(sz, Z_WAITOK) : NULL;\n"
        "\tint resid = 0;\n"
        "\tif (buf) err = vn_rdwr(UIO_READ, src, (caddr_t)buf, (int)sz, 0, UIO_SYSSPACE, IO_NOAUTH, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));\n"
        "\tvnode_close(src, FREAD, ctx);\n"
        "\tif (!buf || err || resid) {\n"
        "\t\tif (buf) kfree_data(buf, sz);\n"
        "\t\tprintf(\"ELDEN_GPU_PREFS read-err=%d sz=%llu\\n\", err, (unsigned long long)sz);\n"
        "\t\treturn;\n"
        "\t}\n"
        "\tint sa_mc = 0, sa_mb = 0, sa_rc = 0, sa_rb = 0;\n"
        "\tint64_t osz_mc = -1, osz_mb = -1, osz_rc = -1, osz_rb = -1;\n"
        "\tint r_mc = native_gpu_prefs_write_one(p, scratch, \"/private/var/mobile/Library/Preferences/com.apple.backboardd.plist\", buf, sz, 501, 20, ctx, &sa_mc, &osz_mc);\n"
        "\tint r_mb = native_gpu_prefs_write_one(p, scratch, \"/private/var/mobile/Library/Preferences/backboardd.plist\", buf, sz, 501, 20, ctx, &sa_mb, &osz_mb);\n"
        "\tint r_rc = native_gpu_prefs_write_one(p, scratch, \"/private/var/root/Library/Preferences/com.apple.backboardd.plist\", buf, sz, 0, 0, ctx, &sa_rc, &osz_rc);\n"
        "\tint r_rb = native_gpu_prefs_write_one(p, scratch, \"/private/var/root/Library/Preferences/backboardd.plist\", buf, sz, 0, 0, ctx, &sa_rb, &osz_rb);\n"
        "\tkfree_data(buf, sz);\n"
        "\tprintf(\"ELDEN_GPU_PREFS bytes=%llu mob_com=%d(old=%lld,sa=%d) mob_bb=%d(old=%lld,sa=%d) root_com=%d(sa=%d) root_bb=%d(sa=%d)\\n\",\n"
        "\t    (unsigned long long)sz, r_mc, (long long)osz_mc, sa_mc, r_mb, (long long)osz_mb, sa_mb, r_rc, sa_rc, r_rb, sa_rb);\n"
        "}\n"
    )
    mount_bin = (
        "\tstatic const char bin_source[] = \"/private/var/ngpu/bin\", bin_point[] = \"/usr/libexec\";\n"
        "\tvolatile int bin_stage = 0, bin_status = 0;\n"
        "\tnative_gpu_addon_mount(p, scratch, 0xa00, bin_source, sizeof(bin_source), bin_point, sizeof(bin_point),\n"
        "\t    \"/usr/libexec/amfid\", \"" + ADRENOPROBED_PATH + "\", &bin_stage, &bin_status);\n"
        "\tnative_gpu_prefs_install(p, scratch);\n"
    )
    log_line = (
        "\tprintf(\"ELDEN_GPU_ADDON files=%d written=%d same=%d failed=%d err=%d ext=%d/%d daemons=%d/%d bin=%d/%d\\n\",\n"
        "\t    native_gpu_addon_files, native_gpu_addon_written, native_gpu_addon_same,\n"
        "\t    native_gpu_addon_failed, native_gpu_addon_error,\n"
        "\t    native_gpu_addon_stage, native_gpu_addon_status,\n"
        "\t    native_gpu_addon2_stage, native_gpu_addon2_status, bin_stage, bin_status);\n"
    )
    patched = kern_exec_c.replace(prep_anchor, prefs_helper + prep_anchor, 1)
    return patched.replace(anchor, anchor[:-1] + mount_bin + log_line + "}", 1)
