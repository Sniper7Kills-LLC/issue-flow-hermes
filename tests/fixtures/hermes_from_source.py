"""Run one command of the REAL Hermes from its source folder (contract 12.196).

Arguments: the source folder, then the arguments of `hermes`. The `hermes` of a Python environment runs a copy of
the code without its release tags. Such a copy does not know its version in a new home, and it then accepts each
`requires_hermes`. The source folder has the tags."""
import runpy
import sys

sys.path.insert(0, sys.argv.pop(1))
import hermes_bootstrap  # noqa: E402,F401

sys.argv[0] = "hermes"
runpy.run_module("hermes_cli.main", run_name="__main__", alter_sys=True)
