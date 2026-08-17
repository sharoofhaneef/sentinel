"""Presence: whether the user can see the window, and what that changes.

The tray itself needs a Windows desktop and a message pump, so it is not what
these tests cover. What they cover is the decision the tray hangs off: a
proactive message must raise a native notification when — and only when — the
user cannot see it land. Getting that wrong is silent in both directions, so
each condition is asserted on its own.

`backend.tray` is deliberately not imported here. presence stays importable and
inert without it, which is what lets the test suite and the headless demo server
run at all.
"""

import pytest

from backend import heartbeat, presence


@pytest.fixture(autouse=True)
def clean_presence():
    """Reset the module globals; they outlive a test otherwise."""
    presence.set_window_away(False)
    presence.register_notifier(None)
    yield
    presence.set_window_away(False)
    presence.register_notifier(None)


class _Notifier:
    """Stands in for the tray. Records what it was asked to show."""

    def __init__(self, error: Exception | None = None):
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def __call__(self, title: str, text: str) -> None:
        self.calls.append((title, text))
        if self.error is not None:
            raise self.error


class TestNotifyIfAway:
    def test_silent_while_the_window_is_on_screen(self, conf):
        notifier = _Notifier()
        presence.register_notifier(notifier)
        assert presence.notify_if_away("Sentinel", "tea is ready") is False
        assert notifier.calls == []

    def test_notifies_once_the_window_is_away(self, conf):
        notifier = _Notifier()
        presence.register_notifier(notifier)
        presence.set_window_away(True)
        assert presence.notify_if_away("Sentinel", "tea is ready") is True
        assert notifier.calls == [("Sentinel", "tea is ready")]

    def test_headless_is_inert(self, conf):
        """No tray registered — away or not, nothing is delivered and nothing raises."""
        presence.set_window_away(True)
        assert presence.notify_if_away("Sentinel", "tea is ready") is False

    def test_config_can_turn_notifications_off(self, conf):
        notifier = _Notifier()
        presence.register_notifier(notifier)
        presence.set_window_away(True)
        conf["tray"]["notifications"] = False
        assert presence.notify_if_away("Sentinel", "tea is ready") is False
        assert notifier.calls == []

    def test_a_failing_notifier_never_escapes(self, conf):
        """A broken toast must not take down the heartbeat tick that raised it."""
        notifier = _Notifier(error=RuntimeError("no shell"))
        presence.register_notifier(notifier)
        presence.set_window_away(True)
        assert presence.notify_if_away("Sentinel", "tea is ready") is False

    def test_registering_none_clears(self, conf):
        presence.register_notifier(_Notifier())
        presence.register_notifier(None)
        presence.set_window_away(True)
        assert presence.notify_if_away("Sentinel", "tea is ready") is False


class TestSummarize:
    def test_short_text_is_untouched(self):
        assert presence.summarize("tea is ready") == "tea is ready"

    def test_newlines_collapse_to_one_line(self):
        assert presence.summarize("tea\n\nis   ready") == "tea is ready"

    def test_long_text_is_cut_on_a_word_boundary(self):
        text = "word " * 100
        out = presence.summarize(text)
        assert len(out) <= presence.NOTIFY_MAX_CHARS + 1  # +1 for the ellipsis
        assert out.endswith("word…")

    def test_a_single_unbroken_run_is_cut_hard(self):
        out = presence.summarize("x" * 500, limit=10)
        assert out == "x" * 10 + "…"


class TestBroadcastNotifies:
    """The heartbeat's side of the seam.

    A connected socket is not proof anyone is watching: hiding the window to the
    tray leaves the socket open. These pin that broadcast asks presence, not the
    client set.
    """

    @pytest.fixture(autouse=True)
    def clean_outbox(self):
        heartbeat._clients.clear()
        heartbeat._outbox.clear()
        yield
        heartbeat._clients.clear()
        heartbeat._outbox.clear()

    @pytest.mark.asyncio
    async def test_hidden_window_with_a_live_socket_still_notifies(self, conf):
        notifier = _Notifier()
        presence.register_notifier(notifier)
        presence.set_window_away(True)
        await heartbeat.broadcast({"type": "message", "kind": "reminder", "text": "stand up"})
        assert notifier.calls == [(conf["agent_name"], "stand up")]

    @pytest.mark.asyncio
    async def test_visible_window_gets_no_notification(self, conf):
        notifier = _Notifier()
        presence.register_notifier(notifier)
        await heartbeat.broadcast({"type": "message", "kind": "reminder", "text": "stand up"})
        assert notifier.calls == []

    @pytest.mark.asyncio
    async def test_the_message_still_reaches_the_chat(self, conf):
        """The notification is a nudge, not the delivery — the outbox still fills."""
        presence.register_notifier(_Notifier())
        presence.set_window_away(True)
        payload = {"type": "message", "kind": "reminder", "text": "stand up"}
        await heartbeat.broadcast(payload)
        assert heartbeat._outbox == [payload]


class TestSingleInstanceGuard:
    """`/api/present` — the endpoint a second launch calls instead of starting.

    The interesting failure is not the logic, which is one line, but the wiring:
    `StaticFiles` is mounted at `/` as a catch-all, so a router included after it
    404s and the guard would silently never fire. Hence one test over real HTTP.
    """

    @pytest.fixture(autouse=True)
    def clean_activator(self):
        presence.register_activator(None)
        yield
        presence.register_activator(None)

    def test_present_raises_the_window_and_says_so(self):
        calls = []
        presence.register_activator(lambda: calls.append(1))
        assert presence.present() == {"raised": True}
        assert len(calls) == 1

    def test_present_reports_false_when_headless(self):
        """No activator is the demo server and the test suite: nothing to raise, so
        the caller must start its own window rather than exit into nothing."""
        assert presence.present() == {"raised": False}

    def test_present_reports_false_when_raising_fails(self):
        def broken():
            raise RuntimeError("no window handle")

        presence.register_activator(broken)
        assert presence.present() == {"raised": False}

    def test_the_route_is_mounted_ahead_of_the_static_catch_all(self):
        from fastapi.testclient import TestClient

        from backend import server

        presence.register_activator(lambda: None)
        # Not used as a context manager on purpose: that would run the lifespan, and
        # the schema it creates would land in the user's real sentinel.db. Routing is
        # resolved without it.
        resp = TestClient(server.app).post("/api/present")
        assert resp.status_code == 200
        assert resp.json() == {"raised": True}
