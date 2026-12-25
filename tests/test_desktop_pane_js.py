"""Runs the behaviour tests for the Case pane in Hermes Desktop (desktop/plugin.js) under Node.

tests/desktop_js/run.mjs loads the real plugin.js with stand-ins for its three imports and checks
that the pane can be closed with its own × button in every state, that closing it keeps the
plugin's tools, chip and commands, and that the title-bar button, the ⌘K command, the shortcut and
the status-bar chip bring it back. Node built-ins only, no packages.

Skipped, with the reason, when Node 18 or newer isn't on PATH. Run alone: node tests/desktop_js/run.mjs
"""
import os
import re
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.path.join(HERE, "desktop_js", "run.mjs")
MIN_NODE = 18  # node:test


class TestCasePaneUnderNode(unittest.TestCase):
    def test_case_pane_behaviour(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not on PATH; the Case pane behaviour tests need Node %d or newer" % MIN_NODE)
        version = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
        m = re.match(r"v(\d+)\.", version)
        if not m or int(m.group(1)) < MIN_NODE:
            self.skipTest("node %r is older than %d; the behaviour tests use node:test" % (version, MIN_NODE))
        done = subprocess.run([node, HARNESS], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, "node %s exited %d\n--- stdout ---\n%s\n--- stderr ---\n%s"
                         % (version, done.returncode, done.stdout, done.stderr))


if __name__ == "__main__":
    unittest.main()
