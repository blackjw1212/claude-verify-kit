#!/usr/bin/env bash
# install-global.sh — 把驗證閘門裝到 ~/.claude/(涵蓋所有專案,不進版控)。
# Windows 請改用 python(非 python3)並手動複製,或在 WSL 執行。
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="${HOME}/.claude"

mkdir -p "$DEST/hooks" "$DEST/skills/codex-review"
# 既有的 CLAUDE.md 與 kit 版不同時先備份:這是使用者自己的全域契約,覆蓋後就找不回來。
if [ -f "$DEST/CLAUDE.md" ] && ! cmp -s "$SRC/CLAUDE.md" "$DEST/CLAUDE.md"; then
  cp "$DEST/CLAUDE.md" "$DEST/CLAUDE.md.bak.$(date +%s)"
  echo "ℹ️  已備份原有 CLAUDE.md"
fi
cp "$SRC/CLAUDE.md"                    "$DEST/CLAUDE.md"
cp "$SRC/.claude/hooks/verify.py"      "$DEST/hooks/verify.py"
cp "$SRC/.claude/hooks/plan-review.py" "$DEST/hooks/plan-review.py"
cp "$SRC/.claude/hooks/loop-gate.py"   "$DEST/hooks/loop-gate.py"
cp "$SRC/.claude/loop.example.json"    "$DEST/loop.example.json"
cp "$SRC/.claude/skills/codex-review/SKILL.md" "$DEST/skills/codex-review/SKILL.md"
chmod +x "$DEST/hooks/verify.py" "$DEST/hooks/plan-review.py" "$DEST/hooks/loop-gate.py"

# 全域 settings.json:hook 指向 ~/.claude/hooks/verify.py
# 若已存在則先備份,再只更新 kit 自己的三個 Stop hook;permissions、model 與其他 hook 原樣保留。
if [ -f "$DEST/settings.json" ]; then
  cp "$DEST/settings.json" "$DEST/settings.json.bak.$(date +%s)"
  echo "ℹ️  已備份原有 settings.json"
fi
DEST_DIR="$DEST" python3 - <<'PY'
import json, os
path = os.path.join(os.environ["DEST_DIR"], "settings.json")
cur = {}
if os.path.exists(path):
    with open(path, encoding="utf-8-sig") as fh:
        cur = json.load(fh)
OURS = (("loop-gate.py", 600), ("plan-review.py", 60), ("verify.py", 600))
hooks = cur.setdefault("hooks", {})
kept = []
for g in hooks.get("Stop") or []:
    inner = [h for h in g.get("hooks", [])
             if not any("hooks/" + n in str(h.get("command", "")).replace("\\", "/") for n, _ in OURS)]
    if inner:
        kept.append(dict(g, hooks=inner))
hooks["Stop"] = [{"hooks": [{"type": "command", "command": "python3 ~/.claude/hooks/" + n, "timeout": t}
                            for n, t in OURS]}] + kept
text = json.dumps(cur, ensure_ascii=False, indent=2) + "\n"
with open(path, "w", encoding="utf-8") as fh:
    fh.write(text)
PY

echo "✅ 已裝到 ${DEST}。重啟 Claude Code,輸入 /hooks 應可見 Stop 事件。"
echo "   (原本 settings.json 的其他設定都保留;備份在 .bak.*。)"
