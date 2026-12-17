"""[lw] Post-merge checks for an RU upstream merge (docs/lw/upstream-sync.md, section 3).

Usage: python tools/check_merge_result.py <merge commit>

1. RU fixes overwritten: files LW never changed (same in B and L) must equal U in M.
2. Unmarked edits: every difference from U to M in an RU Python file names LW.
3. Lost hooks: a name LW owns (``lw_*``, or a def / UPPER_CASE constant in src/lw) that
   RU source used in L, still defined in M but used nowhere means the merge dropped the
   use. One gone with its definition must be named in the ledger
   (docs/lw/upstream-sync/<U>.md); a LW constant read by an RU line went this way
   unnoticed (4550755: ULTIMATE_UNFREEZE_TIMEOUT, Zankou's second ultimate).

4. Reverted RU edits: in files both sides changed, a B-to-U hunk whose old lines are
   all still in M while none of its new lines are means M kept the old code. A marked
   line next to it does not hide it (775e2bc D-04).

5. Replaced methods: an RU method whose body in M only hands over to an ``lw_*`` method
   while RU changed its original body from B to U; port that change into the LW version.

Exits with 1 when any check finds something. Prints a ledger draft at the end.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.lw_boundary import git, parse_hunks, unmarked_ru_changes  # noqa: E402

_LW_NAME = re.compile(r"\blw_\w+")
_LW_DEF = re.compile(r"^\s*(?:def\s+(\w+)|([A-Z][A-Z0-9_]{3,})\s*(?::[^=]*)?=)")


def rev(name: str) -> str:
    result = git("rev-parse", "--verify", "--quiet", name)
    if result.returncode != 0:
        sys.exit(f"unknown revision: {name}")
    return result.stdout.strip()


def tree(revision: str) -> dict[str, str]:
    entries = {}
    for line in git("ls-tree", "-r", revision).stdout.splitlines():
        meta, path = line.split("\t", 1)
        entries[path] = meta.split()[2]
    return entries


def renamed_from(b: str, u: str) -> dict[str, str]:
    """U path -> B path for files RU moved between B and U."""
    out = git("diff", "-M", "--name-status", "--diff-filter=R", b, u).stdout
    moves = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            moves[parts[2]] = parts[1]
    return moves


def overwritten_ru_fixes(tb, tl, tu, tm) -> list[str]:
    return sorted(
        path
        for path in set(tb) | set(tu)
        if path in tb
        and tb.get(path) == tl.get(path)
        and tb.get(path) != tu.get(path)
        and tm.get(path) != tu.get(path)
    )


def _code_lines(lines) -> list[str]:
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


def _contains(haystack: list[str], needle: list[str]) -> bool:
    if not needle:
        return False
    first, size = needle[0], len(needle)
    return any(
        haystack[i : i + size] == needle
        for i in range(len(haystack) - size + 1)
        if haystack[i] == first
    )


def reverted_ru_edits(b: str, u: str, m: str, tb, tl, tu, tm, moves):
    """B-to-U hunks of files both sides changed whose old code M kept instead of U's.

    The old side (with one line of context) must appear in M as one contiguous run and
    the new side must not, so a common line found elsewhere in the file does not count.
    """
    both = []
    for path in sorted(set(tu) & set(tm)):
        old_path = moves.get(path, path)
        if (
            path.endswith(".py")
            and old_path in tb
            and len({tb[old_path], tl.get(old_path, tl.get(path)), tu[path]}) == 3
            and tm[path] != tu[path]
        ):
            both.append(path)
    if not both:
        return []
    old_paths = sorted({moves.get(path, path) for path in both})
    diff = git("diff", "-U1", "--no-color", "-M", b, u, "--", *old_paths, *both).stdout
    merged: dict[str, list[str]] = {}
    found = []
    for hunk in parse_hunks(diff):
        if hunk.path not in both:
            continue
        removed = _code_lines(line[1:] for line in hunk.lines if line.startswith("-"))
        added = _code_lines(line[1:] for line in hunk.lines if line.startswith("+"))
        new_side = _code_lines(line[1:] for line in hunk.lines if line[:1] in " +")
        if not removed:
            continue
        if hunk.path not in merged:
            merged[hunk.path] = _code_lines(git("show", f"{m}:{hunk.path}").stdout.splitlines())
        kept = merged[hunk.path]
        if len(removed) >= 2:
            old_kept = _contains(kept, removed)
        else:
            # One line is too common on its own: it must keep a neighbour from B too.
            before = _code_lines(line[1:] for line in hunk.lines[:1] if line[:1] == " ")
            after = _code_lines(line[1:] for line in hunk.lines[-1:] if line[:1] == " ")
            old_kept = bool(
                (before and _contains(kept, before + removed))
                or (after and _contains(kept, removed + after))
            )
        if old_kept and not (added and _contains(kept, new_side)):
            found.append(hunk)
    return found


def _functions(source: str) -> dict[str, ast.AST]:
    """Qualified name -> function node."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    found = {}

    def visit(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found[prefix + child.name] = child
            elif isinstance(child, ast.ClassDef):
                visit(child, prefix + child.name + ".")

    visit(tree, "")
    return found


def _hands_over_to_lw(node) -> bool:
    """The body (docstring aside) is just ``self.lw_x(...)`` or ``return self.lw_x(...)``."""
    body = [
        stmt
        for stmt in node.body
        if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant))
    ]
    if len(body) != 1 or not isinstance(body[0], (ast.Return, ast.Expr)):
        return False
    call = body[0].value
    return (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr.startswith("lw_")
    )


def _body_dump(node) -> str:
    return "\n".join(ast.dump(stmt) for stmt in node.body)


def replaced_methods_changed(b: str, u: str, m: str, tb, tu, tm, moves) -> list[str]:
    """RU methods M hands over to LW whose RU body changed from B to U."""
    found = []
    for path in sorted(set(tu) & set(tm)):
        old_path = moves.get(path, path)
        if (
            not path.endswith(".py")
            or path.startswith("src/lw/")
            or old_path not in tb
            or tb[old_path] == tu[path]
        ):
            continue
        merged = _functions(git("show", f"{m}:{path}").stdout)
        handed = [name for name, node in merged.items() if _hands_over_to_lw(node)]
        if not handed:
            continue
        old = _functions(git("show", f"{b}:{old_path}").stdout)
        new = _functions(git("show", f"{u}:{path}").stdout)
        for name in handed:
            if name in old and name in new and _body_dump(old[name]) != _body_dump(new[name]):
                found.append(f"{path}: {name}")
    return found


def lw_defined(revision: str) -> set[str]:
    """Functions and UPPER_CASE constants defined in src/lw at ``revision``."""
    out = git(
        "grep",
        "-h",
        "-E",
        r"^\s*(def |[A-Z][A-Z0-9_]{3,}\s*(:[^=]*)?=)",
        revision,
        "--",
        "src/lw/*.py",
    ).stdout
    names = set()
    for line in out.splitlines():
        if match := _LW_DEF.match(line):
            names.add(match.group(1) or match.group(2))
    return {name for name in names if not name.startswith("__")}


def lw_uses(revision: str, owned: set[str]) -> dict[str, list[tuple[str, str]]]:
    """Every lw_* or ``owned`` name in src at ``revision``: [(path, line text)]."""
    words = "|".join(sorted(owned | {r"lw_\w+"}))
    pattern = re.compile(rf"\b({words})\b")  # ERE for git grep: no (?:
    out = git("grep", "-n", "-E", pattern.pattern, revision, "--", "src/*.py").stdout
    uses: dict[str, list[tuple[str, str]]] = {}
    for line in out.splitlines():
        _, path, _, text = line.split(":", 3)
        for name in set(pattern.findall(text)):
            uses.setdefault(name, []).append((path, text))
    return uses


def is_definition(name: str, text: str) -> bool:
    return re.search(rf"\bdef {name}\b|^\s*{name}\s*(:[^=]*)?=", text) is not None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("merge", help="the merge commit M")
    args = parser.parse_args()

    m = rev(args.merge)
    local, u = rev(f"{m}^1"), rev(f"{m}^2")
    b = git("merge-base", local, u).stdout.strip()
    tb, tl, tu, tm = tree(b), tree(local), tree(u), tree(m)
    problems = 0

    print(f"B={b[:10]}  L={local[:10]}  U={u[:10]}  M={m[:10]}\n")

    overwritten = overwritten_ru_fixes(tb, tl, tu, tm)
    print(f"1. LW 没改过、但合并结果与上游不同的文件: {len(overwritten)}")
    for path in overwritten:
        print(f"   {path}")
    problems += len(overwritten)

    hunks = unmarked_ru_changes(u, m)
    print(f"\n2. RU 文件里与上游不同、且没有 LW 标记的改动: {len(hunks)}")
    for hunk in hunks:
        print("   " + hunk.describe().replace("\n", "\n   "))
    problems += len(hunks)

    ru_paths = set(tb) | set(tu)
    owned = lw_defined(local)
    before, after = lw_uses(local, owned), lw_uses(m, owned)
    ru_called = {
        name: path
        for name, sites in before.items()
        for path, text in sites
        if path in ru_paths and not path.startswith("src/lw/") and not is_definition(name, text)
    }
    gone, orphaned = {}, {}
    for name, path in ru_called.items():
        sites = after.get(name, [])
        if any(not is_definition(name, text) for _, text in sites):
            continue  # still called somewhere in src
        (orphaned if sites else gone)[name] = path
    print(f"\n3. 合并前 RU 代码使用、合并后定义还在却没人用的 LW 钩子/常量: {len(orphaned)}")
    for name, path in sorted(orphaned.items()):
        print(f"   {name}  (L 中由 {path} 调用)")
    problems += len(orphaned)
    removed = sorted(gone)
    ledger = Path(__file__).resolve().parents[1] / "docs/lw/upstream-sync" / f"{u[:7]}.md"
    ledger_text = ledger.read_text(encoding="utf-8") if ledger.exists() else ""
    unexplained = [name for name in removed if name not in ledger_text]
    if removed:
        print(
            f"   另有 {len(removed)} 个连同定义一起删除或改名; 账本 {ledger.name} "
            f"没写明去向的 {len(unexplained)} 个算问题:"
        )
        print(
            textwrap.fill(
                ", ".join(unexplained), width=96, initial_indent="   ", subsequent_indent="   "
            )
        )
    problems += len(unexplained)

    moves = renamed_from(b, u)
    reverted = reverted_ru_edits(b, u, m, tb, tl, tu, tm, moves)
    print(f"\n4. 上游这次的改动在合并结果里被旧代码顶回去的: {len(reverted)}")
    for hunk in reverted:
        print("   " + hunk.describe().replace("\n", "\n   "))
    problems += len(reverted)

    replaced = replaced_methods_changed(b, u, m, tb, tu, tm, moves)
    print(f"\n5. 被 LW 整个替换的 RU 方法, 上游这次改了原版: {len(replaced)}")
    for item in replaced:
        print(f"   {item}")
    if replaced:
        print(f"   用 git diff {b[:10]} {u[:10]} -- <文件> 看原版改了什么, 移植进 LW 版本")
    problems += len(replaced)

    print("\n----- 账本草稿 -----")
    print(f"| 合并基点 `B` | `{b}` |")
    print(f"| 本地父提交 `L` | `{local}` |")
    print(f"| 上游父提交 `U` | `{u}` |")
    print(f"| 合并结果 `M` | `{m}` |")
    print(
        f"- `tools/check_merge_result.py {m[:10]}`: 被覆盖的上游修复 {len(overwritten)}, "
        f"无标记改动 {len(hunks)}, 丢失的钩子 {len(orphaned)}, 连同定义删除的钩子 {len(removed)}"
        f"(账本未说明 {len(unexplained)}), "
        f"被顶回的上游改动 {len(reverted)}, 原版被上游改过的 LW 替换方法 {len(replaced)}."
    )
    print(
        f"- 还要运行: `tools/audit_merge_provenance.py {m[:10]}`, "
        f"`tools/scan_upstream_breaks.py --base {b[:10]}`"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
