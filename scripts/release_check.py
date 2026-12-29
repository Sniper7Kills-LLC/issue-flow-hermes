#!/usr/bin/env python3
"""Say whether the version of a commit can be promoted into `main` (contract sections 12.146 and 12.148).

It reads the version in the top `plugin.yaml` of the commit and the tags of the remote. Without a tag for the version,
it also reads `main` of the remote. It writes nothing.
It exits with 1 when the version is taken: its tag is on another commit, or another commit on `main` has it and no tag.
It exits with 2 without an answer, and with 0 in each other case.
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


def remote_refs(remote, *args):
    """{ref: commit} of what `git ls-remote` lists for these words."""
    listed = git("ls-remote", *args)
    if listed.returncode != 0:
        # The text of git is left out: it can hold the address of the remote with a password.
        raise ProjectsError(scrub(f"the remote {remote} gives no answer"))
    return {ref: commit for commit, _, ref in (line.partition("\t") for line in listed.stdout.splitlines())}


def tagged_commit(remote, tag):
    """The commit of this tag on the remote, or None without the tag."""
    refs = remote_refs(remote, "--tags", "--", remote)
    ref = f"refs/tags/{tag}"
    # An annotated tag has two lines. The one with `^{}` names the commit, and the other one the tag object.
    return refs.get(ref + "^{}", refs.get(ref))


def untagged_main(remote, commit, version):
    """The commit of `main` on the remote when it is another commit with this version, or None.

    Without a tag for the version, such a `main` was promoted and never got its tag (contract 12.148).
    """
    # The pattern also matches the end of a longer name, so take the exact ref only.
    main_commit = remote_refs(remote, "--", remote, "refs/heads/main").get("refs/heads/main")
    if not main_commit or main_commit == commit:
        return None
    if git("cat-file", "-e", f"{main_commit}^{{commit}}").returncode != 0:
        raise ProjectsError(scrub(f"the commit {main_commit[:7]} of main is not here; run git fetch {remote} main"))
    shown = git("show", f"{main_commit}:plugin.yaml")
    same = shown.returncode == 0 and plugin_version(shown.stdout) == version
    return main_commit if same else None


def main(argv=None):
    parser = Parser(prog="release_check.py", description=__doc__.splitlines()[0])
    parser.add_argument("--commit", default="HEAD", help="default HEAD")
    parser.add_argument("--remote", default="origin", help="default origin")
    try:
        args = parser.parse_args(argv)
        commit, version = read_version(args.commit)
        tagged = tagged_commit(args.remote, f"v{version}")
        untagged = None if tagged else untagged_main(args.remote, commit, version)
    except ProjectsError as error:
        print(f"release_check.py: {error}", file=sys.stderr)
        return 2
    if untagged:
        print(f'release_check.py: main ({untagged[:7]}) has v{version} and no tag; tag that commit, '
              'then raise "version" in plugin.yaml', file=sys.stderr)
        return 1
    if tagged and tagged != commit:
        print(f'release_check.py: v{version} is the tag of {tagged[:7]} already; raise "version" in plugin.yaml',
              file=sys.stderr)
        return 1
    print(f"v{version} is the tag of this commit." if tagged else f"v{version} has no tag yet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
