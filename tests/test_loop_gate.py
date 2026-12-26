"""loop-gate.py:迴圈閘門。設定或狀態檔壞掉時不可以靜默放行;全部檢查共用一個時間預算。"""

import importlib.util
import json
import os
import subprocess
import sys
import time

import pytest

from conftest import ROOT, pid_alive, write

HOOK = ROOT / ".claude" / "hooks" / "loop-gate.py"
FAIL = f'"{sys.executable}" -c "import sys; print(\'壞了\'); sys.exit(3)"'
OK = f'"{sys.executable}" -c "pass"'


def _run(project):
    cp = subprocess.run([sys.executable, str(HOOK)], input=b"{}", capture_output=True, timeout=60,
                        env=dict(os.environ, CLAUDE_PROJECT_DIR=str(project)))
    assert cp.returncode == 0, cp.stderr.decode("utf-8", "replace")
    return json.loads(cp.stdout.decode("utf-8")) if cp.stdout.strip() else {}


def _arm(project, **cfg):
    write(project, ".claude/loop.json", json.dumps(cfg))


def _load():
    spec = importlib.util.spec_from_file_location("loop_gate_hook", HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_unarmed_and_green_are_silent(project):
    assert _run(project) == {}
    _arm(project, checks=[OK])
    assert _run(project) == {}


def test_rounds_are_bounded_then_released(project):
    _arm(project, checks=[FAIL], max_rounds=2, no_progress_limit=0)
    outs = [_run(project) for _ in range(4)]
    assert [o.get("decision") for o in outs] == ["block", "block", "block", None]
    assert "壞了" in outs[0]["reason"] and "已達最大輪次上限" in outs[2]["reason"]


def test_same_failure_stops_early(project):
    _arm(project, checks=[FAIL], max_rounds=9, no_progress_limit=2)
    outs = [_run(project) for _ in range(4)]
    assert "無推進" in outs[2]["reason"] and "decision" not in outs[3]


@pytest.mark.parametrize("state", ['{"round": "x"}', "{}", "[1]", '{"round": 1, "sigs": 5}', "{bad"])
def test_corrupt_state_still_blocks(project, state):
    _arm(project, checks=[FAIL])
    write(project, ".claude/.loop_state.json", state)
    assert _run(project)["decision"] == "block"


def test_bad_limits_fall_back_to_defaults(project):
    _arm(project, checks=[FAIL], max_rounds="three", no_progress_limit=None, boundaries=5)
    assert "第 1/3 輪" in _run(project)["reason"]


@pytest.mark.parametrize("text", ["{bad", "[]", '{"checks": "exit 0"}', '{"checks": []}', '{"checks": [1]}'])
def test_broken_config_is_allowed_but_visible(project, text):
    write(project, ".claude/loop.json", text)
    out = _run(project)
    assert "decision" not in out and "沒有作用" in out["systemMessage"]


def test_checks_share_one_budget_and_leave_no_process(project, monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "TOTAL_BUDGET", 2)
    write(project, "slow.py", "import os, subprocess, sys, time\n"
                              "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                              "open('pid', 'w').write(str(p.pid))\ntime.sleep(60)\n")
    slow = f'"{sys.executable}" slow.py'
    t0 = time.monotonic()
    green, report, _ = mod.run_checks([slow, slow, OK], str(project))
    assert not green and time.monotonic() - t0 < 25
    assert "已終止" in report and "沒有執行" in report
    pid = int((project / "pid").read_text())
    end = time.monotonic() + 5
    while pid_alive(pid) and time.monotonic() < end:
        time.sleep(0.1)
    assert not pid_alive(pid)
