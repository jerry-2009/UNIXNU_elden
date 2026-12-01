#!/usr/bin/env python3
import hashlib, json, pathlib, re, struct, zlib

BASE = pathlib.Path("D:/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-m2v-new-gop-pll-8g-20261201")

def make_png(w, h, rgb):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    rows = b"".join(b"\x00" + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b"")

out_summary = {}
for bn in ("boot1", "boot2"):
    p = sorted((BASE / bn).glob("*.bin"))[0]
    raw_log = p.read_bytes()
    txt = raw_log.decode("latin1")
    frames_dir = p.parent / "frames"
    frames_dir.mkdir(exist_ok=True)
    frames = []
    for m in re.finditer(r"ELDEN_FRAME_BEGIN session=([0-9a-f]+) id=(\d+) source=(\d+) width=(\d+) height=(\d+) format=rgb565le(.*?)ELDEN_FRAME_END id=\2 crc32=([0-9a-f]+) bytes=(\d+)", txt, re.S):
        fid, src, w, h = int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5))
        body, ecrc, eb = m.group(6), m.group(7), int(m.group(8))
        rows = {}
        for r in re.finditer(rf"ELDEN_FRAME_ROW id={fid} y=(\d+) hex=([0-9a-f]+)", body):
            hx = r.group(2)
            if len(hx) % 2 == 1:
                hx = hx[:-1]
            rows[int(r.group(1))] = bytes.fromhex(hx)
        raw = b"".join(rows.get(y, b"\x00" * (w * 2)).ljust(w * 2, b"\x00")[:w * 2] for y in range(h))
        acrc = f"{zlib.crc32(raw) & 0xffffffff:08x}"
        rgb = bytearray(w * h * 3)
        for i in range(0, len(raw), 2):
            v = raw[i] | (raw[i + 1] << 8)
            j = (i >> 1) * 3
            rgb[j] = ((v >> 11) & 31) * 255 // 31
            rgb[j + 1] = ((v >> 5) & 63) * 255 // 63
            rgb[j + 2] = (v & 31) * 255 // 31
        dst = frames_dir / f"{bn}_frame{fid}_src{src}.png"
        png = make_png(w, h, bytes(rgb))
        dst.write_bytes(png)
        frames.append({"file": dst.name, "id": fid, "source": src, "w": w, "h": h, "crc32": acrc, "crc_ok": acrc == ecrc, "bytes_ok": len(raw) == eb, "png_sha256": hashlib.sha256(png).hexdigest()})
    thermals = [int(x) for x in re.findall(r"ELDEN_THERMAL sample=\d+ port=\d+ result=0 raw=[0-9a-f]+ mc=(\d+)", txt)]
    panic_real = [l for l in re.findall(r"^.*panic.*$", txt, re.M | re.I) if not any(k in l for k in ("gPanicBase", "boot-args", "elden-panic-delay", "no_slto_panic"))]
    gpu_err = [l for l in re.findall(r"^.*(?:gpu.*hang|gpu.*fault|b3a8|gmufault|cp_fault).*$", txt, re.M | re.I) if "boot-args" not in l]
    cs_err = [l for l in re.findall(r"^.*(?:AMFI.*(?:reject|fail|kill|invalid)|cs_invalid|code signature invalid).*$", txt, re.M | re.I) if "boot-args" not in l]
    smmu_err = [l for l in re.findall(r"^.*smmu.*fault.*$", txt, re.M | re.I) if "boot-args" not in l]
    out_summary[bn] = {
        "log_file": p.name,
        "log_bytes": len(raw_log),
        "log_sha256": hashlib.sha256(raw_log).hexdigest(),
        "frames": frames,
        "gpu_prepare": re.findall(r"^.*Elden GPU prepare_inputs.*$", txt, re.M),
        "gpu_startup": re.findall(r"^.*Elden GPU startup.*$", txt, re.M),
        "gpu_addon": re.findall(r"^.*ELDEN_GPU_ADDON.*$", txt, re.M),
        "gpu_uc": re.findall(r"^.*ELDEN_GPU_UC.*$", txt, re.M),
        "gpu_fault_or_hang_count": len(gpu_err),
        "cs_reject_count": len(cs_err),
        "panic_count": len(panic_real),
        "smmu_fault_count": len(smmu_err),
        "vsync": re.findall(r"^.*ELDEN_DISPLAY vsync.*$", txt, re.M),
        "gop_pll": re.findall(r"^.*ELDEN_GOP_PLL.*$", txt, re.M),
        "gop_fence": re.findall(r"^.*ELDEN_GOP_FENCE.*$", txt, re.M),
        "ram_lines": re.findall(r"^.*(?:0x200000000|8192 MB|8589934592|8c007c000|mem_size|physical_memory|Darwin Kernel Version).*$", txt, re.M | re.I)[:4],
        "cpu_gov_last": re.findall(r"^.*ELDEN_CPU_GOV.*$", txt, re.M)[-2:],
        "motion_qualify": re.findall(r"^.*ELDEN_MOTION_EMO2 qualify.*$", txt, re.M),
        "motion_sample_last": re.findall(r"^.*ELDEN_MOTION_EMO2 sample.*$", txt, re.M)[-2:],
        "motion_status_last": re.findall(r"^.*ELDEN_MOTION_EMO2 status.*$", txt, re.M)[-1:],
        "thermal_max_c": round(max(thermals) / 1000.0, 3) if thermals else None,
        "shutdown_fence": re.findall(r"^.*(?:ELDEN_DATA REBOOT_FENCE|ELDEN_RPC RESET_AFTER_SYNC).*$", txt, re.M),
    }
print(json.dumps(out_summary, indent=2))
