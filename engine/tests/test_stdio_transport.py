from __future__ import annotations

from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from unittest import mock

from getittaxed import stdio_transport as transport


class _StandardStream(io.StringIO):
    encoding = "utf-8"
    errors = "strict"

    def fileno(self):
        return 0


class _PrivateStream(io.StringIO):
    def __init__(self, descriptors, fd):
        super().__init__('{"request":"caf\u00e9"}\n')
        self.descriptors = descriptors
        self.fd = fd

    def fileno(self):
        if self.closed:
            raise ValueError("closed")
        return self.fd

    def close(self):
        if not self.closed:
            self.descriptors.close(self.fd)
        super().close()


class _Descriptors:
    """Model Windows dup2 invalidating the old OS handle, unlike fd numbers."""

    O_RDONLY = 0
    devnull = "NUL"

    def __init__(self, failure=None, original_standard=101):
        self.entries = {0: {"target": "wire", "handle": 101, "inheritable": True},
                        1: {"target": "output", "handle": 102, "inheritable": True},
                        2: {"target": "error", "handle": 103, "inheritable": True}}
        self.next_fd = 3
        self.next_handle = 200
        self.standard_handle = original_standard
        self.original_standard = original_standard
        self.failure = failure
        self.failure_used = False
        self.private = None
        self.was_diverted = False

    def _fail(self, stage):
        if self.failure == stage and not self.failure_used:
            self.failure_used = True
            raise OSError("injected " + stage)

    def _entry(self, target, inheritable=False):
        self.next_handle += 1
        return {"target": target, "handle": self.next_handle, "inheritable": inheritable}

    def get_inheritable(self, fd):
        return self.entries[fd]["inheritable"]

    def set_inheritable(self, fd, value):
        self.entries[fd]["inheritable"] = value

    def dup(self, fd):
        self._fail("duplicate")
        result = self.next_fd
        self.next_fd += 1
        self.entries[result] = self._entry(self.entries[fd]["target"])
        return result

    def fdopen(self, fd, mode, **kwargs):
        if self.failure == "stream_closed" and not self.failure_used:
            self.close(fd)
            self._fail("stream_closed")
        self._fail("stream")
        if kwargs != {"encoding": "utf-8", "errors": "strict", "newline": None}:
            raise AssertionError("input decoding changed")
        self.private = _PrivateStream(self, fd)
        return self.private

    def open(self, path, mode):
        self._fail("null")
        fd = self.next_fd
        self.next_fd += 1
        self.entries[fd] = self._entry("null")
        return fd

    def dup2(self, source, target, *, inheritable=True):
        value = self.entries[source]["target"]
        self._fail("restore_fd" if value == "wire" else "divert_fd")
        self.entries[target] = self._entry(value, inheritable)
        if value == "null":
            self.was_diverted = True

    def close(self, fd):
        if fd not in self.entries:
            raise OSError("descriptor already closed")
        del self.entries[fd]

    def get(self):
        return self.standard_handle

    def for_fd(self, fd):
        return self.entries[fd]["handle"]

    def set(self, handle):
        target = next((entry["target"] for entry in self.entries.values()
                       if entry["handle"] == handle), None)
        self._fail("restore_handle" if target == "wire" else "divert_handle")
        if target is None and handle != self.original_standard:
            raise OSError("a stale OS handle was restored")
        # A normal fd0 handle is closed by dup2; it is not an external handle.
        if handle == 101 and self.was_diverted:
            raise OSError("the original standard handle was already closed")
        self.standard_handle = handle


class StdioTransportTests(unittest.TestCase):
    def _windows(self, descriptors):
        stack = ExitStack()
        stack.enter_context(mock.patch.object(transport, "_IS_WINDOWS", True))
        stack.enter_context(mock.patch.object(transport, "_input_lock", threading.Lock()))
        stack.enter_context(mock.patch.object(transport, "os", descriptors))
        stack.enter_context(mock.patch.object(transport, "_WindowsInputHandles", return_value=descriptors))
        return stack

    def test_posix_and_injected_windows_streams_keep_caller_ownership(self):
        with mock.patch.object(transport, "_IS_WINDOWS", False), \
                mock.patch.object(transport, "_WindowsInputHandles") as handles:
            original = _StandardStream()
            with transport.isolated_protocol_input(original) as actual:
                self.assertIs(actual, original)
            self.assertFalse(original.closed)
            handles.assert_not_called()
        for windows in (False, True):
            with self.subTest(windows=windows), mock.patch.object(transport, "_IS_WINDOWS", windows), \
                    mock.patch.object(transport, "_WindowsInputHandles") as handles:
                original = io.StringIO("request\n")
                with transport.isolated_protocol_input(original) as actual:
                    self.assertIs(actual, original)
                    self.assertEqual(actual.readline(), "request\n")
                self.assertFalse(original.closed)
                handles.assert_not_called()
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as original, \
                mock.patch.object(transport, "_IS_WINDOWS", True), \
                mock.patch.object(transport, "_WindowsInputHandles") as handles:
            with transport.isolated_protocol_input(original) as actual:
                self.assertIs(actual, original)
            self.assertFalse(original.closed)
            handles.assert_not_called()

    def test_private_input_null_standard_descriptors_and_fresh_restore_handle(self):
        descriptors = _Descriptors()
        original = _StandardStream()
        with self._windows(descriptors):
            with transport.isolated_protocol_input(original) as protocol:
                self.assertIsNot(protocol, original)
                self.assertEqual(json.loads(protocol.readline()), {"request": "caf\u00e9"})
                self.assertFalse(descriptors.get_inheritable(protocol.fileno()))
                self.assertFalse(descriptors.get_inheritable(0))
                self.assertEqual(descriptors.entries[0]["target"], "null")
                self.assertEqual(descriptors.standard_handle, descriptors.for_fd(0))
            self.assertTrue(protocol.closed)
            self.assertFalse(original.closed)
            self.assertEqual(set(descriptors.entries), {0, 1, 2})
            self.assertEqual(descriptors.entries[0]["target"], "wire")
            self.assertTrue(descriptors.get_inheritable(0))
            self.assertNotEqual(descriptors.standard_handle, 101)
            self.assertEqual(descriptors.standard_handle, descriptors.for_fd(0))

    def test_distinct_external_standard_handle_is_preserved(self):
        descriptors = _Descriptors(original_standard=777)
        with self._windows(descriptors):
            with transport.isolated_protocol_input(_StandardStream()):
                self.assertNotEqual(descriptors.standard_handle, 777)
            self.assertEqual(descriptors.standard_handle, 777)
            self.assertEqual(set(descriptors.entries), {0, 1, 2})

    def test_setup_errors_do_not_yield_or_leave_partial_isolation(self):
        for failure in ("duplicate", "stream", "stream_closed", "null", "divert_fd", "divert_handle"):
            descriptors = _Descriptors(failure=failure)
            entered = False
            with self.subTest(failure=failure), self._windows(descriptors):
                with self.assertRaisesRegex(OSError, "injected " + failure):
                    with transport.isolated_protocol_input(_StandardStream()):
                        entered = True
                self.assertFalse(entered)
                self.assertEqual(set(descriptors.entries), {0, 1, 2})
                self.assertEqual(descriptors.entries[0]["target"], "wire")
                self.assertEqual(descriptors.standard_handle, descriptors.for_fd(0))
                # Successful cleanup permits a later, genuine fresh claim.
                with transport.isolated_protocol_input(_StandardStream()):
                    pass

    def test_body_error_is_preserved_and_nested_claim_is_refused(self):
        descriptors = _Descriptors()
        with self._windows(descriptors):
            with self.assertRaisesRegex(LookupError, "body failed"):
                with transport.isolated_protocol_input(_StandardStream()):
                    with self.assertRaises(transport.InputIsolationError):
                        with transport.isolated_protocol_input(_StandardStream()):
                            self.fail("nested ownership was admitted")
                    raise LookupError("body failed")
            self.assertEqual(set(descriptors.entries), {0, 1, 2})
            self.assertEqual(descriptors.entries[0]["target"], "wire")
            self.assertEqual(descriptors.standard_handle, descriptors.for_fd(0))

    def test_restore_failure_is_explicit_and_prevents_reclaiming_unknown_input(self):
        for failure in ("restore_fd", "restore_handle"):
            descriptors = _Descriptors(failure=failure)
            with self.subTest(failure=failure), self._windows(descriptors):
                with self.assertRaisesRegex(transport.InputIsolationError, "could not be safely restored"):
                    with transport.isolated_protocol_input(_StandardStream()):
                        pass
                self.assertEqual(set(descriptors.entries), {0, 1, 2})
                self.assertTrue(descriptors.private.closed)
                with self.assertRaisesRegex(transport.InputIsolationError, "not safely restored"):
                    with transport.isolated_protocol_input(_StandardStream()):
                        self.fail("unknown descriptor state was served")

    def test_real_spawn_completes_while_protocol_input_is_open_and_quiet(self):
        # The host reader remains blocked after the launch request. In the
        # original Windows failure, another request or closing stdin releases
        # the inherited pipe and conceals the interpreter-startup deadlock.
        script = textwrap.dedent('''\
            import json
            import multiprocessing as mp
            import os
            import sys
            import threading
            import time
            from getittaxed.stdio_transport import isolated_protocol_input, _WindowsInputHandles

            def child_ready(connection):
                connection.send({"child": "ready"})
                connection.close()

            def launch():
                # Let the main host thread enter its next blocking pipe read.
                time.sleep(0.2)
                context = mp.get_context("spawn")
                received, sent = context.Pipe(duplex=False)
                process = context.Process(target=child_ready, args=(sent,), daemon=True)
                try:
                    process.start()
                    sent.close()
                    if not received.poll(15):
                        raise RuntimeError("spawned interpreter never became ready")
                    result = received.recv()
                    process.join(5)
                    if process.exitcode != 0:
                        raise RuntimeError("spawned interpreter did not exit successfully")
                    print(json.dumps(result), flush=True)
                except BaseException as exc:
                    print(json.dumps({"error": type(exc).__name__ + ": " + str(exc)}), flush=True)
                finally:
                    received.close()
                    sent.close()
                    if process.pid is not None:
                        if process.is_alive():
                            process.terminate()
                            process.join(5)
                        process.close()

            if __name__ == "__main__":
                mp.freeze_support()
                thread = None
                original = sys.stdin
                with isolated_protocol_input(original) as protocol:
                    if os.name == "nt":
                        assert protocol is not original
                        assert not os.get_inheritable(protocol.fileno())
                        assert os.read(0, 1) == b""
                        assert _WindowsInputHandles().get() == _WindowsInputHandles().for_fd(0)
                    for line in protocol:
                        assert line == "launch\\n"
                        assert thread is None
                        thread = threading.Thread(target=launch)
                        thread.start()
                    if thread is not None:
                        thread.join(25)
                        assert not thread.is_alive()
                if os.name == "nt":
                    assert protocol.closed
                    assert not original.closed
                    assert _WindowsInputHandles().get() == _WindowsInputHandles().for_fd(0)
                print(json.dumps({"restored": True}), flush=True)
            ''')
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "quiet_protocol_host.py"
            path.write_text(script, encoding="utf-8")
            environment = os.environ.copy()
            engine = str(Path(__file__).resolve().parents[1])
            environment["PYTHONPATH"] = engine + os.pathsep + environment.get("PYTHONPATH", "")
            process = subprocess.Popen([sys.executable, "-B", "-X", "utf8", "-u", str(path)],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True, encoding="utf-8", env=environment)
            messages = queue.Queue()
            reader = threading.Thread(target=lambda: messages.put(process.stdout.readline()), daemon=True)
            reader.start()
            try:
                process.stdin.write("launch\n")
                process.stdin.flush()
                try:
                    message = messages.get(timeout=25)
                except queue.Empty:
                    self.fail("No spawned-worker reply while the original request writer stayed open and quiet")
                self.assertFalse(process.stdin.closed)
                if not message:
                    process.wait(timeout=5)
                    self.fail("Quiet-input host exited before its worker replied: " + process.stderr.read())
                self.assertEqual(json.loads(message), {"child": "ready"})
                process.stdin.close()
                process.wait(timeout=10)
                remainder = process.stdout.read()
                errors = process.stderr.read()
                self.assertEqual(process.returncode, 0, errors)
                self.assertEqual(json.loads(remainder), {"restored": True})
            finally:
                if not process.stdin.closed:
                    process.stdin.close()
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)
                reader.join(timeout=2)
                process.stdout.close()
                process.stderr.close()


if __name__ == "__main__":
    unittest.main()
