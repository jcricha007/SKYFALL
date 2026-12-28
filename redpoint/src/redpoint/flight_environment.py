"""Deterministic disturbances and bounded local terrain, owned by REDPOINT."""
from __future__ import annotations

from bisect import bisect_right
from collections import deque
from copy import deepcopy
import math
import numpy as np

from .aircraft_definition import _object, vector, validate_grid
from .scenario import number


def default_environment():
    return dict(schema_version=1, seed=1, temperature_offset_c=0., pressure_sl_pa=101325.,
                shear_ned_per_m=[0.,0.,0.], gusts=[],
                turbulence=dict(model="disabled", sigma_ned_mps=[0.,0.,0.], time_scale_s=2.),
                terrain=None, sensors=dict(sample_hz=100., delay_s=0., dropout_probability=0.,
                    gyro_bias_rad_s=[0.,0.,0.], gyro_noise_std_rad_s=[0.,0.,0.],
                    accel_bias_mps2=[0.,0.,0.], accel_noise_std_mps2=[0.,0.,0.],
                    airspeed_bias_mps=0., airspeed_noise_std_mps=0.))


def validate_environment(data):
    if data is None: return None
    _object(data, "flight_environment", default_environment().keys(), ("historical_weather", "forecast_weather"))
    if data.get("historical_weather") is not None and data.get("forecast_weather") is not None:
        raise ValueError('Historical and forecast weather are mutually exclusive')
    if data.get("forecast_weather") is not None:
        from .forecast_weather import conditions
        conditions(data['forecast_weather'])
    if data.get("historical_weather") is not None:
        from .historical_weather import conditions
        conditions(data["historical_weather"])
    if type(data['schema_version']) is not int or data['schema_version'] != 1: raise ValueError('Unsupported flight environment')
    if type(data['seed']) is not int or not 0 <= data['seed'] < 2**32: raise ValueError('Seed must be a uint32')
    number(data['temperature_offset_c'], 'Temperature offset C', -60, 60)
    number(data['pressure_sl_pa'], 'Sea-level pressure Pa', 80000, 110000)
    for v in vector(data['shear_ned_per_m'], 'Wind shear'): number(v,'Wind shear',-.1,.1)
    if not isinstance(data['gusts'], list) or len(data['gusts']) > 100: raise ValueError('At most 100 gusts')
    for gust in data['gusts']:
        _object(gust,'gust',('start_s','duration_s','amplitude_ned_mps'))
        number(gust['start_s'],'Gust start',0,86400); number(gust['duration_s'],'Gust duration',.02,3600)
        for x in vector(gust['amplitude_ned_mps'],'Gust amplitude'): number(x,'Gust amplitude',-50,50)
    turbulence=data['turbulence']
    _object(turbulence,'turbulence',('model','sigma_ned_mps','time_scale_s'))
    if turbulence['model'] not in ('disabled','spectral-disturbance'):
        raise ValueError('Supported turbulence is disabled or spectral-disturbance (not a qualified Dryden model)')
    for x in vector(turbulence['sigma_ned_mps'],'Turbulence RMS'): number(x,'Turbulence RMS',0,20)
    number(turbulence['time_scale_s'],'Turbulence time scale',.05,60)
    if data['terrain'] is not None:
        terrain=data['terrain']
        validate_grid(terrain,'north_m','east_m')
        if len(terrain['north_m'])*len(terrain['east_m'])>4096: raise ValueError('Terrain grid is limited to 4096 vertices')
        if not terrain['north_m'][0] <= 0 <= terrain['north_m'][-1] or not terrain['east_m'][0] <= 0 <= terrain['east_m'][-1]:
            raise ValueError('Terrain must include the simulation home')
        for row in terrain['values']:
            for x in row: number(x,'Terrain height relative to simulation home',-2000,10000)
        if abs(terrain_height(terrain,0,0)) > .01: raise ValueError('Terrain at home must be zero relative to simulation home')
    sensors=data['sensors']; _object(sensors,'sensors',default_environment()['sensors'].keys())
    number(sensors['sample_hz'],'Sensor rate Hz',1,250)
    number(sensors['delay_s'],'Sensor delay s',0,2)
    number(sensors['dropout_probability'],'Sample freeze probability',0,1)
    for key in ('gyro_bias_rad_s','gyro_noise_std_rad_s','accel_bias_mps2','accel_noise_std_mps2'):
        for x in vector(sensors[key],key): number(x,key,0 if 'std' in key else -100,100)
    number(sensors['airspeed_bias_mps'],'Airspeed bias',-100,100)
    number(sensors['airspeed_noise_std_mps'],'Airspeed noise',0,100)
    return data


def terrain_height(terrain,north,east):
    """Bilinear height in metres above simulation home, no extrapolation."""
    coords=[]
    for key,x in (('north_m',north),('east_m',east)):
        grid=terrain[key]
        if not math.isfinite(x) or not grid[0] <= x <= grid[-1]:
            raise RuntimeError('Aircraft left the supplied terrain coverage')
        i=min(len(grid)-2,max(0,bisect_right(grid,x)-1))
        coords.append((i,(x-grid[i])/(grid[i+1]-grid[i])))
    (i,u),(j,v)=coords; z=terrain['values']
    return (1-u)*((1-v)*z[i][j]+v*z[i][j+1])+u*((1-v)*z[i+1][j]+v*z[i+1][j+1])


class WindField:
    """Time-continuous, seeded synthetic disturbance; independent of evaluation order.

    This finite spectral sum is deliberately not named Dryden/von Karman. Its
    parameter is RMS over phases, not a meteorologically qualified spectrum.
    """
    def __init__(self,data,steady):
        self.data,self.steady=data,np.array(steady,dtype=float)
        if data.get("historical_weather") is not None:
            from .historical_weather import conditions
            self.steady=np.array(conditions(data["historical_weather"])["wind_ned_mps"])
        self.forecast = None
        if data.get('forecast_weather') is not None:
            from .forecast_weather import conditions
            self.forecast = conditions(data['forecast_weather'])
        rng=np.random.default_rng(data['seed'])
        self.phases=rng.uniform(0,2*math.pi,(3,24))
        self.frequency=np.geomspace(.1,10,24)/data['turbulence']['time_scale_s']
        weights=1/np.sqrt(1+(self.frequency*data['turbulence']['time_scale_s'])**2)
        self.weights=weights*np.sqrt(2/np.sum(weights**2))

    def at(self,t,height_agl,altitude_asl_m=None):
        steady = self.steady
        if self.forecast is not None:
            from .forecast_weather import interpolate_wind
            if altitude_asl_m is None: raise ValueError('Forecast wind requires ASL altitude')
            steady = np.array(interpolate_wind(self.forecast['profile'], altitude_asl_m))
        wind=steady+np.array(self.data['shear_ned_per_m'])*max(0,height_agl)
        for g in self.data['gusts']:
            phase=(t-g['start_s'])/g['duration_s']
            if 0<=phase<=1: wind+=np.array(g['amplitude_ned_mps'])*.5*(1-math.cos(2*math.pi*phase))
        turbulence=self.data['turbulence']
        if turbulence['model']=='spectral-disturbance':
            wind+=np.array(turbulence['sigma_ned_mps'])*np.sum(self.weights*np.cos(self.frequency*t+self.phases),axis=1)
        if not np.all(np.isfinite(wind)) or np.max(np.abs(wind))>100:
            raise RuntimeError('Combined wind exceeds supported 100 m/s component limit')
        return wind.tolist()


class SensorChannel:
    """Apply IMU/airspeed sample hold, delay, bias and noise to JSON measurements.

    Position, attitude, velocity, simulation timestamp and recorded truth are not
    sensor outputs and remain untouched. A dropout freezes the last sample; it
    does not omit mandatory JSON fields or emulate loss of the SITL transport.
    """
    def __init__(self,data):
        self.config=data['sensors']; self.rng=np.random.default_rng(data['seed'] ^ 0x52ED001)
        self.history=deque();self.next_sample=0.;self.last_t=-1.;self.last=None
        self.sample_time=None;self.status='initial';self.samples=0;self.freezes=0

    def apply(self,packet):
        t=packet['timestamp']
        if t<=self.last_t: raise RuntimeError('Sensor clock must increase')
        self.last_t=t; cfg=self.config
        if self.last is None or t+1e-10>=self.next_sample:
            self.next_sample=(math.floor(t*cfg['sample_hz']+1e-8)+1)/cfg['sample_hz']
            drop=self.last is not None and self.rng.random()<cfg['dropout_probability']
            if not drop:
                measured={}
                for field,prefix in (('gyro','gyro'),('accel_body','accel')):
                    unit='rad_s' if prefix=='gyro' else 'mps2'
                    measured[field]=(np.array(packet['imu'][field])+np.array(cfg[prefix+'_bias_'+unit])+
                        self.rng.normal(0,np.array(cfg[prefix+'_noise_std_'+unit]))).tolist()
                measured['airspeed']=max(0.,packet['airspeed']+cfg['airspeed_bias_mps']+
                                        self.rng.normal(0,cfg['airspeed_noise_std_mps']))
                self.history.append((t,measured));self.samples+=1
            else:self.freezes+=1
        # Delayed output is held at the first available sample during startup.
        # Retain one bracketing sample and every not-yet-deliverable sample.
        while len(self.history)>1 and self.history[1][0]<=t-cfg['delay_s']+1e-10:self.history.popleft()
        if self.history:
            self.sample_time,self.last=self.history[0]
        result=deepcopy(packet)
        result['imu']={k:deepcopy(self.last[k]) for k in ('gyro','accel_body')}
        result['airspeed']=self.last['airspeed']
        self.status='warming-up' if t-self.sample_time+1e-10<cfg['delay_s'] else 'delayed-or-held'
        return result


class EnvironmentRuntime:
    def __init__(self,data,model):
        self.data,self.model=data,model
        self.wind=WindField(data,model['environment']['wind_mps'])
        self.sensors=SensorChannel(data)
        self.last_wind=model['environment']['wind_mps'];self.last_ground=0.
        self.home=model['environment']['home'];self.offset=None
        self.position=[0.,0.]

    def configure(self,f):
        settings=self.data
        if self.data.get('historical_weather') is not None:
            from .historical_weather import conditions
            settings=conditions(self.data['historical_weather'])
        if self.data.get('forecast_weather') is not None:
            from .forecast_weather import conditions
            settings=conditions(self.data['forecast_weather'])
        f['atmosphere/delta-T']=settings['temperature_offset_c']*1.8
        f['atmosphere/P-sl-psf']=settings['pressure_sl_pa']/47.88025898

    def before_step(self,f,bridge_time):
        if self.offset is None:self.offset=bridge_time-f.get_sim_time()
        t=f.get_sim_time()+self.offset
        # Same invertible coordinate convention as native mission markers/viewer.
        n=(f['position/lat-geod-deg']-self.home['lat'])*111319.5
        e=(f['position/long-gc-deg']-self.home['lon'])*111319.5*math.cos(math.radians(self.home['lat']))
        self.position=[n,e]
        terrain=self.data['terrain']
        ground=0. if terrain is None else terrain_height(terrain,n,e)
        height=f['position/h-sl-meters']-self.home['alt_m']-ground
        if terrain is not None:
            # The public Python binding has no custom surface-normal callback.
            # Only locally level ground can be used for contact in this increment.
            if height<2:
                cg=[self.model['_derived']['cg_x_m'],self.model['mass']['cg_y_m'],self.model['mass']['cg_z_m']]
                radius=max(self.model['reference']['b_m'],self.model['reference']['cbar_m'],
                           *(math.dist(point['pos'],cg) for point in self.model['ground_contacts']['points']))
                # Bilinear extrema on the footprint rectangle occur at cell
                # corners or boundary intersections; include every one. Cardinal
                # samples alone would miss a saddle or a small interior ridge.
                ns=[n-radius,n+radius]+[x for x in terrain['north_m'] if n-radius<x<n+radius]
                es=[e-radius,e+radius]+[x for x in terrain['east_m'] if e-radius<x<e+radius]
                heights=[terrain_height(terrain,x,y) for x in ns for y in es]
                if max(abs(z-ground) for z in heights)>.01:
                    raise RuntimeError('Sloped terrain contact is unsupported; clearance run stopped before contact')
        self.last_ground=ground
        f['position/terrain-elevation-asl-ft']=(self.home['alt_m']+ground)/.3048
        self.last_wind=self.wind.at(t,height,f['position/h-sl-meters'])
        for axis,value in zip(('north','east','down'),self.last_wind):f[f'atmosphere/wind-{axis}-fps']=value/.3048
