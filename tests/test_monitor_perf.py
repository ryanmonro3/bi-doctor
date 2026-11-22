"""Process and GPU collector: arithmetic with a fake source, and the real Windows calls."""

import os
import sys

import pytest

from bidoctor.monitor.collectors.perf import PerfCollector, engine_metric


class FakeSource:
    def __init__(self):
        self.pid = 8492
        self.cpu_s = 100.0
        self.engines = {
            "pid_8492_luid_0x0_0xE0C3_phys_0_eng_0_engtype_3D": 4.0,
            "pid_8492_luid_0x0_0xE0C3_phys_0_eng_1_engtype_VideoDecode": 10.0,
            "pid_8492_luid_0x0_0xE0C3_phys_0_eng_2_engtype_Compute_0": 20.0,
            "pid_8492_luid_0x0_0xE0C3_phys_0_eng_3_engtype_Compute_1": 5.0,
            "pid_8108_luid_0x0_0xE0C3_phys_0_eng_1_engtype_VideoDecode": 50.0,  # the console
        }
        self.memory = {"pid_8492_luid_0x0_0xE0C3_phys_0": 150 * 2**20, "pid_7392_luid_x": 10.0}

    def service_pid(self, name):
        return self.pid

    def process(self, pid):
        return self.cpu_s, 4_291_106_816.0, 1390

    def gpu(self):
        return self.engines, self.memory


def values(records):
    return {r.series.metric: round(r.value, 1) for r in records}


def test_cpu_memory_and_gpu_of_the_service_process_only():
    src = FakeSource()
    c = PerfCollector(src, cpus=6)
    first = values(c.collect(1000))
    assert "cpu_pct" not in first  # needs two readings
    assert first["private_mb"] == 4092.3 and first["handles"] == 1390
    assert first["gpu_decode_pct"] == 10.0  # the console's 50% is not counted
    assert first["gpu_compute_pct"] == 25.0 and first["gpu_3d_pct"] == 4.0
    assert first["gpu_mem_mb"] == 150.0
    src.cpu_s += 27.0  # 27 CPU-seconds in 15 s on 6 cores = 30% of the PC
    assert values(c.collect(1015))["cpu_pct"] == 30.0


def test_a_restart_starts_the_cpu_sums_again_and_a_stopped_service_gives_nothing():
    src = FakeSource()
    c = PerfCollector(src, cpus=6)
    c.collect(1000)
    src.pid, src.cpu_s = 9000, 2.0  # Blue Iris restarted: a new process
    assert "cpu_pct" not in values(c.collect(1015))
    src.pid = None
    assert c.collect(1030) == []


def test_no_gpu_counters_means_no_gpu_readings():
    src = FakeSource()
    src.engines, src.memory = {}, {}
    got = values(PerfCollector(src).collect(1000))
    assert not any(k.startswith("gpu") for k in got)


def test_engine_names():
    assert engine_metric("pid_1_luid_x_engtype_VideoDecode") == "gpu_decode_pct"
    assert engine_metric("pid_1_luid_x_engtype_Compute_1") == "gpu_compute_pct"
    assert engine_metric("pid_1_luid_x_engtype_VideoProcessing") is None
    assert engine_metric("nonsense") is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_real_windows_calls():
    from bidoctor.monitor.winperf import WindowsPerf

    w = WindowsPerf()
    try:
        pid = w.service_pid("EventLog")  # always running, readable without admin rights
        assert pid and pid > 0
        assert w.service_pid("no-such-service-xyz") is None
        cpu_s, private, handles = w.process(os.getpid())
        assert cpu_s > 0 and private > 1_000_000 and handles > 10
        engines, memory = w.gpu()
        assert isinstance(engines, dict) and isinstance(memory, dict)
    finally:
        w.close()
