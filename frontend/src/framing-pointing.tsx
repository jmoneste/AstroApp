import {useEffect,useState} from 'react';
import {mountRequest,confirmUnpark} from './mount-plan';
import {cameraName,useRigDevices} from './rig-state';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Target={ra:number;dec:number;name:string};
type Server={id:number;name:string};

export function FramingPointing({api,servers,target,canOperate,visible,reset,focalLength}:{
  api:Api;servers:Server[];target:Target|null;canOperate:boolean;visible:boolean;reset:number;focalLength?:number;
}) {
  const [camera,setCamera]=useState('');
  const [centered,setCentered]=useState<Target|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [status,setStatus]=useState('');
  const [progress,setProgress]=useState('');
  useEffect(()=>{
    if(!busy)return;
    let live=true;
    const poll=()=>void api<{mount?:{state:string;detail?:string;ends?:number};solver?:{detail?:string;started_at:number;timeout:number}}>('/api/acquisition/mount/progress')
      .then(value=>{if(live)setProgress([value.mount?.state.replaceAll('_',' '),value.mount?.detail,value.mount?.ends?Math.max(0,Math.ceil(value.mount.ends-Date.now()/1000))+'s remaining':'',value.solver?.detail].filter(Boolean).join(' · '))}).catch(()=>{});
    poll();const timer=setInterval(poll,1000);return()=>{live=false;clearInterval(timer)};
  },[api,busy]);
  const server=servers[0]?.id;

  const {rig,mount,ready,cameras}=useRigDevices(api,server,visible);
  const currentCamera=cameras.find(item=>String(item.DeviceNumber)===camera)||
    cameras.find(item=>String(item.DeviceNumber)===rig.slots.main)||cameras[0];
  useEffect(()=>{setCentered(null);setError('');setStatus('')},[reset]);

  const sameTarget=centered?.name===target?.name;
  const moved=!!(sameTarget&&centered&&target&&(centered.ra!==target.ra||centered.dec!==target.dec));

  async function act(recenter:boolean){
    if(!target||!currentCamera||!server||!ready)return;
    setError('');setStatus('');
    try{
      const config=mountRequest(mount);
      setBusy(true);
      if(!await confirmUnpark(api,mount))return;
      await api('/api/acquisition/mount/center-frame',{method:'PUT',body:JSON.stringify({
        mount:{...config,solve_focal_mm:focalLength},target:{ra:target.ra,dec:target.dec},camera_server:server,camera:currentCamera.DeviceNumber,recenter,
      })});
      setCentered(target);
      setStatus('Center verified within '+mount.tolerance+' arcseconds.');
    }catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  return <section className="panel" hidden={!target&&!busy}>
    <h2>Point the mount</h2>
    <p className="muted">Slew and center goes directly to the current framing center. Recenter plate-solves the current view first and makes small corrections toward the updated framing.</p>
    {rig.side&&<p className="muted">Choose a camera to measure the center. Slewing moves the entire rig. Adjust the other cameras mechanically if their centers differ.</p>}
    {moved&&<p role="status">Frame center moved. Choose Slew and center or Recenter to use the updated coordinates.</p>}
    <form onSubmit={e=>{e.preventDefault();void act(false)}}>
      {rig.side&&<label>Plate-solving camera<select required value={currentCamera?.DeviceNumber??''} onChange={e=>setCamera(e.target.value)}>
        <option value="">Choose a connected camera</option>
        {cameras.map(item=><option key={item.DeviceNumber} value={item.DeviceNumber}>{cameraName(rig,item)}</option>)}
      </select></label>}
      {(!ready||!currentCamera)&&<p className="muted">Connect and assign the mount and main camera in Profile management.</p>}
      <div className="row">
        <button type="submit" disabled={!target||!currentCamera||!ready||busy||!canOperate}>Slew and center</button>
        <button type="button" disabled={!target||!currentCamera||!ready||busy||!canOperate} onClick={()=>void act(true)}>Recenter</button>
        {busy&&<button type="button" className="danger" onClick={()=>void api('/api/acquisition/mount/abort',{method:'POST'})
          .then(()=>setStatus('Abort requested.')).catch(e=>setError(e.message))}>Abort centering</button>}
      </div>
    </form>
    {busy&&progress&&<p role="status">{progress}</p>}
    {status&&!moved&&<p role="status">{status}</p>}
    {error&&<p className="error-box" role="alert">{error}</p>}
  </section>;
}
