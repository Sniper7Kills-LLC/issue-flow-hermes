#!/usr/bin/env python3
"""Say whether the version of a commit can be promoted into `main` (contract section 12.146).

It reads the version in the top `plugin.yaml` of the commit and the tags of the remote. It writes nothing.
It exits with 0 when the version has no tag on another commit, with 1 when it has one, and with 2 without an answer.
"""

import argparse
import os
import sys

from projects import ProjectsError, git_bin, plugin_version, run, scrub


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ProjectsError(message)


def git(*args):
    """The finished git call. It never asks for a password, because nobody may be there to answer."""
    return run([git_bin(), *args], env=dict(os.environ, GIT_TERMINAL_PROMPT="0"), check=False)


def read_version(name):
    """(the full commit of `name`, the version in its `plugin.yaml`)."""
    found = git("rev-parse", "--verify", "--quiet", "--end-of-options", f"{name}^{{commit}}")
    if found.returncode != 0:
        raise ProjectsError(f"the commit {name} cannot be read")
    commit = found.stdout.strip()
    shown = git("show", f"{commit}:plugin.yaml")
    if shown.returncode != 0:
        raise ProjectsError(f"plugin.yaml of {name} cannot be read")
    version = plugin_version(shown.stdout)
    if not version:
        raise ProjectsError(f'plugin.yaml of {name} has no line version: "<number>.<number>.<number>"')
    return commit, version


def tagged_commit(remote, tag):
    """The commit of this tag on the remote, or None without the tag."""
    listed = git("ls-remote", "--tags", "--", remote)
    if listed.returncode != 0:
        # The text of git is left out: it can hold the address of the remote with a password.
        raise ProjectsError(scrub(f"the remote {remote} gives no answer"))
    refs = {ref: commit for commit, _, ref in (line.partition("\t") for line in listed.stdout.splitlines())}
    ref = f"refs/tags/{tag}"
    # An annotated tag has two lines. The one with `^{}` names the commit, and the other one the tag object.
    return refs.get(ref + "^{}", refs.get(ref))


def main(argv=None):
    parser = Parser(prog="release_check.py", description=__doc__.splitlines()[0])
    parser.add_argument("--commit", default="HEAD", help="default HEAD")
    parser.add_argument("--remote", default="origin", help="default origin")
    try:
        args = parser.parse_args(argv)
        commit, version = read_version(args.commit)
        tagged = tagged_commit(args.remote, f"v{version}")
    except ProjectsError as error:
        print(f"release_check.py: {error}", file=sys.stderr)
        return 2
    if tagged and tagged != commit:
        print(f'release_check.py: v{version} is the tag of {tagged[:7]} already; raise "version" in plugin.yaml',
              file=sys.stderr)
        return 1
    print(f"v{version} is the tag of this commit." if tagged else f"v{version} has no tag yet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
