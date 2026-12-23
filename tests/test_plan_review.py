"""plan-review.py:計劃審查閘門,以及 Codex 用不了時跳過。"""

import json
import os
import subprocess
import sys

import pytest

from conftest import POSIX, ROOT, run_hook

HOOK = ROOT / ".claude" / "hooks" / "plan-review.py"


def _run(tmp_path, plan, codex=None, payload=None):
    """codex=None:PATH 上沒有 codex;否則是假 codex 的 shell 內容。"""
    project = tmp_path / "p"
    (project / ".claude").mkdir(parents=True)
    if plan is not None:
        (project / ".claude" / "plan.md").write_text(plan, encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    if codex is not None:
        (bindir / "codex").write_text("#!/bin/sh\n" + codex + "\n", encoding="utf-8")
        (bindir / "codex").chmod(0o755)
    cp = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload or {}).encode(), capture_output=True,
                        env=dict(os.environ, PATH=str(bindir), CLAUDE_PROJECT_DIR=str(project)), timeout=60)
    assert cp.returncode == 0, cp.stderr
    return json.loads(cp.stdout.decode("utf-8")) if cp.stdout.strip() else {}


def test_no_plan_or_passed_marker_is_silent(tmp_path):
    assert _run(tmp_path / "a", None) == {}
    assert _run(tmp_path / "b", "# 計劃\n[REVIEW_PASSED_MARKER]\n") == {}


def test_missing_codex_skips_and_says_not_reviewed(tmp_path):
    out = _run(tmp_path, "# 計劃\n")
    assert "decision" not in out and "沒有經過 Codex 審查" in out["systemMessage"]


def test_skip_marker_with_reason_is_allowed_and_reported(tmp_path):
    out = _run(tmp_path, "# 計劃\n[REVIEW_SKIPPED: codex unavailable: You've hit your usage limit]\n")
    assert "decision" not in out and "usage limit" in out["systemMessage"]


posix_codex = pytest.mark.skipif(not POSIX, reason="POSIX 專屬:假 codex 是 sh 腳本")


@posix_codex
def test_logged_out_codex_skips(tmp_path):
    out = _run(tmp_path, "# 計劃\n", codex="echo 'Not logged in' >&2; exit 1")
    assert "decision" not in out and "尚未登入" in out["systemMessage"]


@posix_codex
@pytest.mark.parametrize("codex", ["exit 0", "echo 'unrecognized subcommand' >&2; exit 2"], ids=["logged-in", "unknown"])
@pytest.mark.parametrize("plan", [
    "# 計劃\n",
    "# 計劃\n[REVIEW_SKIPPED: codex unavailable: ]\n",                 # 沒寫原因
    "# 計劃\n[REVIEW_SKIPPED: codex unavailable: quota]\n新增內容\n",   # 不在結尾
], ids=["unreviewed", "no-reason", "not-last"])
def test_available_codex_still_blocks(tmp_path, codex, plan):
    out = _run(tmp_path, plan, codex=codex)
    assert out["decision"] == "block" and "REVIEW_SKIPPED" in out["reason"]


@posix_codex
@pytest.mark.parametrize("body, mode", [("#!/bin/sh\nexit 0\n", 0o644), ("#!/no/such/interpreter\n", 0o755)],
                         ids=["not-executable", "bad-shebang"])
def test_override_that_cannot_start_blocks(tmp_path, body, mode):
    (tmp_path / ".claude").mkdir()
    f = tmp_path / ".claude" / "verify"
    f.write_text(body, encoding="utf-8")
    f.chmod(mode)
    r = run_hook(tmp_path)
    assert r.blocked and "chmod +x" in r.reason
