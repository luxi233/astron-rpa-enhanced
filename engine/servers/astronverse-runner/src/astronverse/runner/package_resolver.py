"""Formal RPA package dependency graph resolver with SemVer ranges, cycle detection, conflict diagnosis & topological sort."""

from __future__ import annotations

import re
from collections import deque
from typing import Any

_SEMVER_RE = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?")


def parse_semver(version: str) -> tuple[int, int, int]:
    m = _SEMVER_RE.match(str(version or "").strip())
    if not m:
        raise ValueError(f"Invalid SemVer version: {version!r}")
    return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))


def satisfies_constraint(version: str, constraint: str) -> bool:
    """Evaluate a SemVer version against comma-separated range clauses (=, >=, <=, >, <, ^, ~, *)."""
    ver = parse_semver(version)
    raw = str(constraint or "*").strip()
    if not raw or raw == "*":
        return True
    for clause in [c.strip() for c in raw.split(",") if c.strip()]:
        if clause == "*":
            continue
        if clause.startswith("^"):
            base = parse_semver(clause[1:])
            if base[0] > 0:
                upper = (base[0] + 1, 0, 0)
            elif base[1] > 0:
                upper = (0, base[1] + 1, 0)
            else:
                upper = (0, 0, base[2] + 1)
            if not (base <= ver < upper):
                return False
        elif clause.startswith("~"):
            base = parse_semver(clause[1:])
            upper = (base[0], base[1] + 1, 0)
            if not (base <= ver < upper):
                return False
        elif clause.startswith(">="):
            if not (ver >= parse_semver(clause[2:])):
                return False
        elif clause.startswith("<="):
            if not (ver <= parse_semver(clause[2:])):
                return False
        elif clause.startswith("=="):
            if not (ver == parse_semver(clause[2:])):
                return False
        elif clause.startswith("!="):
            if ver == parse_semver(clause[2:]):
                return False
        elif clause.startswith(">"):
            if not (ver > parse_semver(clause[1:])):
                return False
        elif clause.startswith("<"):
            if not (ver < parse_semver(clause[1:])):
                return False
        elif clause.startswith("="):
            if not (ver == parse_semver(clause[1:])):
                return False
        else:
            if not (ver == parse_semver(clause)):
                return False
    return True


class RpaPackageDependencyResolver:
    """Resolves reusable RPA package dependency graphs, detecting missing packages, cycles, client mismatch, and version conflicts."""

    @staticmethod
    def resolve(
        root_dependencies: dict[str, str],
        registry_packages: list[dict[str, Any]],
        client_version: str = "1.1.8",
    ) -> dict[str, Any]:
        """Resolve dependencies and return topological install order or structured conflict/cycle diagnostics."""
        # Group available registry releases by package name sorted descending by SemVer
        catalog: dict[str, list[dict[str, Any]]] = {}
        for pkg in registry_packages or []:
            if not isinstance(pkg, dict) or not pkg.get("name") or not pkg.get("version"):
                continue
            catalog.setdefault(str(pkg["name"]), []).append(pkg)
        for name in catalog:
            catalog[name].sort(key=lambda x: parse_semver(str(x["version"])), reverse=True)

        # Accumulate constraints per package from all requesters
        constraints_by_pkg: dict[str, list[tuple[str, str]]] = {}
        queue: deque[tuple[str, str, str]] = deque()
        for pkg_name, ver_range in (root_dependencies or {}).items():
            queue.append(("__root__", str(pkg_name), str(ver_range or "*")))

        selected: dict[str, dict[str, Any]] = {}
        edges: dict[str, list[str]] = {}
        errors: list[dict[str, Any]] = []
        visited_edges: set[tuple[str, str, str]] = set()

        while queue:
            requester, pkg_name, ver_range = queue.popleft()
            edge_sig = (requester, pkg_name, ver_range)
            if edge_sig in visited_edges:
                continue
            visited_edges.add(edge_sig)

            constraints_by_pkg.setdefault(pkg_name, []).append((requester, ver_range))
            releases = catalog.get(pkg_name)
            if not releases:
                errors.append({"code": "package_not_found", "package": pkg_name, "requested_by": requester, "constraint": ver_range})
                continue

            # Find highest version satisfying ALL constraints gathered so far AND client compatibility
            all_constraints = constraints_by_pkg[pkg_name]
            compatible_by_ver = [
                rel for rel in releases if all(satisfies_constraint(str(rel["version"]), c) for _, c in all_constraints)
            ]
            if not compatible_by_ver:
                errors.append(
                    {
                        "code": "dependency_conflict",
                        "package": pkg_name,
                        "constraints": [{"requested_by": r, "constraint": c} for r, c in all_constraints],
                        "available_versions": [str(rel["version"]) for rel in releases],
                    }
                )
                continue

            client_compat = [
                rel
                for rel in compatible_by_ver
                if not rel.get("min_client_version")
                or parse_semver(client_version) >= parse_semver(str(rel["min_client_version"]))
            ]
            if not client_compat:
                errors.append(
                    {
                        "code": "incompatible_with_client",
                        "package": pkg_name,
                        "client_version": client_version,
                        "min_client_versions": [str(rel.get("min_client_version")) for rel in compatible_by_ver],
                    }
                )
                continue

            chosen = client_compat[0]
            prev = selected.get(pkg_name)
            selected[pkg_name] = chosen
            deps = chosen.get("dependencies") or {}
            edges[pkg_name] = list(deps.keys())
            if prev is None or prev["version"] != chosen["version"]:
                for dep_name, dep_range in deps.items():
                    queue.append((f"{pkg_name}@{chosen['version']}", str(dep_name), str(dep_range or "*")))

        # Detect cycles using 3-color DFS
        color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
        path_stack: list[str] = []
        cycles: list[list[str]] = []

        def _dfs(node: str) -> None:
            color[node] = 1
            path_stack.append(node)
            for nxt in edges.get(node, []):
                if nxt not in selected:
                    continue
                st = color.get(nxt, 0)
                if st == 1:
                    idx = path_stack.index(nxt)
                    cycles.append(path_stack[idx:] + [nxt])
                elif st == 0:
                    _dfs(nxt)
            path_stack.pop()
            color[node] = 2

        for pkg_name in sorted(selected.keys()):
            if color.get(pkg_name, 0) == 0:
                _dfs(pkg_name)

        for cyc in cycles:
            errors.append({"code": "cycle_dependency", "cycle": cyc, "path": " -> ".join(cyc)})

        # Kahn topological sort (dependencies installed before dependents)
        install_order: list[dict[str, str]] = []
        if not cycles:
            indeg: dict[str, int] = {k: 0 for k in selected}
            rev_adj: dict[str, list[str]] = {k: [] for k in selected}
            for pkg_name, dep_list in edges.items():
                if pkg_name not in selected:
                    continue
                for dep in dep_list:
                    if dep in selected:
                        rev_adj[dep].append(pkg_name)
                        indeg[pkg_name] += 1
            ready = deque(sorted(k for k, d in indeg.items() if d == 0))
            while ready:
                cur = ready.popleft()
                install_order.append({"name": cur, "version": str(selected[cur]["version"])})
                for nxt in sorted(rev_adj[cur]):
                    indeg[nxt] -= 1
                    if indeg[nxt] == 0:
                        ready.append(nxt)

        return {
            "ok": len(errors) == 0,
            "client_version": client_version,
            "resolved_count": len(selected),
            "resolved": {k: str(v["version"]) for k, v in sorted(selected.items())},
            "install_order": install_order,
            "cycle_count": len(cycles),
            "cycles": cycles,
            "error_count": len(errors),
            "errors": errors,
        }
