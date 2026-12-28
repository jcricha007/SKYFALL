"""YAML config loading with explicit units.

Every dimensional input carries its unit in the key name (e.g. altitude_ft
or altitude_m, cda_cfd_cm2 or cda_cfd_m2).  Internally everything is SI.
Ambiguous or missing units are hard errors, never guesses.
"""

from dataclasses import dataclass
from typing import Optional

import yaml

from ..aircraft_profile import load_tool_config

from . import constants as c
from .drag import DragModel
from .engine import Engine
from .mission import MissionInputs, Phase

FT_TO_M = 0.3048


class ConfigError(ValueError):
    pass


def _quantity(section: dict, section_name: str, base: str, units: dict,
              required: bool = True, default: Optional[float] = None):
    """Read a value given as one of base_<unit> keys; convert to SI."""
    found = [(key, factor) for unit, factor in units.items()
             for key in [f"{base}_{unit}"] if key in section]
    if len(found) > 1:
        keys = ", ".join(k for k, _ in found)
        raise ConfigError(f"{section_name}: give {base} in exactly one unit "
                          f"(found {keys})")
    if not found:
        if required:
            options = ", ".join(f"{base}_{u}" for u in units)
            raise ConfigError(f"{section_name}: missing {base} (use one of: {options})")
        return default
    key, factor = found[0]
    value = section[key]
    if not isinstance(value, (int, float)):
        raise ConfigError(f"{section_name}: {key} must be a number, got {value!r}")
    return float(value) * factor


def load_config(path: str) -> dict:
    cfg = load_tool_config(path, "transonic_feasibility")
    if not isinstance(cfg, dict):
        raise ConfigError(f"{path}: config must be a YAML mapping")
    return cfg


def parse_engine(cfg: dict) -> Engine:
    if "engine" not in cfg:
        raise ConfigError("config: missing 'engine' section")
    e = cfg["engine"]
    name = e.get("name", "unnamed engine")
    sec = f"engine ({name})"

    # Fuel consumption: mass-flow units directly, or volumetric with density
    fuel = _quantity(e, sec, "fuel_consumption",
                     {"g_min": 1e-3 / 60.0, "kg_min": 1.0 / 60.0,
                      "kg_h": 1.0 / 3600.0},
                     required=False)
    if fuel is None:
        vol_l_min = _quantity(e, sec, "fuel_consumption",
                              {"ml_min": 1e-3, "l_min": 1.0}, required=False)
        if vol_l_min is None:
            raise ConfigError(f"{sec}: missing fuel_consumption (use one of: "
                              "fuel_consumption_g_min, _kg_min, _kg_h, "
                              "_ml_min, _l_min)")
        density = _quantity(e, sec, "fuel_density", {"kg_l": 1.0},
                            required=False,
                            default=c.FUEL_DENSITY_DEFAULT_KG_L)
        fuel = vol_l_min * density / 60.0

    egt = e.get("egt_c")
    if egt is not None and not isinstance(egt, (int, float)):
        raise ConfigError(f"{sec}: egt_c must be a number in °C")

    return Engine(
        name=name,
        diameter_m=_quantity(e, sec, "diameter", {"mm": 1e-3, "m": 1.0}),
        length_m=_quantity(e, sec, "length", {"mm": 1e-3, "m": 1.0}),
        weight_kg=_quantity(e, sec, "weight", {"g": 1e-3, "kg": 1.0}),
        max_rpm=float(e.get("max_rpm") or _fail(f"{sec}: missing max_rpm")),
        static_thrust_n=_quantity(e, sec, "static_thrust",
                                  {"n": 1.0, "kgf": c.G0}),
        fuel_consumption_kg_s=fuel,
        egt_c=float(egt) if egt is not None else None,
        installation_efficiency=float(e.get("installation_efficiency", 1.0)),
        thrust_uncertainty_fraction=float(e.get("thrust_uncertainty_fraction", 0.10)),
    )


def _fail(msg):
    raise ConfigError(msg)


def parse_flight_condition(cfg: dict) -> tuple[float, float]:
    """Returns (mach, altitude_m) of the target condition."""
    if "flight_condition" not in cfg:
        raise ConfigError("config: missing 'flight_condition' section")
    fc = cfg["flight_condition"]
    mach = fc.get("mach")
    if not isinstance(mach, (int, float)) or mach <= 0:
        raise ConfigError("flight_condition: mach must be a positive number")
    alt = _quantity(fc, "flight_condition", "altitude",
                    {"ft": FT_TO_M, "m": 1.0})
    return float(mach), alt


def parse_drag(cfg: dict) -> DragModel:
    if "drag" not in cfg:
        raise ConfigError(
            "config: missing 'drag' section. This tool does not estimate "
            "drag — you must supply CFD results: either cda_cfd_cm2 / "
            "cda_cfd_m2 (peak C_D·A over M 0.90–1.05), or cd plus "
            "reference_area_cm2 / reference_area_m2.")
    d = cfg["drag"]
    cda = _quantity(d, "drag", "cda_cfd", {"cm2": 1e-4, "m2": 1.0},
                    required=False)
    cd = d.get("cd")
    if cda is not None and cd is not None:
        raise ConfigError("drag: give either cda_cfd or cd + reference_area, "
                          "not both")
    if cda is None:
        if cd is None:
            raise ConfigError(
                "drag: no CFD drag supplied. This tool does not estimate "
                "C_D — supply cda_cfd_cm2 / cda_cfd_m2, or cd plus "
                "reference_area_cm2 / reference_area_m2 from your CFD "
                "results.")
        if not isinstance(cd, (int, float)) or cd <= 0:
            raise ConfigError("drag: cd must be a positive number")
        ref = _quantity(d, "drag", "reference_area",
                        {"cm2": 1e-4, "m2": 1.0}, required=False)
        if ref is None:
            raise ConfigError(
                "drag: cd given without its reference area. A bare C_D is "
                "ambiguous — add reference_area_cm2 or reference_area_m2 "
                "(the area your CFD C_D is normalized by).")
        cda = float(cd) * ref
    if cda <= 0:
        raise ConfigError("drag: C_D·A must be positive")
    return DragModel(cda_cfd_m2=cda)


def parse_mission(cfg: dict, engine: Engine, target_mach: float,
                  target_altitude_m: float) -> Optional[MissionInputs]:
    if "mission" not in cfg:
        return None
    m = cfg["mission"]
    sec = "mission"

    if "engine_weight_included" not in m:
        raise ConfigError(
            "mission: set engine_weight_included: true/false — does "
            "dry_mass already include the engine weight? (true = it does; "
            "false = the tool adds the engine weight from the engine entry)")
    dry = _quantity(m, sec, "dry_mass", {"g": 1e-3, "kg": 1.0})
    if not m["engine_weight_included"]:
        dry += engine.weight_kg

    launch = _quantity(m, sec, "launch_speed",
                       {"m_s": 1.0, "km_h": 1.0 / 3.6})
    hold = _quantity(m, sec, "hold_duration", {"s": 1.0, "min": 60.0})

    phases_cfg = m.get("phases")
    if not isinstance(phases_cfg, list) or not phases_cfg:
        raise ConfigError("mission: 'phases' must be a non-empty list")

    phases = []
    n_sprints = 0
    for i, p in enumerate(phases_cfg):
        pname = p.get("name", f"phase {i + 1}")
        psec = f"mission phase '{pname}'"
        alt = _quantity(p, psec, "altitude", {"ft": FT_TO_M, "m": 1.0},
                        required=False)
        if p.get("type") == "sprint":
            n_sprints += 1
            start_mach = p.get("start_mach")
            if start_mach is not None and not isinstance(start_mach, (int, float)):
                raise ConfigError(f"{psec}: start_mach must be a number")
            phases.append(Phase(name=pname, is_sprint=True, altitude_m=alt,
                                start_mach=start_mach))
            continue
        if "throttle_pct" in p:
            raise ConfigError(f"{psec}: 'throttle_pct' was renamed to "
                              "'thrust_pct' (% of max thrust, applied "
                              "linearly to thrust and fuel flow)")
        thrust_pct = p.get("thrust_pct")
        if not isinstance(thrust_pct, (int, float)) or not 0 < thrust_pct <= 100:
            raise ConfigError(f"{psec}: thrust_pct must be in (0, 100]")
        duration = _quantity(p, psec, "duration", {"s": 1.0, "min": 60.0})
        mach = p.get("mach", 0.0)
        if not isinstance(mach, (int, float)) or mach < 0:
            raise ConfigError(f"{psec}: mach must be a non-negative number")
        phases.append(Phase(name=pname, thrust_frac=thrust_pct / 100.0,
                            duration_s=duration, altitude_m=alt,
                            mach=float(mach)))
    if n_sprints != 1:
        raise ConfigError(f"mission: exactly one phase with type: sprint is "
                          f"required (found {n_sprints})")

    return MissionInputs(
        launch_speed_m_s=launch, dry_mass_kg=dry,
        target_mach=float(m.get("target_mach", target_mach)),
        target_altitude_m=target_altitude_m,
        hold_duration_s=hold, phases=phases,
    )

