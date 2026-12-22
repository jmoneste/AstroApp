import {readPreference,writePreference} from './profile-preferences';
import {NumberInput} from './number-input';
import {useEffect,useState} from 'react';
import {mountRequest,confirmUnpark} from './mount-plan';
import {profileSite} from './profiles';
import {equatorialAngle} from './coordinates';
import {useRigDevices} from './rig-state';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Position={designation:string;name:string;ra:number;dec:number;east_arcsec_hour:number;north_arcsec_hour:number;utc:string};
type Job={id:string;target:string;workspace:string;state:string;completed:number;total:number;detail?:string};

export function CometImaging({api,server,canOperate,visible=true}:{api:Api;server?:number;canOperate:boolean;visible?:boolean}) {
  const {rig,mount,ready,cameras,devices}=useRigDevices(api,server,visible);
  const [saved]=useState(()=>readPreference('astroapp.comet.settings',{name:'',manual:false,ra:'',dec:'',mode:'stars' as 'stars'|'comet',seconds:'30',count:'10'}));
  const [name,setName]=useState(saved.name);
  const [manual,setManual]=useState(saved.manual);
  const [ra,setRa]=useState(saved.ra);
  const [dec,setDec]=useState(saved.dec);
  const [mode,setMode]=useState<'stars'|'comet'>(saved.mode);
  const [position,setPosition]=useState<Position|null>(null);
  const [seconds,setSeconds]=useState(saved.seconds);
  const [count,setCount]=useState(saved.count);
  useEffect(()=>writePreference('astroapp.comet.settings',JSON.stringify({name,manual,ra,dec,mode,seconds,count})),[name,manual,ra,dec,mode,seconds,count]);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [jobs,setJobs]=useState<Job[]>([]);
  const camera=cameras.find(device=>String(device.DeviceNumber)===rig.slots.main);
  const guide=devices.find(device=>device.Connected&&device.DeviceType==='camera'&&!device.DSLR&&String(device.DeviceNumber)===rig.slots.guide);
  const json=(body:unknown):RequestInit=>({method:'POST',body:JSON.stringify(body)});
  useEffect(()=>{
    let active=true;
    const poll=()=>void api<Job[]>('/api/acquisition').then(items=>{if(active)setJobs(items.filter(job=>job.workspace==='comet'))}).catch(()=>{});
    poll();const timer=setInterval(poll,2000);
    return ()=>{active=false;clearInterval(timer)};
  },[api]);
  async function run(work:()=>Promise<void>){
    setError('');setBusy(true);
    try{await work()}catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  async function updatePosition(){
    const site=profileSite()??await api<{latitude:number;longitude:number;elevation:number}>('/api/astronomy/location/saved');
    const {latitude,longitude,elevation}=site;
    const result=await api<Position>('/api/comets/ephemeris',json({designation:name.trim(),latitude,longitude,elevation}));
    setPosition(result);return result;
  }
  const canStart=canOperate&&ready&&!!camera&&(rig.guidingDisabled||!!guide)&&(manual?!!ra.trim()&&!!dec.trim():!!name.trim())&&!busy&&+seconds>0&&+seconds<=1800&&Number.isInteger(+count)&&+count>=1&&+count<=1000;
  return <div className="two"><section className="panel">
    <h2>Comet Imaging</h2>
    <p>Internet access is required to look up current positions and newly cataloged comets in JPL Horizons.</p>
    <label className="check"><input type="checkbox" checked={manual} onChange={e=>{
      setManual(e.target.checked);setPosition(null);if(e.target.checked)setMode('stars');
    }}/>Enter coordinates manually</label>
    {manual?<><label>Comet name (optional)<input maxLength={100} value={name} onChange={e=>setName(e.target.value)}/></label>
      <label>RA (degrees or HH:MM:SS)<input value={ra} placeholder="191.25 or 12:45:00" onChange={e=>setRa(e.target.value)}/></label>
      <label>Declination (degrees or DMS)<input value={dec} placeholder="-10.5 or -10:30:00" onChange={e=>setDec(e.target.value)}/></label>
      <p>Manual coordinates work offline with Track on stars. Track on comet requires motion rates from Horizons.</p>
    </>:<form onSubmit={event=>{event.preventDefault();void run(async()=>{await updatePosition()})}}>
      <label>Comet designation<input required maxLength={100} placeholder="29P/Schwassmann-Wachmann" value={name}
        onChange={e=>{setName(e.target.value);setPosition(null)}}/></label>
      <button disabled={busy}>Search</button>
    </form>}
    {position&&<p><b>{position.name}</b><br/>RA {position.ra.toFixed(5)}° · Dec {position.dec.toFixed(5)}° · East {position.east_arcsec_hour.toFixed(2)}″/h · North {position.north_arcsec_hour.toFixed(2)}″/h</p>}
    <label>Tracking<select value={mode} onChange={e=>setMode(e.target.value==='comet'?'comet':'stars')}>
      <option value="stars">Track on stars</option><option value="comet" disabled={manual}>Track on comet</option>
    </select></label>
    {mode==='comet'&&<p>Comet tracking requires a mount that supports custom equatorial rates. AstroApp restores sidereal tracking when the run ends.</p>}
    <label>Exposure (seconds)<NumberInput min=".001" max="1800" step="any" value={seconds} onChange={e=>setSeconds(e.target.value)}/></label>
    <label>Light frames<NumberInput min="1" max="1000" step="1" value={count} onChange={e=>setCount(e.target.value)}/></label>
    {!ready||!camera||(!rig.guidingDisabled&&!guide)?<p>Connect a mount, main camera, and guide camera in Profile management. Save a guiding profile for the guide camera and mount.</p>:
      <p>{camera.DeviceName} · {rig.guidingDisabled?'Unguided':'Guiding with '+guide?.DeviceName}</p>}
    <button type="button" disabled={!canStart} onClick={()=>{
      if(!confirm(rig.guidingDisabled?'Slew, plate solve, center, and start imaging?':'Slew, plate solve, center, and start guided imaging?'))return;
      void run(async()=>{
        if(!await confirmUnpark(api,mount))return;
        const sky=manual?{ra:equatorialAngle(ra,true),dec:equatorialAngle(dec,false),name:name.trim()||'Manual comet',designation:''}:
          await updatePosition();
        await api('/api/acquisition',json({server_id:server,camera:camera!.DeviceNumber,target:sky.name.slice(0,100),
          mount:mountRequest({...mount,server:String(server)}),pointings:[{ra:sky.ra,dec:sky.dec}],
          pre_tasks:{guide_camera:rig.guidingDisabled?null:guide!.DeviceNumber,guide_profile:rig.guidingDisabled?null:rig.guidingProfile??null,center:true},
          workspace:'comet',comet:{designation:sky.designation,mode,manual},groups:[{seconds:+seconds,count:+count,frame:'Light'}]}));
      });
    }}>Start comet imaging</button>
    {error&&<p role="alert">{error}</p>}
  </section><section className="panel"><h2>Comet acquisitions</h2>
    {!jobs.length&&<p>No comet runs yet.</p>}
    {jobs.map(job=><div className="list-row" key={job.id}><div><b>{job.target}</b>
      <small>{job.state.toLowerCase()} · {job.completed}/{job.total}</small>{job.detail&&<small>{job.detail}</small>}</div>
      {canOperate&&!['COMPLETED','FAILED','ABORTED'].includes(job.state)&&
        <button type="button" className="danger" disabled={busy} onClick={()=>void run(async()=>{await api('/api/acquisition/'+job.id+'/cancel',json({}))})}>Cancel</button>}
    </div>)}
  </section></div>;
}
