"""Composable user-defined aircraft profiles shared by PRISM tools.

An aircraft profile is a YAML mapping with reusable ``variables`` and a
``tools`` mapping.  Each tool receives only its named override block, so
analysis-specific settings remain in the tool configuration.  Profile values
win over the tool configuration.  A mapping containing ``"*"`` can be applied
to every item of a list, which is useful for nozzle cases and mission phases.

Profiles can be selected in three ways, in descending precedence:

1. an explicit path passed by the caller;
2. the ``PRISM_AIRCRAFT_PROFILE`` environment variable (used by the launcher);
3. an ``aircraft_profile`` path in the tool configuration.

Tool configurations without a profile remain fully backward compatible.
"""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import re
from typing import Any, Mapping

import yaml


SCHEMA_VERSION = 1
AIRCRAFT_PROFILE_ENV = "PRISM_AIRCRAFT_PROFILE"
_FULL_VARIABLE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_.-]*)\}$")
_VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_.-]*)\}")


class AircraftProfileError(ValueError):
    """Raised when an aircraft profile cannot be resolved or applied."""


def _read_mapping(path: Path, label: str) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise AircraftProfileError(f"{label} does not exist: {path}") from exc
    except OSError as exc:
        raise AircraftProfileError(f"Unable to read {label.lower()} {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise AircraftProfileError(f"Invalid YAML in {label.lower()} {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise AircraftProfileError(f"{label} root must be a mapping: {path}")
    return data


def load_aircraft_profile(path: str | Path) -> dict[str, Any]:
    """Load and validate one user-defined aircraft profile."""

    profile_path = Path(path).expanduser().resolve()
    profile = _read_mapping(profile_path, "Aircraft profile")
    version = int(profile.get("schema_version", SCHEMA_VERSION))
    if version != SCHEMA_VERSION:
        raise AircraftProfileError(
            f"Unsupported aircraft profile schema_version {version}; expected {SCHEMA_VERSION}."
        )
    name = str(profile.get("name", "")).strip()
    if not name:
        raise AircraftProfileError("Aircraft profile name cannot be blank.")
    variables = profile.get("variables", {})
    tools = profile.get("tools", {})
    if not isinstance(variables, Mapping):
        raise AircraftProfileError("Aircraft profile variables must be a mapping.")
    if not isinstance(tools, Mapping):
        raise AircraftProfileError("Aircraft profile tools must be a mapping.")
    for tool_id, overrides in tools.items():
        if not str(tool_id).strip() or not isinstance(overrides, Mapping):
            raise AircraftProfileError(
                "Every aircraft profile tool entry must have a name and mapping value."
            )
    normalized = deepcopy(profile)
    normalized["schema_version"] = SCHEMA_VERSION
    normalized["name"] = name
    normalized["variables"] = dict(variables)
    normalized["tools"] = dict(tools)
    normalized["_path"] = str(profile_path)
    return normalized


def _lookup_variable(variables: Mapping[str, Any], name: str) -> Any:
    value: Any = variables
    for segment in name.split("."):
        if not isinstance(value, Mapping) or segment not in value:
            raise AircraftProfileError(f"Aircraft profile variable is not defined: {name}")
        value = value[segment]
    return deepcopy(value)


def _substitute(value: Any, variables: Mapping[str, Any]) -> Any:
    if isinstance(value, Mapping):
        return {key: _substitute(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [_substitute(item, variables) for item in value]
    if not isinstance(value, str):
        return deepcopy(value)
    full = _FULL_VARIABLE.fullmatch(value)
    if full:
        return _lookup_variable(variables, full.group(1))

    def replacement(match: re.Match[str]) -> str:
        return str(_lookup_variable(variables, match.group(1)))

    return _VARIABLE.sub(replacement, value)


def _deep_merge(base: Any, override: Any, path: str = "") -> Any:
    """Merge override into base, supporting ``{"*": ...}`` for lists."""

    if isinstance(base, list) and isinstance(override, Mapping) and "*" in override:
        extra = set(override) - {"*"}
        if extra:
            raise AircraftProfileError(
                f"List wildcard at {path or '<root>'} cannot be combined with keys {sorted(extra)}."
            )
        return [
            _deep_merge(item, override["*"], f"{path}[{index}]")
            for index, item in enumerate(base)
        ]
    if isinstance(base, Mapping) and isinstance(override, Mapping):
        merged = deepcopy(dict(base))
        for key, value in override.items():
            child_path = f"{path}.{key}" if path else str(key)
            merged[key] = (
                _deep_merge(merged[key], value, child_path)
                if key in merged
                else deepcopy(value)
            )
        return merged
    return deepcopy(override)


def _selected_profile_path(
    config: Mapping[str, Any],
    config_path: Path,
    explicit_profile: str | Path | None,
) -> Path | None:
    if explicit_profile is not None:
        selected = Path(explicit_profile).expanduser()
        return selected.resolve()
    environment = os.environ.get(AIRCRAFT_PROFILE_ENV, "").strip()
    if environment:
        return Path(environment).expanduser().resolve()
    reference = config.get("aircraft_profile")
    if reference is None or not str(reference).strip():
        return None
    selected = Path(str(reference)).expanduser()
    if not selected.is_absolute():
        selected = config_path.parent / selected
    return selected.resolve()


def apply_aircraft_profile(
    config: Mapping[str, Any],
    *,
    tool_id: str,
    config_path: str | Path,
    profile_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return a tool configuration with the selected aircraft overrides applied."""

    if not isinstance(config, Mapping):
        raise AircraftProfileError("Tool configuration root must be a mapping.")
    source_path = Path(config_path).expanduser().resolve()
    selected = _selected_profile_path(config, source_path, profile_path)
    if selected is None:
        return deepcopy(dict(config))
    profile = load_aircraft_profile(selected)
    raw_override = profile["tools"].get(tool_id)
    if raw_override is None:
        return deepcopy(dict(config))
    override = _substitute(raw_override, profile["variables"])
    merged = _deep_merge(dict(config), override)
    return merged


def load_tool_config(
    path: str | Path,
    tool_id: str,
    *,
    profile_path: str | Path | None = None,
) -> dict[str, Any]:
    """Load YAML and apply an optional shared aircraft profile."""

    config_path = Path(path).expanduser().resolve()
    config = _read_mapping(config_path, "Tool configuration")
    return apply_aircraft_profile(
        config,
        tool_id=tool_id,
        config_path=config_path,
        profile_path=profile_path,
    )


def set_active_aircraft_profile(path: str | Path | None) -> dict[str, Any] | None:
    """Set or clear the process-wide profile used by the desktop launcher."""

    if path is None or not str(path).strip():
        os.environ.pop(AIRCRAFT_PROFILE_ENV, None)
        return None
    profile = load_aircraft_profile(path)
    os.environ[AIRCRAFT_PROFILE_ENV] = profile["_path"]
    return profile


def active_aircraft_profile() -> dict[str, Any] | None:
    """Return the environment-selected profile, if any."""

    selected = os.environ.get(AIRCRAFT_PROFILE_ENV, "").strip()
    return None if not selected else load_aircraft_profile(selected)

