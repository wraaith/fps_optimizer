import math
import os
import sys
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../app")))

import fps_optimizer_native as native
import numpy as np


class TestNativeTelemetry:
    def test_normalise_header_strips_bom_and_punctuation(self):
        assert native.normalise_header("\ufeffCPU Power (W)") == "cpupowerw"
        assert native.normalise_header("  MsBetweenPresents ") == "msbetweenpresents"

    def test_parse_float_variants(self):
        assert native.parse_float("16.67 ms") == pytest.approx(16.67)
        assert native.parse_float("1,234.5 W") == pytest.approx(1234.5)
        assert native.parse_float("85%") == pytest.approx(85.0)
        assert native.parse_float("NA") is None
        assert native.parse_float("n/a") is None
        assert native.parse_float("-") is None
        assert native.parse_float("") is None
        assert native.parse_float(None) is None

    def test_presentmon_header_map_and_row_parsing(self):
        header = "\ufeffApplication,ProcessID,SwapChainAddress,PresentStartTime,MsBetweenPresents,CPU Power (W),GPU Power (W)"
        hm = native.PresentMonHeaderMap.from_line(header)
        assert hm is not None
        assert hm.col_count == 7

        row = 'VALORANT-Win64-Shipping.exe,4321,0x123,100.500,6.94 ms,45.2 W,165.8 W'
        app, pid, ms_between, start, cpu_w, gpu_w = hm.parse_row(row)
        assert app == "VALORANT-Win64-Shipping.exe"
        assert pid == 4321
        assert ms_between == pytest.approx(6.94)
        assert start == pytest.approx(100.5)
        assert cpu_w == pytest.approx(45.2)
        assert gpu_w == pytest.approx(165.8)

    def test_presentmon_header_map_rejects_comments_and_quoted_fields(self):
        assert native.PresentMonHeaderMap.from_line("// comment line") is None
        hm = native.PresentMonHeaderMap.from_line("Application,ProcessID,TimeInSeconds,MsBetweenPresents")
        assert hm is not None
        assert hm.parse_row("// comment") is None
        assert hm.parse_row("too,few") is None
        app, pid, ms_b, ts, cpu_w, gpu_w = hm.parse_row('"My, Game.exe",777,10.0,8.33')
        assert app == "My, Game.exe"
        assert pid == 777
        assert ms_b == pytest.approx(8.33)
        assert ts == pytest.approx(10.0)
        assert cpu_w is None
        assert gpu_w is None

    def test_percentiles_match_numpy(self):
        vals = [16.6, 8.3, 12.1, 20.4, 9.9, 15.0, 11.2, 33.3, 7.5, 14.8]
        qs = [1.0, 50.0, 95.0, 99.0]
        got = native.percentiles(vals, qs)
        expected = [float(np.percentile(vals, q)) for q in qs]
        for g, e in zip(got, expected):
            assert g == pytest.approx(e, rel=1e-9, abs=1e-9)

    def test_frame_buffer_rejects_invalid_and_computes_metrics(self):
        buf = native.FrameBuffer(window_seconds=2.0, min_valid_frames=10, min_elapsed_seconds=0.5, max_samples=600)
        assert buf.push_frame(0.0, 1.0) == (False, False)
        assert buf.push_frame(-5.0, 1.0) == (False, False)
        assert buf.push_frame(math.nan, 1.0) == (False, False)
        assert buf.push_frame(16.6, math.inf) == (False, False)

        start = 100.0
        for i in range(60):
            accepted, disc = buf.push_frame(10.0, start + i * 0.01)
            assert accepted is True
            assert disc is False

        # Duplicate / non-monotonic timestamp rejected
        assert buf.push_frame(10.0, start + 0.59) == (False, False)
        assert buf.push_frame(10.0, start + 0.2) == (False, False)

        ready, fps, p50, p95, p99 = buf.compute_metrics()
        assert ready is True
        assert 99.0 <= fps <= 102.0
        assert p50 == pytest.approx(10.0)
        assert p95 == pytest.approx(10.0)
        assert p99 == pytest.approx(10.0)

        # Large gap resets buffer
        accepted, disc = buf.push_frame(10.0, start + 10.0)
        assert accepted is True
        assert disc is True
        assert buf.len() == 1


class TestNativeStatsAndAI:
    def test_compute_mean_std_and_max_z_score_match_numpy(self):
        matrix = [
            [10.0, 50.0, 5.0, 1.0, 0.5],
            [20.0, 55.0, 10.0, 2.0, 1.5],
            [15.0, 60.0, 15.0, 3.0, 2.5],
            [25.0, 65.0, 20.0, 4.0, 3.5],
        ]
        means, stds = native.compute_mean_std(matrix)
        arr = np.array(matrix, dtype=np.float64)
        np_means = np.mean(arr, axis=0)
        np_stds = np.std(arr, axis=0) + 1e-6

        for g, e in zip(means, np_means):
            assert g == pytest.approx(float(e), rel=1e-9, abs=1e-9)
        for g, e in zip(stds, np_stds):
            assert g == pytest.approx(float(e), rel=1e-9, abs=1e-9)

        sample = [30.0, 80.0, 25.0, 5.0, 4.0]
        got_z = native.max_z_score(sample, means, stds)
        expected_z = float(np.max(np.abs(np.array(sample) - np_means) / np_stds))
        assert got_z == pytest.approx(expected_z, rel=1e-9, abs=1e-9)

    def test_ai_engine_runs_without_numpy(self):
        from ai_perf_booster.ai_engine import PerformanceAI
        ai = PerformanceAI()
        ai.train([
            {"cpu_percent": 20, "mem_percent": 45, "swap_percent": 5, "disk_read_mb": 1, "disk_write_mb": 1},
            {"cpu_percent": 25, "mem_percent": 50, "swap_percent": 5, "disk_read_mb": 2, "disk_write_mb": 1},
            {"cpu_percent": 22, "mem_percent": 48, "swap_percent": 6, "disk_read_mb": 1, "disk_write_mb": 2},
        ])
        assert ai.is_fitted is True
        spike = ai.detect_anomaly({"cpu_percent": 95, "mem_percent": 92, "swap_percent": 60, "disk_read_mb": 50, "disk_write_mb": 40})
        assert spike["is_anomaly"] is True


class TestNativeWinAPIs:
    def test_timer_period_roundtrip(self):
        assert native.time_begin_period(1) is True
        assert native.time_end_period(1) is True

    def test_trim_invalid_pid_safe(self):
        trimmed, skipped = native.trim_working_sets_batch([0, 4, 99999999])
        assert trimmed == 0
        assert skipped == 1
