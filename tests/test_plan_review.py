"""plan-review.py:計劃審查閘門,以及 Codex 用不了時跳過。"""

import json
import os
import subprocess
import sys

import pytest

from conftest import POSIX, ROOT, run_hook, write

HOOK = ROOT / ".claude" / "hooks" / "plan-review.py"


def _run(tmp_path, plan, codex=None, payload=None):
    """codex=None:PATH 上沒有 codex;否則是假 codex 的 shell 內容。"""
    project = tmp_path / "p"
    (project / ".claude").mkdir(parents=True, exist_ok=True)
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


@posix_codex
@pytest.mark.parametrize("encoding", ["utf-8", "cp950", "cp1252"])
def test_stop_hook_active_survives_non_utf8_stdin(tmp_path, encoding, monkeypatch):
    # Windows 的 stdin 預設是系統碼頁;中文的 last_assistant_message 不可以讓 stop_hook_active 消失
    monkeypatch.setenv("PYTHONIOENCODING", encoding + ":strict")
    project = tmp_path / "p"
    write(project, ".claude/plan.md", "# 計劃\n")
    write(tmp_path, "bin/codex", "#!/bin/sh\nexit 0\n", 0o755)
    raw = json.dumps({"stop_hook_active": True, "last_assistant_message": "已完成,請確認 ✅"}, ensure_ascii=False)
    cp = subprocess.run([sys.executable, str(HOOK)], input=raw.encode("utf-8"), capture_output=True, timeout=60,
                        env=dict(os.environ, PATH=str(tmp_path / "bin"), CLAUDE_PROJECT_DIR=str(project)))
    assert cp.returncode == 0 and not cp.stdout.strip(), cp.stdout


@posix_codex
def test_sentence_mentioning_the_marker_is_not_a_pass(tmp_path):
    assert _run(tmp_path / "a", "# 計劃\n取得 [REVIEW_PASSED_MARKER] 前不得宣告完成\n", codex="exit 0")["decision"] == "block"
    assert _run(tmp_path / "b", "# 計劃\n`[REVIEW_PASSED_MARKER]`\n", codex="exit 0") == {}


@posix_codex
def test_non_utf8_plan_is_still_gated(tmp_path):
    project = tmp_path / "p"
    write(project, ".claude/plan.md", "# 中文計劃\n".encode("cp950"))
    assert _run(tmp_path, None, codex="exit 0")["decision"] == "block"


M = "[REVIEW_PASSED_MARKER]"


@posix_codex
@pytest.mark.parametrize("line", [
    f"- {M}", f"> {M}", f"* **{M}**", f"1. {M}", f"- [x] {M}", f"## {M}", f"<!-- {M} -->", f"<!-- {M} 2026-12-26 -->",
    f"{M} 2026-12-26", f"{M} (2026-12-26 14:05)", f"2026/12/26 {M}", f"{M} — 2026-12-26T14:05:00+08:00"])
def test_decorated_marker_line_passes(tmp_path, line):
    assert _run(tmp_path, f"# 計劃\n{line}\n", codex="exit 0") == {}


@posix_codex
@pytest.mark.parametrize("line", [
    f"取得 {M} 前不得宣告完成", f"- 尚未取得 {M}", f"{M} 尚未取得", f"not yet {M}", f"{M} pending", f"- [ ] {M}",
    f"~~{M}~~", f"<!-- TODO {M} -->", f"{M} 2026-12-26 之後補"])
def test_marker_inside_a_sentence_still_blocks(tmp_path, line):
    assert _run(tmp_path, f"# 計劃\n{line}\n", codex="exit 0")["decision"] == "block"


@posix_codex
@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le-bom", "utf-16-be-bom"])
def test_stamped_utf16_plan_passes_and_unstamped_blocks(tmp_path, encoding):
    # PowerShell 5.1 的 > 預設寫出 UTF-16
    def enc(s):
        if encoding == "utf-16":
            return s.encode("utf-16")
        return ("\ufeff" + s).encode("utf-16-le" if "le" in encoding else "utf-16-be")
    for name, text, blocked in (("ok", f"# 計劃\r\n{M}\r\n", False), ("no", "# 計劃\r\n", True)):
        write(tmp_path / name / "p", ".claude/plan.md", enc(text))
        assert bool(_run(tmp_path / name, None, codex="exit 0")) == blocked
