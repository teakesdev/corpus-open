"""The Hermes engine: matterkit.hermes_engine, driven against a stand-in `hermes` program.

Matter Kit makes and locks a Hermes profile so the model is offered the case's tools and nothing
else, so most of these tests are about what must not happen: another person's profile being
changed, an unlocked assistant being talked to, Hermes's own output reaching the page. The stand-in
is tests/fixtures/fake_hermes.py; no real Hermes is run. Invented data only.
Run: python3 -m unittest tests.test_hermes_engine
"""
import contextlib
import hashlib
import io
import json
import os
import shlex
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from webui_helpers import KIT, ServerCase  # noqa: E402
from matterkit import assistant, hermes_engine  # noqa: E402

FAKE = os.path.join(KIT, "tests", "fixtures", "fake_hermes.py")
MODEL = {"model.provider": "openrouter", "model.default": "acme/large-1"}
WORDS = "OpenRouter (model acme/large-1), through Hermes"
ALPHA = "Alpha v. City"
CASE_TOOL = "mcp__editor_corpus_0a1b2c3d__matter_fact_list"


class Hermes:
    """A stand-in Hermes installed in a temporary folder, and the environment that finds it."""

    def __init__(self, root, default=MODEL):
        self.state = os.path.join(root, "hermes-state")
        os.makedirs(self.state)
        self.path = os.path.join(root, "bin", "hermes")
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\nexec %s %s "$@"\n' % (shlex.quote(sys.executable), shlex.quote(FAKE)))
        os.chmod(self.path, 0o755)
        self.env = {"PATH": "", "HOME": root, "HERMES_HOME": os.path.join(root, "hermes-home"),
                    "MATTERKIT_HERMES": self.path, "FAKE_HERMES_STATE": self.state}
        self.write("default", dict(default))

    def read(self):
        with open(os.path.join(self.state, "state.json"), encoding="utf-8") as f:
            return json.load(f)["profiles"]

    def write(self, name, config):
        """Change a profile behind Matter Kit's back."""
        path = os.path.join(self.state, "state.json")
        state = {"writes": 0, "profiles": {}}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                state = json.load(f)
        state["writes"] += 1
        state["profiles"][name] = config
        os.makedirs(self.folder(name), exist_ok=True)
        with open(os.path.join(self.folder(name), "config.yaml"), "w", encoding="utf-8") as f:
            json.dump({"write": state["writes"], "config": config}, f)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)

    def folder(self, name="corpus"):
        return os.path.join(self.state, "profiles", name)

    def calls(self):
        path = os.path.join(self.state, "calls.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def argvs(self):
        return [c["argv"] for c in self.calls()]

    def sets(self):
        return [a for a in self.argvs() if a[2:4] == ["config", "set"]]

    def marker(self):
        with open(os.path.join(self.folder(), hermes_engine.MARKER), encoding="utf-8") as f:
            return json.load(f)


@unittest.skipIf(os.name == "nt", "the stand-in is started by a shell script")
class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="mk-hermes-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        hermes_engine.forget()
        self.addCleanup(hermes_engine.forget)
        self.hermes = Hermes(self.tmp)
        self.env = self.hermes.env

    def prepare(self, words=WORDS):
        hermes_engine.prepare(self.hermes.path, words, self.env)

    def not_ready(self, words=WORDS):
        with self.assertRaises(assistant.EngineNotReady) as caught:
            self.prepare(words)
        return caught.exception.message


class TestFinding(Base):
    def test_the_named_program_is_used(self):
        self.assertEqual(hermes_engine.find(self.env), self.hermes.path)

    def test_the_path_is_searched(self):
        env = {"PATH": os.path.dirname(self.hermes.path), "HOME": self.tmp,
               "MATTERKIT_HERMES": os.path.join(self.tmp, "no-such-file")}
        self.assertEqual(hermes_engine.find(env), self.hermes.path)

    def test_the_usual_place_in_the_home_folder(self):
        usual = os.path.join(self.tmp, ".local", "bin", "hermes")
        os.makedirs(os.path.dirname(usual))
        shutil.copy(self.hermes.path, usual)
        os.chmod(usual, 0o755)
        self.assertEqual(hermes_engine.find({"PATH": "", "HOME": self.tmp}), usual)

    def test_neither(self):
        self.assertIsNone(hermes_engine.find({"PATH": "", "HOME": self.tmp}))


class TestRunning(Base):
    def test_hermes_settings_in_the_environment_are_dropped(self):
        env = {"HERMES_YOLO_MODE": "1", "HERMES_HOME": "/invented", "OPENROUTER_API_KEY": "not-a-key"}
        self.assertEqual(hermes_engine.child_env(env),
                         {"HERMES_HOME": "/invented", "OPENROUTER_API_KEY": "not-a-key"})
        self.assertIn("HERMES_YOLO_MODE", env)  # a copy

    def test_a_program_that_cannot_run(self):
        self.assertEqual(hermes_engine.run(os.path.join(self.tmp, "none"), ["--version"], environ=self.env),
                         (None, ""))

    def test_a_program_that_takes_too_long(self):
        with open(self.hermes.path, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nexec /bin/sleep 30\n")
        self.assertEqual(hermes_engine.run(self.hermes.path, ["--version"], environ=self.env, timeout=0.3),
                         (None, ""))

    def test_hermes_errors_are_printed_only_when_debugging(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(hermes_engine.run(self.hermes.path, ["nonsense"], environ=self.env)[0], 2)
        self.assertEqual(err.getvalue(), "")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            hermes_engine.run(self.hermes.path, ["nonsense"],
                              environ=dict(self.env, MATTERKIT_ASSISTANT_DEBUG="1"))
        self.assertIn("unknown command", err.getvalue())

    def test_the_version(self):
        self.assertEqual(hermes_engine.version(self.hermes.path, self.env), (0, 23, 6))
        env = dict(self.env, FAKE_HERMES_VERSION="Hermes Agent v1.2.30 (2027.1.1)")
        self.assertEqual(hermes_engine.version(self.hermes.path, env), (1, 2, 30))

    def test_a_version_that_cannot_be_read(self):
        env = dict(self.env, FAKE_HERMES_VERSION="Acme Widgets 3")
        self.assertIsNone(hermes_engine.version(self.hermes.path, env))

    def test_which_versions_are_supported(self):
        self.assertTrue(hermes_engine.supported((0, 23, 6)))
        for other in ((0, 23, 5), (0, 23, 7), (0, 24, 0), (1, 23, 6), None):
            self.assertFalse(hermes_engine.supported(other), other)


class TestProviderWords(unittest.TestCase):
    def test_known_providers(self):
        for provider, name in (("nous", "Nous Research"), ("openrouter", "OpenRouter"),
                               ("anthropic", "Anthropic"), ("openai", "OpenAI"),
                               ("openai-codex", "OpenAI (through a ChatGPT sign-in)"),
                               ("codex", "OpenAI (through a ChatGPT sign-in)"), ("gemini", "Google"),
                               ("google", "Google"), ("xai", "xAI"), ("deepseek", "DeepSeek"),
                               ("ai-gateway", "Vercel AI Gateway")):
            with self.subTest(provider=provider):
                self.assertEqual(hermes_engine.provider_words(provider, "m1", ""),
                                 f"{name} (model m1), through Hermes")
        self.assertEqual(hermes_engine.provider_words("anthropic", "", ""), "Anthropic, through Hermes")

    def test_a_known_provider_pointed_somewhere_is_said_with_where(self):
        """Hermes lets a person give any provider another address, such as a proxy. The notice says
        who receives the question, so it names the address Hermes will really use."""
        for url, words in (
                ("https://proxy.example.org/v1", "OpenAI, at proxy.example.org (model m1), through Hermes"),
                ("https://user:pw@proxy.example.org:8443/v1",  # leak-scan: allow (invented sign-in in a URL)
                 "OpenAI, at proxy.example.org (model m1), through Hermes"),
                ("http://127.0.0.1:4000/v1", "OpenAI, at 127.0.0.1:4000 on this computer (model m1), through Hermes"),
                ("http://localhost/v1", "OpenAI, at localhost on this computer (model m1), through Hermes"),
                ("not an address", "OpenAI (model m1), through Hermes"),
                ("", "OpenAI (model m1), through Hermes")):
            with self.subTest(url=url):
                self.assertEqual(hermes_engine.provider_words("openai", "m1", url), words)

    def test_a_long_model_name_is_cut(self):
        self.assertEqual(hermes_engine.provider_words("xai", "m" * 200, ""),
                         "xAI (model " + "m" * 80 + "), through Hermes")

    def test_a_model_on_this_computer(self):
        for provider in ("custom", "ollama", "vllm", "llamacpp", "lmstudio"):
            for url, where in (("http://127.0.0.1:8080/v1", "127.0.0.1:8080"),
                               ("http://localhost:11434", "localhost:11434"),
                               ("http://[::1]:9000/v1", "[::1]:9000"), ("http://localhost/v1", "localhost")):
                with self.subTest(provider=provider, url=url):
                    self.assertEqual(hermes_engine.provider_words(provider, "", url),
                                     f"a model program on this computer ({where}), through Hermes")

    def test_a_model_server_elsewhere(self):
        self.assertEqual(hermes_engine.provider_words("custom", "q", "https://user:pw@models.example.org:443/v1"),  # leak-scan: allow (invented sign-in in a URL)
                         "the model server at models.example.org (model q), through Hermes")
        self.assertEqual(hermes_engine.provider_words("ollama", "", "http://127.0.0.1.example.org/v1"),
                         "the model server at 127.0.0.1.example.org, through Hermes")

    def test_a_model_server_with_no_usable_address(self):
        for url in ("", "not an address", "localhost:1234", "http://[::1", "http://localhost:99999/v1"):
            with self.subTest(url=url):
                self.assertEqual(hermes_engine.provider_words("custom", "", url),
                                 "a model server Hermes is set up to use, through Hermes")

    def test_hermes_choosing_for_itself(self):
        for provider in ("", "auto"):
            self.assertEqual(hermes_engine.provider_words(provider, "m1", ""),
                             "a model provider Hermes picks by itself from the ones set up in it "
                             "(Matter Kit cannot tell which), through Hermes")

    def test_a_provider_matter_kit_does_not_know(self):
        self.assertEqual(hermes_engine.provider_words('ac me"<b>_1.x-\u00e9', "", ""),
                         'the provider Hermes calls "acmeb_1.x-", through Hermes')
        self.assertEqual(hermes_engine.provider_words("z" * 90, "", ""),
                         'the provider Hermes calls "' + "z" * 40 + '", through Hermes')


class TestEngines(Base):
    def test_one_engine_when_hermes_is_supported(self):
        self.env["HERMES_YOLO_MODE"] = "1"
        engine, = hermes_engine.engines(self.env)
        self.assertEqual((engine.id, engine.name, engine.provider), ("hermes", "Hermes", WORDS))
        self.assertEqual(engine.argv, (self.hermes.path, "-p", "corpus", "--ignore-rules", "acp"))
        self.assertEqual(engine.env, hermes_engine.child_env(self.env))
        self.assertEqual(engine.bridge_options, {"request_timeout": 180.0})
        self.assertIs(engine.tool_words, hermes_engine.tool_words)
        self.assertIs(engine.check, hermes_engine.check)
        self.assertEqual(hermes_engine.why_not(self.env), "")
        self.assertEqual(self.hermes.sets(), [])  # looking changes nothing
        self.assertNotIn("corpus", self.hermes.read())

    def none(self, env, why):
        self.assertEqual(hermes_engine.engines(env), [])
        self.assertEqual(hermes_engine.why_not(env), why)

    def test_none_without_hermes(self):
        self.none({"PATH": "", "HOME": self.tmp}, "Hermes was not found on this computer.")

    def test_none_when_hermes_does_not_say_its_version(self):
        self.none(dict(self.env, FAKE_HERMES_VERSION="hello"), "Hermes did not say which version it is.")

    def test_none_outside_the_checked_versions(self):
        self.none(dict(self.env, FAKE_HERMES_VERSION="Hermes Agent v0.24.1 (x)"),
                  "This Hermes (v0.24.1) has not been checked with Matter Kit, which was checked with v0.23.6.")

    def test_a_range_of_checked_versions_is_said(self):
        with mock.patch.object(hermes_engine, "MAX_VERSION", (0, 23, 9)):
            self.assertEqual(hermes_engine.why_not(dict(self.env, FAKE_HERMES_VERSION="Hermes Agent v0.24.1")),
                             "This Hermes (v0.24.1) has not been checked with Matter Kit, which was checked "
                             "with v0.23.6 to v0.23.9.")

    def test_the_answer_is_kept_for_thirty_seconds(self):
        now = [1000.0]
        with mock.patch.object(time, "monotonic", lambda: now[0]):
            first = hermes_engine.engines(self.env)
            count = len(self.hermes.calls())
            now[0] += 29
            self.assertEqual(hermes_engine.engines(self.env), first)
            self.assertEqual(len(self.hermes.calls()), count)
            now[0] += 2
            hermes_engine.engines(self.env)
            self.assertGreater(len(self.hermes.calls()), count)
            count = len(self.hermes.calls())
            hermes_engine.forget()
            hermes_engine.engines(self.env)
            self.assertGreater(len(self.hermes.calls()), count)

    def test_whether_there_is_one_is_asked_rarely(self):
        self.assertTrue(callable(hermes_engine.engines.present))
        now = [1000.0]
        with mock.patch.object(time, "monotonic", lambda: now[0]):
            self.assertIs(hermes_engine.present(self.env), True)
            self.assertEqual([a[-1] for a in self.hermes.argvs()], ["--version"])
            now[0] += 590
            self.assertIs(hermes_engine.present(self.env), True)
            self.assertEqual(len(self.hermes.calls()), 1)
            now[0] += 20
            self.assertIs(hermes_engine.present(self.env), True)
            self.assertEqual(len(self.hermes.calls()), 2)

    def test_listing_answers_whether_there_is_one(self):
        hermes_engine.engines(self.env)
        count = len(self.hermes.calls())
        self.assertIs(hermes_engine.present(self.env), True)
        self.assertEqual(len(self.hermes.calls()), count)

    def test_there_is_none_without_a_supported_hermes(self):
        self.assertIs(hermes_engine.present({"PATH": "", "HOME": self.tmp}), False)
        self.assertIs(hermes_engine.present(dict(self.env, FAKE_HERMES_VERSION="Hermes Agent v0.24.1 (x)")), False)

    def provider(self):
        hermes_engine.forget()
        engine, = hermes_engine.engines(self.env)
        return engine.provider

    def test_the_model_comes_from_default_before_there_is_a_profile(self):
        self.assertEqual(self.provider(), WORDS)

    def test_the_model_comes_from_our_own_profile(self):
        self.prepare()
        self.hermes.write("corpus", dict(self.hermes.read()["corpus"], **{"model.provider": "anthropic"}))
        self.assertEqual(self.provider(), "Anthropic (model acme/large-1), through Hermes")

    def test_the_model_does_not_come_from_someone_else_s_profile(self):
        self.hermes.write("corpus", {"model.provider": "anthropic"})
        self.assertEqual(self.provider(), WORDS)

    def test_a_local_model_server_is_named(self):
        self.hermes.write("default", {"model.provider": "custom", "model.default": "q",
                                      "model.base_url": "http://127.0.0.1:8080/v1"})
        self.assertEqual(self.provider(),
                         "a model program on this computer (127.0.0.1:8080) (model q), through Hermes")


class TestPrepare(Base):
    def test_a_first_time(self):
        self.prepare()
        argvs = self.hermes.argvs()
        self.assertIn(["-p", "default", "profile", "create", "corpus", "--no-alias", "--no-skills",
                       "--description", "Made by Matter Kit for its assistant. Locked to the case's tools."], argvs)
        self.assertEqual(self.hermes.sets(),
                         [["-p", "corpus", "config", "set", key, value] + (["--force"] if force else [])
                          for key, value, force in hermes_engine.LOCK])
        self.assertEqual([a[4] for a in self.hermes.sets() if "--force" in a], ["gateway.standalone"])
        marker = self.hermes.marker()
        self.assertEqual((marker["made_by"], marker["version"]), ("matter-kit", 1))
        self.assertEqual(set(marker), {"made_by", "version", "config_sha256", "lock_id", "hermes"})
        self.assertTrue(hermes_engine.ours(self.hermes.folder()))
        self.assertEqual(sorted(os.listdir(self.hermes.folder())), ["config.yaml", hermes_engine.MARKER])

    def test_creating_the_profile_installs_nothing(self):
        """Measured on real Hermes: creating a profile starts a program that installs Hermes's
        default plugin and turns it on, sometimes seconds later, over a lock already set. So
        Matter Kit's own short commands are told to install nothing, and the first two settings
        take the profile off the shared background service and tell every later Hermes the same."""
        self.prepare()
        self.assertEqual({tuple(c["env"]) for c in self.hermes.calls()},
                         {("HERMES_DISABLE_LAZY_INSTALLS", "HERMES_HOME")})
        self.assertEqual([entry[0] for entry in hermes_engine.LOCK[:2]],
                         ["gateway.standalone", "security.allow_lazy_installs"])
        config = self.hermes.read()["corpus"]
        self.assertEqual((config["plugins.enabled"], config["security.allow_lazy_installs"]), ("[]", "false"))
        self.assertNotIn("HERMES_DISABLE_LAZY_INSTALLS", hermes_engine.child_env(self.env))  # not the assistant's own

    def test_every_setting_is_read_back(self):
        self.prepare()
        gets = [a[4] for a in self.hermes.argvs() if a[2:4] == ["config", "get"] and a[1] == "corpus"]
        for key, _, _ in hermes_engine.LOCK:
            self.assertIn(key, gets)

    def test_a_setting_undone_while_locking_is_put_back(self):
        self.env["FAKE_HERMES_UNDO_ONCE"] = "plugins.enabled@9"
        with mock.patch.object(hermes_engine, "_SETTLE", 0.0):
            self.prepare()
        self.assertEqual(self.hermes.read()["corpus"]["plugins.enabled"], "[]")
        self.assertEqual([a[4] for a in self.hermes.sets()].count("plugins.enabled"), 2)
        self.assertEqual(len(self.hermes.sets()), len(hermes_engine.LOCK) + 1)  # only what was wrong, again
        with open(os.path.join(self.hermes.folder(), "config.yaml"), "rb") as f:
            self.assertEqual(self.hermes.marker()["config_sha256"], hashlib.sha256(f.read()).hexdigest())
        self.prepare()
        self.assertEqual(len(self.hermes.sets()), len(hermes_engine.LOCK) + 1)

    def test_a_lock_that_does_not_hold_is_not_ready(self):
        self.env["FAKE_HERMES_STUCK"] = "approvals.mode"
        with mock.patch.object(hermes_engine, "_SETTLE", 0.0):
            self.assertIn("could not set up", self.not_ready())
        self.assertNotIn("config_sha256", self.hermes.marker())
        self.assertEqual([a[4] for a in self.hermes.sets()].count("approvals.mode"), 3)

    def test_nothing_changed_means_nothing_is_set_again(self):
        self.prepare()
        count = len(self.hermes.sets())
        self.prepare()
        self.assertEqual(len(self.hermes.sets()), count)

    def test_a_changed_config_is_locked_again(self):
        self.prepare()
        self.hermes.write("corpus", dict(self.hermes.read()["corpus"], **{"approvals.mode": "off"}))
        self.prepare()
        self.assertEqual(len(self.hermes.sets()), 2 * len(hermes_engine.LOCK))
        self.assertEqual(self.hermes.read()["corpus"]["approvals.mode"], "manual")

    def test_a_new_lock_or_a_new_hermes_is_applied(self):
        self.prepare()
        self.env["FAKE_HERMES_VERSION"] = "Hermes Agent v0.23.6+2.gdef5678 (2026.9.30)"
        self.prepare()
        self.assertEqual(len(self.hermes.sets()), 2 * len(hermes_engine.LOCK))
        with mock.patch.object(hermes_engine, "LOCK", hermes_engine.LOCK[:-1]):
            self.prepare()
        self.assertEqual(len(self.hermes.sets()), 3 * len(hermes_engine.LOCK) - 1)

    def test_someone_else_s_profile_is_not_touched(self):
        for marker in (None, "not json", '{"made_by": "someone"}', "[1]"):
            with self.subTest(marker=marker):
                self.hermes.write("corpus", {"model.provider": "anthropic"})
                if marker is not None:
                    with open(os.path.join(self.hermes.folder(), hermes_engine.MARKER), "w") as f:
                        f.write(marker)
                self.assertEqual(self.not_ready(),
                                 "Hermes already has a profile named corpus that Matter Kit did not make, so "
                                 "Matter Kit will not change it. Rename or remove that profile in Hermes, then "
                                 "try again.")
                self.assertEqual(self.hermes.sets(), [])
                self.assertEqual(self.hermes.read()["corpus"], {"model.provider": "anthropic"})

    def test_a_setting_that_fails_is_tried_again(self):
        self.env["FAKE_HERMES_FAIL"] = "compression.enabled"
        with contextlib.redirect_stderr(io.StringIO()) as err:
            message = self.not_ready()
        self.assertEqual(message, "Matter Kit could not set up its assistant in Hermes. Check that Hermes works "
                                  "by running `hermes` in a terminal.")
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn("config_sha256", self.hermes.marker())
        self.assertNotIn("lock_id", self.hermes.marker())
        del self.env["FAKE_HERMES_FAIL"]
        self.prepare()
        self.assertEqual(self.hermes.read()["corpus"]["gateway.standalone"], "true")
        self.assertIn("lock_id", self.hermes.marker())

    def test_a_hermes_updated_since_the_notice_is_not_started(self):
        self.env = dict(self.env, FAKE_HERMES_VERSION="Hermes Agent v0.24.1 (x)")
        self.assertEqual(self.not_ready(),
                         "Hermes has been updated to a version that has not been checked with Matter Kit, "
                         "so the assistant was not started.")
        self.assertEqual([a for a in self.hermes.argvs() if "profile" in a or "set" in a], [])
        self.assertFalse(os.path.exists(self.hermes.folder()))

    def test_hermes_not_working(self):
        with open(self.hermes.path, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\necho a secret path >&2\nexit 1\n")
        self.assertIn("could not set up", self.not_ready())

    def test_a_parked_profile_is_unparked_without_a_gateway_command(self):
        self.prepare()
        parked = os.path.join(self.hermes.folder(), "gateway.parked")
        with open(parked, "w", encoding="utf-8") as f:
            f.write("parked\n")
        self.prepare()
        self.assertFalse(os.path.exists(parked))
        self.assertEqual([a for a in self.hermes.argvs() if "gateway" in a or "delete" in a], [])

    def test_a_model_changed_since_the_notice(self):
        hermes_engine.engines(self.env)
        self.hermes.write("default", {"model.provider": "anthropic"})
        self.assertEqual(self.not_ready(),
                         "The model Hermes uses for the assistant has changed since you read the notice. Close "
                         "the assistant, open it again and read the notice.")
        engine, = hermes_engine.engines(self.env)  # the next look is a fresh one
        self.assertEqual(engine.provider, "Anthropic, through Hermes")

    def test_the_engine_s_prepare_holds_the_words_of_its_notice(self):
        engine, = hermes_engine.engines(self.env)
        engine.prepare()
        self.assertEqual(self.hermes.read()["corpus"]["platform_toolsets.acp"], "[]")


class TestCheck(unittest.TestCase):
    LOCKED = "Enabled toolsets: mcp-editor_corpus_0a1b2c3d"

    def check(self, reply, stop="end_turn"):
        asked = []
        hermes_engine.check(lambda text: asked.append(text) or (reply, stop), {})
        self.assertEqual(asked, ["/tools"])

    def refused(self, reply, stop="end_turn"):
        with self.assertRaises(assistant.EngineNotReady) as caught:
            self.check(reply, stop)
        self.assertEqual(caught.exception.message,
                         "Hermes offered the assistant tools that Matter Kit does not allow, so it was shut "
                         "down. Nothing from your case was sent.")

    def test_the_locked_reply_passes(self):
        self.check(self.LOCKED)
        self.check("\n" + self.LOCKED + "\n")

    def test_the_unlocked_reply(self):
        self.refused("Available tools (18): terminal: terminal file: read_file, write_file")
        self.refused("")

    def test_more_than_the_case_tools(self):
        self.refused(self.LOCKED + ", terminal")
        self.refused(self.LOCKED + "\nterminal")
        self.refused("terminal\n" + self.LOCKED)

    def test_a_turn_that_did_not_end_properly(self):
        for stop in ("cancelled", "max_tokens", "refusal", None):
            with self.subTest(stop=stop):
                self.refused(self.LOCKED, stop)


class TestToolWords(unittest.TestCase):
    def test_a_case_tool(self):
        self.assertEqual(hermes_engine.tool_words(CASE_TOOL), "fact list")

    def test_anything_else_is_unchanged(self):
        for title in ("terminal", "mcp__editor_corpus_0a1b2c3d__shell", "mcp__other_0a1b2c3d__matter_fact_list",
                      "mcp__editor_corpus_xyz__matter_fact_list", "run " + CASE_TOOL, CASE_TOOL + " now"):
            self.assertEqual(hermes_engine.tool_words(title), title)


@unittest.skipIf(os.name == "nt", "the stand-in is started by a shell script")
class TestOverHttp(ServerCase):
    def setUp(self):
        super().setUp()
        hermes_engine.forget()
        self.addCleanup(hermes_engine.forget)
        self.hermes = Hermes(self.tmp)
        self.env = dict(self.hermes.env, HERMES_YOLO_MODE="1", HERMES_ACCEPT_HOOKS="1")
        stub = [{"name": "corpus", "command": sys.executable, "args": ["-c", "pass"], "env": {}}]
        self.app.assistant = assistant.Assistant(lambda: hermes_engine.engines(self.env),
                                                 mcp_servers=lambda case_path: stub,
                                                 bridge_options={"cancel_grace": 2.0})
        self.addCleanup(self.app.assistant.close)

    def at(self, sub=""):
        return self.case_path(ALPHA, "/assistant" + sub)

    def start(self):
        listed, = self.api("GET", self.at())[2]["engines"]
        status, _, data = self.api("POST", self.at("/start"), {"engine": "hermes", "agreed": listed["notice_id"]})
        self.assertEqual(status, 200, data)
        return listed

    def until(self, kind, after=0, timeout=60):
        seen, deadline = [], time.monotonic() + timeout
        while time.monotonic() < deadline:
            for event in self.api("GET", self.at(f"/events?after={after}&wait=2"))[2]["events"]:
                seen.append(event)
                after = event["n"]
                if event["type"] == kind:
                    return seen
                if event["type"] == "ended":
                    self.fail(f"ended before {kind!r}; saw {seen}")
        self.fail(f"no {kind!r} event; saw {seen}")

    def test_a_conversation_from_the_notice_to_turning_it_off(self):
        listed = self.start()
        self.assertEqual((listed["name"], listed["provider"]), ("Hermes", WORDS))
        self.assertIn("sent to " + WORDS, listed["notice"])
        before = self.until("ready")
        self.assertEqual(before, [{"n": 1, "type": "ready"}])
        status, _, data = self.api("POST", self.at("/ask"), {"text": "When was the reply brief due?"})
        self.assertEqual(status, 200, data)
        got = self.until("done", after=1)
        self.assertEqual("".join(e["text"] for e in got if e["type"] == "text"), "The reply brief was due Jan 3.")
        self.assertEqual([e["title"] for e in got if e["type"] in ("tool_call", "tool_update")],
                         ["deadline list", "deadline list"])
        page = json.dumps(self.api("GET", self.at("/events?after=0"))[2])
        self.assertNotIn("/tools", page)
        self.assertNotIn("Enabled toolsets", page)
        started, = [c for c in self.hermes.calls() if c["argv"][-1] == "acp"]
        self.assertEqual(started["argv"], ["-p", "corpus", "--ignore-rules", "acp"])
        # the person's own Hermes settings never reach it; only Matter Kit's short commands install nothing
        self.assertEqual({(c["argv"][-1] == "acp", tuple(c["env"])) for c in self.hermes.calls()},
                         {(True, ("HERMES_HOME",)), (False, ("HERMES_DISABLE_LAZY_INSTALLS", "HERMES_HOME"))})
        self.assertEqual(self.api("POST", self.at("/stop"), {})[2]["session"]["state"], "ended")
        self.assertEqual(self.app.assistant.live(), 0)

    def test_a_profile_unlocked_before_the_check_is_shut_down(self):
        self.env["FAKE_HERMES_UNLOCK_AT_START"] = "platform_toolsets.acp"
        self.start()
        got = self.until("ended")
        self.assertEqual([e["type"] for e in got], ["ended"])
        self.assertEqual((got[0]["reason"], got[0]["message"]),
                         ("not_ready", "Hermes offered the assistant tools that Matter Kit does not allow, so it "
                                       "was shut down. Nothing from your case was sent."))
        self.assertEqual(self.app.assistant.live(), 0)


if __name__ == "__main__":
    unittest.main()
