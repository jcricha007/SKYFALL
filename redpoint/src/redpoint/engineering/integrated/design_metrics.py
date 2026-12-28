"""Read-only quantities from the current geometry and stated flight condition."""
import math

from ..atmosphere import STANDARD_GRAVITY_M_S2, standard_atmosphere


def aerodynamic_metrics(project, model):
    metadata = model.metadata
    area = float(metadata["wing_exposed_area_m2"])
    span = float(metadata["wing_span_m"])
    state = standard_atmosphere(project["flight_condition"]["altitude_m"])
    mach = float(project["flight_condition"]["mach"])
    mass = float(project["aircraft"]["design_mass_kg"])
    if not math.isfinite(mach) or mach < 0 or not math.isfinite(mass) or mass <= 0:
        raise ValueError("Design Mach must be nonnegative and design mass must be positive.")
    speed = mach*state.speed_of_sound_m_s
    q = .5*state.density_kg_m3*speed**2
    return dict(reference_area_m2=area, span_m=span, aspect_ratio=span**2/area,
                mean_aerodynamic_chord_m=metadata["wing_mac_m"],
                fuselage_planform_area_m2=metadata["fuselage_planform_area_m2"],
                true_airspeed_m_s=speed, dynamic_pressure_pa=q,
                wing_loading_n_m2=mass*STANDARD_GRAVITY_M_S2/area,
                required_cl=mass*STANDARD_GRAVITY_M_S2/(q*area) if q > 0 else None)


def aerodynamic_summary(project, model):
    data = aerodynamic_metrics(project, model)
    cl = "unavailable at zero airspeed" if data["required_cl"] is None else f"{data['required_cl']:.4g}"
    return (f"Exposed reference area {data['reference_area_m2']:.5g} m² · span {data['span_m']:.5g} m\n"
            f"AR {data['aspect_ratio']:.4g} · MAC {data['mean_aerodynamic_chord_m']:.5g} m\n"
            f"Fuselage top-view projected area {data['fuselage_planform_area_m2']:.5g} m²\n"
            f"Design TAS {data['true_airspeed_m_s']:.5g} m/s · q {data['dynamic_pressure_pa']:.5g} Pa\n"
            f"Wing loading {data['wing_loading_n_m2']:.5g} N/m² · required CL at 1 g: {cl}\n"
            "Calculated from this draft and ISA. Required CL is a force-balance demand, not predicted lift.\n"
            "CD₀, CLmax and efficiency require aerodynamic source data; use Performance Cases for captured lift/drag reports.")
