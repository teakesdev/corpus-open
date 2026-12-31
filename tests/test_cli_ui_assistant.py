"""`matter ui --assistant`: the assistant panel is offered only when asked for. Invented data only.
Run: python3 -m unittest tests.test_cli_ui_assistant
"""
import contextlib
import io
import os
import sys
import unittest
from unittest import mock

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, KIT)

import matter  # noqa: E402
from matterkit import hermes_engine, webui  # noqa: E402


class TestAssistantFlag(unittest.TestCase):
    def ui(self, *extra, why=""):
        argv = ["matter", "ui", KIT, "--operator", "Pat Example", "--no-open", *extra]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(webui, "serve") as serve, \
                mock.patch.object(hermes_engine, "why_not", return_value=why) as asked, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            matter.main()
        serve.assert_called_once()
        return serve.call_args, asked, err.getvalue()

    def test_without_the_flag_there_are_no_engines(self):
        call, asked, err = self.ui()
        self.assertEqual(call, mock.call(KIT, "Pat Example", port=0, open_browser=False))
        asked.assert_not_called()
        self.assertEqual(err, "")

    def test_with_the_flag_hermes_is_offered(self):
        call, _, err = self.ui("--assistant")
        self.assertEqual(call, mock.call(KIT, "Pat Example", port=0, open_browser=False,
                                         engines=hermes_engine.engines))
        self.assertEqual(err, "")

    def test_with_the_flag_and_no_hermes_the_reason_is_said(self):
        _, _, err = self.ui("--assistant", why="Hermes was not found on this computer.")
        self.assertEqual(err, "The assistant is off: Hermes was not found on this computer.\n")


if __name__ == "__main__":
    unittest.main()
