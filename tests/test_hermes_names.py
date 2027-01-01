"""Tests of contract 12.198: the names of Hermes that issue-flow uses.

`HermesNames` needs no Hermes. It finds each name in the code and compares it with tests/fixtures/hermes_names.json and
with the table of the contract. `RealHermesNames` looks at each name in the REAL Hermes. It starts no gateway.

To judge a new Hermes before a machine takes it, give its checkout. HERMES_PYTHON names a Python that has its packages:

    HERMES_SOURCE=<checkout> [HERMES_PYTHON=<python>] python3 -m unittest tests.test_hermes_names
"""

import ast
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from tests.test_projects import hermes_for_a_new_home
except ImportError:      # `unittest discover -s tests` imports the modules by their bare names
    from test_projects import hermes_for_a_new_home

ROOT = Path(__file__).resolve().parent.parent
TABLE = ROOT / "tests" / "fixtures" / "hermes_names.json"
LOOK = ROOT / "tests" / "fixtures" / "hermes_names.py"
CONTRACT = ROOT / "docs" / "phase2-contract.md"
FOLDERS = ("plugins", "scripts", "hooks", "skills")
OTHER = {"fastapi"}         # a package that is no part of Python and no part of Hermes
OBJECTS = {"ctx", "event", "source", "gateway", "adapter", "client"}      # our plugins call an object of Hermes so
NOT_A_TEXT = "(a name that is not a text)"
MISSING = ("{place} uses {name}, and tests/fixtures/hermes_names.json does not have it. Add one line there and one row to "
           "the table of contract 12.198.")


def rows():
    return json.loads(TABLE.read_text(encoding="utf-8"))


def code_files(root):
    """{the name of a part: its Python files}. A part is a plugin, or a folder."""
    parts = {"issue-flow": [root / "__init__.py"]}
    for folder in FOLDERS:
        for path in sorted((root / folder).rglob("*.py")):
            inside = path.relative_to(root).parts
            parts.setdefault(inside[1] if folder == "plugins" else folder, []).append(path)
    return parts


class Names(ast.NodeVisitor):
    """Each name of Hermes in one file, as (line, name). An attribute of an object starts with a dot.

    Each attribute of an object in `objects` counts, and of another object each private one.
    """

    def __init__(self, own, objects):
        self.own, self.objects, self.found, self.modules = own, objects, [], {}

    def is_hermes(self, module):
        return module.split(".")[0] not in sys.stdlib_module_names | OTHER | self.own

    def visit_Import(self, node):
        for alias in node.names:
            if self.is_hermes(alias.name):
                self.found.append((node.lineno, alias.name))
                # `import a.b` gives the name `a`, and the code then reads `a.b.c`.
                name = alias.asname or alias.name.split(".")[0]
                self.modules[name] = alias.name if alias.asname else name

    def visit_ImportFrom(self, node):
        if node.level == 0 and self.is_hermes(node.module):
            for alias in node.names:
                self.found.append((node.lineno, f"{node.module}.{alias.name}"))
                self.modules[alias.asname or alias.name] = f"{node.module}.{alias.name}"

    def visit_Call(self, node):
        called = ast.unparse(node.func).split(".")[-1]
        if called in ("import_module", "__import__"):
            name = node.args[0].value if node.args and isinstance(node.args[0], ast.Constant) else NOT_A_TEXT
            if self.is_hermes(name):
                self.found.append((node.lineno, name))
        if called in ("getattr", "hasattr", "setattr") and isinstance(node.args[1], ast.Constant):
            self.attribute(node.lineno, node.args[0], node.args[1].value)
        self.generic_visit(node)

    def visit_Attribute(self, node):
        read = ast.unparse(node).split(".")
        if read[0] in self.modules and all(part.isidentifier() for part in read):
            self.found.append((node.lineno, ".".join([self.modules[read[0]], *read[1:]])))
        elif read[0] not in ("self", "cls"):
            self.attribute(node.lineno, node.value, node.attr)
        self.generic_visit(node)

    def attribute(self, line, holder, name):
        private = name.startswith("_") and not name.startswith("__")
        if private or (isinstance(holder, ast.Name) and holder.id in self.objects):
            self.found.append((line, "." + name))


def names_of(path, own, objects):
    """The names of Hermes in a file. The names have to be found in two walks: an attribute can come before its import."""
    tree, seen = ast.parse(path.read_text(encoding="utf-8")), Names(own, objects)
    seen.visit(tree)
    seen.found.clear()
    seen.visit(tree)
    return sorted(set(seen.found))


def missing(root, table):
    """One sentence for each name in the code below `root` that the table does not have."""
    parts = code_files(root)
    told = []
    for part, paths in parts.items():
        own = {path.stem for path in paths} - {"__init__"}      # a part imports its own files by their bare names
        known = [row["name"] for row in table if part in row["used"]]
        for path in paths:
            for line, name in names_of(path, own, set() if part in FOLDERS else OBJECTS):
                if not (any(one.endswith(name) for one in known) if name.startswith(".") else name in known):
                    told.append(MISSING.format(place=f"{path.relative_to(root)}:{line}", name=name))
    return told


class HermesNames(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hermes-names-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_each_name_in_the_code_is_in_the_table(self):
        self.assertEqual(missing(ROOT, rows()), [])

    def test_each_line_of_the_table_is_used_where_it_says(self):
        parts = code_files(ROOT)
        for row in rows():
            for part in row["used"]:
                with self.subTest(name=row["name"], part=part):
                    code = "\n".join(path.read_text(encoding="utf-8") for path in parts[part])
                    self.assertTrue(re.search(rf"\b{row['name'].split('.')[-1]}\b", code), "the code does not use it")
        names = [row["name"] for row in rows()]
        self.assertEqual(names, sorted(set(names)))

    def test_a_new_name_is_found(self):
        plugin = self.tmp / "plugins" / "issue-flow-channels" / "__init__.py"
        for code, name in (("from tools.approval import _ask\n", "tools.approval._ask"),
                           ("import hermes_state\n", "hermes_state"),
                           ("def register(ctx):\n    from hermes_cli import plugins as p\n", "hermes_cli.plugins"),
                           ("import importlib\nimportlib.import_module('agent.secret_scope')\n", "agent.secret_scope"),
                           ("import importlib\nimportlib.import_module(name)\n", NOT_A_TEXT),
                           ("def hook(gateway):\n    gateway._evict_cached_agent()\n", "._evict_cached_agent"),
                           ("def hook(gateway):\n    getattr(gateway, '_agents')\n", "._agents"),
                           ("def hook(event):\n    return event.channel_prompt\n", ".channel_prompt"),
                           ("def register(ctx):\n    getattr(ctx, 'register_command', None)\n", ".register_command")):
            with self.subTest(code=code):
                for path in (ROOT / "__init__.py", ROOT / "plugins" / "issue-flow-channels" / "__init__.py"):
                    place = self.tmp / path.relative_to(ROOT)
                    place.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, place)
                text = plugin.read_text(encoding="utf-8")
                plugin.write_text(text + "\n\n" + code, encoding="utf-8")
                line = len(text.splitlines()) + 2 + len(code.splitlines())
                self.assertEqual(missing(self.tmp, rows()), [
                    f"plugins/issue-flow-channels/__init__.py:{line} uses {name}, and tests/fixtures/hermes_names.json "
                    "does not have it. Add one line there and one row to the table of contract 12.198."])

    def test_a_new_name_of_a_known_module_is_found(self):
        plugin = self.tmp / "plugins" / "issue-flow-projects" / "__init__.py"
        plugin.parent.mkdir(parents=True)
        shutil.copy2(ROOT / "__init__.py", self.tmp / "__init__.py")
        plugin.write_text("def routes():\n    from gateway import run\n    return run._gateway_runner_ref(), run._profiles\n",
                          encoding="utf-8")
        self.assertEqual(missing(self.tmp, rows()), [
            "plugins/issue-flow-projects/__init__.py:3 uses gateway.run._profiles, and tests/fixtures/hermes_names.json does "
            "not have it. Add one line there and one row to the table of contract 12.198."])

    def test_a_name_of_another_plugin_does_not_count(self):
        (self.tmp / "plugins" / "issue-flow-oversight").mkdir(parents=True)
        shutil.copy2(ROOT / "__init__.py", self.tmp / "__init__.py")
        (self.tmp / "plugins" / "issue-flow-oversight" / "__init__.py").write_text("import gateway.run\n", encoding="utf-8")
        self.assertEqual(missing(self.tmp, rows()), [
            "plugins/issue-flow-oversight/__init__.py:1 uses gateway.run, and tests/fixtures/hermes_names.json does not have "
            "it. Add one line there and one row to the table of contract 12.198."])

    def test_the_contract_has_one_full_row_for_each_name(self):
        section = CONTRACT.read_text(encoding="utf-8").split("\n### 12.198 ")[1].split("\n### ")[0]
        told = [[cell.strip() for cell in line.strip("|").split("|")]
                for line in section.splitlines() if re.match(r"\| `[\w.]+` \|", line)]
        self.assertEqual([cells[0].strip("`") for cells in told], [row["name"] for row in rows()])
        for cells, row in zip(told, rows()):
            with self.subTest(name=row["name"]):
                self.assertEqual((len(cells), all(cells)), (5, True))
                self.assertEqual(cells[1], ", ".join(row["used"]))
                # A public name needs no replacement.
                self.assertEqual(cells[3] == "is public", row["public"])


@unittest.skipUnless(shutil.which("hermes") or os.environ.get("HERMES_SOURCE"), "the real `hermes` CLI is not on PATH")
class RealHermesNames(unittest.TestCase):
    """Each run has a new home. Python writes no bytecode, so the checkout of Hermes stays as it is."""

    @classmethod
    def setUpClass(cls):
        cls.python = os.environ.get("HERMES_PYTHON") or str(Path(hermes_for_a_new_home()).parent / "python")
        cls.source = os.environ.get("HERMES_SOURCE")
        if not cls.source:
            asked = subprocess.run([shutil.which("hermes"), "--print-runtime-command"], capture_output=True, text=True)
            cls.source = re.search(r"sys\.path\.insert\(0, '([^']+)'\)", asked.stdout)[1]
        cls.source = Path(cls.source).resolve()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hermes-names-real-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)

    def look(self, source, *names):
        """{name: None, or why it does not fit} from the Hermes in the folder `source`."""
        home = Path(tempfile.mkdtemp(prefix="home-", dir=self.tmp)) / ".hermes"
        home.mkdir()
        # DISCORD_ and GATEWAY_ have the persons who may use the bot.
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("HERMES_", "_HERMES_", "PYTHON", "XDG_", "DISCORD_", "GATEWAY_"))}
        env.update(HOME=str(home.parent), HERMES_HOME=str(home), HERMES_DISABLE_LAZY_INSTALLS="1")
        done = subprocess.run([self.python, "-B", LOOK, source, TABLE, home, *names], capture_output=True, text=True,
                              env=env, cwd=home, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout.splitlines()[-1])

    def without(self, file):
        """(a folder with links to the files of Hermes, the place in it of the one file that has no link)."""
        place = Path(tempfile.mkdtemp(prefix="hermes-", dir=self.tmp))
        folder, copy = self.source, place
        for part in file.relative_to(self.source).parts:
            for path in folder.iterdir():
                if path.name != part:
                    (copy / path.name).symlink_to(path)
            folder, copy = folder / part, copy / part
            if folder.is_dir():
                copy.mkdir()
        return place, copy

    def with_more(self, file, more):
        """A folder as in `without`. The one file has more lines at its end."""
        place, copy = self.without(self.source / file)
        copy.write_text(f"{(self.source / file).read_text(encoding='utf-8')}\n\n{more}", encoding="utf-8")
        return place

    def renamed(self, name, file):
        """A folder as in `without`. The one file has another name for `name`. `file` defines a member of a class."""
        parts, last = name.split("."), name.split(".")[-1]
        count = max(n for n in range(1, len(parts) + 1) if self.source.joinpath(*parts[:n]).with_suffix(".py").is_file())
        file = Path(file or self.source.joinpath(*parts[:count]).with_suffix(".py"))
        define = re.compile(rf"(?m)^(\s*(?:async def |def |class |self\.)?){last}(?=\(|:| =)")
        place, copy = self.without(file)
        if count == len(parts):
            copy.with_name(f"{last}_renamed.py").symlink_to(file)
        else:
            text, changes = define.subn(rf"\g<1>{last}_renamed", file.read_text(encoding="utf-8"))
            self.assertGreater(changes, 0, name)
            copy.write_text(text, encoding="utf-8")
        return place

    def test_each_name_is_as_we_use_it(self):
        found = self.look(self.source)
        self.assertEqual(list(found), [row["name"] for row in rows()])
        # The failure names each name that does not fit, and why.
        wrong = [f"{name}: {reason}" for name, reason in found.items() if reason is not None]
        self.assertEqual(wrong, [], "\n".join(wrong))

    def test_a_renamed_name_is_found(self):
        files = self.look(self.source, "--where")

        def why(row):
            return self.look(self.renamed(row["name"], files[row["name"]]), row["name"])[row["name"]]

        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            found = dict(zip([row["name"] for row in rows()], pool.map(why, rows())))
        self.assertEqual([name for name, reason in found.items() if reason is None], [])
        wanted = {
            "gateway.platforms.event.MessageEvent.get_command": "MessageEvent has no get_command",
            "gateway.platforms.event.MessageEvent.raw_message": "MessageEvent has no field raw_message",
            "gateway.platforms.event.MessageEvent.source": "MessageEvent has no field source",
            "gateway.run": "this source has no gateway.run",
            "gateway.run.GatewayRunner._authorize_source_prepared": "GatewayRunner has no _authorize_source_prepared",
            "gateway.run.GatewayRunner.adapters": "GatewayRunner does not set adapters",
            "gateway.run._gateway_runner_ref": "gateway.run has no _gateway_runner_ref",
            "gateway.session.SessionSource.chat_id": "SessionSource has no field chat_id",
            "hermes_cli.gateway_runtime.attachable": "hermes_cli.gateway_runtime has no attachable",
            "hermes_cli.plugins.PluginContext.register_idle_task": "PluginContext has no register_idle_task"}
        self.assertEqual({name: found[name] for name in wanted}, wanted)

    def test_other_arguments_and_another_answer_are_found(self):
        runtime, name = "hermes_cli/gateway_runtime.py", "hermes_cli.gateway_runtime.attachable"
        for more, reason in (("def attachable(result, endpoint):\n    return False\n",
                              "it does not take the arguments: missing a required argument: 'endpoint'"),
                             ("def attachable(result):\n    return 'no'\n", "the answer is 'no'"),
                             ("def attachable(result):\n    return False\n", "the answer is False")):
            with self.subTest(reason=reason):
                self.assertEqual(self.look(self.with_more(runtime, more), name), {name: reason})

    def test_a_call_of_the_gateway_with_a_method_only_is_looked_at(self):
        name = "hermes_cli.gateway_client.GatewayClient.rpc"
        for more, reason in (
                ("_rpc = GatewayClient.rpc\n\n\nasync def rpc(self, method, session_id, **params):\n"
                 "    return await _rpc(self, method, session_id=session_id, **params)\n\n\nGatewayClient.rpc = rpc\n",
                 "it does not take the arguments: missing a required argument: 'session_id'"),
                ("_rpc = GatewayClient.rpc\n\n\nasync def rpc(self, method, **params):\n"
                 "    return [await _rpc(self, method, **params)] if not params else await _rpc(self, method, **params)\n\n\n"
                 "GatewayClient.rpc = rpc\n",
                 "the answer is [{'method': 'plugin.issue-flow-projects.routes', 'params': {}}]")):
            with self.subTest(reason=reason):
                self.assertEqual(self.look(self.with_more("hermes_cli/gateway_client.py", more), name), {name: reason})

    def test_another_answer_to_the_reload_of_the_plugins_is_found(self):
        name = "gateway.control_socket.reload_gateway_plugins"
        for answer, reason in (("{'done': True}", "the answer has no 'reloaded'"),
                               ("{'reloaded': 1}", "'reloaded' of the answer is 1"),
                               ("True", "the answer has no 'reloaded'")):
            more = ("_reload = reload_gateway_plugins\n\n\ndef reload_gateway_plugins(home, *, profile_home=None):\n"
                    f"    return _reload(home, profile_home=profile_home) and {answer}\n")
            with self.subTest(answer=answer):
                self.assertEqual(self.look(self.with_more("gateway/control_socket.py", more), name), {name: reason})

    def test_another_answer_to_the_check_of_a_person_is_found(self):
        name = "gateway.run.GatewayRunner._authorize_source_prepared"
        for answer, reason in (("allowed and 'allowed'", "the answer is 'allowed'"), ("int(allowed) or False", "the answer is 1"),
                               ("False", "the answer is False"), ("True", "the answer is True")):
            more = ("_authorize = GatewayAuthorizationMixin._authorize_source_prepared\n\n\n"
                    "async def _authorize_source_prepared(self, source):\n"
                    f"    allowed = await _authorize(self, source)\n    return {answer}\n\n\n"
                    "GatewayAuthorizationMixin._authorize_source_prepared = _authorize_source_prepared\n")
            with self.subTest(answer=answer):
                self.assertEqual(self.look(self.with_more("gateway/authz_mixin.py", more), name), {name: reason})

    def test_the_table_says_which_names_are_public(self):
        """The list of the public names is a page of Hermes. A name that became public can replace its guard here."""
        page = self.source / "apps" / "docs" / "content" / "en" / "developer-guide" / "plugins" / "public-api.md"
        listed = re.findall(r"(?m)^\| `([\w.]+)` \| (?:`(\w+)`|whole module) \|", page.read_text(encoding="utf-8"))
        self.assertGreater(len(listed), 100)

        def public(name):
            parts = name.split(".")
            return not any(part.startswith("_") for part in parts) and any(
                (module == ".".join(parts[:count])) and (not one or parts[count:count + 1] == [one])
                for module, one in listed for count in range(1, len(parts) + 1))

        self.assertEqual({row["name"]: public(row["name"]) for row in rows()}, {row["name"]: row["public"] for row in rows()})


if __name__ == "__main__":
    unittest.main()
