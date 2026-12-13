"""
Deployment helpers (ADR-008): settings per environment, a local rendering of
parameter.yml that mirrors fabric-cicd's find_replace, and T-SQL batches.

Nothing here talks to Fabric; scripts/deploy_fabric.py does.

    settings = read_settings("DEV", os.environ)
    render_items(Path("powerbi"), out_dir, "DEV", os.environ)   # raises on any gap
"""

from __future__ import annotations

import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

import yaml

ENVIRONMENTS = ("DEV", "PROD")
ENV_PREFIX = "$ENV:"
PLACEHOLDER = re.compile(r"<[a-z][a-z0-9]*(?:-[a-z0-9]+)+>")   # e.g. <warehouse-sql-endpoint>
RENDERED_SUFFIXES = {".tmdl", ".json", ".pbism", ".pbir", ".platform"}
SUPPORTED_KEYS = {"find_value", "replace_value", "item_type", "file_path"}
ENDPOINT = re.compile(r"^[a-z0-9-]+\.datawarehouse\.fabric\.microsoft\.com$")


class DeployError(ValueError):
    """A deployment input is missing or wrong. Messages never include values."""


@dataclass(frozen=True)
class Settings:
    environment: str
    workspace_id: str
    sql_endpoint: str
    warehouse: str


def variable(environment: str, name: str) -> str:
    return f"SENTINELBANK_{environment}_{name}"


def read_settings(environment: str, environ: Mapping[str, str]) -> Settings:
    """Settings for one environment from environment variables, checked for shape."""
    environment = environment.upper()
    if environment not in ENVIRONMENTS:
        raise DeployError(f"Unknown environment {environment!r}; use one of {', '.join(ENVIRONMENTS)}")
    names = {key: variable(environment, key.upper()) for key in ("workspace_id", "sql_endpoint", "warehouse")}
    missing = [v for v in names.values() if not environ.get(v, "").strip()]
    if missing:
        raise DeployError(f"Set these environment variables: {', '.join(missing)}")
    values = {key: environ[v].strip() for key, v in names.items()}
    try:
        uuid.UUID(values["workspace_id"])
    except ValueError:
        raise DeployError(f"{names['workspace_id']} is not a workspace ID (GUID)") from None
    if not ENDPOINT.match(values["sql_endpoint"].lower()):
        raise DeployError(f"{names['sql_endpoint']} is not a Fabric SQL endpoint (*.datawarehouse.fabric.microsoft.com)")
    if not re.fullmatch(r"[\w -]{1,128}", values["warehouse"]):
        raise DeployError(f"{names['warehouse']} is not a valid Warehouse name")
    return Settings(environment, **values)


def load_parameters(path: Path) -> list[dict]:
    """find_replace entries from parameter.yml, limited to the keys the dry run understands."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    unsupported = sorted(set(data) - {"find_replace"})
    if unsupported:
        raise DeployError(f"parameter.yml sections not checked by the dry run: {unsupported}")
    entries = data.get("find_replace") or []
    for i, entry in enumerate(entries):
        extra = sorted(set(entry) - SUPPORTED_KEYS)
        if extra or not {"find_value", "replace_value"} <= set(entry):
            raise DeployError(f"find_replace entry {i}: needs find_value and replace_value; unsupported keys {extra}")
        missing = [e for e in ENVIRONMENTS if e not in entry["replace_value"]]
        if missing:
            raise DeployError(f"find_replace entry {i} ({entry['find_value']}): no value for {', '.join(missing)}")
    return entries


def resolve(value: str, environ: Mapping[str, str]) -> str:
    """Replace each $ENV:NAME with its environment variable; a missing one is an error."""
    def one(match: re.Match) -> str:
        if match[1] not in environ:
            raise DeployError(f"Environment variable {match[1]} is not set")
        return environ[match[1]]
    return re.sub(rf"{re.escape(ENV_PREFIX)}(\w+)", one, str(value))


def render_items(repository: Path, out: Path, environment: str, environ: Mapping[str, str]) -> list[Path]:
    """
    Copy the item folder to out, apply parameter.yml for one environment, and
    fail if any <placeholder> is left. Returns the files that changed.
    """
    environment = environment.upper()
    entries = load_parameters(Path(repository) / "parameter.yml")
    shutil.copytree(repository, out, dirs_exist_ok=True)
    changed: list[Path] = []
    for entry in entries:
        targets = [out / entry["file_path"]] if entry.get("file_path") else sorted(out.rglob("*"))
        targets = [t for t in targets if t.is_file() and t.suffix in RENDERED_SUFFIXES]
        if entry.get("item_type"):
            targets = [t for t in targets if any(p.endswith("." + entry["item_type"]) for p in t.relative_to(out).parts)]
        hit = False
        for target in targets:
            text = target.read_text(encoding="utf-8")
            if entry["find_value"] in text:
                target.write_text(text.replace(entry["find_value"], resolve(entry["replace_value"][environment], environ)), encoding="utf-8")
                changed.append(target)
                hit = True
        if not hit:
            raise DeployError(f"find_value {entry['find_value']!r} matches no file")

    left = [f"{p.relative_to(out)}: {m}" for p in sorted(out.rglob("*"))
            if p.is_file() and p.suffix in RENDERED_SUFFIXES for m in PLACEHOLDER.findall(p.read_text(encoding="utf-8"))]
    if left:
        raise DeployError(f"Placeholders left after parameter.yml for {environment}: {'; '.join(left)}")
    return sorted(set(changed))


def sql_batches(text: str) -> list[str]:
    """T-SQL split on GO lines, as SSMS and sqlcmd do; empty batches dropped."""
    parts = re.split(r"^\s*GO\s*(?:--.*)?$", text, flags=re.IGNORECASE | re.MULTILINE)
    return [p.strip() for p in parts if re.sub(r"/\*.*?\*/|--[^\n]*", "", p, flags=re.DOTALL).strip()]
