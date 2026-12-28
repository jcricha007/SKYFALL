"""All judgment-call constants for the transonic feasibility tool.

Every tunable number lives here, in one place, with its rationale.
Physical constants (gas properties, ISA definition) are also collected
here so the physics chain is auditable against hand calculations.
"""

# ---------------------------------------------------------------------------
# Gas properties
# ---------------------------------------------------------------------------
GAMMA_AIR = 1.4            # ratio of specific heats, cold air (inlet/compressor)
CP_AIR = 1005.0            # J/(kg K), cold air
R_AIR = 287.053            # J/(kg K), specific gas constant of air

GAMMA_EXHAUST = 1.33       # ratio of specific heats, hot exhaust (turbine/nozzle)
CP_EXHAUST = 1150.0        # J/(kg K), hot exhaust

# ---------------------------------------------------------------------------
# ISA sea-level reference
# ---------------------------------------------------------------------------
T_SL = 288.15              # K
P_SL = 101325.0            # Pa
LAPSE_RATE = 0.0065        # K/m, troposphere
G0 = 9.80665               # m/s^2
TROPOPAUSE_ALT_M = 11000.0 # m
T_TROPOPAUSE = 216.65      # K

# ---------------------------------------------------------------------------
# Engine cycle model (single-stage centrifugal hobby turbojet, PR ~ 4)
# ---------------------------------------------------------------------------
V_JET_SLS = 490.0          # m/s — effective jet velocity at sea-level static for
                           # this engine class; anchors mdot_SLS = F_static / V_JET_SLS
PRESSURE_RATIO = 4.0       # compressor pressure ratio (single-stage centrifugal)
ETA_COMPRESSOR = 0.75      # compressor isentropic efficiency
COMBUSTOR_DP_FRAC = 0.05   # combustor total-pressure loss (5%)
ETA_TURBINE = 0.80         # turbine isentropic efficiency
ETA_NOZZLE = 0.95          # nozzle velocity-coefficient-style efficiency (on KE)
INLET_RECOVERY = 0.97      # pitot inlet total-pressure recovery, valid to M ~ 1.05
TIT_DEFAULT_K = 1120.0     # turbine inlet temperature if no EGT given
TIT_EGT_OFFSET_K = 120.0   # TIT ~ EGT + 120 K when spec-sheet EGT is provided

# ---------------------------------------------------------------------------
# Afterburner model
# ---------------------------------------------------------------------------
AB_THRUST_MULTIPLIER = 1.5   # net thrust with AB = 1.5 x dry net thrust
AB_FUEL_MULTIPLIER = 2.0     # fuel flow with AB = 2.0 x dry fuel flow at same thrust setting

# ---------------------------------------------------------------------------
# Thrust setting model: mission phases command a fraction of max thrust
# directly (thrust_pct), and fuel flow is proportional to thrust.  No
# throttle-curve mapping is applied.
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Drag
# ---------------------------------------------------------------------------
CFD_TO_FLIGHT_ADDER = 1.12   # +12% on CFD C_D·A: roughness, excrescences, trim

# Transonic drag-rise shape: C_D·A(M) as a fraction of the user-entered PEAK
# C_D·A (peak taken over M 0.90-1.05). Tune these against future CFD sweeps.
DRAG_M_SUBSONIC_END = 0.85   # below this: flat subsonic plateau
DRAG_M_PEAK_START = 1.00     # smooth ramp ends here (100% of peak)
DRAG_M_PEAK_END = 1.05       # hold near peak to here
DRAG_M_DECAY_END = 1.10      # ease down to post-peak level by here
DRAG_SUBSONIC_FRACTION = 0.55  # plateau level below M 0.85
DRAG_POST_PEAK_FRACTION = 0.90 # level at/beyond M 1.10

# ---------------------------------------------------------------------------
# Decision rule
# ---------------------------------------------------------------------------
TD_REQUIRED = 1.2            # required thrust/drag at target, conservative thrust
THRUST_UNCERTAINTY_HAIRCUT = 0.10  # -10% on cycle thrust for go/no-go only
TD_COMFORTABLE = 1.35        # below this (but passing) => flag as marginal/gray zone

# ---------------------------------------------------------------------------
# Mission planner
# ---------------------------------------------------------------------------
SPRINT_DT_S = 0.1            # fixed integration step for the transonic sprint
SPRINT_MAX_TIME_S = 300.0    # give up on the sprint after this long (stalled)
SPRINT_REPORT_FROM_MACH = 0.90  # headline metric: time/fuel from M 0.90 to target
FUEL_RESERVE_FRAC = 0.10     # 10% reserve on top of computed mission fuel
FUEL_ITER_MAX = 50           # fixed-point iterations on fuel load
FUEL_ITER_TOL_KG = 0.001     # convergence tolerance on fuel mass
FUEL_DENSITY_DEFAULT_KG_L = 0.80  # Jet-A / kerosene, for volumetric fuel specs

KGF_PER_N = 1.0 / G0         # kgf shown alongside newtons in reports

