"""Tests for skills/project-planner/scripts/render-spec.py.

Port of the upstream script test (scripts/test-render-spec.py), as unittest. The renderer
is copied into a docs/specs/ directory and run as a script, the way the planner skill runs
it, against a throwaway spec package. No test uses a network.

The properties: the render is a multi-page site (spec.html index plus one html/ page per
feature and per `pages:` entry, full content in place), relative markdown links rewrite so
they resolve from every generated page, diagrams and mockups stay self-contained as a
folder, the review-comments round trip embeds and tolerates malformed blocks, stale html/
pages are deleted, a successful run stamps `html_generated`, and a second render of an
unchanged package gives the same files.
"""

import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RENDERER = (Path(__file__).resolve().parent.parent / "skills" / "project-planner"
            / "scripts" / "render-spec.py")

SPEC_MD = """---
name: Widget Tracker
slug: widget-tracker
status: draft
created: 2026-08-16
html_generated: null
branch_model: trunk
features:
  - id: intake
    file: features/01-intake.md
pages:
  - id: plan
    file: pages/plan.md
---

# Widget Tracker

## Overview

The tracker records every widget the shop receives. Details in
[the intake feature](features/01-intake.md) and [the plan](pages/plan.md).

## Architecture & stack

```mermaid
flowchart LR
  ui[Web UI] --> api[API] --> db[(Postgres)]
```

The API owns all database access.

## Assumptions

- The shop has one location.
"""

FEATURE_MD = """---
id: intake
feature: Widget Intake
epic: Epic 1
status: planned
issues: []
mockups: [mockups/01-intake.html]
---

## Purpose

An operator registers an arriving widget in under a minute. See
[the index](../spec.md) and [the form mockup](mockups/01-intake.html).

## User flows

```mermaid
flowchart TD
  start[Scan widget] --> form[Intake form] --> save{Valid?}
  save -- yes --> done[Stored]
  save -- no --> form
```

1. The operator scans the widget barcode.
2. The form pre-fills the serial number.

## Behaviour rules

| Field | Rule |
| --- | --- |
| serial | unique, required |
| state | `pending | running | stored` |

- top rule
  - nested two-space rule
    - nested four-space child
- second top rule

A [strange link](x"onmouseover="alert1) survives escaping.
"""

PAGE_MD = """---
id: plan
title: Implementation plan
---

## Ordering

Intake ships first — see [the intake feature](../features/01-intake.md).
"""

MOCKUP_HTML = "<h1>Intake form mockup</h1>"

REVIEW_MD = """# Review comments

<!-- exported header -->

## [index] overview
status: open
date: 2026-08-16
Say which shop.

## [feature-intake] intake-purpose
status: resolved
date: 2026-08-16
Answered.

## Malformed heading block
must survive as an index comment
"""

STAMP = re.compile(r"^html_generated: \d{4}-\d{2}-\d{2}$", re.M)


def make_spec_dir(with_mermaid_asset):
    root = Path(tempfile.mkdtemp(prefix="render-spec-test-"))
    spec = root / "docs" / "specs"
    for sub in ("features", "pages", "mockups"):
        (spec / sub).mkdir(parents=True)
    (spec / "spec.md").write_text(SPEC_MD)
    (spec / "features" / "01-intake.md").write_text(FEATURE_MD)
    (spec / "pages" / "plan.md").write_text(PAGE_MD)
    (spec / "mockups" / "01-intake.html").write_text(MOCKUP_HTML)
    if with_mermaid_asset:
        (spec / "assets").mkdir()
        (spec / "assets" / "mermaid.min.js").write_text(
            "window.mermaid={initialize:function(){}};/*VENDORED-SENTINEL*/")
    shutil.copy(RENDERER, spec / "render-spec.py")
    return root, spec


def render(spec):
    return subprocess.run([sys.executable, str(spec / "render-spec.py")],
                          capture_output=True, text=True)


def read(path):
    return path.read_text() if path.exists() else ""


class RenderSpecWithMermaidAsset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root, cls.spec = make_spec_dir(with_mermaid_asset=True)
        (cls.spec / "review-comments.md").write_text(REVIEW_MD)
        (cls.spec / "html").mkdir()
        (cls.spec / "html" / "feature-old.html").write_text("stale")
        cls.result = render(cls.spec)
        cls.index = read(cls.spec / "spec.html")
        cls.feature = read(cls.spec / "html" / "feature-intake.html")
        cls.page = read(cls.spec / "html" / "page-plan.html")
        cls.body = cls.feature.split("</aside>")[-1]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root)

    def test_exits_zero_and_writes_the_pages(self):
        self.assertEqual(self.result.returncode, 0, self.result.stderr)
        self.assertNotEqual(self.index, "")
        self.assertNotEqual(self.feature, "")
        self.assertNotEqual(self.page, "")

    def test_stale_html_page_removed(self):
        self.assertFalse((self.spec / "html" / "feature-old.html").exists())
        self.assertIn("stale", self.result.stderr)

    def test_content_rendered_in_place(self):
        self.assertIn("records every widget the shop receives", self.index)
        self.assertIn("registers an arriving widget in under a minute", self.feature)
        self.assertIn("Implementation plan", self.page)
        self.assertIn("Intake ships first", self.page)

    def test_markdown_links_rewrite_to_generated_pages(self):
        self.assertIn('href="html/feature-intake.html"', self.index)
        self.assertNotIn('href="features/01-intake.md"', self.index)
        self.assertIn('href="html/page-plan.html"', self.index)
        self.assertIn('href="feature-intake.html"', self.page)
        self.assertIn('href="../spec.html"', self.feature)

    def test_mockup_link_rebased_from_html_dir(self):
        self.assertIn('href="../mockups/01-intake.html"', self.feature)

    def test_sidebar_and_pager(self):
        self.assertIn('class="sub" href="#overview"', self.index)
        self.assertIn('href="../spec.html"', self.page)
        self.assertIn('href="feature-intake.html"', self.page)
        self.assertIn('href="page-plan.html"', self.feature)

    def test_lists_tables_and_escaping(self):
        body = self.body
        self.assertIn("pre-fills the serial number", body)
        self.assertIn("<th>Field</th>", body)
        self.assertIn("<td>serial</td>", body)
        self.assertIn("<td><code>pending | running | stored</code></td>", body)
        self.assertIn("<li>top rule\n<ul>", body)
        self.assertNotIn("<ul>\n<ul>", body)
        self.assertNotIn("<ul><ul>", body)
        # outer list plus exactly two nested levels; an empty intermediate list makes it 4
        self.assertEqual(body.count("<ul>"), 3)
        self.assertNotIn('onmouseover="alert1', body)
        self.assertIn("onmouseover", body)

    def test_mermaid_referenced_relatively_not_inlined(self):
        self.assertEqual(self.index.count('<pre class="mermaid">'), 1)
        self.assertEqual(self.feature.count('<pre class="mermaid">'), 1)
        self.assertIn('<script src="assets/mermaid.min.js">', self.index)
        self.assertIn('<script src="../assets/mermaid.min.js">', self.feature)
        self.assertNotIn("VENDORED-SENTINEL", self.index)
        self.assertIn("mermaid.initialize", self.index)
        self.assertIn("mermaid.initialize", self.feature)

    def test_mockup_embedded_both_ways(self):
        self.assertIn('iframe src="../mockups/01-intake.html"', self.feature)
        self.assertIn('target="_blank">Open ../mockups/01-intake.html', self.feature)

    def test_callouts_and_no_external_requests(self):
        self.assertIn('class="callout-h"', self.index)
        for page in (self.index, self.feature):
            self.assertNotIn('src="http', page)
            self.assertNotIn("<link ", page)

    def test_review_layer_and_comments(self):
        self.assertIn('id="rv-embedded"', self.index)
        self.assertIn('data-rvkey="widget-tracker"', self.index)
        self.assertIn('"section": "overview"', self.index)
        self.assertIn('"section": "overview"', self.feature)
        self.assertIn("must survive as an index comment", self.index)
        self.assertIn('"page": "index"', self.index)
        self.assertIn('"status": "resolved"', self.index)

    def test_html_generated_stamped(self):
        self.assertIsNotNone(STAMP.search(read(self.spec / "spec.md")))

    def test_second_render_is_stable(self):
        before = {p.relative_to(self.spec): p.read_bytes()
                  for p in sorted((self.spec / "html").glob("*.html"))}
        before_index = (self.spec / "spec.html").read_bytes()
        again = render(self.spec)
        self.assertEqual(again.returncode, 0, again.stderr)
        after = {p.relative_to(self.spec): p.read_bytes()
                 for p in sorted((self.spec / "html").glob("*.html"))}
        self.assertEqual(before, after)
        self.assertEqual(before_index, (self.spec / "spec.html").read_bytes())


class RenderSpecWithoutMermaidAsset(unittest.TestCase):
    def test_diagrams_degrade_to_readable_source(self):
        root, spec = make_spec_dir(with_mermaid_asset=False)
        try:
            result = render(spec)
            self.assertEqual(result.returncode, 0, result.stderr)
            index = read(spec / "spec.html")
            feature = read(spec / "html" / "feature-intake.html")
            self.assertIn('<pre class="mermaid">', index)
            self.assertIn("classList.add('raw')", index)
            self.assertIn("classList.add('raw')", feature)
            self.assertIn("not vendored", result.stdout)
        finally:
            shutil.rmtree(root)


class RenderSpecFrontMatter(unittest.TestCase):
    def test_missing_html_generated_key_is_inserted(self):
        root, spec = make_spec_dir(with_mermaid_asset=False)
        try:
            spec_md = spec / "spec.md"
            spec_md.write_text(spec_md.read_text().replace("html_generated: null\n", ""))
            result = render(spec)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIsNotNone(STAMP.search(read(spec_md)))
            self.assertIn("was missing", result.stderr)
        finally:
            shutil.rmtree(root)

    def test_missing_spec_md_fails_with_a_message(self):
        root = Path(tempfile.mkdtemp(prefix="render-spec-test-"))
        try:
            shutil.copy(RENDERER, root / "render-spec.py")
            result = subprocess.run([sys.executable, str(root / "render-spec.py")],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn("no spec.md", result.stderr)
        finally:
            shutil.rmtree(root)


if __name__ == "__main__":
    unittest.main()
