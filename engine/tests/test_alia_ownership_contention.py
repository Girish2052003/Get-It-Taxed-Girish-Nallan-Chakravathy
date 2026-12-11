"""Real kernel ownership, bounded observer waits, and failed-release accounting."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from getittaxed.intelligence.alia import lifecycle
from getittaxed.intelligence.alia.lifecycle import Coordination, FileLock, OwnershipBusy


class ForegroundContentionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.coordination = Coordination(Path(self.temporary.name))

    def test_status_observer_does_not_reject_an_admitted_foreground_operation(self):
        observed, release, attempted, finished = (threading.Event() for _ in range(4))
        errors, entered = [], []
        original = FileLock.acquire

        def acquire(lock):
            if lock.path.name == "foreground.lock" and threading.current_thread() is writer:
                attempted.set()
            result = original(lock)
            if lock.path.name == "foreground.lock" and threading.current_thread() is observer:
                observed.set()
                if not release.wait(3):
                    lock.close()
                    raise TimeoutError("The controlled observer was not released")
            return result

        def inspect():
            try:
                self.coordination.foreground_pending()
            except BaseException as exc:
                errors.append(exc)

        def mutate():
            try:
                with self.coordination.foreground("maintenance", timeout=2):
                    entered.append(True)
            except BaseException as exc:
                errors.append(exc)
            finally:
                finished.set()

        observer = threading.Thread(target=inspect)
        writer = threading.Thread(target=mutate)
        with patch.object(FileLock, "acquire", acquire):
            observer.start()
            try:
                self.assertTrue(observed.wait(2))
                writer.start()
                self.assertTrue(attempted.wait(2))
                self.assertFalse(finished.wait(.05), "A read-only observer rejected the real operation")
            finally:
                release.set()
                observer.join(3)
                if writer.ident is not None:
                    writer.join(3)
        self.assertFalse(observer.is_alive() or writer.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(entered, [True])
        self.assertFalse(self.coordination.foreground_pending())

    def test_real_concurrent_status_readers_do_not_create_spurious_busy_errors(self):
        stop = threading.Event()
        errors, observations = [], []

        def observe():
            try:
                while not stop.is_set():
                    self.coordination.foreground_pending()
                    observations.append(True)
            except BaseException as exc:
                errors.append(exc)

        readers = [threading.Thread(target=observe) for _ in range(2)]
        for reader in readers:
            reader.start()
        try:
            for _ in range(100):
                with self.coordination.foreground("maintenance", timeout=2):
                    with self.assertRaises(OwnershipBusy):
                        self.coordination.work().acquire()
        finally:
            stop.set()
            for reader in readers:
                reader.join(3)
        self.assertTrue(observations)
        self.assertEqual(errors, [])
        self.assertTrue(all(not reader.is_alive() for reader in readers))

    def test_another_real_writer_is_rejected_without_waiting_or_overlapping(self):
        errors, entered = [], []

        def compete():
            try:
                with self.coordination.foreground("maintenance", timeout=2):
                    entered.append(True)
            except BaseException as exc:
                errors.append(exc)

        with self.coordination.foreground("audit"):
            with patch.object(lifecycle.time, "sleep", side_effect=AssertionError("A second writer must not wait")):
                other = threading.Thread(target=compete)
                other.start()
                other.join(3)
            self.assertFalse(other.is_alive())
            self.assertEqual(entered, [])
            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], OwnershipBusy)
            self.assertTrue(self.coordination.foreground_pending())
        with self.coordination.foreground("maintenance", timeout=0) as lease:
            self.assertFalse(lease.released)
        self.assertTrue(lease.released)

    def test_intent_and_work_share_one_caller_deadline(self):
        # A controlled clock accounts for .4 seconds admitting intent and .2
        # waking the scheduler. The real work lock gets only the remaining .4.
        clock = [100.]
        wakes = []
        original = FileLock.acquire

        def acquire(lock):
            if lock.path.name == "foreground.lock":
                clock[0] += .4
            return original(lock)

        def advance(seconds):
            clock[0] += seconds

        def wake():
            if not wakes:
                clock[0] += .2
            wakes.append(True)

        with self.coordination.work():
            with patch.object(lifecycle.time, "monotonic", side_effect=lambda: clock[0]), \
                    patch.object(lifecycle.time, "sleep", side_effect=advance), \
                    patch.object(self.coordination, "_wake", side_effect=wake), \
                    patch.object(FileLock, "acquire", acquire):
                with self.assertRaises(OwnershipBusy):
                    self.coordination.foreground("audit", timeout=1)
        self.assertAlmostEqual(clock[0], 101.)
        with self.coordination.foreground("audit", timeout=0):
            pass

    def test_zero_timeout_fails_closed_and_releases_partial_ownership(self):
        with self.coordination.work():
            with self.assertRaises(OwnershipBusy):
                self.coordination.foreground("audit", timeout=0)
            self.assertFalse(self.coordination.foreground_pending())
        with self.coordination.foreground("audit", timeout=0):
            pass

    def test_invalid_deadlines_never_take_ownership(self):
        for timeout in (-1, 31, float("inf"), float("nan"), "1"):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                self.coordination.foreground("audit", timeout=timeout)
        with self.coordination.foreground("audit", timeout=0):
            pass

    def test_close_releases_all_locks_before_wake_and_preserves_first_error(self):
        lease = self.coordination.foreground("audit")
        close_work = lease.work.close
        original_error = OSError("Controlled work-release failure")
        observed = []

        def fail_after_close():
            close_work()
            raise original_error

        def wake():
            observed.append(lease.released)
            raise RuntimeError("Controlled wake failure")

        with patch.object(lease.work, "close", side_effect=fail_after_close), \
                patch.object(self.coordination, "_wake", side_effect=wake):
            with self.assertRaises(OSError) as raised:
                lease.close()
            self.assertIs(raised.exception, original_error)
            lease.close()
        self.assertEqual(observed, [True])
        self.assertTrue(lease.released)
        with self.coordination.foreground("maintenance", timeout=0):
            pass

    def test_failed_acquisition_cleans_all_locks_and_preserves_original_error(self):
        original_error = ValueError("Controlled initial wake failure")
        original_close = FileLock.close

        def close(lock):
            original_close(lock)
            if lock.path.name == "foreground-owner.lock":
                raise OSError("Controlled cleanup failure after descriptor release")

        with patch.object(self.coordination, "_wake", side_effect=original_error), \
                patch.object(FileLock, "close", close):
            with self.assertRaises(ValueError) as raised:
                self.coordination.foreground("maintenance")
            self.assertIs(raised.exception, original_error)
        with self.coordination.foreground("maintenance", timeout=0):
            pass

    def test_uncertain_os_close_is_not_reported_released_or_retried(self):
        lease = self.coordination.foreground("audit")
        descriptor = lease.work.descriptor
        real_close = os.close
        attempted = []

        def close(value):
            attempted.append(value)
            if value == descriptor:
                raise OSError("Controlled OS close failure; descriptor ownership uncertain")
            return real_close(value)

        try:
            with patch.object(lifecycle.os, "close", side_effect=close):
                with self.assertRaises(OSError):
                    lease.close()
                self.assertFalse(lease.released)
                self.assertTrue(lease.intent.released and lease.owner.released)
                lease.close()
                lease.work.close()
                with self.assertRaises(RuntimeError):
                    lease.work.acquire()
            self.assertEqual(attempted.count(descriptor), 1)
        finally:
            # The injected syscall never closed this real descriptor. Only the
            # test owns that knowledge; production must not retry a reused fd.
            real_close(descriptor)

    def test_windows_seek_failure_still_closes_the_owned_descriptor(self):
        lock = self.coordination.work().acquire()
        windows_api = SimpleNamespace(LK_UNLCK=0, locking=Mock())
        with patch.dict(sys.modules, {"msvcrt": windows_api}), \
                patch.object(lifecycle.os, "name", "nt"), \
                patch.object(lifecycle.os, "lseek", side_effect=OSError("Controlled seek failure")):
            with self.assertRaisesRegex(OSError, "Controlled seek failure"):
                lock.close()
        self.assertTrue(lock.released)
        windows_api.locking.assert_not_called()
        with self.coordination.work():
            pass


if __name__ == "__main__":
    unittest.main()
