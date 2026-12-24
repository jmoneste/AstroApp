import {PasswordInput} from './password-input';
import {restoreActiveProfile} from './profiles';
import {flushPreferences,writePreference} from './profile-preferences';
import {connectionLocation} from './mount-plan';
import {FocusToolbar} from './focus-toolbar';
import {CenteringSettings} from './centering-settings';
import {CometImaging} from './comet-imaging';
import {Forecast} from './forecast';
import {UsbSpeed} from './usb-speed';
import {DiagnosticTrace} from './diagnostic-trace';
import type {FramingTarget} from './astronomy';
import {Focus} from './focus';
import {FilterFocus} from './filter-focus';
import {Guiding} from './guiding';
import {MountToolbar} from './mount-toolbar';
import {VideoCapture} from './video-capture';
import {NumberInput} from './number-input';
import {CacheSettings} from "./cache-settings";
import {Navigation,names,type DeviceMenu} from "./navigation";
import {LocationPermission} from "./location";
import {RigDevices} from "./rig";
import {GoTo} from "./goto";
import {StorageSettings} from "./storage";
import React, {lazy,Suspense,useCallback, useEffect, useState, useRef} from 'react';
import {createRoot} from 'react-dom/client';
import './style.css';
import {Acquisition} from './acquisition';
import {Astronomy,type AstronomyView} from './astronomy';
import {PolarAlignment} from './polar';
import {Framing,type FramingSelection} from './framing';
import {Requirements} from './requirements';
import {AccessoryControls} from './accessories';
import {Accounts} from './accounts';
import {NetworkSettings,RemoteAccess,ServerPower} from './network';
import {AutomationSettings,SafetyBanner} from './automation';

import {OpticsCalculator, opticalKeys, opticalLabels, type Equipment} from './equipment-optics';
const Help=lazy(()=>import('./help').then(module=>({default:module.Help})));
function OpticalInput({text,...props}:{text:boolean}&React.ComponentPropsWithoutRef<'input'>) {
  return text?<input {...props} type="text"/>:<NumberInput {...props}/>;
}
type Server = {id:number;name:string;url:string};
type Device = {DeviceName:string;DeviceType:string;DeviceNumber:number;UniqueID:string;Connected?:boolean;SerialConfigurable?:boolean;Port?:string;SerialBaud?:number};
async function api<T>(path:string, init:RequestInit={}):Promise<T> {
  const response=await fetch(path,{...init,headers:{'Content-Type':'application/json',...init.headers},credentials:'same-origin'});
  if(!response.ok){let message=`HTTP ${response.status}`;try{const result=await response.json();if(typeof result.detail==='string')message=result.detail;else if(Array.isArray(result.detail))message=result.detail.map((issue:{msg:string;loc:string[]})=>{const field=issue.loc.slice(1).join(' / ');return (field?field+' — ':'')+issue.msg.replace(/^Value error, /,'')}).join(' · ')||message}catch{}throw new Error(message)}
  if(response.status===204)return undefined as T;
  return response.json() as Promise<T>;
}
const post=(body:unknown):RequestInit=>({method:'POST',body:JSON.stringify(body)});
type MotionProgress={mount:{state:string;detail?:string;ends?:number;updated_at:number}|null;solver:{started_at:number;timeout:number;narrowband:boolean;downsample:number;detail?:string}|null};
function MotionStatus(){
 const [value,setValue]=useState<MotionProgress|null>(null);
 const [now,setNow]=useState(Date.now()/1000);
 useEffect(()=>{
   let open=true;
   const refresh=()=>{void api<MotionProgress>('/api/acquisition/mount/progress').then(data=>{if(open){setValue(data);setNow(Date.now()/1000)}}).catch(()=>{});};
   refresh();const timer=setInterval(refresh,1000);return()=>{open=false;clearInterval(timer)};
 },[]);
 if(!value?.mount&&!value?.solver)return null;
 return <div className="panel" role="status" aria-live="polite">
   {value.mount&&<div><b>{value.mount.state.replaceAll('_',' ').toLowerCase()}</b>{value.mount.detail&&<> · {value.mount.detail}</>}{value.mount.ends&&<> · {Math.max(0,Math.ceil(value.mount.ends-now))}s remaining</>}</div>}
   {value.solver&&<div>Plate solving · {value.solver.narrowband?'Narrowband':'Broadband'} · {Math.max(0,Math.floor(now-value.solver.started_at))}s / {value.solver.timeout}s{value.solver.detail&&<> · {value.solver.detail}</>}</div>}
 </div>;
}
function App(){
 const [profileEpoch,setProfileEpoch]=useState(0);
 useEffect(()=>{const loaded=()=>{setProfileEpoch(n=>n+1);setFraming(savedFraming());setFramingDraft(null);setIncomingFraming(null);setQuickTarget('')};const failed=(e:Event)=>setError((e as CustomEvent<string>).detail);window.addEventListener('astro-profile-loaded',loaded);window.addEventListener('astro-preference-error',failed);return()=>{window.removeEventListener('astro-profile-loaded',loaded);window.removeEventListener('astro-preference-error',failed)}},[]);
 const [version,setVersion]=useState('');
 const [username,setUsername]=useState('admin'),[role,setRole]=useState('viewer');
 const [auth,setAuth]=useState<boolean|null>(null),[configured,setConfigured]=useState(true),[password,setPassword]=useState(''),[error,setError]=useState('');
 const [openHardware,setOpenHardware]=useState<'mount'|'focus'|null>(null);
 const [night,setNight]=useState(()=>localStorage.getItem('astro-night')==='true');
 const [previewBrightness,setPreviewBrightness]=useState(()=>Number(localStorage.getItem('astro-preview-brightness')||'100'));
 useEffect(()=>localStorage.setItem('astro-preview-brightness',String(previewBrightness)),[previewBrightness]);
 const [brightness,setBrightness]=useState(()=>Number(localStorage.getItem('astro-brightness')||'100'));
 useEffect(()=>{localStorage.setItem('astro-night',String(night));localStorage.setItem('astro-brightness',String(brightness))},[night,brightness]);
 const [tab,setTab]=useState('Dashboard'),[items,setItems]=useState<Equipment[]>([]),[servers,setServers]=useState<Server[]>([]),[devices,setDevices]=useState<Device[]>([]);
 const [quickTarget,setQuickTarget]=useState('');
 const [videoTarget,setVideoTarget]=useState<{target:string;sequence:number}>();
 const [incomingFraming,setIncomingFraming]=useState<FramingTarget|null>(null);
 const [framing,setFraming]=useState<FramingSelection|null>(null);
 function savedFraming():FramingSelection|null{try{return JSON.parse(localStorage.getItem('astroapp.planner.framing')||'null')}catch{return null}}
 function saveFraming(value:FramingSelection|null){setFraming(value);writePreference('astroapp.planner.framing',JSON.stringify(value))}
 const [framingDraft,setFramingDraft]=useState<FramingSelection|null>(null);
 const [plannerRevision,setPlannerRevision]=useState(0);
 const replacingPlanner=useRef(false);
 async function replacePlanner(value:FramingSelection){
   if(replacingPlanner.current)return;
   replacingPlanner.current=true;
   try{
     const previous=(await api<{id:string;state:string;workspace?:string;mode?:string}[]>('/api/acquisition')).filter(job=>job.workspace==='planner'||!job.workspace&&job.mode==='pointing');
     const removable=['SCHEDULED','PAUSED','COMPLETED','FAILED','ABORTED'];
     if(previous.some(job=>!removable.includes(job.state))){
       if(!confirm('Stop the current Session Planner acquisition and replace it with the new framing? Saved images will be kept.'))return;
       for(const job of previous.filter(job=>!removable.includes(job.state)))await api('/api/acquisition/'+job.id+'/cancel',post({}));
       for(let attempt=0;attempt<60;attempt++){
         const current=await api<typeof previous>('/api/acquisition');
         if(!current.some(job=>previous.some(old=>old.id===job.id)&&!removable.includes(job.state)))break;
         if(attempt===59)throw new Error('The previous session is still stopping. Try importing the framing again.');
         await new Promise(resolve=>setTimeout(resolve,1000));
       }
     }
     for(const job of previous)await api('/api/acquisition/'+job.id,{method:'DELETE'});
     writePreference('astroapp.exposure-groups.Session Planner','[]');
     saveFraming({...value,fromFraming:true});
     await flushPreferences();
     setPlannerRevision(n=>n+1);
     setTab('Session Planner');
   }catch(error){alert(error instanceof Error?error.message:String(error))}
   finally{replacingPlanner.current=false}
 }

 const [visited,setVisited]=useState<string[]>([]);
 useEffect(()=>{
   if(!auth){setVisited([]);return}
   setVisited(current=>current.includes(tab)?current:[...current,tab]);
 },[auth,tab]);
 const [selectedServer,setSelectedServer]=useState<number|null>(null);
 const [diag,setDiag]=useState<{disk_free:number;solver_installed:boolean;status:string}|null>(null);
 const [category,setCategory]=useState('Telescope'),[manufacturer,setManufacturer]=useState(''),[model,setModel]=useState('');
 const [busy,setBusy]=useState(false);
 const [serial,setSerial]=useState('');
 const [serialBaud,setSerialBaud]=useState('');
 const [ports,setPorts]=useState<string[]>([]);
 const [serialDrivers,setSerialDrivers]=useState<Device[]>([]);
 const [serialDriver,setSerialDriver]=useState('');
 const [readingDevice,setReadingDevice]=useState<string|null>(null);
 const [reading,setReading]=useState<Record<string,{value:unknown;error:string|null}>|null>(null);
 const [driverDetailsOpen,setDriverDetailsOpen]=useState(false);
 const [optical,setOptical]=useState<Record<string,string>>({});
 const [editing,setEditing]=useState<Equipment|null>(null);
 const refresh=useCallback(async()=>{try{const [i,s,d]=await Promise.all([api<Equipment[]>('/api/equipment'),api<Server[]>('/api/servers'),api<typeof diag>('/api/diagnostics')]);setItems(i);setServers(s);setDiag(d);window.dispatchEvent(new Event("astro-equipment-changed"))}catch(e){setError(String(e))}},[]);
 useEffect(()=>{
   async function restoreSession(){
     try {
       const status=await api<{configured:boolean;login_bypass:boolean;version:string}>('/api/status');
       setConfigured(status.configured);
       setVersion(status.version);
       const account=await api<{role:string}>('/api/me').catch(async error=>{
         if(!status.login_bypass)throw error;
         await api('/api/login/bypass',post({}));
         return api<{role:string}>('/api/me');
       });
       await restoreActiveProfile(api,account.role!=='viewer');setFraming(savedFraming());setRole(account.role);setAuth(true);
     } catch {setAuth(false)}
   }
   void restoreSession();
 },[]);
 useEffect(()=>{if(auth)void refresh()},[auth,refresh]);
 useEffect(()=>{
   if(!auth||tab!=='Devices'||!driverDetailsOpen||!servers[0]||busy)return;
   let active=true;
   const id=servers[0].id;
   const sync=()=>void api<{devices:Device[]}>(`/api/servers/${id}/devices`).then(result=>{
     if(active){setDevices(result.devices);setSelectedServer(id)}
   }).catch(()=>{});
   const loadPorts=()=>void Promise.all([api<string[]>('/api/local/serial-ports'),api<Device[]>('/api/local/serial-driver-options')])
      .then(([attached,drivers])=>{if(active){setPorts(attached);setSerialDrivers(drivers)}}).catch(()=>{});
   sync();loadPorts();const interval=setInterval(sync,3000);
   return()=>{active=false;clearInterval(interval)};
 },[auth,tab,driverDetailsOpen,servers[0]?.id,busy]);
 useEffect(()=>{
  if(!auth||tab!=='Devices'||!driverDetailsOpen||!readingDevice)return;
  let live=true;
  let timer:ReturnType<typeof setTimeout>;
  const poll=async()=>{
   try {
    const reply=await api<{readings:Record<string,{value:unknown;error:string|null}>}>(readingDevice);
    if(live)setReading(reply.readings);
   } catch {
    if(live)setReading(null);
   } finally {
    if(live)timer=setTimeout(()=>void poll(),5000);
   }
  };
  void poll();
  return()=>{live=false;clearTimeout(timer)};
 },[auth,tab,driverDetailsOpen,readingDevice]);
 const action=async(fn:()=>Promise<void>)=>{setError('');setBusy(true);try{await fn()}catch(e){setError(e instanceof Error?e.message:String(e))}finally{setBusy(false)}};
 if(auth===null)return <main className="center">Connecting…</main>;
 if(!auth)return <main className="login"><section className="login-card"><div className="mark">✦</div><p className="eyebrow">LOCAL OBSERVATORY</p><h1>AstroApp</h1><p>Sign in to your observatory server.</p>{!configured&&<p className="notice">Administrator setup is required on the server. Run the setup command in the project documentation.</p>}<form onSubmit={e=>{e.preventDefault();void action(async()=>{await api('/api/login',post({username,password}));const account=await api<{role:string}>('/api/me');await restoreActiveProfile(api,account.role!=='viewer');setFraming(savedFraming());setRole(account.role);setPassword('');setAuth(true)})}}><label>Username<input required autoComplete="username" value={username} onChange={e=>setUsername(e.target.value)}/></label><label>Password<PasswordInput  autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)}/></label><button disabled={busy||!configured}>Sign in</button></form>{error&&<p className="error">{error}</p>}</section></main>;
 return <div className={'shell'+(night?' night':'')} style={{opacity:brightness/100,'--preview-brightness':previewBrightness/100} as React.CSSProperties}><aside><div className="brand"><span className="mark">✦</span><span>AstroApp<small>OBSERVATORY</small>{version&&<span className="brand-version">Version: {version}</span>}</span></div><Navigation tab={tab} select={name=>{setTab(name);setError('')}}/><div className="sidefoot"><span className="dot"/> Local server<br/><button className="text-button" onClick={()=>void action(async()=>{await flushPreferences();await api('/api/logout',post({}));setAuth(false)})}>Sign out</button></div></aside><main className="content"><header><div><p className="eyebrow">YOUR OBSERVATORY / {(names[tab]||tab).toUpperCase()}</p><h1>{names[tab]||tab}</h1>{tab==='Dashboard'&&diag&&<p className="muted">{(diag.disk_free/1073741824).toFixed(1)} GiB free · {diag.status}</p>}</div><div className="row"><button className="secondary" onClick={()=>void refresh()}>Refresh</button><button className="danger" disabled={role==='viewer'} onClick={()=>{if(confirm('Cancel all running and scheduled camera acquisitions?'))void action(async()=>{await api('/api/acquisition/cancel-all',post({}))})}}>Cancel acquisitions</button><button className="danger" disabled={role==='viewer'} onClick={()=>void action(async()=>{await api('/api/astronomy/abort-solve',post({}))})}>Abort plate solve</button></div></header>{['Imaging','AutoRun','Session Planner','Calibration Frames','Image Gallery','Video Capture','Focus','Guiding','Polar Alignment','Offset','Exposure','Dashboard'].includes(tab)&&<label className="preview-brightness">Preview brightness {previewBrightness}%<input type="range" min="50" max="250" step="5" value={previewBrightness} onChange={e=>setPreviewBrightness(+e.target.value)}/></label>}<SafetyBanner api={api}/><MotionStatus/>{error&&<div className="error-box" role="alert">{error}</div>}
 <div className="settings-grid">
 {tab==='Settings'&&role==='administrator'&&<ServerPower api={api}/>}
 {tab==='Settings'&&<section className="panel"><h2>Display preferences</h2><label className="check"><input type="checkbox" checked={night} onChange={e=>setNight(e.target.checked)}/>Red night mode</label><label>Interface brightness<input type="range" min="30" max="100" value={brightness} onChange={e=>setBrightness(+e.target.value)}/></label>{document.fullscreenEnabled&&<button className="secondary" onClick={()=>void action(async()=>{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen()})}>Toggle fullscreen</button>}</section>}
 {tab==='Settings'&&<NetworkSettings api={api} administrator={role==='administrator'} visible/>}
 {tab==='Settings'&&role==='administrator'&&<RemoteAccess api={api} visible/>}
 <StorageSettings api={api} server={servers[0]?.id} administrator={role==='administrator'} show={tab==='Settings'}/>
 {tab==='Settings'&&<CacheSettings api={api} administrator={role==='administrator'}/>}
 {tab==='Settings'&&<AutomationSettings api={api} administrator={role==='administrator'} visible/>}
 {tab==='Settings'&&<Accounts api={api} administrator={role==='administrator'} onSignedOut={()=>setAuth(false)}/>}
 </div>
 {[...new Set([...visited,tab])].map(view=><div key={view==='Devices'?view:view+':'+profileEpoch} hidden={tab!==view}>
 {renderWorkspace(view,tab===view)}
 </div>)}
 </main>{role!=='viewer'&&<div className="hardware-toolbar"><FocusToolbar api={api} server={servers[0]?.id} open={openHardware==='focus'} setOpen={open=>setOpenHardware(open?'focus':null)}/><MountToolbar api={api} server={servers[0]?.id} workspace={tab} open={openHardware==='mount'} setOpen={open=>setOpenHardware(open?'mount':null)}/></div>}</div>
 function renderWorkspace(tab:string,visible:boolean){return <>
 {visible&&['Framing and Mosaic','AutoRun','Session Planner','Polar Alignment','Video Capture','Comet Imaging'].includes(tab)&&<CenteringSettings api={api} canOperate={role!=='viewer'}/>}
 {tab==='Polar Alignment'&&<details className="panel"><summary>Manual Polar Alignment</summary><PolarAlignment api={api} canOperate={role!=='viewer'}/></details>}
 {tab==='Framing and Mosaic'&&<Framing incoming={incomingFraming} api={api} items={items} servers={servers} visible={visible}
   canOperate={role!=='viewer'} onDraft={setFramingDraft} onClear={()=>{saveFraming(null);setIncomingFraming(null)}}
   onPlan={selection=>void replacePlanner(selection)}/>}
 {['Plate Solving','Target Visibility'].includes(tab)&&<Astronomy key={tab} view={(tab==='Target Visibility'?'Sky Atlas and GoTo':tab) as AstronomyView} api={api} equipment={items} onFraming={target=>{setIncomingFraming({...target});setTab('Framing and Mosaic')}}/>}
 {(tab==='Sampling'||tab==='Guidescope')&&<OpticsCalculator key={tab} mode={tab} items={items} api={api}/>}
 {tab==='System Diagnostics'&&<section className="panel"><h2>Server status</h2>{diag&&Object.entries(diag).map(([key,value])=><div className="result" key={key}><span>{key.replaceAll('_',' ')}</span><b>{key.startsWith('disk_')&&typeof value==='number'?`${(value/1e9).toFixed(2)} GB`:String(value)}</b></div>)}</section>}
 {tab==='System Diagnostics'&&role!=='viewer'&&<UsbSpeed api={api}/>}
 {tab==='System Diagnostics'&&role==='administrator'&&<DiagnosticTrace api={api}/>}
 {tab==='System Diagnostics'&&<Requirements api={api}/>}
 {tab==='Help'&&<Suspense fallback={<p role="status">Loading the manual…</p>}><Help open={setTab} api={api}/></Suspense>}
 {tab==='AutoRun'&&<GoTo visible={visible} api={api} servers={servers} canOperate={role!=='viewer'} onTarget={setQuickTarget}/>}
 {['Dashboard','Imaging','AutoRun','Calibration Frames','Offset','Image Gallery','Session Planner','Polar Alignment'].includes(tab)&&<Acquisition onOffsetSaved={(id,offset)=>setItems(current=>current.map(item=>item.id===id
   ?{...item,properties:{...item.properties,offset}}:item))} key={tab==='Session Planner'?tab+plannerRevision:tab} view={tab} visible={visible} quickTarget={quickTarget} api={api} servers={servers} equipment={items} framing={tab==='Session Planner'?framing:null} onPlanLoaded={saveFraming} onCorrectPlan={()=>setTab('Framing and Mosaic')} canShutdown={role==='administrator'} importFraming={()=>{if(framingDraft)void replacePlanner(framingDraft);else setTab('Framing and Mosaic')}} canOperate={role!=='viewer'}/>}

 {tab==='Video Capture'&&<VideoCapture visible={visible} api={api} server={servers[0]?.id} equipment={items}
   requested={videoTarget} canOperate={role!=='viewer'}/>}
 {tab==='Guiding'&&<Guiding visible={visible} api={api} server={servers[0]?.id} canOperate={role!=='viewer'}/>}
 {tab==='Comet Imaging'&&<CometImaging visible={visible} api={api} server={servers[0]?.id} canOperate={role!=='viewer'}/>}
 {tab==='Filter Focus Calculator'&&<FilterFocus api={api} server={servers[0]?.id} visible={visible} canOperate={role!=='viewer'}/>}
 {(tab==='Focus'||tab==='EAF Backlash Calculator')&&<Focus backlashOnly={tab==='EAF Backlash Calculator'} visible={visible} api={api} server={servers[0]?.id} canOperate={role!=='viewer'}/>}
 {(tab==='Devices'||tab.startsWith('device-'))&&<RigDevices menu={tab.startsWith('device-')?tab.slice(7) as DeviceMenu:undefined}
   visible={visible} api={api} equipment={items} server={servers[0]?.id} canOperate={role!=='viewer'} openMount={()=>setTab('AutoRun')}/>}
 {tab==='Devices'&&<details className="panel" open={driverDetailsOpen} onToggle={event=>setDriverDetailsOpen(event.currentTarget.open)}><summary>Driver connection and diagnostics</summary><div className="driver-diagnostics"><section className="panel"><h2>Local INDI devices</h2>
 <p className="muted">Only hardware detected during the latest scan appears here.</p>
 <button className="secondary" disabled={busy||!servers.length} onClick={()=>void action(async()=>{
   const endpoint=servers[0];
   setDevices([]);setPorts([]);setSerial('');setSerialBaud('');setSerialDriver('');setSerialDrivers([]);
   setReading(null);setReadingDevice(null);
   const r=role==='viewer'?await api<{devices:Device[]}>(`/api/servers/${endpoint.id}/devices`):
     await api<{devices:Device[]}>('/api/profiles/refresh-local-devices',{method:'POST'});
   setDevices(r.devices);setSelectedServer(endpoint.id);
   window.dispatchEvent(new CustomEvent('astro-drivers',{detail:r.devices}));
   if(role!=='viewer'){
     const [attached,drivers]=await Promise.all([api<string[]>('/api/local/serial-ports'),api<Device[]>('/api/local/serial-driver-options')]);
     setPorts(attached);setSerialDrivers(drivers);
   }
 })}>Refresh local devices</button>
 {!devices.length&&<p>{busy?'Scanning local hardware…':'No local equipment detected. Connect equipment and refresh.'}</p>}
 {devices.filter((device,index)=>!device.Port||devices.findIndex(other=>other.Port===device.Port)===index).map(d=>{
   const type=d.DeviceType.toLowerCase(),path=`/api/servers/${selectedServer}/devices/${type}/${d.DeviceNumber}`;
   async function read() {
     const result=await api<{readings:Record<string,{value:unknown;error:string|null}>}>(path);
     setReading(result.readings);setReadingDevice(path);setSerial('');
   }
   return <div className="list-row driver-device-row" key={d.UniqueID}><div><b>{d.DeviceName}</b><small>{d.DeviceType} · {d.Connected?"Connected":"Disconnected"}{d.Port&&<> · {d.Port}{d.SerialBaud? " · "+d.SerialBaud+" baud":null}</>}</small></div>
   <div className="row"><button className="secondary" disabled={busy} onClick={()=>void action(read)}>Read state</button>
   {[true,false].map(connected=><button key={String(connected)} className="secondary" disabled={busy||role==='viewer'||connected===d.Connected} onClick={()=>void action(async()=>{
     const result=await api<{warnings?:string[]}>(path+'/connection',{method:'PUT',
       body:JSON.stringify({connected,location:type==='telescope'&&connected?connectionLocation():undefined})});
     if(result.warnings?.length)setError(result.warnings.join(' · '));setDevices(current=>current.map(item=>item.UniqueID===d.UniqueID?{...item,Connected:connected}:item));await read();
   })}>{connected?'Connect':'Disconnect'}</button>)}</div></div>;
 })}
 {role!=='viewer'&&ports.length>0&&serialDrivers.length>0&&<details>
   <summary>Identify a USB serial device</summary>
   <p className="muted">Generic USB serial adapters may require a driver assignment the first time they are connected.</p>
   <form onSubmit={event=>{event.preventDefault();void action(async()=>{
     const path=`/api/servers/${selectedServer}/devices/${serialDriver}`;
     await api(path+'/serial',{method:'PUT',body:JSON.stringify({port:serial,baud:serialBaud?Number(serialBaud):null})});
     const connection=await api<{warnings?:string[]}>(path+'/connection',{method:'PUT',
       body:JSON.stringify({connected:true,location:serialDriver.startsWith('telescope/')?connectionLocation():undefined})});
     if(connection.warnings?.length)setError(connection.warnings.join(' · '));
     const result=await api<{devices:Device[]}>(`/api/servers/${selectedServer}/devices`);
     setDevices(result.devices);setSerialDrivers(await api<Device[]>('/api/local/serial-driver-options'));
     setSerialDriver('');setSerial('');window.dispatchEvent(new Event('astro-drivers'));
   })}}>
     <label>Driver<select required value={serialDriver} onChange={e=>setSerialDriver(e.target.value)}>
       <option value="">Select a driver</option>{serialDrivers.map(d=><option key={d.UniqueID} value={d.DeviceType+'/'+d.DeviceNumber}>{d.DeviceName} · {d.DeviceType}</option>)}
     </select></label>
     <label>USB serial port<select required value={serial} onChange={e=>setSerial(e.target.value)}>
       <option value="">Select an attached port</option>{ports.map(port=><option key={port}>{port}</option>)}
     </select></label>
     <label>Serial baud rate<select value={serialBaud} onChange={e=>setSerialBaud(e.target.value)}>
       <option value="">Use driver setting</option>{[9600,19200,38400,57600,115200].map(baud=><option key={baud} value={baud}>{baud}{serialDrivers.some(d=>d.DeviceName==="EQMod Mount"&&serialDriver===d.DeviceType+"/"+d.DeviceNumber)?(baud===9600?" · EQMOD cable":baud===115200?" · EQ6-R direct USB":""):""}</option>)}
     </select></label>
     <button disabled={busy||!serialDriver||!serial}>Verify and connect</button>
   </form>
 </details>}
 </section><section className="panel"><h2>Device readings</h2>
 {reading&&readingDevice&&<>
 {role!=='viewer'&&devices.some(d=>d.SerialConfigurable&&readingDevice.endsWith('/'+d.DeviceType.toLowerCase()+'/'+d.DeviceNumber))&&reading.connected?.value===false&&<form onSubmit={e=>{
   e.preventDefault();void action(async()=>{await api(readingDevice+'/serial',{method:'PUT',body:JSON.stringify({port:serial,baud:serialBaud?Number(serialBaud):null})})});
 }}><label>Device USB serial port<select required value={serial} onChange={e=>setSerial(e.target.value)}>
 <option value="">Choose a persistent USB serial port</option>{ports.map(port=><option key={port}>{port}</option>)}
 </select></label><label>Serial baud rate<select value={serialBaud} onChange={e=>setSerialBaud(e.target.value)}>
 <option value="">Use driver setting</option>{[9600,19200,38400,57600,115200].map(baud=><option key={baud} value={baud}>{baud}{devices.some(d=>d.DeviceName==="EQMod Mount"&&readingDevice.endsWith("/"+d.DeviceType+"/"+d.DeviceNumber))?(baud===9600?" · EQMOD cable":baud===115200?" · EQ6-R direct USB":""):""}</option>)}
 </select></label><button disabled={!serial||busy}>Set serial port</button></form>}
 {role!=='viewer'&&readingDevice.includes('/telescope/')&&reading.connected?.value===true&&
 <div className="row">{(reading.atpark?.value===true?[['unpark','Unpark']]:[['tracking-on','Start tracking'],['tracking-off','Stop tracking']]).map(([command,label])=>
 <button key={command} className="secondary" disabled={busy} onClick={()=>{if(confirm(label+' on the selected mount?'))void action(async()=>{
  await api(readingDevice+'/state',{method:'PUT',body:JSON.stringify({action:command})});
  setReading((await api<{readings:Record<string,{value:unknown;error:string|null}>}>(readingDevice)).readings);
 })}}>{label}</button>)}</div>}
 {role!=='viewer'&&<AccessoryControls key={readingDevice} api={api} path={readingDevice} reading={reading}
   onChanged={async()=>setReading((await api<{readings:NonNullable<typeof reading>}>(readingDevice)).readings)}/>}
 {Object.entries(reading).map(([key,value])=><div className="result" key={key}><span>{({coolerpower:'Cooler power',coolingsetpoint:'Cooling setpoint',cooleron:'Cooler status',ccdtemperature:'Sensor temperature'} as Record<string,string>)[key]||key}</span>
 <b title={value.error||undefined}>{key==='coolerpower'&&typeof value.value==='number'?`${value.value}%`:
   key==='cooleron'&&typeof value.value==='boolean'?(value.value?'On':'Off'):
   key==='ccdtemperature'&&typeof value.value==='number'?`${value.value.toFixed(1)} °C`:value.error?'Unavailable':typeof value.value==='object'?JSON.stringify(value.value):String(value.value)}</b></div>)}
 </>}
 </section></div></details>}
 {tab==='Equipment Database'&&<div className="two"><section className="panel"><h2>{editing?'Edit equipment':'Add equipment'}</h2><form onSubmit={e=>{e.preventDefault();void action(async()=>{const properties={...editing?.properties};if(category==='Filter')properties.narrowband=optical.narrowband==='true';else delete properties.narrowband;if(['Main camera','Guide camera'].includes(category))properties.antidew=optical.antidew==='true';else delete properties.antidew;for(const key of opticalKeys(category)){delete properties[key];const value=optical[key]?.trim();if(value)properties[key]=key==='driver_model'?value:Number(value);}const body={category,manufacturer,model,properties};await api(editing?`/api/equipment/${editing.id}`:'/api/equipment',editing?{method:'PUT',body:JSON.stringify(body)}:post(body));setEditing(null);setModel('');setManufacturer('');setOptical({});await refresh()})}}><label>Category<select value={category} onChange={e=>setCategory(e.target.value)}>{['Telescope','Camera lens','Main camera','Guide camera','Mount','Guide scope','OAG','Reducer','Barlow','Extender','HyperStar','Focuser','Filter wheel','Filter','Accessory'].map(x=><option key={x}>{x}</option>)}</select></label><label>Manufacturer<input value={manufacturer} onChange={e=>setManufacturer(e.target.value)}/></label><label>Model<input value={model} onChange={e=>setModel(e.target.value)} required/></label>{opticalKeys(category).map(key=><label key={key}>{opticalLabels[key]}<OpticalInput text={key==='driver_model'}
 min={key==='gain'||key==='offset'?0:0.000001} step={key==='gain'||key==='offset'?1:'any'} value={optical[key]??''} onChange={e=>setOptical({...optical,[key]:e.target.value})}/></label>)}{['Main camera','Guide camera'].includes(category)&&<label className="check"><input type="checkbox" checked={optical.antidew==='true'} onChange={e=>setOptical({...optical,antidew:String(e.target.checked)})}/>Camera has anti-dew heater</label>}{category==='Filter'&&<label className="check"><input type="checkbox" checked={optical.narrowband==='true'} onChange={e=>setOptical({...optical,narrowband:String(e.target.checked)})}/>Narrowband (NB)</label>}<button disabled={busy||role!=='administrator'}>{editing?'Save changes' :'Add to inventory'}</button>{editing&&<button type="button" className="secondary" onClick={()=>{setEditing(null);setModel('');setManufacturer('');setOptical({})}}>Cancel</button>}</form></section><section className="panel"><h2>Inventory</h2><button className="secondary" disabled={busy} onClick={()=>{if(confirm('Import the supplied equipment list and available verified specifications?'))void action(async()=>{await api('/api/equipment/import-initial',post({}));await refresh()})}}>Import supplied inventory</button>{items.length===0&&<p className="muted">No equipment added yet.</p>}{[...new Set(items.map(item=>item.category))].sort().map(section=>
 <details key={section}><summary>{section} · {items.filter(item=>item.category===section).length}</summary>
 {items.filter(item=>item.category===section).map(i=><div className="list-row" key={i.id}><div><b>{i.manufacturer} {i.model}</b><small>{i.category}{i.properties.antidew===true?' · Anti-dew heater':''}</small>{i.properties.derived&&typeof i.properties.derived==='object'?<details><summary>Telescope capabilities</summary>
    {Object.entries(i.properties.derived).map(([key,value])=><div className="result" key={key}><span>{key.replaceAll('_',' ')}</span><b>{typeof value==='number'?value.toFixed(3):String(value)}</b></div>)}</details>:null}</div><div className="row"><button className="secondary" onClick={()=>{setEditing(i);setCategory(i.category);setManufacturer(i.manufacturer);setModel(i.model);setOptical({...Object.fromEntries(opticalKeys(i.category).map(key=>[key,String(i.properties[key]??'')])),antidew:String(i.properties.antidew===true),narrowband:String(i.properties.narrowband===true)})}}>Edit</button><button className="danger" onClick={()=>{if(confirm(`Delete ${i.model}?`))void action(async()=>{await api(`/api/equipment/${i.id}`,{method:'DELETE'});await refresh()})}}>Delete</button></div></div>)}</details>)}</section></div>}
 {tab==='Clear Outside'&&<Forecast api={api}/>}
 {tab==='Exposure'&&<Acquisition view="Exposure" visible={visible} servers={servers} equipment={items} api={api} canOperate={role!=='viewer'}/>}
</>} 
}

createRoot(document.getElementById('root')!).render(<React.StrictMode>{new URLSearchParams(location.search).has("location-permission")?<LocationPermission/>:<App/>}</React.StrictMode>);
