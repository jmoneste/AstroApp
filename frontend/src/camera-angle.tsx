import {readPreference,writePreference} from './profile-preferences';
import {NumberInput} from './number-input';
import {useCallback,useEffect,useRef,useState} from 'react';
import {useRigDevices,cameraName,rotatorFor} from './rig-state';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type ComparisonTarget={name:string;ra:number;dec:number;rotation:number;half:number};
type Frame={job_id:string;camera:number;server_id:number;metadata:Record<string,string|number>};
type Solution={ra_icrs_deg:number;dec_icrs_deg:number;positive_y_angle_at_center_deg_east_of_north:number;corners_icrs_deg:[number,number][]};
type Server={id:number;name:string};
const rad=Math.PI/180;
const difference=(a:number,b:number)=>((a-b+540)%360)-180;
const norm=(degrees:number)=>((degrees%360)+360)%360;

function projectedCorner(ra:number,dec:number,target:ComparisonTarget):[number,number]|null {
  const x=difference(ra,target.ra)*rad,y=dec*rad,d=target.dec*rad;
  const denominator=Math.sin(d)*Math.sin(y)+Math.cos(d)*Math.cos(y)*Math.cos(x);
  if(denominator<=0)return null;
  return [Math.cos(y)*Math.sin(x)/(denominator*rad),
    (Math.cos(d)*Math.sin(y)-Math.sin(d)*Math.cos(y)*Math.cos(x))/(denominator*rad)];
}

export function useCameraAngle({api,target,servers,canOperate,visible}:{
  api:Api;target:ComparisonTarget|null;servers:Server[];canOperate:boolean;visible:boolean;
}){
  const server=servers[0]?.id;
  const {rig,cameras,devices:allDevices}=useRigDevices(api,server,visible);
  const devices=cameras.length?cameras:allDevices.filter(device=>device.Connected&&device.DeviceType==='camera'&&
    String(device.DeviceNumber)!==rig.slots.guide&&(!rig.side||!device.DSLR));
  const [cameraChoice,setCamera]=useState('');
  const camera=String((devices.find(item=>String(item.DeviceNumber)===cameraChoice)||
    devices.find(item=>String(item.DeviceNumber)===rig.slots.main)||devices[0])?.DeviceNumber||'');
  const [result,setResult]=useState<Solution|null>(null);
  const [frame,setFrame]=useState<Frame|null>(null);
  const [error,setError]=useState('');
  const [phase,setPhase]=useState('');
  const [saved]=useState(()=>readPreference('astroapp.camera-angle.settings',{exposure:5,direction:'1'}));
  const [exposure,setExposure]=useState(saved.exposure);
  const [direction,setDirection]=useState(saved.direction);
  useEffect(()=>writePreference('astroapp.camera-angle.settings',JSON.stringify({exposure,direction})),[exposure,direction]);
  const pending=useRef<AbortController|null>(null);
  const assignedRotator=rotatorFor(rig,camera);
  const rotator=allDevices.some(device=>device.DeviceType==='rotator'&&device.Connected&&String(device.DeviceNumber)===assignedRotator)?assignedRotator:'';

  useEffect(()=>()=>pending.current?.abort(),[]);

  const capture=useCallback(async(signal:AbortSignal)=>{
    if(!target||!camera||!server)return;
    const post=(body:unknown)=>({method:'POST',body:JSON.stringify(body),signal});
    setResult(null);setFrame(null);setPhase('Taking camera preview…');
    const {id}=await api<{id:string}>('/api/acquisition',post({
      server_id:server,camera:+camera,target:target.name,preview:true,solve_preview:true,
      rotator:rotator?+rotator:null,groups:[{seconds:exposure,count:1,frame:'Light'}],
    }));
    const deadline=Date.now()+180_000;
    while(!signal.aborted&&Date.now()<deadline){
      const jobs=await api<{id:string;state:string;detail?:string}[]>('/api/acquisition',{signal});
      const job=jobs.find(item=>item.id===id);
      if(job?.state==='COMPLETED'){
        const latest=(await api<Frame[]>('/api/quick-preview',{signal})).find(item=>item.job_id===id);
        if(!latest)throw Error('The camera preview is no longer available.');
        setFrame(latest);setPhase('Plate solving the preview…');
        setResult(await api<Solution>('/api/acquisition/preview/'+id+'/solve',post({ra:target.ra,dec:target.dec})));
        return;
      }
      if(job&&['FAILED','ABORTED'].includes(job.state))throw Error(job.detail||'Camera preview failed.');
      await new Promise(resolve=>setTimeout(resolve,700));
    }
    if(!signal.aborted)throw Error('Timed out waiting for the camera preview.');
  },[api,camera,exposure,rotator,server,target]);
  const run=useCallback(async(work:(signal:AbortSignal)=>Promise<void>)=>{
    if(pending.current)return;
    const request=new AbortController();
    pending.current=request;setError('');
    try{await work(request.signal)}
    catch(e){if(!request.signal.aborted)setError(e instanceof Error?e.message:String(e))}
    finally{pending.current=null;if(!request.signal.aborted)setPhase('')}
  },[]);
  if(!target)return {controls:null,overlay:null,details:null};
  const measured=frame?.camera===Number(camera)?result:null;
  const skyAngle=measured?.positive_y_angle_at_center_deg_east_of_north;
  const delta=skyAngle===undefined?0:difference(target.rotation,skyAngle);
  const offset=measured?2*Math.asin(Math.min(1,Math.sqrt(Math.sin((target.dec-measured.dec_icrs_deg)*rad/2)**2+
    Math.cos(target.dec*rad)*Math.cos(measured.dec_icrs_deg*rad)*
    Math.sin((target.ra-measured.ra_icrs_deg)*rad/2)**2)))/rad*60:null;
  const corners=measured?.corners_icrs_deg.map(([ra,dec])=>projectedCorner(ra,dec,target));
  const outline=(points:[number,number][])=>points.map(([x,y])=>`${384-384*x/target.half},${384-384*y/target.half}`).join(' ');
  const actual=corners?.every(point=>point!==null)?outline(corners as [number,number][]):'';
  const controls=<><div className="row">
      {rig.side&&<label>Main camera<select disabled={!!phase} value={camera} onChange={e=>{setCamera(e.target.value);setResult(null);setFrame(null)}}>
        <option value="">Choose a connected camera</option>{devices.map(item=><option value={item.DeviceNumber} key={item.DeviceNumber}>{cameraName(rig,item)}</option>)}
      </select></label>}
      <label>Angle exposure (s)<NumberInput min=".1" max="30" step=".1" value={exposure} disabled={!!phase} onChange={e=>setExposure(+e.target.value)}/></label>
      <button disabled={!camera||!!phase||!canOperate||exposure<.1||exposure>30} onClick={()=>void run(capture)}>Get camera angle</button>
    </div>
    {phase&&<p role="status">{phase}</p>}
    {error&&<p className="error-box" role="alert">{error}</p>}
  </>;
  const overlay=actual?<polygon points={actual} fill="#ffb36318" stroke="#ffc27c" strokeWidth="4"
    strokeDasharray="4 7" aria-label="Measured camera footprint"/>:null;
  const details=<>
    {measured&&<><p><span style={{color:'#ffc27c'}}>Dotted amber · measured camera footprint</span></p>
      <p>Framing angle {target.rotation.toFixed(1)}° · Camera angle {skyAngle?.toFixed(1)}° · Difference {Math.abs(delta).toFixed(1)}°</p>
      <p>Center offset {offset?.toFixed(1)}′. {Math.abs(delta)<.1?'Camera angle matches within 0.1°.':`Rotate ${Math.abs(delta).toFixed(1)}° toward ${delta<0?'decreasing':'increasing'} sky position angle, then take another preview to verify.`}</p>
      {!actual&&<p>The measured frame is outside the comparison projection. Move closer to the target and rescan.</p>}
      {rotator&&frame&&canOperate&&<div className="row">
        <label>CAA direction<select value={direction} disabled={!!phase} onChange={e=>setDirection(e.target.value)}>
          <option value="1">Increasing CAA angle increases sky angle</option><option value="-1">Increasing CAA angle decreases sky angle</option></select></label>
        <button disabled={!!phase||Math.abs(delta)<.1} onClick={()=>void run(async signal=>{
          const path='/api/servers/'+frame.server_id+'/devices/rotator/'+rotator;
          const current=await api<{readings:{position?:{value?:number};connected?:{value?:boolean}}}>(path,{signal});
          const position=current.readings.position?.value, reported=frame.metadata.ROTANGLE;
          if(!current.readings.connected?.value||typeof position!=='number')throw Error('Connect the assigned CAA before applying a correction.');
          if(typeof reported!=='number'||Math.abs(difference(position,reported))>.5)throw Error('Take a fresh preview with the CAA attached and connected.');
          const next=norm(position+delta*+direction);
          if(!confirm('Move the CAA to '+next.toFixed(1)+'° after checking clearance?'))return;
          setPhase('Rotating the camera…');
          await api(path+'/position',{method:'PUT',body:JSON.stringify({position:next}),signal});
          await capture(signal);
        })}>Match angle with CAA</button>
      </div>}
    </>}
  </>;
  return {controls,overlay,details};
}
