// REDPOINT geometry-only adapter. The pinned builder and definitions are unchanged.
import {pathToFileURL} from 'node:url';
import fs from 'node:fs';
import path from 'node:path';

// The upstream builder draws only glow/prop-blur textures on these canvases.
// STL has no textures; no geometry call is emulated or replaced.
globalThis.document={createElement(kind){
  if(kind!=='canvas')throw Error('Unexpected geometry DOM dependency');
  return {width:0,height:0,getContext(kind){
    if(kind!=='2d')throw Error('Unexpected geometry canvas dependency');
    return {createRadialGradient(){return {addColorStop(){}};},fillRect(){}};
  }};
}};
const [source,id,output]=process.argv.slice(2);
const THREE=await import(pathToFileURL(path.join(source,'vendor/three.module.js')));
const {AIRCRAFT}=await import(pathToFileURL(path.join(source,'js/aircraft/index.js')));
const {buildAircraft}=await import(pathToFileURL(path.join(source,'js/aircraft.js')));
if(!Object.hasOwn(AIRCRAFT,id))throw Error('Unknown reference aircraft');
const model=buildAircraft(AIRCRAFT[id]);
// The builder uses .pivot for a child hinge Group. This bundled Three also
// defines .pivot as a Vector3 offset; feeding it a Group makes matrices NaN.
// Preserve the hinge graph, excluding only that unintended vector offset.
const hinges=[];
model.group.traverse(node=>{if(node.pivot?.isObject3D){hinges.push([node,node.pivot]);node.pivot=null;}});
try{model.group.updateMatrixWorld(true);}finally{for(const [node,pivot] of hinges)node.pivot=pivot;}
const excluded=new Set([model.lining,model.rainGlass.mesh,model.parts.disc]);
const vertices=[],bounds=[[Infinity,Infinity,Infinity],[-Infinity,-Infinity,-Infinity]];
const v=new THREE.Vector3();
function structural(point){return [point.z*1000,point.x*1000,point.y*1000];}
model.group.traverseVisible(mesh=>{
  if(!mesh.isMesh)return;
  for(let p=mesh;p;p=p.parent)if(excluded.has(p))return;
  if(Array.isArray(mesh.material))throw Error('Unsupported material groups');
  if(mesh.material.opacity===0)return;
  const geometry=mesh.geometry,positions=geometry.getAttribute('position'),indices=geometry.index;
  const count=indices?indices.count:positions.count;
  if(count%3)throw Error('Non-triangular reference geometry');
  if(vertices.length+count>1500000)throw Error('Reference triangle budget exceeded');
  for(let i=0;i<count;i++){
    v.fromBufferAttribute(positions,indices?indices.getX(i):i).applyMatrix4(mesh.matrixWorld);
    const point=structural(v);
    if(!point.every(Number.isFinite))throw Error('Nonfinite source geometry');
    vertices.push(point);
    point.forEach((value,axis)=>{bounds[0][axis]=Math.min(bounds[0][axis],value);bounds[1][axis]=Math.max(bounds[1][axis],value);});
  }
});
if(!vertices.length)throw Error('No reference geometry');
const triangles=vertices.length/3,stl=Buffer.alloc(84+triangles*50);
stl.write('REDPOINT pinned Cayley visual; structural mm; CG origin');stl.writeUInt32LE(triangles,80);
const a=new THREE.Vector3(),b=new THREE.Vector3(),c=new THREE.Vector3(),normal=new THREE.Vector3();
for(let i=0;i<triangles;i++){
  a.fromArray(vertices[3*i]);b.fromArray(vertices[3*i+1]);c.fromArray(vertices[3*i+2]);
  normal.crossVectors(b.sub(a),c.sub(a)).normalize();
  const values=[...normal.toArray(),...vertices[3*i],...vertices[3*i+1],...vertices[3*i+2]];
  values.forEach((value,j)=>stl.writeFloatLE(value,84+i*50+j*4));
}
const controls=[];
for(const [name,parts] of [['flap',model.parts.flaps],['elevator',model.parts.elevs],
  ['aileron-right',[model.parts.ailR]],['aileron-left',[model.parts.ailL]],['rudder',[model.parts.rudder]],['stabilator',[model.parts.stab]]]){
  (parts||[]).forEach((part,index)=>{
    if(!part)return;
    const pivot=part.pivot||part;
    const position=new THREE.Vector3().setFromMatrixPosition(pivot.matrixWorld);
    const axis=new THREE.Vector3(1,0,0).transformDirection(pivot.matrixWorld);
    controls.push({name:name+'-'+index,pivot_stl_mm:structural(position),axis_stl:[axis.z,axis.x,axis.y]});
  });
}
fs.writeFileSync(path.join(output,'aircraft.stl'),stl,{flag:'wx'});
fs.writeFileSync(path.join(output,'geometry.json'),JSON.stringify({schema_version:1,kind:'redpoint-reference-geometry',aircraft:id,
  triangles,bounds_stl_mm:bounds,cg_stl_mm:[0,0,0],cockpit_eye_stl_mm:structural(model.eye),control_pivots:controls,
  source_frame:'metres; +X right, +Y up, +Z aft; origin at source CG',
  output_frame:'millimetres; +X aft, +Y right, +Z up; origin at source CG',
  transform:'stl_mm = 1000 * [source.z, source.x, source.y]',
  compatibility:{hinge_groups_excluded_from_vector_pivot_offset:hinges.length},
  appearance:'neutral static geometry; STL discards materials/transparency; rain, lining, light sprites and prop blur excluded',
  animation:'pivot metadata retained; this STL does not animate control surfaces',physical_qualification:'not_assessed'},null,2),{flag:'wx'});
model.dispose();
