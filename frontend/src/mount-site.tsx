import {writePreference} from './profile-preferences';
import {useEffect,useState} from 'react';
import {siteAngle} from './coordinates';
import {mountDefaults} from './mount-plan';
type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
export function profileClock(){
  return {timezone:localStorage.getItem('astroapp.mount.zone')||Intl.DateTimeFormat().resolvedOptions().timeZone||'UTC',
    apply_dst:localStorage.getItem('astroapp.mount.dst')!=='false',local_time:localStorage.getItem('astroapp.mount.manual')||''};
}
export function ProfileClock({api,canOperate}:{api:Api;canOperate:boolean}){
  const [clock,setClock]=useState(profileClock);
  const [zones,setZones]=useState<{id:string;offset:string}[]>([]);
  useEffect(()=>{const reload=()=>setClock(profileClock());window.addEventListener('astro-profile-loaded',reload);return()=>window.removeEventListener('astro-profile-loaded',reload)},[]);
  useEffect(()=>{let active=true;const query=new URLSearchParams({apply_dst:String(clock.apply_dst)});if(clock.local_time)query.set('local_time',clock.local_time);
    void api<typeof zones>('/api/acquisition/mount/timezones?'+query).then(data=>{if(active)setZones(data)}).catch(()=>{});return()=>{active=false}},[api,clock.apply_dst,clock.local_time]);
  function update(change:Partial<typeof clock>){const next={...clock,...change};setClock(next);writePreference('astroapp.mount.zone',next.timezone);writePreference('astroapp.mount.dst',String(next.apply_dst));writePreference('astroapp.mount.manual',next.local_time)}
  return <fieldset disabled={!canOperate}><legend>Mount time settings</legend>
    <label>Timezone<select value={clock.timezone} onChange={e=>update({timezone:e.target.value})}>{!zones.some(z=>z.id===clock.timezone)&&<option>{clock.timezone}</option>}{zones.map(z=><option key={z.id} value={z.id}>{z.id} · {z.offset}</option>)}</select></label>
    <label className="check"><input type="checkbox" checked={clock.apply_dst} onChange={e=>update({apply_dst:e.target.checked})}/>Apply daylight saving time (DST)</label>
    <label>Manual local date and time<input type="datetime-local" step="1" value={clock.local_time} onChange={e=>update({local_time:e.target.value})}/></label><small>Leave blank to use current time.</small>
  </fieldset>
}
type SiteClock={latitude:number;longitude:number;elevation:number;utc:string;offset:number};
type ProfileClockReading={utc:string;local:string;offset:number};
const utcText=(value:string)=>value.slice(0,19).replace('T',' ')+' UTC';
const coordinateText=(value:number)=>Number(value.toFixed(5));
const offsetText=(hours:number)=>{const minutes=Math.round(Math.abs(hours)*60);return 'GMT '+(hours<0?'−':'+')+String(Math.floor(minutes/60)).padStart(2,'0')+':'+String(minutes%60).padStart(2,'0')};
export function MountSite({api,server,number,connected}:{api:Api;server?:number;number:number;connected:boolean}){
  const [reported,setReported]=useState<SiteClock|null>(null);
  const [profileTime,setProfileTime]=useState<ProfileClockReading|null>(null);
  const [clockError,setClockError]=useState('');
  const [message,setMessage]=useState('');
  const [busy,setBusy]=useState(false);
  const site=mountDefaults(),clock=profileClock();
  const path=`/api/acquisition/mount/site/${server}/${number}`;
  useEffect(()=>{if(!connected){setReported(null);return}let active=true;const refresh=()=>void api<SiteClock>(path).then(data=>{if(active)setReported(data)}).catch(()=>{if(active)setReported(null)});refresh();const timer=setInterval(refresh,5000);return()=>{active=false;clearInterval(timer)}},[api,path,connected]);
  const clockQuery=new URLSearchParams({zone_name:clock.timezone,apply_dst:String(clock.apply_dst)});
  if(clock.local_time)clockQuery.set('local_time',clock.local_time);
  const clockPath='/api/acquisition/mount/clock?'+clockQuery;
  useEffect(()=>{
    let active=true;
    const refresh=()=>void api<ProfileClockReading>(clockPath).then(data=>{if(active){setProfileTime(data);setClockError('')}}).catch(error=>{if(active){setProfileTime(null);setClockError(error.message)}});
    refresh();const timer=setInterval(refresh,1000);
    return()=>{active=false;clearInterval(timer)}
  },[api,clockPath]);
  async function sync(){setBusy(true);setMessage('');try{await api(path,{method:'PUT',body:JSON.stringify({...clock,local_time:clock.local_time||null,latitude:siteAngle(site.latitude,true),longitude:siteAngle(site.longitude,false),elevation:Number(site.elevation||0)})});setReported(await api<SiteClock>(path));setMessage('Mount location and time synced.')}catch(e){setMessage(String(e))}finally{setBusy(false)}}
  return <details><summary>Mount sync</summary><div className="solve-default-grid"><div><h4>Mount reports</h4>{reported?<p>{coordinateText(reported.latitude)}°, {coordinateText(reported.longitude)}° · {reported.elevation} m<br/>{utcText(reported.utc)} · {offsetText(reported.offset)}</p>:<p>Unavailable</p>}</div><div><h4>Profile settings</h4><p>{site.latitude}°, {site.longitude}° · {site.elevation} m<br/>{clock.timezone} · DST {clock.apply_dst?'on':'off'}<br/>{profileTime?<>{utcText(profileTime.utc)} · {offsetText(profileTime.offset)}<br/>{profileTime.local.slice(0,19).replace('T',' ')} local time {clock.local_time?'(manual)':''}</>:clockError||'Reading profile time…'}</p></div></div><button className="secondary" disabled={busy||!connected} onClick={()=>void sync()}>Sync to mount</button>{message&&<p role="status">{message}</p>}</details>
}
