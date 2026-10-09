import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src.lw.volleyball_diagnostics import (
    VolleyballRecorder,
    diagnostic_sleep,
    record_volleyball_frame,
)
from src.lw.volleyball_ext import recover_volleyball_service, reset_volleyball_service_recovery


class TestVolleyballDiagnostics(unittest.TestCase):
    def test_evidence_preserves_cue_colors_nr_timing_and_excludes_bottom_uid(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "诊断"
            recorder = VolleyballRecorder(root, "开启")
            frame = np.zeros((200, 300, 3), dtype=np.uint8)
            frame[192:] = (0, 0, 255)  # Synthetic UID strip must not be included.
            frame[170:184, 255:273] = (177, 165, 85)
            recorder.observe(
                frame, {"service_active": True}, (0.85, 0.85, 0.91, 0.92), now=10
            )
            recorder.event("service_k", {"sent": True, "elapsed": 2.5}, now=10.5)
            frame[:] = 255  # Writer owns copies, not the mutable capture buffer.
            recorder.close()
            self.assertFalse(recorder.worker.is_alive())
            rows = [json.loads(line) for line in (root / "trace.jsonl").read_text().splitlines()]
            sample = next(row for row in rows if "sample" in row)
            self.assertEqual(sample["sample"]["nr"], "开启")
            self.assertEqual(sample["sample"]["monotonic"], 10)
            cue = cv2.imdecode(np.fromfile(root / sample["images"]["cue"], dtype=np.uint8), 1)
            self.assertTrue(np.all(cue == (177, 165, 85)))
            for filename in sample["images"].values():
                image = cv2.imdecode(np.fromfile(root / filename, dtype=np.uint8), 1)
                self.assertFalse(np.any((image[:, :, 2] > 230) & (image[:, :, 1] < 40)))
            event = next(row for row in rows if row.get("event") == "service_k")
            self.assertEqual(
                (event["sent"], event["elapsed"], event["monotonic"]), (True, 2.5, 10.5)
            )

    def test_slow_writer_queue_sample_and_event_limits_are_bounded(self):
        with patch("src.lw.volleyball_diagnostics.threading.Thread"):
            recorder = VolleyballRecorder(Path("unused"), "关闭")
            recorder.MAX_SAMPLES = 1
            recorder.MAX_EVENTS = 6
            frame = np.zeros((100, 100, 3), dtype=np.uint8)
            recorder.observe(frame, {"service_active": False}, (0.85, 0.85, 0.91, 0.92), now=0)
            recorder.observe(frame.copy(), {}, (0.85, 0.85, 0.91, 0.92), now=1)
            for now in range(10):
                recorder.event("spike_candidate", {}, now=now)
            self.assertEqual(recorder.samples, 1)
            self.assertEqual(recorder.jobs.qsize(), 4)
            self.assertEqual(recorder.events, 6)
            self.assertEqual(recorder.dropped, 2)
            recorder.close()
            self.assertIsNone(recorder.last_frame)

    def test_disabled_diagnostics_and_writer_failure_do_not_interrupt_inputs(self):
        task = SimpleNamespace(sleep=Mock())
        record_volleyball_frame(task, "service_j")
        diagnostic_sleep(task, 0.6)
        task.sleep.assert_called_once_with(0.6)
        task._lw_volleyball_recorder = SimpleNamespace(error="OSError")
        task._lw_diag_error_reported = False
        task.log_warning = Mock()
        record_volleyball_frame(task, "service_j")
        record_volleyball_frame(task, "service_k")
        task.log_warning.assert_called_once()

    def test_enabled_frame_hook_records_hud_ratios_settings_and_key_outcome(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            recorder = VolleyballRecorder(root, "关闭")
            task = SimpleNamespace(
                _lw_volleyball_recorder=recorder, _lw_diag_error_reported=False,
                _service_phase_active=True, _service_k_due_at=12.5,
                frame=np.full((100, 100, 3), 255, dtype=np.uint8),
                SERVICE_ACTION_ROIS=((0.9, 0.4, 0.99, 0.45),),
                RALLY_ACTION_ROIS=((0.9, 0.5, 0.99, 0.55),),
                SPIKE_CUE_ROI=(0.85, 0.85, 0.91, 0.92),
                CONF_SERVE_DELAY="delay", CONF_RALLY_KEY_MODE="key",
                CONF_PLAY_INTERVAL="interval",
                config={"delay": 2.5, "key": "仅J", "interval": 0.5},
            )
            record_volleyball_frame(task, "service_j", sent=True)
            recorder.close()
            rows = [json.loads(line) for line in (root / "trace.jsonl").read_text().splitlines()]
            sample = next(row["sample"] for row in rows if "sample" in row)
            self.assertEqual(sample["white_ratios"], {"service": [1.0], "rally": [1.0]})
            self.assertEqual(sample["settings"]["delay"], 2.5)
            self.assertEqual(sample["service_k_due"], 12.5)
            event = next(row for row in rows if row.get("event") == "service_j")
            self.assertEqual((event["sent"], event["last_sample_id"]), (True, 1))

    def test_diagnostic_wait_samples_without_extending_the_requested_delay(self):
        now = [10.0]
        task = SimpleNamespace(
            _lw_volleyball_recorder=SimpleNamespace(
                error=None, samples=0, MAX_SAMPLES=100, SAMPLE_INTERVAL=0.05
            ),
            sleep=Mock(side_effect=lambda seconds: now.__setitem__(0, now[0] + seconds)),
        )
        with patch("src.lw.volleyball_diagnostics.time.monotonic", side_effect=lambda: now[0]), patch(
            "src.lw.volleyball_diagnostics.record_volleyball_frame"
        ) as sample:
            diagnostic_sleep(task, 0.6)
        self.assertAlmostEqual(now[0], 10.6)
        self.assertGreaterEqual(sample.call_count, 10)
        self.assertAlmostEqual(sum(call.args[0] for call in task.sleep.call_args_list), 0.6)

    def test_pending_serve_deadline_is_not_replayed_and_reset_clears_recovery_budget(self):
        task = SimpleNamespace(
            _service_phase_started_at=0.0, SERVICE_PHASE_WARNING_SECONDS=10,
            _service_k_due_at=20, _lw_service_recovery_attempts=1, send_key=Mock(),
        )
        recover_volleyball_service(task, 10)
        task.send_key.assert_not_called()
        reset_volleyball_service_recovery(task)
        self.assertEqual(task._lw_service_recovery_attempts, 0)

    def test_rejected_retry_j_does_not_schedule_k_or_repeat_unboundedly(self):
        task = SimpleNamespace(
            _service_phase_started_at=0.0, SERVICE_PHASE_WARNING_SECONDS=10,
            _service_k_due_at=None, send_key=Mock(return_value=False), log_warning=Mock(),
        )
        with patch("src.lw.volleyball_ext.time.monotonic", return_value=10):
            recover_volleyball_service(task, 10)
        self.assertIsNone(task._service_k_due_at)
        with self.assertRaises(RuntimeError):
            recover_volleyball_service(task, 20)
        task.send_key.assert_called_once_with("j")


if __name__ == "__main__":
    unittest.main()
