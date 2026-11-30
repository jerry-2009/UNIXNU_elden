"""Stage 7 GPU Phase 1.5 (p15-r3) headless adrenoprobed /usr/libexec bindfs overlay,
launchd job-cache (ProcessType=Background), AMFI exact-CDHash owner-launch exception,
and kern_exec serial telemetry."""
import copy, hashlib, plistlib, struct

ADRENOPROBED_JOB_KEY = "/System/Library/LaunchDaemons/org.blu-sharky.adrenoprobed.plist"
ADRENOPROBED_PATH = "/usr/libexec/adrenoprobed"
ADRENOPROBED_CDHASH = "b1bdad82540148ec5a8dc1cf589ffb0f61b8780d"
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
    cd_bytes = ",".join("0x" + ADRENOPROBED_CDHASH[i:i + 2] for i in range(0, 40, 2))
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
        "    static const unsigned char expected[20]={" + cd_bytes + "};\n"
        "    unsigned char actual[20];\n"
        "    if(proc_getcdhash(p,actual) || memcmp(actual,expected,sizeof(expected)))return 0;\n"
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


def patch_kern_exec_addon_log(kern_exec_c: str) -> str:
    """Mount /private/var/ngpu/bin onto /usr/libexec (bindfs MNT_RDONLY|MNT_UNION)
    to expose /usr/libexec/adrenoprobed and emit concise USB serial console telemetry."""
    anchor = (
        "\t    \"/Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/Wallpapers/7570.iPadOS_17_Flat-1024w-1366h@2x~ipad.wallpaper/\"\n"
        "\t    \"7570.iPadOS_17_Flat_Background-1024w-1366h@2x~ipad.ca/J120.png\", &native_gpu_addon3_stage, &native_gpu_addon3_status);\n"
        "}"
    )
    assert kern_exec_c.count(anchor) == 1, "Expected unique end of native_gpu_addon_prepare()"
    mount_bin = (
        "\tstatic const char bin_source[] = \"/private/var/ngpu/bin\", bin_point[] = \"/usr/libexec\";\n"
        "\tvolatile int bin_stage = 0, bin_status = 0;\n"
        "\tnative_gpu_addon_mount(p, scratch, 0xa00, bin_source, sizeof(bin_source), bin_point, sizeof(bin_point),\n"
        "\t    \"/usr/libexec/amfid\", \"" + ADRENOPROBED_PATH + "\", &bin_stage, &bin_status);\n"
    )
    log_line = (
        "\tprintf(\"ELDEN_GPU_ADDON files=%d written=%d same=%d failed=%d err=%d ext=%d/%d daemons=%d/%d bin=%d/%d\\n\",\n"
        "\t    native_gpu_addon_files, native_gpu_addon_written, native_gpu_addon_same,\n"
        "\t    native_gpu_addon_failed, native_gpu_addon_error,\n"
        "\t    native_gpu_addon_stage, native_gpu_addon_status,\n"
        "\t    native_gpu_addon2_stage, native_gpu_addon2_status, bin_stage, bin_status);\n"
    )
    return kern_exec_c.replace(anchor, anchor[:-1] + mount_bin + log_line + "}", 1)
