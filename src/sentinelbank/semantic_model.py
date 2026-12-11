"""
Check the Power BI semantic model against the Warehouse DDL (ADR-006).

Reads the subset of TMDL this repo uses, with no Fabric or Power BI needed.
It does not run DAX: it checks that everything the model names exists and that
the security design holds.

    from sentinelbank.semantic_model import check_model

    problems = check_model(model_dir, ddl_files)   # [] when the model is sound
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

EVALUATION_FOLDER = "Model evaluation"
TMDL_TYPES = {   # T-SQL type -> TMDL dataType
    "INT": "int64", "BIGINT": "int64", "SMALLINT": "int64", "BIT": "boolean",
    "DATE": "dateTime", "DATETIME2": "dateTime", "FLOAT": "double",
    # Not TMDL decimal: it keeps 4 decimals and Bitcoin amounts need more (ADR-002).
    "DECIMAL": "double",
    "VARCHAR": "string", "CHAR": "string",
}

_COLUMN_REF = re.compile(r"(\w+)\[([^\]]+)\]")
_MEASURE_REF = re.compile(r"(?<!\w)\[([^\]]+)\]")


@dataclass
class Node:
    """One TMDL line with the lines indented below it."""

    text: str
    children: list["Node"] = field(default_factory=list)

    def prop(self, name: str) -> str | None:
        for c in self.children:
            key, sep, value = c.text.partition(":")
            if sep and key == name:
                return value.strip()
        return None

    def objects(self, kind: str) -> dict[str, "Node"]:
        """Children such as `column x`, by name without quotes."""
        out = {}
        for c in self.children:
            m = re.match(rf"{kind} (?:'([^']+)'|([^\s=]+))", c.text)
            if m:
                out[m[1] or m[2]] = c
        return out

    def expression(self) -> str:
        """DAX after `=`, on the same line or on the lines two levels deeper."""
        return "\n".join([self.text.partition("=")[2].strip(), *(c.text for c in self.children if c.text.startswith("\x00"))]).strip()


def parse_tmdl(text: str) -> Node:
    root = Node("")
    stack = [(-1, root)]
    for number, line in enumerate(text.splitlines(), 1):
        body = line.lstrip("\t")
        if not body.strip() or body.startswith("///"):
            continue
        if body.startswith(" "):
            raise ValueError(f"line {number}: indent with tabs, not spaces")
        depth = len(line) - len(body)
        # An expression block sits two or more levels below its object.
        owner_depth, owner = next((d, n) for d, n in reversed(stack) if d < depth)
        if depth >= owner_depth + 2:
            owner.children.append(Node("\x00" + body))
            continue
        while stack[-1][0] >= depth:
            stack.pop()
        node = Node(body.rstrip())
        stack[-1][1].children.append(node)
        stack.append((depth, node))
    return root


def parse_ddl(text: str) -> dict[str, dict[str, str]]:
    """{table: {column: SQL type}} for every CREATE TABLE gold.*"""
    return {
        m[1]: dict(re.findall(r"^\s+\[?(\w+)\]?\s+([A-Z]+[0-9]?)", m[2], re.MULTILINE))
        for m in re.finditer(r"CREATE TABLE gold\.(\w+)\s*\((.*?)\n\s*\);", text, re.DOTALL)
    }


def parse_primary_keys(text: str) -> dict[str, list[str]]:
    found = re.findall(r"ALTER TABLE gold\.(\w+) ADD CONSTRAINT \w+\s+PRIMARY KEY NONCLUSTERED \(([^)]+)\)", text)
    return {table: [c.strip() for c in cols.split(",")] for table, cols in found}


def check_model(model_dir: Path, ddl_files: list[Path]) -> list[str]:
    """Every problem found, as readable text."""
    definition = Path(model_dir) / "definition"
    ddl = "\n".join(Path(p).read_text(encoding="utf-8") for p in ddl_files)
    schema, keys = parse_ddl(ddl), parse_primary_keys(ddl)
    problems: list[str] = []

    tables: dict[str, Node] = {}
    for path in sorted((definition / "tables").glob("*.tmdl")):
        tables.update(parse_tmdl(path.read_text(encoding="utf-8")).objects("table"))
    columns = {t: node.objects("column") for t, node in tables.items()}
    measures = {name: m for node in tables.values() for name, m in node.objects("measure").items()}

    # Tables and columns against the DDL.
    for t in sorted(set(schema) ^ set(tables)):
        problems.append(f"table {t}: only in the {'DDL' if t in schema else 'model'}")
    for t in sorted(set(schema) & set(tables)):
        for c in sorted(set(schema[t]) ^ set(columns[t])):
            problems.append(f"{t}[{c}]: only in the {'DDL' if c in schema[t] else 'model'}")
        for c in sorted(set(schema[t]) & set(columns[t])):
            want, got = TMDL_TYPES.get(schema[t][c]), columns[t][c].prop("dataType")
            if got != want:
                problems.append(f"{t}[{c}]: dataType {got}, expected {want} for {schema[t][c]}")
            if columns[t][c].prop("sourceColumn") != c:
                problems.append(f"{t}[{c}]: sourceColumn is {columns[t][c].prop('sourceColumn')}")
        partition = next(iter(tables[t].objects("partition").values()), None)
        source = next((n for n in partition.children if n.text == "source"), None) if partition else None
        if not source or partition.prop("mode") != "directLake" or (source.prop("schemaName"), source.prop("entityName")) != ("gold", t):
            problems.append(f"table {t}: partition is not Direct Lake on gold.{t}")

    def check_dax(where: str, dax: str) -> None:
        for t, c in _COLUMN_REF.findall(dax):
            if c not in columns.get(t, {}):
                problems.append(f"{where}: unknown column {t}[{c}]")
        for name in _MEASURE_REF.findall(dax):
            if name not in measures:
                problems.append(f"{where}: unknown measure [{name}]")
        for t in re.findall(r"COUNTROWS\((\w+)\)", dax):
            if t not in tables:
                problems.append(f"{where}: unknown table {t}")

    for name, m in measures.items():
        check_dax(f"measure {name}", m.expression())

    # Relationships end on a primary key, with at most one path between two tables.
    edges: dict[str, list[str]] = {}
    for name, rel in parse_tmdl((definition / "relationships.tmdl").read_text(encoding="utf-8")).objects("relationship").items():
        (ft, fc), (tt, tc) = (tuple((rel.prop(p) or ".").split(".", 1)) for p in ("fromColumn", "toColumn"))
        for t, c in ((ft, fc), (tt, tc)):
            if c not in columns.get(t, {}):
                problems.append(f"relationship {name}: unknown column {t}[{c}]")
        if keys.get(tt) != [tc]:
            problems.append(f"relationship {name}: {tt}[{tc}] is not the primary key")
        edges.setdefault(tt, []).append(ft)

    def reach(t: str) -> list[str]:
        return [x for child in edges.get(t, []) for x in [child, *reach(child)]]

    for t in edges:
        for target, n in Counter(reach(t)).items():
            if n > 1:
                problems.append(f"{n} filter paths from {t} to {target}")

    # Roles.
    hidden: set[tuple[str, str]] = set()
    restricted: list[tuple[str, set[tuple[str, str]]]] = []
    for path in sorted((definition / "roles").glob("*.tmdl")):
        for role, node in parse_tmdl(path.read_text(encoding="utf-8")).objects("role").items():
            permissions = node.objects("tablePermission")
            mine: set[tuple[str, str]] = set()
            for t, permission in permissions.items():
                if t not in tables:
                    problems.append(f"role {role}: unknown table {t}")
                check_dax(f"role {role}", permission.expression())
                for c, cp in permission.objects("columnPermission").items():
                    if c not in columns.get(t, {}):
                        problems.append(f"role {role}: unknown column {t}[{c}]")
                    if cp.expression() == "none":
                        mine.add((t, c))
            hidden |= mine
            if permissions:
                restricted.append((role, mine))
                if "security_user_bank" not in permissions:
                    problems.append(f"role {role}: can read security_user_bank")
    labels = {(t, "is_suspicious") for t in columns if "is_suspicious" in columns[t]}
    for role, mine in restricted:
        for t, c in sorted(labels - mine):
            problems.append(f"role {role}: {t}[{c}] is visible")

    # A measure that reaches a hidden column fails for restricted roles.
    def reads_hidden(name: str, seen: frozenset[str] = frozenset()) -> bool:
        if name in seen or name not in measures:
            return False
        dax = measures[name].expression()
        return any(ref in hidden for ref in _COLUMN_REF.findall(dax)) or any(
            reads_hidden(ref, seen | {name}) for ref in _MEASURE_REF.findall(dax))

    for name, m in measures.items():
        if reads_hidden(name) and m.prop("displayFolder") != EVALUATION_FOLDER:
            problems.append(f"measure {name}: reads a hidden column outside the '{EVALUATION_FOLDER}' folder")
    return problems
