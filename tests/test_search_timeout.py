"""CourtListener's search can take over a minute under load (50-95 s seen 2026-12-08). get_json must
wait long enough, try again once after a timeout or a 502/503/504, and end in a plain sentence, not a
traceback. It must not retry a redirect or a refused key."""
import io
import os
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from matterkit.adapters import courtlistener as cl  # noqa: E402


class _Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class _Opener:
    """Plays back a script: an exception is raised, bytes are answered."""

    def __init__(self, script):
        self.script = list(script)
        self.timeouts = []

    def open(self, req, timeout=None):
        self.timeouts.append(timeout)
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return _Resp(step)


def _http(code):
    return urllib.error.HTTPError("http://127.0.0.1/x", code, "status", {}, io.BytesIO(b""))


class TestSearchTimeout(unittest.TestCase):
    def run_script(self, script, **env):
        op = _Opener(script)
        with mock.patch.object(cl, "opener", lambda: op), mock.patch.object(cl, "_sleep") as sleep, \
                mock.patch.dict(os.environ, env):
            try:
                return cl.get_json("http://127.0.0.1/x", auth_mode="authenticated", token="t"), op, sleep
            except Exception as e:  # handed back so each test can assert on it
                return e, op, sleep

    def test_a_timeout_is_tried_again_and_the_answer_is_used(self):
        out, op, sleep = self.run_script([TimeoutError("The read operation timed out"), b'{"results": []}'])
        self.assertEqual(out, {"results": []})
        self.assertEqual(len(op.timeouts), 2)
        sleep.assert_called_once()

    def test_a_connect_timeout_wrapped_in_urlerror_is_tried_again(self):
        out, op, _ = self.run_script([urllib.error.URLError(TimeoutError("timed out")), b'{"ok": 1}'])
        self.assertEqual(out, {"ok": 1})
        self.assertEqual(len(op.timeouts), 2)

    def test_timeouts_on_every_try_end_in_a_plain_sentence(self):
        out, op, _ = self.run_script([TimeoutError("x")] * cl.ATTEMPTS)
        self.assertIsInstance(out, RuntimeError)
        self.assertNotIsInstance(out, TimeoutError)
        self.assertIn("did not answer", str(out))
        self.assertIn("says nothing about whether", str(out))
        self.assertEqual(len(op.timeouts), cl.ATTEMPTS)

    def test_the_wait_covers_a_slow_search(self):
        _, op, _ = self.run_script([b"{}"])
        self.assertGreaterEqual(op.timeouts[0], 100)

    def test_the_wait_can_be_set(self):
        _, op, _ = self.run_script([b"{}"], MATTER_COURTLISTENER_TIMEOUT="7")
        self.assertEqual(op.timeouts[0], 7.0)
        _, op, _ = self.run_script([b"{}"], MATTER_COURTLISTENER_TIMEOUT="soon")
        self.assertEqual(op.timeouts[0], cl.TIMEOUT_S)

    def test_a_503_is_tried_again(self):
        out, op, _ = self.run_script([_http(503), b'{"ok": 1}'])
        self.assertEqual(out, {"ok": 1})
        self.assertEqual(len(op.timeouts), 2)

    def test_a_refused_key_is_not_tried_again(self):
        out, op, sleep = self.run_script([_http(401), b"{}"])
        self.assertIsInstance(out, RuntimeError)
        self.assertEqual(len(op.timeouts), 1)
        sleep.assert_not_called()

    def test_a_redirect_is_not_tried_again(self):
        out, op, _ = self.run_script([_http(302), b"{}"])
        self.assertIsInstance(out, cl.ConsentError)
        self.assertEqual(len(op.timeouts), 1)

    def test_a_throttle_is_not_tried_again(self):
        out, op, _ = self.run_script([_http(429), b"{}"])
        self.assertIsInstance(out, RuntimeError)
        self.assertEqual(len(op.timeouts), 1)

    def test_an_unreachable_host_ends_in_a_plain_sentence(self):
        out, op, _ = self.run_script([urllib.error.URLError(OSError("nodename nor servname provided"))])
        self.assertIsInstance(out, RuntimeError)
        self.assertIn("could not be reached", str(out))
        self.assertEqual(len(op.timeouts), 1)


if __name__ == "__main__":
    unittest.main()
