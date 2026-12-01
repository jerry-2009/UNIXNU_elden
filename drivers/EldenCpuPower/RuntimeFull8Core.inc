/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Continuous 8-core SM8750 SCMI load-aware DVFS governor (ecp=4 / mode 4).
 * Unlocks NCC0 (CPU0-5 Silver) up to 2745.6 MHz and NCC1 (CPU6-7 Prime) up to
 * 3072.0 MHz (aligned with PianoThermal/Perf.h normal-scene caps), guarded by
 * continuous <= 40.0 C battery thermal cutoff and clean RPC shutdown restore. */
static uint32_t govPeakKhz[2], govMinKhz[2];
static bool governorFull8Ready(uint32_t expectedEpoch, uint32_t *epoch = nullptr) {
    if (__atomic_load_n(&governorStop, __ATOMIC_ACQUIRE) ||
        !elden_recovery_armed() || native_owner_data_status || !elden_init_exec_accepted ||
        !elden_recovery_rpc_ready() || elden_recovery_deadline_remaining() < 15) return false;
    int temperature = 0; uint32_t e = 0, cycle = 0;
    if (!elden_battery_temperature_get(&temperature, &e, &cycle) || !e || !cycle ||
        temperature < 500 || temperature > 4000 || (expectedEpoch && expectedEpoch != e)) return false;
    if (epoch) *epoch = e;
    return true;
}
static bool governorFull8Sleep(unsigned ms, uint32_t epoch) {
    for (unsigned waited = 0; waited < ms; waited += 20) {
        if (!governorFull8Ready(epoch)) return false;
        IOSleep(20);
    }
    return governorFull8Ready(epoch);
}
static void governorFull8Report(const char *phase, uint64_t started, uint64_t hz) {
    const auto &c = governorControl;
    uint32_t cur0 = c.governor.domain[0].khz[c.governor.domain[0].level];
    uint32_t cur1 = c.governor.domain[1].khz[c.governor.domain[1].level];
    report("\nELDEN_CPU_GOV mode=4 phase=%s elapsed-ms=%llu state=%u error=%u scmi=%u/%d windows=%u sets=%u confirmed=%u restore=%u/%u levels=%u,%u table-khz=%u,%u peak-khz=%u,%u min-khz=%u,%u caps=%u,%u\n",
        phase, (counter(nullptr) - started) / (hz / 1000), (unsigned)c.phase, (unsigned)c.failure,
        (unsigned)c.error.error, c.error.status, c.windows, c.sets, c.confirmations,
        c.restoreConfirmed, c.restoreSets,
        c.governor.domain[0].level, c.governor.domain[1].level,
        cur0, cur1, govPeakKhz[0], govPeakKhz[1], govMinKhz[0], govMinKhz[1],
        c.ceiling[0], c.ceiling[1]);
}
static void governorFull8Worker(void) {
    unsigned idle = 0;
    if (!__atomic_compare_exchange_n(&governorRun, &idle, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return;
    bool owned = false, clean = true; uint32_t epoch = 0;
    EldenCpuTicks previous[8] = {}, current[8] = {};
    unsigned wait = 0;
    for (; wait < 2400 && !__atomic_load_n(&governorStop, __ATOMIC_ACQUIRE); ++wait) {
        if (governorFull8Ready(0, &epoch) && elden_recovery_deadline_remaining() >= 60 && sampleLoads(previous)) break;
        IOSleep(100);
    }
    if (wait == 2400 || !governorFull8Ready(epoch)) {
        report("\nELDEN_CPU_GOV mode=4 refused startup gate; no SCMI\n");
        goto done;
    }
    report("\nELDEN_CPU_GOV mode=4 phase=settle seconds=5 epoch=%u\n", epoch);
    if (!governorFull8Sleep(5000, epoch)) {
        report("\nELDEN_CPU_GOV mode=4 refused settle; no SCMI\n");
        goto done;
    }
    {
        uint32_t empty = 0;
        if (!__atomic_compare_exchange_n(&sm8750_cpucp_owner, &empty, 0x45504350u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
            report("\nELDEN_CPU_GOV mode=4 refused owner=%x\n", empty);
            goto done;
        }
        owned = true;
    }
    if (!map(tx, ELDEN_CPUCP_TX_BASE, ELDEN_CPUCP_TX_BYTES) || !map(shared, ELDEN_CPUCP_SCMI_BASE, ELDEN_CPUCP_SCMI_BYTES)) {
        report("\nELDEN_CPU_GOV mode=4 refused mapping\n");
        goto release;
    }
    {
        uint64_t hz = counterFrequency(), tick = hz_tick_interval;
        if (hz != 19200000 || !tick || tick > hz / 50) {
            report("\nELDEN_CPU_GOV mode=4 refused timebase\n");
            goto release;
        }
        scmi::Io io = {nullptr, read, write, ring, counter, pause, governorThreadAllowed, hz, 30, governorMessage};
        /* Safe Android / PianoThermal normal-scene caps: Silver 2745.6 MHz, Prime 3072.0 MHz, bootCeiling=false */
        const elden_cpufreq::Config config = {{2745600, 3072000}, false};
        bool initialized = elden_cpufreq::initialize(&governorControl, io, config, governorFull8Ready(epoch));
        uint64_t started = counter(nullptr), printed = started; uint32_t touch = 0;
        if (initialized) {
            for (unsigned d = 0; d < 2; ++d) {
                const scmi::Domain &dom = governorControl.perf.domain[d];
                uint32_t origKhz = dom.levels[governorControl.original[d]].khz;
                uint32_t ceilKhz = dom.levels[governorControl.ceiling[d]].khz;
                govPeakKhz[d] = origKhz;
                govMinKhz[d] = origKhz;
                report("\nELDEN_CPU_GOV mode=4 domain=%u name=%s levels=%u orig=%u(%u) cap=%u(%u) sustained=%u\n",
                    d, dom.name, dom.count, governorControl.original[d], origKhz,
                    governorControl.ceiling[d], ceilKhz, dom.sustainedKhz);
            }
        }
        governorFull8Report(initialized ? "active" : "refused", started, hz);
        if (initialized) {
            bool sampled = sampleLoads(previous); unsigned drains = 0;
            while (!elden_cpufreq::terminal(&governorControl)) {
                IOSleep(20); uint64_t at = counter(nullptr);
                elden_cpufreq::Input input = {};
                input.ready = governorFull8Ready(epoch);
                input.stop = __atomic_load_n(&governorStop, __ATOMIC_ACQUIRE) || !sampled;
                uint32_t seq = __atomic_load_n(&native_touch_seq, __ATOMIC_ACQUIRE);
                if (!(seq & 1)) touch = seq;
                input.touches = touch;
                if (!sampleLoads(current) || !governorWindows(previous, current, hz, tick, input.cpu)) {
                    elden_cpufreq::fail(&governorControl, elden_cpufreq::InvalidWindow);
                    input.stop = true;
                }
                for (unsigned cpu = 0; cpu < 8; ++cpu) previous[cpu] = current[cpu];
                if (input.stop || !input.ready || governorControl.stopping) {
                    if (++drains > 200) {
                        elden_cpufreq::fail(&governorControl, elden_cpufreq::ConfirmationTimeout);
                        governorControl.phase = elden_cpufreq::Held;
                        report("\nELDEN_CPU_GOV mode=4 drain budget expired\n");
                        break;
                    }
                }
                elden_cpufreq::step(&governorControl, input);
                for (unsigned d = 0; d < 2; ++d) {
                    uint32_t k = governorControl.governor.domain[d].khz[governorControl.governor.domain[d].level];
                    if (k > govPeakKhz[d]) govPeakKhz[d] = k;
                    if (k && k < govMinKhz[d]) govMinKhz[d] = k;
                }
                if (at - printed >= 5 * hz) {
                    governorFull8Report("running", started, hz);
                    printed = at;
                }
            }
        }
        governorFull8Report("end", started, hz);
        clean = governorControl.phase == elden_cpufreq::Stopped || (!governorControl.sets && governorControl.phase == elden_cpufreq::Refused);
    }
release:
    {
        bool free = clean && (!governorControl.perf.channel.transfers || (shared.address && (read(nullptr, scmi::kChannelStatus) & scmi::kChannelFree)));
        clean = clean && free;
        if (clean) {
            unmap(shared); unmap(tx);
            __atomic_store_n(&sm8750_cpucp_owner, 0u, __ATOMIC_RELEASE);
            owned = false;
        }
        report("\nELDEN_CPU_GOV mode=4 release clean=%u held=%u transfers=%llu\n",
            clean ? 1u : 0u, owned ? 1u : 0u, governorControl.perf.channel.transfers);
    }
done:
    __atomic_store_n(&governorRun, clean && !owned ? 2u : 3u, __ATOMIC_RELEASE);
}
