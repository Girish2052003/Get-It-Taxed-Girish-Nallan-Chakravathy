"""Finite transition contract for Windows-controlled ChatGPT consent (R90–R94).

Compare every reachable state/event pair with production dispatch and saved
policy. The listener and existing permission are substitutes here. The real
listener, selection file and access checks run in test_chat_bridge.py.
"""
from collections import deque
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from getittaxed import chat_bridge


@dataclass(frozen=True)
class State:
    granted: bool = False
    saved: bool = False
    paused: bool = False
    listening: bool = False
    automatic: bool = True


EVENTS = ("remember", "temporary", "pause", "resume", "stop", "restore",
          "automatic", "manual", "restart", "revoke", "status")


def step(state, event):
    """Independent model. App exit, explicit stop and loss of authority differ."""
    if event == "revoke":
        return State()
    if event in ("remember", "temporary"):
        return State(True, event == "remember", False, True, state.automatic)
    if event == "stop" or (event == "restart" and not state.saved):
        return State(automatic=state.automatic)
    if event == "restart":
        return replace(state, listening=False)
    if event in ("automatic", "manual"):
        return replace(state, automatic=event == "automatic")
    if event == "pause" and state.granted:
        return replace(state, paused=True, listening=False)
    if ((event == "resume" and state.granted)
            or (event == "restore" and state.saved and not state.paused and state.automatic)):
        return replace(state, paused=False, listening=True)
    return state


class Endpoint:
    last_contact = last_verified = None
    def __init__(self):
        self.stopped = Event()

    def stop(self):
        self.stopped.set()

    def approved(self):
        return not self.stopped.is_set()


class PC:
    chat_bridge = chat_policy = None

    def __init__(self, path):
        # Match Application.__init__ before creating the policy. Temporary
        # directories on Windows may be returned through an 8.3 alias.
        self.data_dir = Path(path).resolve()
        (self.data_dir / "assistant").mkdir()

    def _stop_chat(self):
        if self.chat_bridge:
            self.chat_bridge.stop()
            self.chat_bridge = None

    def dispatch(self, action, **params):
        return chat_bridge.desktop_request(self, "assistant.chat." + action, params)

    def perform(self, event):
        if event in ("restart", "revoke"):
            chat_bridge.close(self, revoke=event == "revoke")
        elif event in ("remember", "temporary"):
            self.dispatch("start", confirmed=True, remember=event == "remember")
        elif event in ("automatic", "manual"):
            self.dispatch("configure", confirmed=True, auto_reconnect=event == "automatic")
        else:
            self.dispatch(event)
        status = self.dispatch("status")
        return State(bool(self.chat_policy.origin), status["remembered"], status["paused"],
                     status["active"], status["auto_reconnect"])


class ConnectionContract(TestCase):
    def test_all_reachable_single_event_transitions(self):
        paths = {State(): ()}
        queue = deque(paths)
        while queue:
            s = queue.popleft()
            for e in EVENTS:
                after = step(s, e)
                if after not in paths:
                    paths[after] = paths[s] + (e,)
                    queue.append(after)
        self.assertEqual(len(paths), 12)
        with patch.object(chat_bridge, "_grant", return_value=({}, bytes(range(32)))), \
                patch.object(chat_bridge.ChatBridge, "open",
                             side_effect=lambda *args: (Endpoint(), {"active": True})):
            for before, path in paths.items():
                for e in EVENTS:
                    with self.subTest(path=path, event=e), TemporaryDirectory() as d:
                        pc = PC(Path(d))
                        for setup in path:
                            pc.perform(setup)
                        actual = pc.perform(e)
                        self.assertEqual(actual, step(before, e))
                        if actual.listening:
                            self.assertTrue(actual.granted and not actual.paused)
                        if not actual.granted:
                            self.assertFalse(actual.saved or actual.paused)
