"""exclude_dirs:逐檔檢查略過第三方目錄,其餘不受影響。"""

import json

import pytest

from conftest import configure, load_hook, run_hook, write

BAD = "{bad\n"


def test_only_the_listed_directory_is_skipped(project):
    write(project, "components/vendor/a.json", BAD)
    write(project, "components/vendor2/ok.json", "{}\n")
    assert run_hook(project).blocked
    configure(project, exclude_dirs=["components/vendor"])
    assert not run_hook(project).blocked
    write(project, "components/vendor2/b.json", BAD)        # 前綴相同的另一個目錄不可以一起被略過
    r = run_hook(project)
    assert r.blocked and "vendor2/b.json" in r.reason and "vendor/a.json" not in r.reason
    log = (project / ".claude" / ".verify.log").read_text(encoding="utf-8").splitlines()
    assert json.loads(log[-1])["excluded"] == ["components/vendor"]


def test_removing_the_exclusion_rechecks(project):
    write(project, "v/a.json", BAD)
    configure(project, exclude_dirs=["v/"])
    assert not run_hook(project).blocked
    configure(project, exclude_dirs=[])
    assert run_hook(project).blocked


@pytest.mark.parametrize("value", ["v", ["."], [""], ["../v"], ["/abs"], ["*"], [".claude"], [".claude/hooks"], ["C:/v"], [3]],
                         ids=str)
def test_illegal_values_are_ignored_and_reported(project, value):
    write(project, "v/a.json", BAD)
    configure(project, exclude_dirs=value)
    r = run_hook(project)
    assert r.blocked and "exclude_dirs" in r.system


def test_excluded_files_still_count_as_firmware_input(tmp_path):
    hook = load_hook()
    write(tmp_path, "platformio.ini", "[env:x]\n")
    write(tmp_path, "components/vendor/a.cpp", "int a;\n")
    cfg = dict(hook.DEFAULT_CONFIG, exclude_dirs=["components/vendor"])
    ctx = hook.Ctx(tmp_path, cfg, 0.0)
    ctx.manifest = hook.Manifest(tmp_path).scan(ctx.files())
    assert "components/vendor/a.cpp" in hook.analyze_firmware(ctx)[1]
