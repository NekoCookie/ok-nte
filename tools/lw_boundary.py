"""[lw] Checks for the LW/RU code boundary described in AGENTS.md.

- LW edits to RU files carry a ``[lw]`` marker, so an upstream merge can find them.
- An LW mixin method is not shadowed by an RU class: the mixin is a base class, so a
  same-named RU method wins silently and the LW code never runs.

Used by ``tests/TestLwBoundary.py`` and the merge tools.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UPSTREAM_REF = "upstream/main"

# A hunk is LW-marked when one of its lines (changed or one line of context) names LW.
LW_MARK = re.compile(r"\[lw\]|\blw_|_lw_|\bsrc[./]lw\b", re.IGNORECASE)
_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=REPO, capture_output=True, text=True, encoding="utf-8"
    )


def ru_base(ref: str = UPSTREAM_REF) -> str | None:
    """The last merged RU commit, or None when the upstream ref is unavailable."""
    result = git("merge-base", "HEAD", ref)
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None


@dataclass(frozen=True)
class Hunk:
    path: str
    header: str
    lines: tuple[str, ...]

    def changed_positions(self) -> list[tuple[str, int]]:
        """(``-`` or ``+``, line number in the old or new file) of each changed line."""
        match = _HUNK_HEADER.match(self.header)
        old_no, new_no = (int(match.group(1)), int(match.group(2))) if match else (0, 0)
        positions = []
        for line in self.lines:
            kind = line[:1]
            if kind == "-":
                if line[1:].strip():
                    positions.append(("-", old_no))
                old_no += 1
            elif kind == "+":
                if line[1:].strip():
                    positions.append(("+", new_no))
                new_no += 1
            else:
                old_no += 1
                new_no += 1
        return positions

    def changed(self) -> list[str]:
        return [line for line in self.lines if line[:1] in "+-" and line[1:].strip()]

    def is_import_only(self, old_imports: set[int], new_imports: set[int]) -> bool:
        positions = self.changed_positions()
        return bool(positions) and all(
            number in (old_imports if kind == "-" else new_imports) for kind, number in positions
        )

    def is_marked(self) -> bool:
        return any(LW_MARK.search(line) for line in self.lines)

    def matches_upstream(self, upstream_lines: list[str]) -> bool:
        """An RU commit taken ahead of the next merge (cherry-pick), not an LW edit: every
        added line is in RU's current file and every removed one is gone from it, or the
        hunk's new side (context and added lines, in order) is a block of RU's current file.
        The second form covers RU refactors whose removed lines still occur elsewhere."""
        changed = self.changed()
        if not changed:
            return False
        present = set(upstream_lines)
        if all((line[1:].strip() in present) == (line[0] == "+") for line in changed):
            return True
        new_side = [line[1:].strip() for line in self.lines if line[:1] in " +"]
        size = len(new_side)
        return any(
            upstream_lines[start:start + size] == new_side
            for start in range(len(upstream_lines) - size + 1)
        )

    def describe(self, limit: int = 6) -> str:
        shown = "\n".join(f"    {line}" for line in self.changed()[:limit])
        return f"{self.path} {self.header}\n{shown}"


def parse_hunks(diff_text: str) -> list[Hunk]:
    hunks, path, header, lines = [], None, None, []

    def flush():
        if path and header:
            hunks.append(Hunk(path, header, tuple(lines)))

    for line in diff_text.splitlines():
        if line.startswith("diff --git"):
            flush()
            path, header, lines = line.split(" b/", 1)[-1], None, []
        elif line.startswith("@@"):
            flush()
            header, lines = line.split(" @@", 1)[0] + " @@", []
        elif header is not None and not line.startswith(("+++ ", "--- ", "\\ ")):
            lines.append(line)
    flush()
    return hunks


def import_lines(source: str | None) -> set[int]:
    """Line numbers covered by import statements in ``source``."""
    try:
        tree = ast.parse(source or "")
    except SyntaxError:
        return set()
    lines = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            lines.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    return lines


def unmarked_hunks(diff_text: str, read_old=None, read_new=None, read_upstream=None) -> list[Hunk]:
    """Hunks of LW edits to RU files that name no LW marker.

    ``read_old(path)`` / ``read_new(path)`` return the file text on each side; with them,
    hunks that only change import statements are not reported (they follow marked edits).
    """
    imports: dict[tuple[str, str], set[int]] = {}

    def lines_of(side, path):
        reader = read_old if side == "old" else read_new
        if reader is None:
            return set()
        if (side, path) not in imports:
            imports[side, path] = import_lines(reader(path))
        return imports[side, path]

    upstream: dict[str, list[str]] = {}

    def upstream_lines(path):
        if read_upstream is None:
            return []
        if path not in upstream:
            text = read_upstream(path) or ""
            upstream[path] = [line.strip() for line in text.splitlines()]
        return upstream[path]

    return [
        hunk
        for hunk in parse_hunks(diff_text)
        if hunk.changed()
        and not hunk.is_marked()
        and not hunk.is_import_only(lines_of("old", hunk.path), lines_of("new", hunk.path))
        and not (read_upstream and hunk.matches_upstream(upstream_lines(hunk.path)))
    ]


def read_revision(revision: str | None):
    """A reader for a revision's file text; None reads the working tree."""

    def read(path: str) -> str | None:
        if revision is None:
            file = REPO / path
            return file.read_text(encoding="utf-8") if file.exists() else None
        result = git("show", f"{revision}:{path}")
        return result.stdout if result.returncode == 0 else None

    return read


def ru_python_files(base: str) -> list[str]:
    paths = git("ls-tree", "-r", "--name-only", base).stdout.split()
    return [path for path in paths if path.endswith(".py")]


def unmarked_ru_changes(base: str, target: str | None = None) -> list[Hunk]:
    """Unmarked edits from RU ``base`` to ``target`` (default: the working tree)."""
    files = ru_python_files(base)
    if not files:
        return []
    revs = [base] if target is None else [base, target]
    diff = git("diff", "-U1", "--no-color", "--no-renames", *revs, "--", *files).stdout
    return unmarked_hunks(
        diff, read_revision(base), read_revision(target), read_revision(UPSTREAM_REF)
    )


def is_lw_mixin(cls: type) -> bool:
    return cls.__module__.startswith("src.lw") and cls.__name__.endswith("Mixin")


def shadowed_mixin_methods(classes) -> list[str]:
    """``RUClass: Mixin.method <- Owner`` for LW mixin methods an RU class shadows."""
    found = set()
    for cls in classes:
        if cls.__module__.startswith("src.lw"):
            continue
        mro = cls.__mro__
        for mixin in mro:
            if not is_lw_mixin(mixin):
                continue
            for name, value in vars(mixin).items():
                if name.startswith("__") or not (
                    callable(value) or isinstance(value, (staticmethod, classmethod, property))
                ):
                    continue
                owner = next(c for c in mro if name in vars(c))
                if owner is not mixin and not owner.__module__.startswith("src.lw"):
                    found.add(
                        f"{cls.__module__}.{cls.__qualname__}: {mixin.__name__}.{name} "
                        f"<- {owner.__module__}.{owner.__qualname__}"
                    )
    return sorted(found)


def import_ru_modules() -> tuple[list[type], list[str]]:
    """Import every non-LW module under src; return its classes and import failures."""
    classes, failures = [], []
    for path in sorted((REPO / "src").rglob("*.py")):
        rel = path.relative_to(REPO).with_suffix("")
        parts = rel.parts[:-1] if rel.name == "__init__" else rel.parts
        if parts[:2] == ("src", "lw"):
            continue
        name = ".".join(parts)
        try:
            module = importlib.import_module(name)
        except Exception as error:  # noqa: BLE001 - reported to the caller
            failures.append(f"{name}: {type(error).__name__}: {error}")
            continue
        classes.extend(
            cls for _, cls in inspect.getmembers(module, inspect.isclass) if cls.__module__ == name
        )
    return classes, failures
