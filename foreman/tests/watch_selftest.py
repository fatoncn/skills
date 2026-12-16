"""用临时账本和可控轮询时钟回放 watch 的交接窗口。"""
import contextlib
import io
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import active_counts
import watch


class WatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.ticket = self.home / "projects/p/issues/_nogit/1"
        self.ticket.mkdir(parents=True)
        self.registry = self.home / "listeners"

    def replay(self, *steps, args=()):
        out = io.StringIO()
        ticks = iter(steps)
        with contextlib.redirect_stdout(out), patch.object(watch.signal, "signal"), \
             patch.object(watch.time, "monotonic", side_effect=range(len(steps)+2)), \
             patch.object(watch.time, "sleep", side_effect=lambda _: next(ticks)()):
            watch.watch(self.home, "p", self.registry, [*args, "--timeout", str(len(steps)+1)])
        return out.getvalue()

    def test_first_scan(self):
        old = self.ticket / "run-1.rc"
        old.write_text("0")
        os.utime(old, ns=(1, 1))
        (self.ticket / "review-3.pid").write_text(str(os.getpid()))
        listing = os.listdir

        def finish(directory):
            if Path(directory) != self.ticket:
                return listing(directory)
            # 第一个完成标记出现在枚举前，第二个出现在枚举与读取状态之间。
            mark = self.ticket / "run-2.rc"
            mark.write_text("0")
            os.utime(mark, ns=(100, 100))
            names = listing(directory)
            (self.ticket / "review-3.rc").write_text("1")
            return names

        with patch.object(watch.os, "listdir", finish), patch.object(watch.time, "time_ns", return_value=100):
            out = self.replay()
        self.assertNotIn("run#1", out)
        self.assertIn("run#2 DONE rc=0", out)
        self.assertIn("review#3 DONE rc=1", out)

    def test_handoff(self):
        def start():
            (self.ticket / "review-1.argv").touch()
            (self.ticket / "review-2.argv").touch()
            (self.ticket / "run-3.rc").write_text("130")
            (self.ticket / "run-4.lost").touch()

        def finish():
            (self.ticket / "review-1.rc").write_text("0")
            (self.ticket / "run-3.cancelled").touch()

        out = self.replay(start, finish, lambda: None)
        self.assertIn("review#1 DONE rc=0", out)
        self.assertIn("review#2 DEAD", out)
        self.assertIn("run#3 CANCELLED rc=130", out)
        self.assertIn("run#4 DEAD", out)
        self.assertLess(out.index("run#4 DEAD"), out.index("review#2 DEAD"))
        self.assertIn("事件=4", out)

    def test_recreate(self):
        def finish():
            self.ticket.mkdir(exist_ok=True)
            (self.ticket / "run-1.rc").write_text("0")
            (self.ticket / "review-2.argv").touch()

        def replace():
            self.ticket.rename(self.home / "retired")
            finish()

        out = self.replay(finish, replace, lambda: shutil.rmtree(self.ticket), finish)
        self.assertEqual(out.count("run#1 DONE"), 3)
        self.assertNotIn("DEAD", out)

    def test_scope_and_waiting(self):
        other = self.home / "projects/q/issues/r"
        for directory in (self.ticket, other / "1", other / "2"):
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "review-1.pid").write_text(str(os.getpid()))
            (directory / "review-1.questions.json").write_text("{}")
        self.assertIn("事件=3", self.replay(args=["--all-projects"]))
        filtered = self.replay(args=["--all-projects", "--issue", "1"])
        self.assertIn("q/r 票=1", filtered)
        self.assertIn("事件=2", filtered)
        q = self.ticket / "review-1.questions.json"
        out = self.replay(lambda: None, lambda: q.rename(q.with_suffix(".answered.json")),
                          lambda: q.write_text("{}"), lambda: None)
        self.assertNotIn("q/r", out)
        self.assertEqual(out.count("review#1 WAITING"), 2)

    def test_permission(self):
        self.registry.mkdir()
        stem = self.ticket / "review-1"
        stem.with_suffix(".pid").write_text(str(os.getpid()))
        with (self.registry / "test.json").open("w") as file, patch.object(os, "kill", side_effect=PermissionError):
            watch.register(file, "p", [])
            self.assertTrue(watch.covered(self.registry, "p", "_nogit", "1", "review", "1"))
            self.assertIsNone(watch.state(stem, "review-1"))
            stem.with_suffix(".rc").write_text("0")
            stem.with_suffix(".check.pending").touch()
            stem.with_suffix(".check.pid").write_text(str(os.getpid()))
            self.assertIsNone(watch.state(stem, "review-1"))

    def test_unknown_argv(self):
        with patch.object(active_counts.subprocess, "check_output", return_value="123 Python"), \
             patch.object(active_counts, "process_argv", side_effect=PermissionError), \
             patch.object(os, "kill", side_effect=PermissionError) as probe:
            for selected in (self.ticket, self.ticket.parent / "2"):
                self.assertEqual(active_counts.counts(self.home / "projects", [selected]), ("?", "?", "?"))
            probe.side_effect = ProcessLookupError
            self.assertEqual(active_counts.counts(self.home / "projects", []), [0, 0, 0])


if __name__ == "__main__":
    unittest.main()
