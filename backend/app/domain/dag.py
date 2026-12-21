"""Curriculum prerequisite DAG validation via 3-color DFS."""

from collections.abc import Mapping, Sequence


class DagValidationError(ValueError):
    """Raised when prerequisite edges violate subject-scoped DAG invariants."""


def validate_prerequisites_dag(
    edges: Mapping[str, Sequence[str]],
    subject_nodes: set[str],
) -> None:
    for node, prereqs in edges.items():
        if node not in subject_nodes:
            raise DagValidationError(f"Subtopic '{node}' is not in this subject.")
        for prereq in prereqs:
            if prereq == node:
                raise DagValidationError(f"Subtopic '{node}' cannot have a self prerequisite.")
            if prereq not in subject_nodes:
                raise DagValidationError(
                    f"Prerequisite '{prereq}' for '{node}' is not in this subject."
                )

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str) -> None:
        if node in visiting:
            raise DagValidationError(f"Prerequisite cycle detected involving '{node}'.")
        if node in visited:
            return
        visiting.add(node)
        for prereq in edges.get(node, ()):
            visit(prereq)
        visiting.remove(node)
        visited.add(node)

    for node in sorted(subject_nodes):
        visit(node)
