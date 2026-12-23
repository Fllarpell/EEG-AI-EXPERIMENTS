"""Stratified assignment of the pilot's displayed source labels."""

from __future__ import annotations

import ast
import random
from collections import defaultdict
from dataclasses import replace

from src.data_manager import TaskPayload, task_condition
from src.stimulus_format import ORIGIN_LABELS


def mccabe_score(code: str) -> int:
    """Count decision points in the main Python function."""
    module = ast.parse(code)
    main = next(
        (node for node in module.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))),
        None,
    )
    if main is None:
        raise ValueError("Для расчёта McCabe нужна основная функция.")

    class Decisions(ast.NodeVisitor):
        score = 1

        def generic_visit(self, node: ast.AST) -> None:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                return  # A separate function has its own control flow.
            if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.ExceptHandler)):
                self.score += 1
            elif isinstance(node, ast.BoolOp):
                self.score += len(node.values) - 1
            elif isinstance(node, ast.comprehension):
                self.score += 1 + len(node.ifs)
            elif isinstance(node, ast.Match):
                self.score += sum(
                    case.guard is not None
                    or not isinstance(case.pattern, ast.MatchAs)
                    or case.pattern.pattern is not None
                    for case in node.cases
                )
            super().generic_visit(node)

    decisions = Decisions()
    for statement in main.body:
        decisions.visit(statement)
    return decisions.score


def mccabe_bucket(score: int) -> str:
    if 3 <= score <= 5:
        return "3–5"
    if 6 <= score <= 8:
        return "6–8"
    raise ValueError(f"McCabe {score} вне бакетов 3–5 и 6–8.")


def select_balanced_tasks(tasks: list[TaskPayload], first: TaskPayload) -> list[TaskPayload]:
    """Draw four tasks per bug × complexity pair, then split each by label."""
    groups = defaultdict(list)
    for task in tasks:
        try:
            bucket = mccabe_bucket(mccabe_score(task.code_text))
        except (ValueError, SyntaxError) as exc:
            raise ValueError(f"Пилотное задание {task.task_id}: {exc}") from exc
        groups[task.has_bug, bucket].append(task)

    selected = []
    for has_bug in (False, True):
        for bucket in ("3–5", "6–8"):
            candidates = groups[has_bug, bucket]
            if len(candidates) < 4:
                raise ValueError(
                    f"Для баланса нужно 4 задания в группе has_bug={has_bug}, "
                    f"McCabe {bucket}. Доступно {len(candidates)}."
                )
            if first in candidates:
                picked = [first, *random.sample([task for task in candidates if task != first], 3)]
                random.shuffle(picked)
            else:
                picked = random.sample(candidates, 4)
            for i, label in enumerate(ORIGIN_LABELS.values()):
                selected.extend(
                    replace(
                        task,
                        show_label=True,
                        label_text=label,
                        condition=task_condition(task.origin, task.difficulty, True, task.has_bug),
                    )
                    for task in picked[2 * i:2 * i + 2]
                )

    random.shuffle(selected)
    warm_up = next(task for task in selected if task.task_id == first.task_id)
    return [warm_up, *(task for task in selected if task.task_id != first.task_id)]
