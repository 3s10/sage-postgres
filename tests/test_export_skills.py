"""R7-C4: skill export from instruction records.

All pure — the rendering functions take plain strings and return strings, so no
database is involved. `collect()` is the only DB-touching function and is
covered by the integration path documented in the plan doc.

The tests that matter here are the YAML-safety ones. Topic titles and record
text are model-authored: a title containing a colon or a quote produces a skill
file Hermes silently fails to parse, and a silently-unloaded skill is worse
than no skill because nothing reports it.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from export_skills import (  # noqa: E402
    MAX_DESCRIPTION,
    MIN_INSTRUCTIONS,
    _slug,
    _triggers,
    _yaml_quote,
    render_skill,
)


class TestSlug:
    def test_lowercases_and_hyphenates(self):
        assert _slug("GRC Pipeline") == "grc-pipeline"

    def test_collapses_runs_of_symbols(self):
        assert _slug("SDR // HA  bridge!!") == "sdr-ha-bridge"

    def test_trims_leading_and_trailing_hyphens(self):
        assert _slug("  ...OpenScan trays...  ") == "openscan-trays"

    def test_symbolic_title_falls_back(self):
        # Never return an empty filename stem.
        assert _slug("???") == "skill"
        assert _slug("") == "skill"

    def test_output_is_always_filesystem_safe(self):
        import re
        for title in ("a/b", "C:\\path", "..", "x\ny", "тест"):
            assert re.fullmatch(r"[a-z0-9-]+", _slug(title)), title


class TestTriggers:
    def test_includes_full_title_first(self):
        assert _triggers("GRC pipeline")[0] == "grc pipeline"

    def test_includes_long_words(self):
        assert "pipeline" in _triggers("GRC pipeline")

    def test_drops_short_words(self):
        # Two-letter fragments fire on unrelated turns and burn context.
        assert "of" not in _triggers("Bill of materials")

    def test_deduplicates_and_is_order_stable(self):
        out = _triggers("memory memory")
        assert out == ["memory memory", "memory"]


class TestYamlQuote:
    def test_quotes_plainly(self):
        assert _yaml_quote("hello") == '"hello"'

    def test_escapes_embedded_quotes(self):
        assert _yaml_quote('say "hi"') == '"say \\"hi\\""'

    def test_escapes_backslashes_before_quotes(self):
        # Order matters: escaping quotes first would double-escape the
        # backslashes introduced by that step.
        assert _yaml_quote('a\\b') == '"a\\\\b"'

    def test_collapses_newlines(self):
        # A raw newline inside a scalar terminates it and corrupts the file.
        assert "\n" not in _yaml_quote("line one\nline two")


class TestRenderSkill:
    INSTRUCTIONS = [
        "Always run schema/verify_schema.sql before deploying.",
        "Never use psql against SAGE; use the sage-memory CLI.",
        "Keep .env gitignored.",
    ]

    def test_has_frontmatter_delimiters(self):
        out = render_skill("GRC pipeline", "Control mapping.", self.INSTRUCTIONS)
        assert out.startswith("---\n")
        assert out.count("---\n") >= 2

    def test_name_is_the_slug(self):
        out = render_skill("GRC Pipeline", "s", self.INSTRUCTIONS)
        assert "name: grc-pipeline" in out

    def test_every_instruction_appears_verbatim(self):
        # No LLM rewriting: an export that paraphrases would invent steps that
        # were never in the memory.
        out = render_skill("t", "s", self.INSTRUCTIONS)
        for instruction in self.INSTRUCTIONS:
            assert instruction in out

    def test_description_falls_back_to_title_when_summary_is_empty(self):
        out = render_skill("Fallback title", "", self.INSTRUCTIONS)
        assert "Fallback title" in out.split("---")[1]

    def test_description_is_capped(self):
        out = render_skill("t", "x" * (MAX_DESCRIPTION + 200), self.INSTRUCTIONS)
        description = [ln for ln in out.splitlines() if ln.startswith("description:")][0]
        assert len(description) <= MAX_DESCRIPTION + len("description: ") + 2

    def test_hostile_title_does_not_break_frontmatter(self):
        # A colon in an unquoted YAML scalar silently changes the parse.
        out = render_skill('Deploy: "prod" \\ now', "summary: with colon", self.INSTRUCTIONS)
        head = out.split("---")[1]
        assert "description: \"" in head
        for line in head.strip().splitlines():
            assert line.startswith(("name:", "description:", "triggers:", "  - ")), line

    def test_multiline_instruction_is_flattened(self):
        out = render_skill("t", "s", ["step one\nstep two"])
        assert "- step one step two" in out

    def test_carries_a_provenance_warning(self):
        # These files are regenerated; an operator editing one by hand must
        # know it is not a source file.
        out = render_skill("t", "s", self.INSTRUCTIONS)
        assert "overwritten on the next export" in out

    def test_parses_as_yaml_frontmatter(self):
        yaml = pytest.importorskip("yaml")
        out = render_skill('Tricky: "title"', 'Sum: mary', self.INSTRUCTIONS)
        head = out.split("---")[1]
        parsed = yaml.safe_load(head)
        assert parsed["name"] == "tricky-title"
        assert isinstance(parsed["triggers"], list) and parsed["triggers"]


class TestThreshold:
    def test_min_instructions_is_a_procedure_not_a_note(self):
        # Documented rationale: two instructions are a note, three start to
        # look like a procedure. Pinned so a casual change is deliberate.
        assert MIN_INSTRUCTIONS == 3
