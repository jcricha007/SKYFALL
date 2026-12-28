"""WILLOW producer boundary from transfers.py. Requires the WILLOW package."""
from hashlib import sha256
from .bench import numeric
from .performance import check_source, identity, operating_point


def operating_map(runs, sources, *, throttle, altitude_m, reduction_pct, installed_net):
    if installed_net is not True:
        raise ValueError("Confirm installed net thrust per engine at one common altitude.")
    if not 1 <= len(runs) <= 16 or len(sources) != len(runs):
        raise ValueError("Select 1-16 runs and one original CSV per run.")
    by_digest = {sha256(raw).hexdigest(): raw for raw in sources}
    revision = identity(runs[0])
    nodes = {}
    for run in runs:
        if identity(run) != revision or run["hardware"] != runs[0]["hardware"]:
            raise ValueError("Each run must use the same EDF revision and hardware.")
        check_source(run, by_digest.get(run["source_sha256"], b""))
        point, exact = operating_point(run, throttle)
        speed = point[5]
        if not exact or speed in nodes:
            raise ValueError("Use one recorded throttle shared by all runs and distinct true airspeeds.")
        nodes[speed] = (point[3], run["source_sha256"], run["condition"])
    speeds = sorted(nodes)
    source = (f"WILLOW {revision}. Confirmed installed net per engine. Electric, zero liquid fuel. "
              "Check battery endurance separately. CSV SHA256 and conditions in speed order: " +
              " | ".join(f"{nodes[v][1]} {nodes[v][2]}" for v in speeds))
    if len(source) > 2000:
        raise ValueError("Too much source text for REDPOINT. Select fewer runs.")
    if numeric(reduction_pct, 100) == 100:
        raise ValueError("Use a thrust reduction below 100%.")
    return dict(schema_version=1, name="WILLOW " + revision[7:19], source=source,
                power_setting=f"{throttle}% throttle", basis="per_engine_installed_net",
                altitudes_m=[numeric(altitude_m, 20000)], speeds_m_s=speeds,
                net_thrust_n=[[nodes[v][0] for v in speeds]], fuel_flow_kg_s=[[0.0]*len(nodes)],
                thrust_reduction_fraction=reduction_pct / 100)
