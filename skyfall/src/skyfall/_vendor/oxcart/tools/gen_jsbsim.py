"""params/edf_demo.yaml  ->  JSBSim aircraft XML + resolved params for the bridge + ArduPlane defaults file.

No physics is hard-coded here: every number comes from the (merged) parameter file.
Usage: python tools/gen_jsbsim.py [--params params/edf_demo.yaml]
"""
import argparse, json, os, copy, yaml

M2FT, N2LBF = 3.28084, 0.224809

def deep_merge(a, b):
    out = copy.deepcopy(a)
    for k, v in (b or {}).items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out

def apply_scale(P):
    """Dynamic (Froude) scaling of the airframe: lengths x L, areas x L^2, mass as given, inertia = I0 * (m/m_ref) * L^2,
    speeds x sqrt(L), contact stiffness x L^2. Nondimensional aero coefficients are unchanged (Reynolds effects ignored)."""
    sc = P.get("scale")
    if not sc or not sc.get("linear") or abs(sc["linear"] - 1) < 1e-9: return P
    L = float(sc["linear"]); ratio = P["mass"]["mass_kg"] / float(sc.get("mass_ref_kg", 1.0))
    r = P["reference"]; r["S_m2"] *= L * L
    for k in ("b_m", "cbar_m", "aero_ref_x_m", "neutral_point_x_m"): r[k] *= L
    mp = P["mass_properties"]; mp["mesh_volume_centroid_m"] = [x * L for x in mp["mesh_volume_centroid_m"]]
    for k in mp["inertia_kgm2_about_mesh_centroid"]: mp["inertia_kgm2_about_mesh_centroid"][k] *= ratio * L * L
    m = P["mass"]
    for k in ("cg_x_m", "cg_y_m", "cg_z_m"):
        if m.get(k) is not None: m[k] *= L
    if m.get("inertia_kgm2"):
        for k in m["inertia_kgm2"]: m["inertia_kgm2"][k] *= ratio * L * L
    g = P["ground_contacts"]; g["spring_n_per_m"] *= L * L; g["damping_n_s_per_m"] *= L ** 2.5
    for pt in g["points"]: pt["pos"] = [x * L for x in pt["pos"]]
    P["propulsion"]["position_m"] = [x * L for x in P["propulsion"]["position_m"]]
    la = P["launch"]; la["ramp_length_m"] *= L; la["ramp_base_height_m"] *= L; la["exit_speed_mps"] *= L ** 0.5
    P["crash"]["max_touchdown_sink_mps"] *= L ** 0.5
    P["_scale"] = dict(linear=L, speed_factor=L ** 0.5, time_factor=L ** 0.5)
    return P

def load(path):
    main = yaml.safe_load(open(path)); base = {}
    for inc in main.get("include", []):
        base = deep_merge(base, yaml.safe_load(open(os.path.join(os.path.dirname(path), inc))))
    return apply_scale(deep_merge(base, {k: v for k, v in main.items() if k != "include"}))

def table(var, xs, ys, scale=1.0, indent="        "):
    rows = "\n".join(f"{indent}  {x:g}\t{y * scale:.6g}" for x, y in zip(xs, ys))
    return f'{indent}<table>\n{indent} <independentVar lookup="row">{var}</independentVar>\n{indent} <tableData>\n{rows}\n{indent} </tableData>\n{indent}</table>'

def build(P):
    ref, T, D, CD_ = P["reference"], P["aero"], P["derivatives_per_rad"], P["control_derivatives_per_rad"]
    tb, M, C = P["tables"], P["mass"], P["controls"]
    S, b, cbar, xref, xnp = ref["S_m2"], ref["b_m"], ref["cbar_m"], ref["aero_ref_x_m"], ref["neutral_point_x_m"]
    # --- CG: explicit value wins, else static-margin target, else STL volume centroid
    cen = P["mass_properties"]["mesh_volume_centroid_m"]
    if M.get("cg_x_m") is not None: cgx, cgsrc = M["cg_x_m"], "cg_x_m (override)"
    elif M.get("static_margin_target") is not None: cgx, cgsrc = xnp - M["static_margin_target"] * cbar, "static_margin_target"
    else: cgx, cgsrc = cen[0], "STL volume centroid"
    cgy, cgz = M["cg_y_m"], M["cg_z_m"]
    inertia = M.get("inertia_kgm2") or P["mass_properties"]["inertia_kgm2_about_mesh_centroid"]
    CLs, CDs = T.get("CL_scale", 1.0), T.get("CD0_scale", 1.0)
    pr = {k: (lambda c: c["max_deg"])(C[k]) for k in ("aileron", "elevator", "rudder")}

    qS, qSb, qSc = "aero/qbar-psf</property>\n        <property>metrics/Sw-sqft", None, None
    def term(coef_xml, scale_prop):  # qbar*S*scale_prop*coef
        return coef_xml
    def fn(name, desc, parts):
        inner = "\n".join(parts)
        return f"""   <function name="{name}">
    <description>{desc}</description>
    <product>
     <property>aero/qbar-psf</property>
     <property>metrics/Sw-sqft</property>
{{REF}}
     <sum>
{inner}
     </sum>
    </product>
   </function>"""
    pbar = "<property>aero/bi2vel</property>"; cbar_ = "<property>aero/ci2vel</property>"
    nb = lambda p, k, sc: f"      <product><value>{k:.6g}</value><property>{p}</property>{sc}</product>"
    P_, Q_, R_ = "velocities/p-aero-rad_sec", "velocities/q-aero-rad_sec", "velocities/r-aero-rad_sec"
    ail, ele, rud = "fcs/aileron-pos-rad", "fcs/elevator-pos-rad", "fcs/rudder-pos-rad"
    tab = lambda var, xs, ys, sc=1.0: table(var, xs, ys, sc, indent="       ")

    L = fn("aero/force/lift", "CL(alpha) + elevator + pitch-rate", [
        tab("aero/alpha-deg", tb["alpha_deg"], tb["CL"], CLs), nb(ele, CD_["elevator"]["CL"], ""), nb(Q_, D["CL_q"], cbar_)])
    Dr = fn("aero/force/drag", "CD(alpha) + control drag", [
        tab("aero/alpha-deg", tb["alpha_deg"], tb["CD"], CDs), nb(ail, CD_["aileron"]["CD"], ""), nb(ele, CD_["elevator"]["CD"], ""), nb(rud, CD_["rudder"]["CD"], "")])
    Y = fn("aero/force/side", "CY(beta) + rudder", [
        tab("aero/beta-deg", tb["beta_deg"], tb["CY_beta"]), nb(ail, CD_["aileron"]["CY"], ""), nb(rud, CD_["rudder"]["CY"], ""), nb(R_, D["CY_r"], pbar)])
    Rl = fn("aero/moment/roll", "Cl", [
        tab("aero/beta-deg", tb["beta_deg"], tb["Cl_beta"]), nb(P_, D["Cl_p"], pbar), nb(R_, D["Cl_r"], pbar), nb(ail, CD_["aileron"]["Cl"], ""), nb(rud, CD_["rudder"]["Cl"], "")])
    Pm = fn("aero/moment/pitch", "Cm(alpha) + damping + elevator", [
        tab("aero/alpha-deg", tb["alpha_deg"], tb["Cm"]), nb(Q_, D["Cm_q"], cbar_), nb(ele, CD_["elevator"]["Cm"], ""), nb(ail, CD_["aileron"]["Cm"], "")])
    Yw = fn("aero/moment/yaw", "Cn", [
        tab("aero/beta-deg", tb["beta_deg"], tb["Cn_beta"]), nb(P_, D["Cn_p"], pbar), nb(R_, D["Cn_r"], pbar), nb(rud, CD_["rudder"]["Cn"], ""), nb(ail, CD_["aileron"]["Cn"], "")])
    sub = lambda s, refprop: s.replace("{REF}", f"     <property>{refprop}</property>" if refprop else "")
    aero = "\n".join([
        "  <axis name=\"LIFT\">\n" + sub(L, None) + "\n  </axis>",
        "  <axis name=\"DRAG\">\n" + sub(Dr, None) + "\n  </axis>",
        "  <axis name=\"SIDE\">\n" + sub(Y, None) + "\n  </axis>",
        "  <axis name=\"ROLL\">\n" + sub(Rl, "metrics/bw-ft") + "\n  </axis>",
        "  <axis name=\"PITCH\">\n" + sub(Pm, "metrics/cbarw-ft") + "\n  </axis>",
        "  <axis name=\"YAW\">\n" + sub(Yw, "metrics/bw-ft") + "\n  </axis>"])

    # --- ground contacts
    g = P["ground_contacts"]
    contacts = "\n".join(f"""  <contact type="STRUCTURE" name="{c['name'].upper()}">
   <location unit="M"><x>{c['pos'][0]}</x><y>{c['pos'][1]}</y><z>{c['pos'][2]}</z></location>
   <static_friction>{g['static_friction']}</static_friction>
   <dynamic_friction>{g['dynamic_friction']}</dynamic_friction>
   <rolling_friction>{g['dynamic_friction']}</rolling_friction>
   <spring_coeff unit="N/M">{g['spring_n_per_m']}</spring_coeff>
   <damping_coeff unit="N/M/SEC">{g['damping_n_s_per_m']}</damping_coeff>
   <max_steer unit="DEG">0</max_steer>
   <brake_group>NONE</brake_group>
   <retractable>0</retractable>
  </contact>""" for c in g["points"])

    # --- control channels
    def chan(name, key, sign_note):
        mx = pr[key]; rate = C[key]["rate_deg_s"] / mx
        return f"""  <channel name="{name}">
   <actuator name="fcs/{key}-actuator">
    <input>fcs/{key}-cmd-norm</input>
    <rate_limit>{rate:.6g}</rate_limit>
    <clipto><min>-1</min><max>1</max></clipto>
   </actuator>
   <aerosurface_scale name="fcs/{key}-pos-rad">
    <input>fcs/{key}-actuator</input>
    <domain><min>-1</min><max>1</max></domain>
    <range><min>{-mx * 0.0174533:.6g}</min><max>{mx * 0.0174533:.6g}</max></range>
   </aerosurface_scale>
  </channel>"""   # pilot-sense: +aileron roll right, +elevator nose up, +rudder nose right
    pw = P["propulsion"]; thr = pw["throttle_to_thrust"]
    T0 = pw["static_thrust_n"] * pw["installed_factor"] * N2LBF
    px, py, pz = pw["position_m"]
    xml = f"""<?xml version="1.0"?>
<!-- GENERATED by tools/gen_jsbsim.py from params/edf_demo.yaml. DO NOT EDIT; edit the YAML. CG source: {cgsrc} -->
<fdm_config name="{P['name']}" version="2.0" release="BETA">
 <fileheader><author>generated</author><description>EDF demo, parameter-file driven</description></fileheader>
 <metrics>
  <wingarea unit="M2">{S}</wingarea>
  <wingspan unit="M">{b}</wingspan>
  <chord unit="M">{cbar}</chord>
  <location name="AERORP" unit="M"><x>{xref}</x><y>0</y><z>0</z></location>
  <location name="EYEPOINT" unit="M"><x>0.05</x><y>0</y><z>0.05</z></location>
  <location name="VRP" unit="M"><x>0</x><y>0</y><z>0</z></location>
 </metrics>
 <mass_balance>
  <ixx unit="KG*M2">{inertia['Ixx']}</ixx>
  <iyy unit="KG*M2">{inertia['Iyy']}</iyy>
  <izz unit="KG*M2">{inertia['Izz']}</izz>
  <ixz unit="KG*M2">{inertia.get('Ixz', 0.0)}</ixz>
  <emptywt unit="KG">{M['mass_kg']}</emptywt>
  <location name="CG" unit="M"><x>{cgx:.5f}</x><y>{cgy}</y><z>{cgz}</z></location>
 </mass_balance>
 <ground_reactions>
{contacts}
 </ground_reactions>
 <external_reactions>
  <force name="edf" frame="BODY" unit="LBS">
   <location unit="M"><x>{px}</x><y>{py}</y><z>{pz}</z></location>
   <direction><x>1</x><y>0</y><z>0</z></direction>
  </force>
 </external_reactions>
 <flight_control name="FCS">
  <property value="0">edf/throttle-cmd-norm</property>
{chan('Roll', 'aileron', '')}
{chan('Pitch', 'elevator', '')}
{chan('Yaw', 'rudder', '')}
  <channel name="Throttle">
   <lag_filter name="propulsion/edf-throttle">
    <input>edf/throttle-cmd-norm</input>
    <c1>{1.0 / pw['spool_time_const_s']:.6g}</c1>
   </lag_filter>
   <fcs_function name="external_reactions/edf/magnitude">
    <function>
     <product>
      <value>{T0:.6g}</value>
{table('propulsion/edf-throttle', thr['throttle'], thr['fraction'], indent='      ')}
      <max>
       <value>0</value>
       <difference><value>1</value><quotient><product><property>velocities/vt-fps</property><value>0.3048</value></product><value>{pw['exit_velocity_mps']}</value></quotient></difference>
      </max>
     </product>
    </function>
   </fcs_function>
  </channel>
 </flight_control>
 <aerodynamics>
{aero}
 </aerodynamics>
</fdm_config>
"""
    return xml, dict(cg_x_m=cgx, cg_source=cgsrc, static_margin=(xnp - cgx) / cbar)

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--params", default="params/edf_demo.yaml"); a = ap.parse_args()
    P = load(a.params); xml, info = build(P)
    d = os.path.join("jsbsim_root", "aircraft", P["name"]); os.makedirs(d, exist_ok=True)
    open(os.path.join(d, P["name"] + ".xml"), "w").write(xml)
    P["_derived"] = info
    os.makedirs("sim", exist_ok=True); json.dump(P, open("sim/model_resolved.json", "w"), indent=1)
    base = [l.strip() for l in open("oxcart-data/software/FlightSoftware/EDF_ArduPilot_Config.param")] if os.path.exists("oxcart-data/software/FlightSoftware/EDF_ArduPilot_Config.param") else []
    # carry the real aircraft's controller gains/limits (not hardware pins/ports/servo reversals)
    keep = ("PTCH_", "RLL_", "YAW_RATE", "PTCH2SRV_", "RLL2SRV_", "YAW2SRV_", "TECS_", "NAVL1_", "STAB_", "KFF_", "LIM_", "TRIM_", "THR_MAX", "THR_MIN",
            "THR_SLEWRATE", "MIXING_", "TKOFF_", "LAND_", "AIRSPEED_", "WP_", "MIN_GROUNDSPEED", "FBWB_")
    lines = [l.replace(",", " ", 1) for l in base if l.startswith(keep)]
    ov = P.get("autopilot", {}).get("params", {})
    lines = [l for l in lines if l.split()[0] not in ov] + [f"{k} {v}" for k, v in ov.items()]
    os.makedirs("sitl", exist_ok=True); open("sitl/edf_demo.parm", "w").write("\n".join(lines) + "\n")
    print(f"wrote jsbsim_root/aircraft/{P['name']}/{P['name']}.xml, sim/model_resolved.json, sitl/edf_demo.parm  |  {info}")
