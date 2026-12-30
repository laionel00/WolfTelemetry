import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import diagnostics


class DiagnosticTests(unittest.TestCase):
    def test_rotation_and_partial_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test.log"
            stream = diagnostics.Console(path)
            handler = stream.logger.handlers[0]
            try:
                handler.maxBytes = 100
                for i in range(20):
                    stream.write("frame ")
                    stream.write(str(i) + "\n")
            finally:
                handler.close()
            self.assertEqual(len(list(Path(temp).iterdir())), 4)
            self.assertIn("frame 19", path.read_text())

    def test_without_psutil(self):
        with patch.object(diagnostics, "_last", 10), patch("diagnostics.time.monotonic", return_value=45):
            stats = diagnostics.sample(Path(__file__), None)
        self.assertEqual(stats["beat_age_s"], 35)
        self.assertEqual(stats["wal_mb"], -1)

    def test_slow_route_excludes_query(self):
        self.path = "/api/demo?token=secret"
        with self.assertLogs("wolf.health", "WARNING") as logged:
            with patch("diagnostics.time.monotonic", side_effect=[1, 4]):
                self.assertEqual(diagnostics.timed(lambda obj: 42)(self), 42)
        self.assertIn("/api/demo", logged.output[0])
        self.assertNotIn("secret", logged.output[0])

    def test_stalls_exclude_expected_interval_and_bound_queue(self):
        from unittest.mock import Mock
        monitor = diagnostics.Stalls()
        log = Mock()
        monitor.tick(0, .2)
        monitor.tick(.21, .2)
        monitor.report(log)
        log.warning.assert_not_called()
        for _ in range(300):
            monitor.check("draw", .06)
        monitor.tick(.6, .2)
        self.assertEqual(len(monitor.pending), 256)
        monitor.report(log)
        self.assertEqual(log.warning.call_args.args[2], "interval")
        self.assertFalse(monitor.pending)
