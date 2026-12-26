#!/usr/bin/env bash
# apply-to-repo.sh — 把驗證閘門套進指定 repo(專案層),commit,可選 push。
#
# 用法:
#   ./apply-to-repo.sh /path/to/repo            # 套用 + commit(不 push)
#   ./apply-to-repo.sh --push /path/to/repo     # 套用 + commit + push(用你自己的 git 認證)
#   ./apply-to-repo.sh --push ~/a ~/b ~/c       # 多個一次處理
#
# 注意:push 需要你本機已對該 repo 設好 git 認證(SSH key 或 token)。
#       本腳本只新增/覆寫 CLAUDE.md 與 .claude/,不碰你其他檔案。
set -euo pipefail

DO_PUSH=0
if [ "${1:-}" = "--push" ]; then DO_PUSH=1; shift; fi
[ "$#" -ge 1 ] || { echo "用法:$0 [--push] <repo路徑> [更多...]"; exit 1; }

SRC="$(cd "$(dirname "$0")" && pwd)"

apply_one() {
  local repo="$1"
  echo "──────── $repo ────────"
  cd "$repo" 2>/dev/null || { echo "❌ 進不去,跳過"; return 1; }
  git rev-parse --is-inside-work-tree >/dev/null 2>&1 || { echo "❌ 不是 git repo,跳過"; return 1; }

  mkdir -p .claude/hooks .claude/skills/codex-review

  # 契約檔:repo 已有 CLAUDE.md 或 AGENTS.md 就保留不覆蓋(專案自己的契約優先)。
  ADD_CONTRACT=""
  if [ ! -f CLAUDE.md ] && [ ! -f AGENTS.md ]; then
    cp "$SRC/CLAUDE.md" ./CLAUDE.md
    ADD_CONTRACT="CLAUDE.md"
  else
    echo "ℹ️  已有 CLAUDE.md/AGENTS.md,保留既有契約檔不覆蓋。"
  fi

  # settings.json:已存在則先備份,再只更新 kit 自己的三個 Stop hook,其餘設定
  # (包括專案自己的其他 Stop hook)原樣保留。
  if [ -f .claude/settings.json ]; then
    cp .claude/settings.json ".claude/settings.json.bak.$(date +%s)"
    SRC_DIR="$SRC" python3 - <<'PY'
import json, os
kit = json.load(open(os.environ["SRC_DIR"] + "/.claude/settings.json", encoding="utf-8-sig"))
cur = json.load(open(".claude/settings.json", encoding="utf-8-sig"))
hooks = cur.setdefault("hooks", {})
OURS = ("hooks/loop-gate.py", "hooks/plan-review.py", "hooks/verify.py")
kept = []
for g in hooks.get("Stop") or []:
    inner = [h for h in g.get("hooks", [])
             if not any(o in str(h.get("command", "")).replace("\\", "/") for o in OURS)]
    if inner:
        kept.append(dict(g, hooks=inner))
hooks["Stop"] = kit["hooks"]["Stop"] + kept
open(".claude/settings.json", "w", encoding="utf-8").write(json.dumps(cur, ensure_ascii=False, indent=2) + "\n")
PY
    echo "ℹ️  既有 settings.json 已備份(.bak.*)並更新 kit 的 Stop hook,其餘設定未動。"
  else
    cp "$SRC/.claude/settings.json" ./.claude/settings.json
  fi

  cp "$SRC/.claude/hooks/verify.py"     ./.claude/hooks/verify.py
  cp "$SRC/.claude/hooks/plan-review.py" ./.claude/hooks/plan-review.py
  cp "$SRC/.claude/hooks/loop-gate.py"   ./.claude/hooks/loop-gate.py
  cp "$SRC/.claude/loop.example.json"    ./.claude/loop.example.json
  cp "$SRC/.claude/skills/codex-review/SKILL.md" ./.claude/skills/codex-review/SKILL.md
  chmod +x .claude/hooks/verify.py .claude/hooks/plan-review.py .claude/hooks/loop-gate.py 2>/dev/null || true

  touch .gitignore
  for line in ".claude/.last_verify_ok" ".claude/.verify_state.json" ".claude/.verify.log" ".claude/.verify_cache.json" \
              ".claude/skip-verify" ".claude/plan.md" \
              ".claude/loop.json" ".claude/.loop_state.json" ".claude/settings.json.bak.*" ".claude/hooks/__pycache__/"; do
    grep -qxF "$line" .gitignore || echo "$line" >> .gitignore
  done

  # 鎖 hooks 行尾為 LF:否則 clone/rebase 重新 checkout 時 autocrlf 會轉成 CRLF,
  # 造成各 repo 的 hook 內容雜湊不一致。範圍限定 .claude/hooks/ —— 不可用 *.py,
  # 那會連專案自己的 Python 原始碼一起重正規化,產生大規模無關 diff。
  touch .gitattributes
  grep -qxF ".claude/hooks/*.py text eol=lf" .gitattributes || \
    echo ".claude/hooks/*.py text eol=lf" >> .gitattributes

  local all=(.claude/settings.json .claude/hooks/verify.py
               .claude/hooks/plan-review.py .claude/hooks/loop-gate.py
               .claude/loop.example.json .claude/skills/codex-review/SKILL.md
               .gitignore .gitattributes)
  if [ -n "$ADD_CONTRACT" ]; then all+=(CLAUDE.md); fi
  # 被專案 .gitignore 排除(而且沒有追蹤)的檔案不能 git add:照裝到磁碟,但不進版控,而且要講清楚。
  local files=() f
  for f in "${all[@]}"; do
    if git check-ignore -q -- "$f"; then echo "⚠️  $f 被 .gitignore 排除:只裝在磁碟,不進 commit(clone 拿不到)"
    else files+=("$f"); fi
  done
  git add -- "${files[@]}"
  # 只看、只提交這些檔:使用者事先 git add 的其他檔案留在暫存區,不混進這個 commit。
  if git diff --cached --quiet -- "${files[@]}"; then echo "ℹ️  無變更,略過。"; return; fi
  git commit -m "chore(claude): add Stop-hook verifier + CLAUDE.md working contract" -- "${files[@]}"
  echo "✅ 已 commit(本機)。"

  if [ "$DO_PUSH" = "1" ]; then
    echo "⤴️  push 中…"
    # 用 origin HEAD 而非裸 git push:分支若沒設 upstream,裸 push 會
    # 直接 fatal(no upstream branch),即使遠端與認證都正常。
    if git push origin HEAD; then echo "✅ push 完成:$repo"
    else echo "❌ push 失敗:$repo(commit 已在本機;檢查遠端/認證後重跑 git push)"; return 1; fi
  else
    echo "ℹ️  未 push。要推請加 --push,或自行 git push。"
  fi
}

# 不可寫成 `( apply_one ) || …`:在 || 的左邊 set -e 會失效,合併設定或 commit 失敗照樣往下走並印「✅ 已 commit」。
failed=0
for repo in "$@"; do
  set +e
  ( set -e; apply_one "$repo" )
  rc=$?
  set -e
  [ "$rc" = 0 ] || { echo "⚠️  $repo 出錯(結束碼 $rc),沒有套用完成;繼續下一個。"; failed=1; }
done
if [ "$failed" = 1 ]; then echo "❌ 有 repo 沒有套用成功(見上)。"; exit 1; fi
echo "全部處理完畢。"
