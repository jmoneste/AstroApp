import {useEffect,useState} from 'react';
import {AccessoryControls} from './accessories';
import {useRigDevices} from './rig-state';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Readings=Record<string,{value:unknown;error:string|null}>;

export function FocusToolbar({api,server,open,setOpen}:{api:Api;server?:number;open:boolean;setOpen:(open:boolean)=>void}) {
  const {rig,devices}=useRigDevices(api,server,open);
  const device=devices.find(entry=>entry.Connected&&entry.DeviceType==='focuser'&&String(entry.DeviceNumber)===rig.slots.eaf);
  const path=open&&server&&device?`/api/servers/${server}/devices/focuser/${device.DeviceNumber}`:'';
  const [state,setState]=useState<{path:string;readings:Readings}>();
  const [error,setError]=useState('');
  useEffect(()=>{
    if(!path)return;
    let live=true;
    const read=async()=>{
      try {
        const {readings}=await api<{readings:Readings}>(path);
        if(live){setState({path,readings});setError('')}
      } catch(error) {
        if(live){setState(undefined);setError(String(error))}
      }
    };
    void read();
    const timer=setInterval(()=>void read(),800);
    return()=>{live=false;clearInterval(timer)};
  },[api,path]);
  const readings=state?.path===path?state?.readings:undefined;
  return <div className="mount-toolbar focus-toolbar">
    {open?<section className="panel mount-toolbar-panel" aria-label="EAF controls">
      <div className="row"><strong>EAF controls</strong>
        <button type="button" className="secondary" onClick={()=>setOpen(false)}>Close</button>
      </div>
      {!path?<p>Connect and assign an EAF in Profile management.</p>:
        readings?.absolute?.value===true?<AccessoryControls key={path} api={api} path={path} reading={readings}/>:
        <p>{error|| (readings?'This focuser does not report absolute position control.':'Reading focuser state…')}</p>}
    </section>:<button type="button" className="secondary" onClick={()=>{setError('');setOpen(true)}}>EAF controls</button>}
  </div>;
}
