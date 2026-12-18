import {writePreference} from './profile-preferences';
import {useEffect,useState} from 'react';
import {siteAngle} from './coordinates';
import {mountDefaults} from './mount-plan';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;

export function MountSite({api,server,number,connected}:{api:Api;server?:number;number:number;connected:boolean}){
  const [zone,setZone]=useState(()=>localStorage.getItem('astroapp.mount.zone')||Intl.DateTimeFormat().resolvedOptions().timeZone||'UTC');
  const [manual,setManual]=useState('');
  const [dst,setDst]=useState(()=>localStorage.getItem('astroapp.mount.dst')!=='false');
  const [open,setOpen]=useState(false);
  const [zones,setZones]=useState<{id:string;offset:string}[]>([]);
  useEffect(()=>{
    if(!open)return;
    const abort=new AbortController();
    const query=new URLSearchParams({apply_dst:String(dst)});
    if(manual)query.set('local_time',manual);
    void api<typeof zones>('/api/acquisition/mount/timezones?'+query,{signal:abort.signal})
      .then(result=>{if(!abort.signal.aborted)setZones(result)})
      .catch(e=>{if(!abort.signal.aborted)setError(e.message)});
    return ()=>abort.abort();
  },[api,open,dst,manual]);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState('');
  const [error,setError]=useState('');
  async function sync(useManual:boolean){
    setBusy(true);setMessage('');setError('');
    try{
      const site=mountDefaults();
      const result=await api<{utc:string;timezone:string}>(`/api/acquisition/mount/site/${server}/${number}`,{
        method:'PUT',body:JSON.stringify({latitude:siteAngle(site.latitude,true),longitude:siteAngle(site.longitude,false),
          elevation:Number(site.elevation||0),timezone:zone,local_time:useManual?manual:null,apply_dst:dst}),
      });
      writePreference('astroapp.mount.zone',result.timezone);
      writePreference('astroapp.mount.dst',String(dst));
      setMessage(`Mount location and time synced · ${result.utc} · ${result.timezone}`);
    }catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  return <details onToggle={e=>setOpen(e.currentTarget.open)}><summary>Mount location and time</summary>
    <p className="muted">Uses the observing location saved in the app. Enter a timezone for the observing site.</p>
    <label>Timezone<select value={zone} disabled={busy||!zones.length} onChange={e=>setZone(e.target.value)}>
      {!zones.some(item=>item.id===zone)&&<option value={zone}>{zone}</option>}
      {zones.map(item=><option key={item.id} value={item.id}>{item.id} · {item.offset}</option>)}
    </select></label>
    <label className="check"><input type="checkbox" checked={dst} onChange={e=>setDst(e.target.checked)}/>Apply daylight saving time (DST)</label>
    <button className="secondary" disabled={busy||!connected||!zone.trim()} onClick={()=>void sync(false)}>Sync location and current time</button>
    <label>Manual local date and time<input type="datetime-local" step="1" value={manual} onChange={e=>setManual(e.target.value)}/></label>
    <button className="secondary" disabled={busy||!connected||!manual||!zone.trim()} onClick={()=>void sync(true)}>Apply manual time and location</button>
    {message&&<p role="status">{message}</p>}{error&&<p className="error-box" role="alert">{error}</p>}
  </details>;
}
