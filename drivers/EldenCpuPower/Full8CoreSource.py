"""Add continuous 8-core SCMI DVFS mode 4 (ecp=4) on top of RuntimeSource; preserve modes 1/2/3."""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
_spec = importlib.util.spec_from_file_location("elden_cpu_runtime_source", HERE / "RuntimeSource.py")
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
runtime_source = _mod.source


def replace(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError("Full8Core source anchor differs: " + old[:70])
    return text.replace(old, new)


def source() -> bytes:
    text = runtime_source().decode("utf-8")
    inc = (HERE / "RuntimeFull8Core.inc").read_text(encoding="utf-8")
    marker = "static void worker(void *,wait_result_t){"
    text = replace(
        text,
        marker,
        inc + "\n" + marker + "\n    if(selectedMode==4){governorFull8Worker();thread_terminate(current_thread());return;}",
    )
    text = replace(text, "(mode!=1&&mode!=2&&mode!=3)", "(mode!=1&&mode!=2&&mode!=3&&mode!=4)")
    return text.encode("utf-8")
