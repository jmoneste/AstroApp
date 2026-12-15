import {NumberInput} from './number-input';
import {useEffect,useRef,useState} from 'react';
import {LocationFields} from './location';
import {siteAngle} from './coordinates';
import {mountDefaults,type FilterCentering} from './mount-plan';
import {activeRigSlot,type Rig} from './rig';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Site={latitude:number;longitude:number;elevation:number};
type Profile={id:number;name:string;side:boolean;camera_count?:number;labels?:Record<string,string>;slots:Record<string,number>;
  location:Site;minimum_altitude:number;telescope_id?:number|null;guide_scope_id?:number|null;guiding_profile_id?:number|null;centering?:{probe:number;tolerance:number;filters?:FilterCentering};
  device_settings?:Rig['deviceSettings'];planner?:Rig['planner'];guide_rate?:number};

export function profileSite(){
  try {return JSON.parse(localStorage.getItem('astroapp.profile.site')||'null') as (Site&{minimum_altitude:number})|null}
  catch {return null}
}
const asFields=(site:Site)=>({latitude:String(site.latitude),longitude:String(site.longitude),elevation:String(site.elevation??0)});
export function profileFields(){
  const site=profileSite();
  return site?asFields(site):{latitude:'',longitude:'',elevation:'0'};
}

export function profileRig(profile:Profile):Rig {
  return {side:profile.side,cameraCount:profile.camera_count??3,labels:profile.labels,slots:Object.fromEntries(Object.entries(profile.slots).map(([key,id])=>[key,String(id)])),
    planner:profile.planner,guideRate:profile.guide_rate??.5,telescope:profile.telescope_id??null,guideScope:profile.guide_scope_id??null,guidingProfile:profile.guiding_profile_id??null,deviceSettings:profile.device_settings,
    centering:profile.centering?{probe:String(profile.centering.probe),tolerance:String(profile.centering.tolerance),filters:profile.centering.filters}:undefined};
}

export function deviceProfilePayload(rig:Rig){
  const centering=rig.centering||mountDefaults();
  return {side:rig.side,camera_count:rig.cameraCount??3,labels:rig.labels||{},slots:Object.fromEntries(Object.entries(rig.slots)
    .filter(([key,id])=>id&&activeRigSlot(rig,key)).map(([key,id])=>[key,+id])),
    telescope_id:rig.telescope??null,guide_scope_id:rig.guideScope??null,guiding_profile_id:rig.guidingProfile??null,
    centering:{probe:+centering.probe,tolerance:+centering.tolerance,
      filters:Object.fromEntries(Object.entries(rig.centering?.filters??{}).map(([slot,item])=>[slot,{
        exposure:item.exposure===''||item.exposure==null?null:Number(item.exposure),
        gain:item.gain===''||item.gain==null?null:Number(item.gain),
      }]))},guide_rate:rig.guideRate??.5};
}

export async function saveDeviceProfile(api:Api, rig:Rig) {
  const id=localStorage.getItem('astroapp.profile.id');
  if(!id)throw Error('Select or create a profile in Profile management.');
  return profileRig(await api<Profile>(`/api/profiles/${id}/devices`,{method:'PUT',body:JSON.stringify(deviceProfilePayload(rig))}));
}

export function Profiles({api,rig,apply,canOperate,onConnected}:{api:Api;rig:Rig;apply:(rig:Rig)=>void;canOperate:boolean;onConnected:()=>void}) {
  const [profiles,setProfiles]=useState<Profile[]>([]);
  const [selected,setSelected]=useState(()=>localStorage.getItem('astroapp.profile.id')||'');
  const [editing,setEditing]=useState<number|'new'|null>(null);
  const [name,setName]=useState('');
  const [site,setSite]=useState(profileFields);
  const [minimum,setMinimum]=useState(()=>String(profileSite()?.minimum_altitude??25));
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [status,setStatus]=useState('');
  const [connectionWarnings,setConnectionWarnings]=useState<string[]>([]);
  const warningDialog=useRef<HTMLDialogElement>(null);
  useEffect(()=>{
    if(connectionWarnings.length&&!warningDialog.current?.open)warningDialog.current?.showModal();
  },[connectionWarnings]);
  const slotNames:Record<string,string>={main:'Main camera',second:'Main camera 2',third:'Main camera 3',guide:'Guide camera',
    mount:'Mount',eaf:'Focuser',efw:'Filter wheel',caa:'Rotator',caaSecond:'Rotator 2',caaThird:'Rotator 3',power:'Power box'};
  const refresh=()=>api<Profile[]>('/api/profiles').then(setProfiles);
  useEffect(()=>{
    const reload=()=>void api<Profile[]>('/api/profiles').then(setProfiles).catch(e=>setError(e.message));
    reload();
    window.addEventListener('astro-profile-saved',reload);
    if(!profileSite())void api<Site>('/api/astronomy/location/saved').then(location=>setSite(current=>current.latitude?current:asFields(location))).catch(()=>{});
    return ()=>window.removeEventListener('astro-profile-saved',reload);
  },[api]);
  function remember(profile:Profile){
    setSelected(String(profile.id));
    localStorage.setItem('astroapp.profile.id',String(profile.id));
    localStorage.setItem('astroapp.profile.site',JSON.stringify({...profile.location,minimum_altitude:profile.minimum_altitude}));
    if(profile.guiding_profile_id)localStorage.setItem('astroapp.guide.profile',String(profile.guiding_profile_id));
    apply(profileRig(profile));
  }
  async function connect(value:Rig, discoverAll=false,profileId?:number){
    const result=await api<{errors:Record<string,string>;verified?:number;slots?:Record<string,number>}>('/api/profiles/connect',{
      method:'POST',body:JSON.stringify({...deviceProfilePayload(value),discover_all:discoverAll,profile_id:profileId})});
    if(discoverAll&&result.slots){
      const inactive=Object.fromEntries(Object.entries(value.slots).filter(([key])=>!activeRigSlot(value,key)));
      apply({...value,slots:{...inactive,...Object.fromEntries(Object.entries(result.slots).map(([key,id])=>[key,String(id)]))}});
    }
    onConnected();
    const errors=Object.entries(result.errors).map(([slot,msg])=>`${slotNames[slot]??slot}: ${msg}`);
    if(errors.length)setConnectionWarnings(errors)
    else setStatus(discoverAll?`${result.verified} devices connected and verified.`:'Profile loaded.');
  }
  async function run(work:()=>Promise<void>){
    setBusy(true);setStatus('');setError('');
    try{await work()}catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  async function disconnect(){
    try {
      const result=await api<{disconnected:number;errors:Record<string,string>}>('/api/profiles/disconnect-all',{method:'POST'});
      const failures=Object.entries(result.errors).map(([device,message])=>device+': '+message);
      if(failures.length)setError(failures.join(' · '));
      if(result.disconnected)setStatus(`Disconnected ${result.disconnected} ${result.disconnected===1?'device':'devices'}.`);
      else if(!failures.length)setStatus('No devices were connected.');
    } finally {onConnected()}
  }
  const current=profiles.find(profile=>String(profile.id)===selected);
  useEffect(()=>{
    if(!current)return;
    const notify=(event:Event)=>{
      const devices=(event as CustomEvent<{DeviceNumber:number}[]>).detail;
      if(!devices)return;
      const online=new Set(devices.map(device=>device.DeviceNumber));
      const offline=Object.entries(current.slots).flatMap(([role,number])=>online.has(number)?[]:[
        `${slotNames[role]??role}: ${current.device_settings?.[String(number)]?.device_name??'Assigned device'} is offline.`,
      ]);
      if(offline.length)setConnectionWarnings(offline);
    };
    window.addEventListener('astro-drivers',notify);
    return ()=>window.removeEventListener('astro-drivers',notify);
  },[current]);
  return <section className="rig-device"><h3>Profiles</h3>
    <label>Saved profile<select value={selected} disabled={!canOperate||busy} onChange={e=>{
      const profile=profiles.find(p=>p.id===+e.target.value);
      if(!profile)return;
      setEditing(null);remember(profile);setSite(asFields(profile.location));setMinimum(String(profile.minimum_altitude));
      void run(()=>connect(profileRig(profile),false,profile.id));
    }}><option value="" disabled>Select profile</option>{profiles.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
    <div className="row">
      <button className="secondary" disabled={busy||!canOperate} onClick={()=>void run(()=>current?connect(profileRig(current),false,current.id):connect(rig,true))}>Connect All</button>
      <button className="secondary" disabled={busy||!canOperate} onClick={()=>void run(disconnect)}>Disconnect All</button>
      <button className="secondary" disabled={busy||!canOperate||!current} onClick={()=>{
        if(!current)return;
        setName(current.name);setSite(asFields(current.location));setMinimum(String(current.minimum_altitude));setEditing(current.id);
      }}>Edit profile</button>
      <button className="danger" disabled={busy||!canOperate||!current} onClick={()=>{
        if(!current||!confirm('Delete '+current.name+'? This cannot be reversed.'))return;
        void run(async()=>{
          await api('/api/profiles/'+current.id,{method:'DELETE'});
          localStorage.removeItem('astroapp.profile.id');localStorage.removeItem('astroapp.profile.site');
          setSelected('');setEditing(null);setStatus('Profile deleted.');apply({...rig,planner:undefined,guideRate:.5});await refresh();
        });
      }}>Delete profile</button>
      <button className="secondary" disabled={busy||!canOperate} onClick={()=>{setName('');setEditing('new')}}>New profile</button>
    </div>
    {canOperate&&editing!==null&&<form onSubmit={e=>{e.preventDefault();void run(async()=>{
      const location={latitude:siteAngle(site.latitude,true),longitude:siteAngle(site.longitude,false),elevation:+site.elevation};
      const result=await api<Profile>(editing==='new'?'/api/profiles':'/api/profiles/'+editing,{
        method:editing==='new'?'POST':'PUT',
        body:JSON.stringify({...deviceProfilePayload(rig),name:name.trim(),location,minimum_altitude:+minimum,planner:rig.planner||{}}),
      });
      remember(result);await refresh();setEditing(null);setStatus('Profile saved.');
    })}}>
      <label>Profile name<input required maxLength={80} value={name} onChange={e=>setName(e.target.value)} placeholder="Home or remote site"/></label>
      <LocationFields api={api} values={site} update={change=>setSite(old=>({...old,...change}))}/>
      <label>Minimum altitude for target visibility (°)<NumberInput required min="0" max="90" step="any" value={minimum} onChange={e=>setMinimum(e.target.value)}/></label>
      <div className="row"><button disabled={busy}>Save profile</button><button type="button" className="secondary" onClick={()=>setEditing(null)}>Cancel</button></div>
    </form>}
    <dialog ref={warningDialog} onClose={()=>setConnectionWarnings([])} aria-labelledby="profile-connection-title">
      <h3 id="profile-connection-title">Equipment connection</h3>
      <ul>{connectionWarnings.map(message=><li key={message}>{message}</li>)}</ul>
      <form method="dialog"><button>Dismiss</button></form>
    </dialog>
    {status&&<p role="status">{status}</p>}{error&&<div className="error-box row"><span role="alert">{error}</span>
      <button type="button" className="secondary" aria-label="Dismiss profile warning" onClick={()=>setError('')}>×</button>
    </div>}
  </section>;
}
