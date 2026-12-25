"""Tests for models.json and scripts/models_check.py (contract 12.39).

Each run uses a copy of the script beside an invented models.json, an invented model catalog and a
temporary HERMES_HOME. No test reads the catalog of this machine and none asks a network.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "models_check.py"
KEYS = ["modelLight", "modelStandard", "modelStrong", "secondCheck", "designWorker", "architect2", "challenger"]
PROJECT_KEYS = KEYS[:5]
OFFERED = ["anthropic/claude-opus-5.6", "anthropic/claude-sonnet-5.6", "anthropic/claude-haiku-5.5",
           "openai/gpt-6.3-astra", "openai/gpt-6.2-astra", "openai/gpt-6.2-astra-pro", "openai/gpt-6.2-sol"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="models-check-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "scripts").mkdir()
        shutil.copy2(SCRIPT, self.tmp / "scripts" / "models_check.py")
        self.home = self.tmp / "hermes-home"
        self.home.mkdir()
        self.defaults({"modelStrong": "claude-opus-5-6"})
        self.catalog = self.write_catalog(self.tmp / "catalog.json", OFFERED)

    def defaults(self, names):
        data = {"version": 1, "defaults": {k: {"model": v, "provider": "p"} for k, v in names.items()}}
        (self.tmp / "models.json").write_text(json.dumps(data))

    def write_catalog(self, path, ids):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"providers": {"openrouter": {"models": [{"id": i} for i in ids]}}}))
        return path

    def project(self, settings, name="widgets"):
        folder = self.tmp / name
        folder.mkdir()
        (folder / ".issue-flow.hermes.json").write_text(json.dumps(settings))
        return folder

    def check(self, *args, home=None, catalog=True):
        argv = [sys.executable, str(self.tmp / "scripts" / "models_check.py"), *map(str, args)]
        if catalog:
            argv += ["--catalog", str(self.catalog)]
        env = dict(os.environ, HERMES_HOME=str(home or self.home))
        return subprocess.run(argv, capture_output=True, text=True, env=env, cwd=str(self.tmp))

    def state(self, model):
        self.defaults({"modelStrong": model})
        return self.check().stdout


class Lines(Base):
    def test_prints_one_line_for_a_current_a_behind_and_an_unknown_model(self):
        self.defaults({"modelStrong": "claude-opus-5-6", "architect2": "my-model"})
        r = self.check("--project", self.project({"modelStandard": "claude-sonnet-5-5"}))
        self.assertEqual(r.stdout, "defaults modelStrong claude-opus-5-6: current\n"
                                   "defaults architect2 my-model: not in the catalog\n"
                                   "widgets modelStandard claude-sonnet-5-5: behind, claude-sonnet-5-6 is offered\n")
        self.assertEqual((r.returncode, r.stderr), (1, ""))

    def test_prints_the_defaults_in_the_order_of_the_seven_keys(self):
        self.defaults({k: "claude-opus-5-6" for k in reversed(KEYS)})
        self.assertEqual(self.check().stdout,
                         "".join("defaults %s claude-opus-5-6: current\n" % k for k in KEYS))

    def test_reads_the_five_project_keys_with_a_name_or_an_object(self):
        folder = self.project({"modelLight": "claude-haiku-5-5", "modelStandard": "claude-sonnet-5-6",
                               "modelStrong": "claude-opus-5-6",
                               "secondCheck": {"model": "gpt-6.3-astra", "provider": "openai-codex"},
                               "designWorker": {"model": "gpt-6.2-astra", "provider": "openai-codex"},
                               "architect2": "claude-opus-5-5", "challenger": "claude-opus-5-5",
                               "pluginVersion": "0.1.0"})
        r = self.check("--project", folder)
        self.assertEqual(r.stdout.splitlines()[1:], [
            "widgets modelLight claude-haiku-5-5: current",
            "widgets modelStandard claude-sonnet-5-6: current",
            "widgets modelStrong claude-opus-5-6: current",
            "widgets secondCheck gpt-6.3-astra: current",
            "widgets designWorker gpt-6.2-astra: behind, gpt-6.3-astra is offered"])

    def test_names_the_project_after_its_directory_when_the_path_is_relative(self):
        self.project({"modelStrong": "claude-opus-5-6"}, name="gadgets")
        r = self.check("--project", "gadgets/.")
        self.assertEqual(r.stdout.splitlines()[1], "gadgets modelStrong claude-opus-5-6: current")


class Names(Base):
    def test_a_dot_in_the_catalog_and_a_dash_in_a_setting_are_the_same_model(self):
        self.assertEqual(self.state("claude-opus-5-6"), "defaults modelStrong claude-opus-5-6: current\n")
        self.assertEqual(self.state("claude-opus-5.6"), "defaults modelStrong claude-opus-5.6: current\n")
        self.assertEqual(self.state("anthropic/claude-opus-5.6"),
                         "defaults modelStrong anthropic/claude-opus-5.6: current\n")

    def test_version_5_10_is_newer_than_version_5_6(self):
        self.write_catalog(self.catalog, ["anthropic/claude-opus-5.10", "anthropic/claude-opus-5.6"])
        self.assertEqual(self.state("claude-opus-5-6"),
                         "defaults modelStrong claude-opus-5-6: behind, claude-opus-5-10 is offered\n")
        self.assertEqual(self.state("claude-opus-5-10"), "defaults modelStrong claude-opus-5-10: current\n")

    def test_a_pro_model_is_not_newer_than_the_model_without_the_ending(self):
        # No `gpt-6.3-astra`: a check that puts `-pro` into the same family reports "behind".
        self.write_catalog(self.catalog, ["openai/gpt-6.2-astra", "openai/gpt-6.3-astra-pro",
                                          "openai/gpt-6.9-astra-mini"])
        self.assertEqual(self.state("gpt-6.2-astra"), "defaults modelStrong gpt-6.2-astra: current\n")

    def test_writes_the_newer_name_in_the_form_of_the_setting(self):
        for old, new in [("claude-opus-5", "claude-opus-5-6"), ("claude-opus-5.5", "claude-opus-5.6"),
                         ("anthropic/claude-opus-5.5", "anthropic/claude-opus-5.6"),
                         ("gpt-6-astra", "gpt-6.3-astra")]:
            self.assertEqual(self.state(old),
                             "defaults modelStrong %s: behind, %s is offered\n" % (old, new))

    def test_a_version_above_each_offered_one_is_not_in_the_catalog(self):
        self.assertEqual(self.state("claude-opus-5-9"),
                         "defaults modelStrong claude-opus-5-9: not in the catalog\n")

    def test_a_date_at_the_end_of_a_name_is_not_a_version_number(self):
        self.assertEqual(self.state("claude-opus-5-5-20251101"),
                         "defaults modelStrong claude-opus-5-5-20251101: not in the catalog\n")

    def test_a_name_without_a_version_number_is_a_family_of_its_own(self):
        self.assertEqual(self.state("claude-opus"), "defaults modelStrong claude-opus: not in the catalog\n")

    def test_an_unknown_model_does_not_change_the_exit_code(self):
        self.defaults({"modelStrong": "my-model"})
        self.assertEqual(self.check().returncode, 0)

    def test_nothing_behind_gives_exit_code_0(self):
        self.assertEqual(self.check().returncode, 0)


class Catalog(Base):
    def test_reads_the_catalog_of_the_hermes_root_from_a_profile_home(self):
        self.write_catalog(self.home / "cache" / "model_catalog.json", OFFERED)
        for home in (self.home, self.home / "profiles" / "if-pm"):
            r = self.check(home=home, catalog=False)
            self.assertEqual((r.returncode, r.stdout), (0, "defaults modelStrong claude-opus-5-6: current\n"), home)

    def assert_unreadable(self, path, reason):
        r = self.check("--catalog", path, catalog=False)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertEqual(r.stderr, "models_check.py: cannot read the model catalog %s: %s\n" % (path, reason))

    def test_a_missing_catalog_gives_exit_code_2(self):
        self.assert_unreadable(self.tmp / "none.json", "No such file or directory")

    def test_a_catalog_that_is_not_json_gives_exit_code_2(self):
        bad = self.tmp / "bad.json"
        bad.write_text("x")
        self.assert_unreadable(bad, "Expecting value: line 1 column 1 (char 0)")

    def test_a_catalog_without_a_model_gives_exit_code_2(self):
        for i, text in enumerate(('[]', '{"providers": []}', '{"providers": {"a": {"models": [{}]}}}')):
            bad = self.tmp / ("shape%d.json" % i)
            bad.write_text(text)
            self.assert_unreadable(bad, "no list of models")

    def test_missing_project_settings_give_exit_code_2(self):
        r = self.check("--project", self.tmp / "nowhere")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertEqual(r.stderr, "models_check.py: cannot read the project settings %s: No such file or directory\n"
                         % (self.tmp / "nowhere" / ".issue-flow.hermes.json"))

    def test_a_missing_models_file_gives_exit_code_2(self):
        (self.tmp / "models.json").unlink()
        r = self.check()
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertEqual(r.stderr, "models_check.py: cannot read %s: No such file or directory\n"
                         % (self.tmp / "models.json"))


class Json(Base):
    def test_holds_the_same_facts_as_the_lines(self):
        self.defaults({"modelStrong": "claude-opus-5-6", "architect2": "my-model"})
        r = self.check("--json", "--project", self.project({"modelStandard": "claude-sonnet-5-5"}))
        self.assertEqual(json.loads(r.stdout), {"models": [
            {"owner": "defaults", "key": "modelStrong", "model": "claude-opus-5-6", "state": "current",
             "offered": None},
            {"owner": "defaults", "key": "architect2", "model": "my-model", "state": "not in the catalog",
             "offered": None},
            {"owner": "widgets", "key": "modelStandard", "model": "claude-sonnet-5-5", "state": "behind",
             "offered": "claude-sonnet-5-6"}]})
        self.assertEqual(r.returncode, 1)

    def test_writes_nothing(self):
        folder = self.project({"modelStandard": "claude-sonnet-5-5"})

        def snapshot():
            return {str(p): (p.stat().st_mtime_ns, None if p.is_dir() else p.read_bytes())
                    for p in [self.tmp, *self.tmp.rglob("*")]}
        before = snapshot()
        self.check("--project", folder)
        self.check("--json", "--project", folder)
        self.assertEqual(snapshot(), before)


class RealModelsFile(unittest.TestCase):
    def test_holds_a_model_and_a_provider_for_each_of_the_seven_keys(self):
        data = json.loads((ROOT / "models.json").read_text())
        self.assertEqual(sorted(data), ["checkedAt", "defaults", "source", "version"])
        self.assertEqual(data["version"], 1)
        self.assertRegex(data["checkedAt"], r"^\d{4}-\d{2}-\d{2}$")
        for name in ("model_catalog.json", "hermes_cli/codex_models.py", "hermes_cli/models_catalog_static.py"):
            self.assertIn(name, data["source"])
        self.assertEqual(list(data["defaults"]), KEYS)
        for key, value in data["defaults"].items():
            self.assertEqual(sorted(value), ["model", "provider"], key)
            self.assertTrue(value["model"] and value["provider"], key)


if __name__ == "__main__":
    unittest.main()
