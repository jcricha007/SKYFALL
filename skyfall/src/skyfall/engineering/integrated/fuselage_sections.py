"""Fuselage section selection, separate from its longitudinal profile."""


def base_planform(fuselage):
    value = fuselage.get('base_planform','circle')
    if value not in {'circle','rectangle'}:
        raise ValueError('Fuselage Base planform must be Circle or Rectangle.')
    return value


def elliptical_station(station):
    """Use one axial size factor for both axes, with symmetric top/bottom."""
    scale = float(station['width_fraction'])
    return dict(station,upper_fraction=scale/2,lower_fraction=scale/2,shape_exponent=2.)


def fuselage_planform_area(project):
    """Projected top-view body silhouette, excluding wings and appendages."""
    from .fuselage_envelope import envelope_from_project
    from .geometry import _fuselage_station_definitions
    envelope = envelope_from_project(project)
    if envelope is not None:
        # Integral of each degree-seven width polynomial is the mean of its
        # Bezier controls times length, exactly; independent of display samples.
        return sum((b-a)*sum(2*row[1] for row in controls)/len(controls)
                   for a,b,controls in envelope.segments())
    stations = _fuselage_station_definitions(project)
    body = project["aircraft"]
    return float(body["body_length_m"])*float(body["body_width_m"])*sum(
        (float(b["x_fraction"])-float(a["x_fraction"]))*
        (float(a["width_fraction"])+float(b["width_fraction"]))/2
        for a,b in zip(stations, stations[1:]))
