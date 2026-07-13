#!/usr/bin/env python3
"""把旧配置中的用户字面量设置合并到新版 CapsWriter 配置模板。

只处理新旧版本中都存在、并且两边都能被 ``ast.literal_eval`` 安全解析的
类属性。模型路径、函数调用和表达式等结构性配置始终采用新版模板。
"""

from __future__ import annotations

import argparse
import ast
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Assignment:
    class_name: str
    name: str
    value: ast.expr


def class_assignments(tree: ast.Module) -> dict[tuple[str, str], Assignment]:
    result: dict[tuple[str, str], Assignment] = {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        for statement in node.body:
            name: str | None = None
            value: ast.expr | None = None
            if (
                isinstance(statement, ast.Assign)
                and len(statement.targets) == 1
                and isinstance(statement.targets[0], ast.Name)
            ):
                name = statement.targets[0].id
                value = statement.value
            elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                name = statement.target.id
                value = statement.value
            if name and value is not None:
                result[(node.name, name)] = Assignment(node.name, name, value)
    return result


def literal_value(node: ast.expr) -> object:
    return ast.literal_eval(node)


def point_to_offset(source: str, line_starts: list[int], lineno: int, byte_col: int) -> int:
    line_start = line_starts[lineno - 1]
    line_end = source.find("\n", line_start)
    if line_end < 0:
        line_end = len(source)
    line = source[line_start:line_end]
    prefix = line.encode("utf-8")[:byte_col].decode("utf-8")
    return line_start + len(prefix)


def node_range(source: str, node: ast.expr) -> tuple[int, int]:
    line_starts = [0]
    for index, char in enumerate(source):
        if char == "\n":
            line_starts.append(index + 1)
    start = point_to_offset(source, line_starts, node.lineno, node.col_offset)
    end = point_to_offset(source, line_starts, node.end_lineno, node.end_col_offset)
    return start, end


def merge(old_source: str, new_source: str) -> tuple[str, list[str], list[str]]:
    old_tree = ast.parse(old_source)
    new_tree = ast.parse(new_source)
    old_items = class_assignments(old_tree)
    new_items = class_assignments(new_tree)
    replacements: list[tuple[int, int, str]] = []
    preserved: list[str] = []
    skipped: list[str] = []
    newline = "\r\n" if "\r\n" in new_source else "\n"

    for key, new_assignment in new_items.items():
        old_assignment = old_items.get(key)
        if old_assignment is None:
            continue
        label = f"{key[0]}.{key[1]}"
        try:
            literal_value(old_assignment.value)
            literal_value(new_assignment.value)
        except (ValueError, TypeError):
            skipped.append(label)
            continue

        old_start, old_end = node_range(old_source, old_assignment.value)
        new_start, new_end = node_range(new_source, new_assignment.value)
        old_expression = old_source[old_start:old_end]
        old_expression = old_expression.replace("\r\n", "\n").replace("\r", "\n")
        if newline == "\r\n":
            old_expression = old_expression.replace("\n", "\r\n")
        replacements.append((new_start, new_end, old_expression))
        preserved.append(label)

    merged = new_source
    for start, end, expression in sorted(replacements, reverse=True):
        merged = merged[:start] + expression + merged[end:]
    return merged, preserved, skipped


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    old_source = args.old.read_text(encoding="utf-8-sig")
    new_source = args.new.read_text(encoding="utf-8-sig")
    merged, preserved, skipped = merge(old_source, new_source)
    ast.parse(merged)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(merged, encoding="utf-8", newline="")
    print(
        json.dumps(
            {"output": str(args.output), "preserved": preserved, "structural_defaults": skipped},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
