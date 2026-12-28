from copy import deepcopy
from uuid import uuid4
from redpoint.engineering.mass_cases import seed_budget, edit_item
from redpoint.engineering.mission_performance import draft_mission_plan

def example_budget(project, configuration='baseline'):
    budget=seed_budget(project,configuration)
    budget['items'][0].update(mass_kg=18.0,position_m=[-1.0,0.0,0.0])
    fuel={'id':str(uuid4()),'name':'Declared fuel at tank CG','category':'fuel','mass_kg':4.0,'position_m':[-2.0,0.0,0.0]}
    payload={'id':str(uuid4()),'name':'Payload','category':'payload','mass_kg':2.0,'position_m':[-.5,0.0,0.0]}
    budget=edit_item(edit_item(budget,fuel),payload)
    case=budget['cases'][0];case.update(name='Loaded',loads_kg={fuel['id']:4.0,payload['id']:2.0},altitude_m=0.0,speed_m_s=25.0)
    budget['cases'].append({**deepcopy(case),'id':str(uuid4()),'name':'Reserve fuel','loads_kg':{fuel['id']:1.0,payload['id']:2.0},
                            'altitude_m':2000.0,'load_factor':2.0})
    return budget

def example_operating_map():
    """Synthetic acceptance data only; never installed as aircraft/engine defaults."""
    return {'schema_version': 1, 'name': 'Synthetic acceptance map', 'source': 'Test fixture only; not engine performance data',
        'power_setting': 'Synthetic fixed power', 'basis': 'per_engine_installed_net',
        'altitudes_m': [0.0, 4000.0], 'speeds_m_s': [0.0, 50.0],
        'net_thrust_n': [[100.0, 80.0], [60.0, 40.0]],
        'fuel_flow_kg_s': [[.02, .03], [.01, .02]], 'thrust_reduction_fraction': .1}


def example_drag_table():
    """An analytic synthetic grid solely for arithmetic/transport acceptance."""
    mach, lift = [.3, .9, 1.5], [0., .4, 1.2]
    return {'schema_version': 1, 'name': 'Synthetic whole-aircraft drag table',
        'source': 'Synthetic acceptance arithmetic; not measured, CFD or qualified aircraft data',
        'applicability': 'Synthetic Mach/positive-CL samples only. No physical validity, trim, Reynolds or surface-state claim.',
        'model': 'tabulated_total_drag', 'force_basis': 'whole_aircraft_wind_axes',
        'reference_area_basis': 'declared_fixed_area', 'reference_area_m2': 1.5,
        'mach_values': mach, 'lift_coefficient_values': lift,
        'total_drag_coefficients': [[.02 + .04*m + .03*c + .01*m*c for c in lift] for m in mach],
        'drag_multiplier': 1.15, 'maximum_dynamic_pressure_pa': 150000.}


def example_mission_plan(project, configuration='baseline'):
    plan = draft_mission_plan(project, configuration)
    plan.update(name='Synthetic mission schedule', source='Synthetic fixed-condition acceptance only; no aircraft validation claim',
                unusable_fuel_kg=.5, reserve_fuel_kg=.5)
    plan['segments'][0].update(name='First condition', duration_s=10., altitude_m=0., speed_m_s=40.)
    plan['segments'].append({**deepcopy(plan['segments'][0]), 'id':str(uuid4()), 'name':'Second condition', 'speed_m_s':50.})
    return plan
