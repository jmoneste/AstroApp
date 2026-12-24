import {useEffect,useState} from 'react';
import {NumberInput} from './number-input';
import {useRigDevices} from './rig-state';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Result={name:string;position:number|null};
type Status={state:string;action?:string;current_filter?:string;results?:Result[];error?:string};

export function FilterFocus({api,server,canOperate,visible}:{api:Api;server?:number;canOperate:boolean;visible:boolean}) {
  const {rig,devices,cameras}=useRigDevices(api,server,visible);
  const profileId=localStorage.getItem('astroapp.profile.id');
  const [settings,setSettings]=useState(()=>{
    let saved:Record<string,unknown>={};
    try{saved=JSON.parse(localStorage.getItem('astroapp.focus.settings')||'{}')}catch{}
    return {exposure:String(saved.exposure??2),step:String(saved.step??50),initial_steps:String(saved.initial_steps??4),
      backlash:String(saved.backlash??0),limit:String(saved.limit??''),reverse:!!saved.reverse};
  });
  const [status,setStatus]=useState<Status>();
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const ready=!!profileId&&!!server&&cameras.some(camera=>String(camera.DeviceNumber)===rig.slots.main)&&
    ['efw','eaf'].every(role=>devices.some(device=>device.Connected&&String(device.DeviceNumber)===rig.slots[role]));
  const running=status?.action==='filter-positions'&&['Preparing','Focusing'].includes(status.state);
  useEffect(()=>{
    if(!visible)return;
    let current=true;
    const refresh=()=>void api<Status>('/api/focus').then(value=>{if(current)setStatus(value)}).catch(e=>{if(current)setError(e.message)});
    refresh();const timer=setInterval(refresh,1000);
    return()=>{current=false;clearInterval(timer)};
  },[api,visible]);
  async function start(){
    setBusy(true);setError('');
    try {
      setStatus(await api<Status>('/api/focus/filter-positions',{method:'POST',body:JSON.stringify({
        profile_id:Number(profileId),server,exposure:+settings.exposure,step:+settings.step,initial_steps:+settings.initial_steps,
        backlash:+settings.backlash,limit:settings.limit===''?null:+settings.limit,reverse:settings.reverse
      })}));
    } catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  return <section className="panel"><h2>Calculate filter focus positions</h2>
    <p>Point at a star field and roughly focus the main camera. The calculator runs autofocus for each assigned filter, skips NONE and saves each verified absolute position in the EFW and current profile.</p>
    {!ready&&<p className="error-box">Connect and assign the main camera, EFW and EAF in a saved profile.</p>}
    <form onSubmit={e=>{e.preventDefault();void start()}}>
      <fieldset disabled={!canOperate||!ready||running||busy}>
        <div className="guide-settings">
          {([['exposure','Exposure (s)',.05,30,'any'],['step','Focus step',1,10000,1],['initial_steps','Initial steps',1,8,1],
            ['backlash','Backlash',0,10000,1],['limit','Travel limit (optional)',1,100000000,1]] as const).map(([key,label,min,max,step])=>
            <label key={key}>{label}<NumberInput required={key!=='limit'} value={settings[key]} min={min} max={max} step={step}
              onChange={e=>setSettings(old=>({...old,[key]:e.target.value}))}/></label>)}
        </div>
        <label className="check"><input type="checkbox" checked={settings.reverse} onChange={e=>setSettings(old=>({...old,reverse:e.target.checked}))}/>Reverse autofocus direction</label>
        <button>Start filter focus calculation</button>
      </fieldset>
    </form>
    {running&&<button className="danger" onClick={()=>void api('/api/focus/stop',{method:'POST'}).catch(e=>setError(e.message))}>Stop calculation</button>}
    {status?.action==='filter-positions'&&<><p role="status">{status.state}{status.current_filter?' · '+status.current_filter:''}</p>
      <table><thead><tr><th>Slot</th><th>Filter</th><th>Focus position</th></tr></thead><tbody>
        {status.results?.map((slot,i)=><tr key={i}><td>{i+1}</td><td>{slot.name}</td><td>{slot.position??'—'}</td></tr>)}
      </tbody></table></>}
    {(error||status?.action==='filter-positions'&&status.error)&&<p className="error-box" role="alert">{error||status?.error}</p>}
  </section>;
}
