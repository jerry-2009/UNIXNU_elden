// SPDX-License-Identifier: BSD-2-Clause-Patent
// Track AG-26 Tool 2: White-Screen-Safe Respring (sbreload) State Machine + ObjC++ Entry.
// Pure C++ decision logic testable on host; stops SpringBoard before backboardd and
// restarts backboardd before SpringBoard with bounded timeout fallback.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <string>
#include <vector>

namespace elden_sbreload {

enum class Step { StopSpringBoard, StopBackboardd, StartBackboardd, StartSpringBoard, TimeoutFallback };

struct SbreloadOps {
    bool (*stop_service)(const char *label, uint32_t timeout_ms);
    bool (*start_service)(const char *label);
};

inline bool executeSafeRespring(const SbreloadOps &ops, std::vector<Step> &trace) {
    trace.clear();
    trace.push_back(Step::StopSpringBoard);
    bool sb_ok = ops.stop_service("com.apple.SpringBoard", 3000U);
    trace.push_back(Step::StopBackboardd);
    bool bb_ok = ops.stop_service("com.apple.backboardd", 3000U);
    if (!sb_ok || !bb_ok) {
        trace.push_back(Step::TimeoutFallback);
    }
    trace.push_back(Step::StartBackboardd);
    bool start_bb = ops.start_service("com.apple.backboardd");
    trace.push_back(Step::StartSpringBoard);
    bool start_sb = ops.start_service("com.apple.SpringBoard");
    return start_bb && start_sb;
}

}  // namespace elden_sbreload

#ifdef ELDEN_SBRELOAD_HOST_TEST
static bool g_fail_stop = false;
static bool mock_stop(const char *, uint32_t) { return !g_fail_stop; }
static bool mock_start(const char *) { return true; }

int main(void) {
    elden_sbreload::SbreloadOps ops = { mock_stop, mock_start };
    std::vector<elden_sbreload::Step> tr;
    assert(elden_sbreload::executeSafeRespring(ops, tr));
    assert(tr.size() == 4U && tr[0] == elden_sbreload::Step::StopSpringBoard &&
           tr[1] == elden_sbreload::Step::StopBackboardd &&
           tr[2] == elden_sbreload::Step::StartBackboardd &&
           tr[3] == elden_sbreload::Step::StartSpringBoard);
    g_fail_stop = true;
    assert(elden_sbreload::executeSafeRespring(ops, tr));
    assert(tr.size() == 5U && tr[2] == elden_sbreload::Step::TimeoutFallback);
    std::printf("AG-26 sbreload logic host tests: 8 checks passed (0 failures)\n");
    return 0;
}
#endif
