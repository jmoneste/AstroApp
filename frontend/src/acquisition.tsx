import {readPreference,writePreference} from './profile-preferences';
import {FlatSettings} from './flat-settings';
import {NumberInput} from './number-input';
import {Projects,object,range} from './projects';
import {CaptureFiles} from './capture-files';
import {imagingSlots,loadRig} from './rig';
import {acquisitionRefocus} from './refocus-settings';
import {AduHistogram} from './adu-histogram';
import {PolarCorrection,type Baseline} from './polar-correction';
import {SkyThumbnail} from './sky-thumbnail';
import {useRigDevices,cameraName,rotatorFor} from "./rig-state";
import {OffsetCalibration} from "./offset";
import {useEffect, useMemo, useState} from 'react';
import {cameraCategories, type Equipment} from './equipment-optics';
import {mountRequest,confirmUnpark} from './mount-plan';
import type {FramingSelection} from './framing';
import {BackgroundEstimate} from './background';

type MeridianStatus={phase:"countdown"|"waiting"|"flipping"|"completed";due?:number|null;started_at?:number;completed_at?:number|null};
type Job = {meridian?:MeridianStatus|null;camera:number;server_id:number;parallel?:boolean; mode?:string; workspace?:"planner"|"autorun"|null; id: string; target: string; state: string; detail: string | null; completed: number; total: number; exposure_ends: number | null};
function meridianStatus(status:MeridianStatus|undefined|null,now:number){
  if(!status)return null;
  const duration=(seconds:number)=>{
    const value=Math.max(0,Math.ceil(seconds));
    return [Math.floor(value/3600),Math.floor(value%3600/60),value%60].map(n=>String(n).padStart(2,'0')).join(':');
  };
  if(status.phase==='countdown')return 'Time to meridian flip · '+duration((status.due??now/1000)-now/1000);
  if(status.phase==='waiting')return 'Waiting to flip · '+duration(now/1000-(status.started_at??now/1000))+' elapsed · '+duration((status.due??now/1000)-now/1000)+' remaining';
  if(status.phase==='flipping')return 'Meridian flip in progress';
  return 'Meridian flip completed successfully'+(status.completed_at?' · '+new Date(status.completed_at*1000).toLocaleTimeString():'');
}

type ImageRef={job_id:string;sequence:number};
const imageKey=(item:ImageRef)=>item.job_id+'/'+item.sequence;
type Image = {camera:number; server_id:number;job_id: string; sequence: number; metadata: Record<string, string | number>; created_at: number; preview_ready: boolean; quality: Record<string,number|null> | null};
type Server = {id: number; name: string};
type Group = {seconds: string; count: string; gain: string; offset: string; binning: string; temperature: string; delay: string; frame: string; filter_slot?:string; auto_flat?:boolean; flat_reference?:string};

const newGroup = (frame = 'Light'): Group => ({seconds: '5', count: '1', gain: '0', offset: '', binning: '1', temperature: '', delay: '0', frame});
function readExposureGroups(key:string):Group[]|null {
  try {
    const saved=JSON.parse(localStorage.getItem(key)??'null');
    return Array.isArray(saved)&&saved.length<=32&&saved.every(group=>group&&
      ['seconds','count','gain','offset','binning','temperature','delay','frame'].every(key=>typeof group[key]==='string'))
      ?saved:null;
  } catch {
    return null;
  }
}
const json = (body: unknown): RequestInit => ({method: 'POST', body: JSON.stringify(body)});
const removable = ['SCHEDULED','PAUSED','COMPLETED','FAILED','ABORTED'];
const terminal = ['COMPLETED', 'FAILED', 'ABORTED'];
function workspaceJobs(jobs:Job[],view:string){
  return jobs.filter(job=>view==='Session Planner'?(job.workspace==='planner'||!job.workspace&&job.mode==='pointing')
    :view==='AutoRun'?(job.workspace==='autorun'||!job.workspace&&job.mode==='camera'):false);
}
const editingCameraView=(view:string)=>['Imaging','AutoRun','Calibration Frames','Session Planner','Polar Alignment','Exposure','Offset'].includes(view);

function groupFilterName(slot:string|undefined,filters:string[]){
  return slot==null||slot===''?'Current':filters[+slot]??'Unavailable';
}
function GroupTable({groups,update,calibration,lightOnly,iso,canSetTemperature,template,reference,filters}:{groups:Group[];update:(groups:Group[])=>void;calibration:boolean;lightOnly:boolean;iso?:number[];canSetTemperature:boolean;template:Group;reference:Group|null;filters:string[]}){
  const [draft,setDraft]=useState<Group|null>(null);
  const [editing,setEditing]=useState<number|null>(null);
  const group=draft??reference??template;
  const fields=[['seconds','Exposure (s)'],['count','Count'],['gain','Gain'],['offset','Offset'],['binning','Bin'],['temperature','Temperature (°C)'],['delay','Delay (s)']] as const;
  const visibleFields=fields.filter(([key])=>(key!=='temperature'||canSetTemperature)&&(!iso||!['offset','binning','temperature'].includes(key)&&(key!=='gain'||iso.length>0)));
  function minimum(key:typeof fields[number][0]){
    return key==='temperature'?-15:key==='seconds'?.001:key==='count'||key==='binning'?1:0;
  }
  const valid=group.seconds!==''&&group.count!==''&&visibleFields.every(([key])=>{
    const value=group[key];
    return value===''||(+value>=minimum(key)&&(key==='temperature'?+value<=30:key==='binning'?+value<=16:true)&&
      (['seconds','temperature','delay'].includes(key)||Number.isInteger(+value)));
  });
  useEffect(()=>{setDraft(null);setEditing(null)},[reference]);
  return <>
    <fieldset><legend>Exposure group editor</legend>
      {!lightOnly&&<label>Frame type<select value={group.frame} onChange={e=>setDraft({...group,frame:e.target.value,auto_flat:false})}>
        {(calibration?['Dark','Flat','Bias','Dark flat']:['Light','Dark','Flat','Bias','Dark flat']).map(frame=><option key={frame}>{frame}</option>)}
      </select></label>}
      {filters.length>0&&<label>Filter<select value={group.filter_slot??''} onChange={e=>setDraft({...group,filter_slot:e.target.value})}>
        <option value="">Keep current filter</option>{filters.map((name,index)=><option key={index} value={index}>{name}</option>)}
      </select></label>}
      {visibleFields.map(([key,label])=>iso&&key==='gain'?<label key={key}>ISO<select value={iso.includes(+group.gain)?group.gain:''} onChange={e=>setDraft({...group,gain:e.target.value})}>
        <option value="">Current ISO</option>{iso.map(value=><option key={value}>{value}</option>)}
      </select></label>:<label key={key}>{label}<NumberInput min={minimum(key)} max={key==='temperature'?30:key==='binning'?16:undefined} step={['seconds','temperature','delay'].includes(key)?'any':1} value={group[key]} onChange={e=>setDraft({...group,[key]:e.target.value})}/></label>)}
      {calibration&&group.frame==='Flat'&&group.flat_reference&&<p>Using the selected light for camera settings and recorded focus position.</p>}
      {calibration&&group.frame==='Flat'&&<label className="check"><input type="checkbox" checked={!!group.auto_flat} onChange={e=>setDraft({...group,auto_flat:e.target.checked})}/>Automatic flat exposure and matching dark flats. Cover the telescope when prompted.</label>}
      <button type="button" className="secondary" disabled={!valid||(editing===null&&groups.length>=32)} onClick={()=>{
        update(editing===null?[...groups,group]:groups.map((item,index)=>index===editing?group:item));setDraft(null);setEditing(null);
      }}>{editing===null?'Add exposure group':'Update exposure group'}</button>
      {editing!==null&&<button type="button" className="secondary" onClick={()=>{setDraft(null);setEditing(null)}}>Cancel edit</button>}
    </fieldset>
    <fieldset><legend>Exposure groups</legend>
      {!groups.length?<p>Add an exposure group to start.</p>:<div className="group-table"><table><thead><tr><th>Type</th>{filters.length>0&&<th>Filter</th>}{visibleFields.map(([key,label])=><th key={key}>{iso&&key==='gain'?'ISO':label}</th>)}<th>Actions</th></tr></thead><tbody>
      {groups.map((item,index)=><tr key={index}><td>{item.frame}{item.auto_flat?' (automatic)':''}</td>{filters.length>0&&<td>{groupFilterName(item.filter_slot,filters)}</td>}{visibleFields.map(([key])=><td key={key}>{item[key]||'—'}</td>)}<td>
        <button type="button" className="secondary" onClick={()=>{setDraft(lightOnly?{...item,frame:"Light",auto_flat:false}:item);setEditing(index)}}>Edit</button>
        <button type="button" className="secondary" onClick={()=>{update(groups.filter((_,i)=>i!==index));setDraft(null);setEditing(null)}}>Delete</button>
      </td></tr>)}</tbody></table></div>}
    </fieldset>
  </>;
}
type UsbTransfer = {state?:'moving'|'cancelling'|'cancelled'|'finished'|'failed';action?:'copy'|'move';total_bytes:number;bytes_copied:number;
  moved:number;total_files:number;remaining_seconds?:number;errors?:string[]};

function UsbExport({api,calibration,statusOnly=false,refresh}:{api:<T>(path:string,init?:RequestInit)=>Promise<T>;calibration:boolean;statusOnly?:boolean;refresh:()=>void}){
  const [drives,setDrives]=useState<{id:string;path:string;usb:boolean}[]>([]);
  const [choice,setChoice]=useState('');
  const [pending,setPending]=useState(false);
  const [transfer,setTransfer]=useState<UsbTransfer>();
  const [status,setStatus]=useState('');
  const [error,setError]=useState('');
  const path='/api/acquisition/usb-export';
  const moving=transfer?.state==='moving'||transfer?.state==='cancelling';

  useEffect(()=>{
    let active=true;
    const request=()=>void api<{mounts:typeof drives}>('/api/storage').then(result=>{
      if(active)setDrives(result.mounts.filter(item=>item.usb));
    }).catch(e=>{if(active)setError(e.message)});
    request();
    const timer=setInterval(request,5000);
    return ()=>{active=false;clearInterval(timer)};
  },[api]);
  useEffect(()=>{
    let active=true;
    const request=()=>void api<UsbTransfer>(path).then(value=>{if(active)setTransfer(value)})
      .catch(e=>{if(active)setError(e.message)});
    request();
    const timer=setInterval(request,1000);
    return ()=>{active=false;clearInterval(timer)};
  },[api]);
  useEffect(()=>{
    if(transfer?.state==='finished'||transfer?.state==='cancelled')refresh();
  },[transfer?.state]);

  async function run(eject:boolean){
    setPending(true);setError('');setStatus('');
    try {
      if(eject){
        const result=await api<{message:string}>('/api/acquisition/usb-eject',json({mount_id:choice}));
        setDrives(current=>current.filter(drive=>drive.id!==choice));
        setChoice('');
        setStatus(result.message);
      } else {
        setTransfer(await api<UsbTransfer>(path,json({mount_id:choice,calibration_only:calibration})));
      }
    } catch (e) {
      setError(e instanceof Error?e.message:String(e));
    } finally {
      setPending(false);
    }
  }

  const unavailable=pending||moving||!drives.some(item=>item.id===choice);
  return <section className="panel"><h3>{statusOnly?'USB transfer':'Move calibration frames to USB'}</h3>
    {drives.length?<label>Flash drive<select value={choice} onChange={e=>setChoice(e.target.value)}><option value="">Select a flash drive</option>
      {drives.map(item=><option key={item.id} value={item.id}>{item.path}</option>)}</select></label>:<p>Connect a USB flash drive to the server.</p>}
    <div className="row">
      {!statusOnly&&<button disabled={unavailable} onClick={()=>{
        if(confirm('Move all '+(calibration?'calibration frames':'saved images')+' to this flash drive? The originals will be removed. This cannot be reversed.'))void run(false);
      }}>{moving?'Moving files…':'Move all to USB'}</button>}
      <button type="button" className="secondary" disabled={unavailable} onClick={()=>void run(true)}>Safely eject USB</button>
      {moving&&<button type="button" className="danger" disabled={pending||transfer?.state==='cancelling'} onClick={async ()=>{
        setPending(true);setError('');
        try {setTransfer(await api<UsbTransfer>(path+'/cancel',{method:'POST'}))}
        catch(error){setError(error instanceof Error?error.message:String(error))}
        finally {setPending(false)}
      }}>Cancel transfer</button>}
    </div>
    {moving&&transfer&&<>
      <progress aria-label="USB transfer progress" max={transfer.total_bytes||undefined}
        value={transfer.total_bytes?Math.min(transfer.bytes_copied,transfer.total_bytes):undefined}/>
      <p role="status">{transfer.total_bytes?
        Math.floor(100*transfer.bytes_copied/transfer.total_bytes)+'% copied · '+transfer.moved+' of '+transfer.total_files+' files '+(transfer.action==='copy'?'copied':'moved')
        :'Checking files and available space…'}{transfer.remaining_seconds!==undefined&&
        (transfer.remaining_seconds>0?' · About '+Math.ceil(transfer.remaining_seconds/60)+' min left':' · Finalizing writes…')}</p>
    </>}
    {transfer?.state==='cancelling'&&<p role="status">Cancelling. Waiting for the current disk operation to return.</p>}
    {transfer?.state==='cancelled'&&<p role="status">Transfer cancelled. {transfer.moved} completed files retained.</p>}
    {transfer?.state==='finished'&&<p role="status">Transfer finished. {transfer.moved} files {transfer.action==='copy'?'copied':'moved'}.</p>}
    {transfer?.state==='failed'&&<p role="status">Transfer stopped. {transfer.moved} files {transfer.action==='copy'?'copied':'moved'}.</p>}
    {status&&<p role="status">{status}</p>}{error&&<p role="alert">{error}</p>}
    {transfer?.errors?.map((message,index)=><p key={index} role="alert">{message}</p>)}
  </section>;
}
export function Acquisition({view, servers, equipment, api, canOperate, visible:workspaceVisible=true, canShutdown=false, framing, importFraming, onCorrectPlan, onPlanLoaded, onOffsetSaved, quickTarget}: {
  view: string; visible?:boolean; servers: Server[]; equipment: Equipment[]; canOperate: boolean; canShutdown?: boolean; framing?:FramingSelection|null; importFraming?:()=>void; onCorrectPlan?:()=>void; onPlanLoaded?:(value:FramingSelection)=>void;
  quickTarget?:string;
  onOffsetSaved?: (equipmentId:number,offset:number)=>void;
  api: <T>(path: string, init?: RequestInit) => Promise<T>;
}) {
  const server=String(servers[0]?.id||'');
  const {rig,mount,ready,cameras,devices}=useRigDevices(api,servers[0]?.id,workspaceVisible);
  const wheel=devices.find(device=>device.DeviceType==='filterwheel'&&device.Connected&&String(device.DeviceNumber)===rig.slots.efw);
  const [filters,setFilters]=useState<string[]>([]);
  const [filterRefresh,setFilterRefresh]=useState(0);
  useEffect(()=>{const refresh=()=>setFilterRefresh(n=>n+1);window.addEventListener('astro-filter-names-changed',refresh);return()=>window.removeEventListener('astro-filter-names-changed',refresh)},[]);
  useEffect(()=>{
    let open=true;
    setFilters([]);
    if(servers[0]&&wheel)void api<{readings:{names?:{value:unknown}}}>(`/api/servers/${servers[0].id}/devices/filterwheel/${wheel.DeviceNumber}`)
      .then(result=>{if(open&&Array.isArray(result.readings.names?.value))setFilters(result.readings.names.value as string[])}).catch(()=>{});
    return ()=>{open=false};
  },[api,servers[0]?.id,wheel?.DeviceNumber,workspaceVisible,filterRefresh]);
  const [polarSettings]=useState(()=>readPreference('astroapp.polar.settings',{rotationStep:'10',rotationDirection:'1'}));
  const [rotationStep,setRotationStep]=useState(polarSettings.rotationStep);
  const [rotationDirection,setRotationDirection]=useState(polarSettings.rotationDirection);
  useEffect(()=>{if(view==='Polar Alignment')writePreference('astroapp.polar.settings',JSON.stringify({rotationStep,rotationDirection}))},[rotationStep,rotationDirection,view]);
  const [expanded,setExpanded]=useState<number|null>(null);
  const [testJob,setTestJob]=useState('');
  const [analyzing,setAnalyzing]=useState(false);
  const [estimate,setEstimate]=useState<{suggested_seconds:number;current_seconds:number;sky_adu:number;background_noise_adu:number;clipped_percent:number;limit:string}|null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  useEffect(()=>{
    if(!workspaceVisible||view!=='Session Planner')return;
    const failed=workspaceJobs(jobs,view).find(job=>job.state==='FAILED'&&job.detail?.includes('Guiding is not configured'));
    if(!failed)return;
    const key='astroapp.guiding-warning.'+failed.id;
    if(sessionStorage.getItem(key))return;
    sessionStorage.setItem(key,'seen');
    alert(failed.detail);
  },[jobs,view,workspaceVisible]);
  const [images, setImages] = useState<Image[]>([]);
  const [cameraChoice,setCamera]=useState(()=>localStorage.getItem('astroapp.capture.camera.'+view)||'');
  useEffect(()=>writePreference('astroapp.capture.camera.'+view,cameraChoice),[view,cameraChoice]);
  const camera=String((cameras.find(item=>String(item.DeviceNumber)===cameraChoice)||
    cameras.find(item=>String(item.DeviceNumber)===rig.slots.main)||cameras[0])?.DeviceNumber||'');
  const polar=view==='Polar Alignment', planning=view==='Session Planner';
  const [target, setTarget] = useState(polar?'Three-point polar alignment':framing?.target||localStorage.getItem('astroapp.capture.target')||'');
  useEffect(()=>{if(view==='AutoRun'&&quickTarget)setTarget(quickTarget)},[view,quickTarget]);
  const grouped=['AutoRun','Session Planner','Calibration Frames'].includes(view);
  const lightOnly=view==='AutoRun';
  const groupStorageKey='astroapp.exposure-groups.'+view;
  const [groups, setGroups] = useState<Group[]>(()=>readExposureGroups(groupStorageKey)??
    (grouped?[]:[newGroup(view==='Offset'?'Dark':'Light')]));
  const hasLegacyFrames=lightOnly&&groups.some(group=>group.frame!=='Light');
  function updateGroups(next:Group[]){
    setGroups(next);
    try {
      writePreference(groupStorageKey,JSON.stringify(next));
    } catch {
      setError('Exposure groups could not be saved in this browser.');
    }
  }
  const [reference,setReference]=useState<Group|null>(null);
  const [referenceImage,setReferenceImage]=useState<Image|null>(null);
  const referenceFilter=String(referenceImage?.metadata.FILTER??'').trim();
  const matchingFilterSlots=filters.flatMap((name,index)=>name.trim().toLowerCase()===referenceFilter.toLowerCase()?[index]:[]);
  const referenceFilterSlot=referenceFilter&&matchingFilterSlots.length===1?String(matchingFilterSlots[0]):'';
  const matchedReference=useMemo(()=>reference?{...reference,filter_slot:referenceFilterSlot}:null,[reference,referenceFilterSlot]);
  const [temporary,setTemporary]=useState<Image|null>(null);
  const [start, setStart] = useState('');
  const [preTasks,setPreTasks]=useState({guide:false,cooler_on:false,center:true});
  const startGuiding=!rig.guidingDisabled&&preTasks.guide;
  const [flipEnabled,setFlipEnabled]=useState(false);
  const [flip,setFlip]=useState({minutes_after:'5',max_minutes_after:'10',pause_before:'0',
    settle_seconds:'10',use_pier_side:true,recenter:true,rotate_preview:false});
  const [afterCompletion,setAfterCompletion]=useState({
    mount:'none' as 'none'|'home'|'park',disconnect:false,cooler_off:false,shutdown:false,
  });
  function loadPlan(data:unknown){
    const plan=object(data), source=object(plan.framing);
    if(typeof source.target!=='string'||!source.target.trim()||!Array.isArray(source.panels)||source.panels.length===0||source.panels.length>225||
      !Array.isArray(plan.groups)||plan.groups.length>32)throw new Error('Invalid observing plan.');
    const panels=source.panels.map(raw=>{
      const panel=object(raw);
      return {ra:range(panel.ra,0,360),dec:range(panel.dec,-90,90),row:range(panel.row,1,15),
        column:range(panel.column,1,15),plane_corners:[] as [number,number][]};
    });
    const newGroups=plan.groups.map(raw=>{
      const group=object(raw), frame=String(group.frame);
      if(!['Light','Dark','Flat','Bias','Dark flat'].includes(frame))throw new Error('Invalid frame type.');
      const optional=(field:string,min:number,max:number)=>group[field]===''||group[field]===undefined?'':String(range(Number(group[field]),min,max));
      return {frame,seconds:String(range(Number(group.seconds),.001,86400)),count:String(range(Number(group.count),1,10000)),
        gain:optional('gain',0,1e6),offset:optional('offset',0,1e6),binning:optional('binning',1,16),
        temperature:optional('temperature',-15,30),delay:optional('delay',0,3600)||'0',filter_slot:optional('filter_slot',0,63),
        auto_flat:group.auto_flat===true};
    });
    onPlanLoaded?.({target:source.target.slice(0,100),ra:range(source.ra,0,360),dec:range(source.dec,-90,90),
      rotation:range(source.rotation,0,360),panels});
    updateGroups(newGroups);
    if(plan.preTasks){const tasks=object(plan.preTasks);setPreTasks({guide:tasks.guide===true,cooler_on:tasks.cooler_on===true,center:tasks.center!==false});}
    if(plan.afterCompletion){
      const tasks=object(plan.afterCompletion);
      setAfterCompletion({mount:tasks.mount==='home'||tasks.mount==='park'?tasks.mount:'none',
        disconnect:tasks.disconnect===true,cooler_off:tasks.cooler_off===true,shutdown:tasks.shutdown===true});
    }
    if(plan.flip){
      const config=object(plan.flip);
      setFlip({minutes_after:String(range(Number(config.minutes_after),0,120)),
        max_minutes_after:String(range(Number(config.max_minutes_after),0,120)),
        pause_before:String(range(Number(config.pause_before),0,120)),
        settle_seconds:String(range(Number(config.settle_seconds),0,300)),use_pier_side:config.use_pier_side===true,
        recenter:config.recenter===true,rotate_preview:config.rotate_preview===true});
      setFlipEnabled(plan.flipEnabled===true);
    }
    setStart('');
  }
  const [plannerNotice,setPlannerNotice]=useState('');
  const plannerProfile=localStorage.getItem('astroapp.profile.id');
  useEffect(()=>{
    if(!planning)return;
    const saved=loadRig().planner;
    if(!saved)return;
    setPreTasks(old=>({...old,...saved.preTasks as typeof old,...(framing?.fromFraming?{center:true}:{})}));
    setAfterCompletion(old=>({...old,...saved.afterCompletion as typeof old}));
    setFlip(old=>({...old,...saved.flip as typeof old}));
    setFlipEnabled(saved.flipEnabled===true);
  },[planning,plannerProfile]);
  async function savePlanner(){
    const id=localStorage.getItem('astroapp.profile.id');
    if(!id)return;
    const planner={preTasks,afterCompletion,flip,flipEnabled};
    await api('/api/profiles/'+id+'/planner',{method:'PUT',body:JSON.stringify(planner)});
    localStorage.setItem('astroapp.rig',JSON.stringify({...loadRig(),planner}));
    window.dispatchEvent(new Event('astro-rig'));
    setPlannerNotice('Planner settings saved to profile.');
  }
  const [unmonitored, setUnmonitored] = useState(false);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [filterText,setFilterText] = useState(()=>localStorage.getItem('astroapp.capture.filter.'+view)||'');
  useEffect(()=>writePreference('astroapp.capture.filter.'+view,filterText),[filterText,view]);
  const [filterCamera,setFilterCamera] = useState('');
  const [page,setPage] = useState(0);
  const [checked,setChecked]=useState<Map<string,ImageRef>>(()=>new Map());
  const [deleteNotice,setDeleteNotice]=useState('');
  const allPageChecked=images.length>0&&images.every(item=>checked.has(imageKey(item)));
  function checkImages(items:ImageRef[],selected:boolean){
    setChecked(old=>{
      const next=new Map(old);
      for(const item of items){
        if(selected&&next.size<200)next.set(imageKey(item),{job_id:item.job_id,sequence:item.sequence});
        if(!selected)next.delete(imageKey(item));
      }
      return next;
    });
  }

  const [savedCameraNames,setSavedCameraNames]=useState<string[]>([]);
  const [filterFrame,setFilterFrame] = useState('');
  useEffect(()=>{if(!polar&&view!=='Imaging'&&target)writePreference('astroapp.capture.target',target)},[target,polar,view]);
  useEffect(()=>{if(camera)writePreference('astroapp.capture.camera',camera)},[camera]);
  const [crosshair, setCrosshair] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [selection, setSelection] = useState<Image | null>(null);
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    if(!workspaceVisible)return;
    let open = true;
    let socket: WebSocket;
    let retry: ReturnType<typeof setTimeout>;
    const loadImages = (current:Job[] = []) => {
      const path=view==='Imaging'?'/api/quick-preview':'/api/images';
      const scoped=workspaceJobs(current,view);
      const running=scoped.filter(job=>!terminal.includes(job.state)&&job.state!=='SCHEDULED');
      const recent=running.length?running:scoped.slice(0,1);
      const request=recent.length
        ?Promise.all(recent.map(job=>api<Image[]>(path+'?limit=3&job='+encodeURIComponent(job.id))))
            .then(groups=>groups.flat().sort((a,b)=>b.created_at-a.created_at||b.sequence-a.sequence))
        :view==='Session Planner'?Promise.resolve([] as Image[]):api<Image[]>(path);
      return request.then(value=>{if(open)setImages(value)});
    };
    const update=(current:Job[])=>{
      if(!open)return;
      setJobs(current);
      if(view!=='Image Gallery')void loadImages(current).catch(()=>{});
    };
    const connect = () => {
      socket = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/api/events');
      socket.onmessage = event => {
        const {data} = JSON.parse(event.data);
        if(data.acquisition)update(data.acquisition);
      };
      socket.onclose = () => {if (open) retry = setTimeout(connect, 3000)};
    };
    connect();
    const loadJobs=()=>void api<Job[]>('/api/acquisition').then(update).catch(e=>{if(open)setError(e.message)});
    loadJobs();
    const fallback=setInterval(()=>{if(socket.readyState!==WebSocket.OPEN)loadJobs()},5000);
    const clock = setInterval(() => setNow(Date.now()), 500);
    return () => {open = false; clearTimeout(retry); clearInterval(clock); clearInterval(fallback); socket.close()};
  }, [api,view,workspaceVisible]);

  useEffect(()=>{
    if(!workspaceVisible||view!=='Image Gallery')return;
    const abort=new AbortController();
    const params=new URLSearchParams({target:filterText.trim(),camera:filterCamera,frame:filterFrame,
      offset:String(page*40),limit:'40'});
    const refresh=()=>{
      void api<Image[]>('/api/images?'+params,{signal:abort.signal}).then(list=>{
        if(!abort.signal.aborted)setImages(list)
      }).catch(e=>{if(!abort.signal.aborted)setError(e.message)});
      void api<string[]>('/api/images/cameras',{signal:abort.signal}).then(names=>{
        if(!abort.signal.aborted)setSavedCameraNames(names)
      }).catch(e=>{if(!abort.signal.aborted)setError(e.message)});
    };
    const timer=setTimeout(refresh,150);
    const poll=setInterval(refresh,5000);
    return()=>{clearTimeout(timer);clearInterval(poll);abort.abort()};
  },[api,view,filterText,filterCamera,filterFrame,page,workspaceVisible]);


  async function act(work: () => Promise<unknown>) {
    setPending(true);
    setError('');
    try {
      await work();
      setJobs(await api<Job[]>('/api/acquisition'));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setPending(false);
    }
  }

  const cameraNames = new Map<string,string>();
  const cameraKey = (value:unknown) => {
    const key=String(value??'').toLowerCase().replace(/[^a-z0-9]/g,'')
      .replace(/^(zwocamera|zwoccd|zwo|playeroneastronomy|playeroneccd|playerone)/,'').replace(/camera$/,'').replace(/^asicamera(?=asi)/,'');
    return key==='poseidoncpro'?'poseidonc':key==='xenam'?'xena':key==='asi715'?'asi715mc':key;
  };
  const selectedCamera=cameras.find(device=>String(device.DeviceNumber)===camera);
  const deviceName=selectedCamera?.DeviceName;
  const referenceCameraUnavailable=referenceImage!==null&&(referenceImage.server_id!==+server||!cameras.some(item=>item.DeviceNumber===referenceImage.camera)||+camera!==referenceImage.camera);
  const tethered=!!selectedCamera?.DSLR;
  const canSetTemperature=selectedCamera?.CanSetTemperature===true;
  const canSwitchCooler=selectedCamera?.CanSwitchCooler===true;
  const [iso,setIso]=useState<number[]>([]);
  useEffect(()=>{
    setIso([]);
    if(!tethered||!server||!camera)return;
    const abort=new AbortController();
    void api<{readings:{isochoices?:{value:number[]}}}>(`/api/servers/${server}/devices/camera/${camera}`,{signal:abort.signal})
      .then(result=>{if(!abort.signal.aborted)setIso(result.readings.isochoices?.value??[])}).catch(()=>{});
    return ()=>abort.abort();
  },[api,server,camera,tethered]);
  const cameraEntry=deviceName&&equipment.find(item=>cameraCategories.includes(item.category)&&
    [item.model,item.properties.driver_model,item.manufacturer+' '+item.model].some(value=>value&&cameraKey(value)===cameraKey(deviceName)));
  const savedSettings=rig.deviceSettings?.[camera];
  const defaultBinning=typeof savedSettings?.binx==='number'&&savedSettings.binx===savedSettings.biny?String(savedSettings.binx):'1';
  const defaultTemperature=canSetTemperature&&savedSettings?.cooleron===true&&typeof savedSettings.setpoint==='number'?String(savedSettings.setpoint):'';
  const defaultGain=tethered?'':cameraEntry&&typeof cameraEntry.properties.gain==='number'?String(cameraEntry.properties.gain):typeof savedSettings?.gain==='number'?String(savedSettings.gain):'0';
  const defaultOffset=typeof savedSettings?.offset==='number'?String(savedSettings.offset):cameraEntry&&typeof cameraEntry.properties.offset==='number'?String(cameraEntry.properties.offset):'';
  useEffect(()=>{
    if(deviceName&&!grouped&&!readExposureGroups(groupStorageKey))setGroups(current=>current.map(group=>({...group,gain:defaultGain,offset:defaultOffset,binning:defaultBinning,temperature:defaultTemperature})));
  },[deviceName,defaultGain,defaultOffset,defaultBinning,defaultTemperature,groupStorageKey,grouped]);
  for (const entry of equipment.filter(item=>cameraCategories.includes(item.category))) {
    const model=String(entry.properties.driver_model||entry.model);
    const key=cameraKey(model);
    const full=cameraKey(entry.manufacturer+' '+entry.model);
    const driver=savedCameraNames.find(name=>[key,full].includes(cameraKey(name)));
    cameraNames.set(cameraKey(driver??model),`${entry.manufacturer} ${entry.model}`.trim());
  }
  for(const model of savedCameraNames) {
    const key=cameraKey(model);
    if(key&&!cameraNames.has(key))cameraNames.set(key,model);
  }
  const canBatch=rig.side&&['Imaging','AutoRun','Calibration Frames'].includes(view);
  const parallel=canBatch&&(cameraChoice===''||cameraChoice==='sbs');
  const slotNumbers=[...new Set(imagingSlots(rig).map(slot=>rig.slots[slot])
    .filter(value=>cameras.some(item=>String(item.DeviceNumber)===value)).map(Number))];
  const multiPreview=canBatch;
  const visible=view==='Exposure'?images.filter(item=>item.metadata.IMAGETYP==='Light')
    :view==='Offset'?images.filter(item=>item.metadata.OBJECT==='Offset calibration')
    :view==='Calibration Frames'?images.filter(item=>['Dark','Bias','Flat','Dark flat'].includes(String(item.metadata.IMAGETYP))):images;
  const activeTest=view==='Exposure'?jobs.find(item=>item.mode==='preview'&&item.target==='Exposure measurement'&&!terminal.includes(item.state)):undefined;
  const testExposure=jobs.find(item=>item.id===testJob)??activeTest;
  useEffect(()=>{
    if(!testJob&&!analyzing&&activeTest)setTestJob(activeTest.id);
  },[testJob,analyzing,activeTest?.id]);
  useEffect(()=>{
    if(!testJob)return;
    const job=jobs.find(item=>item.id===testJob);
    if(job?.state==='FAILED'||job?.state==='ABORTED'){setError(job.detail||'Test exposure stopped.');setTestJob('');return}
    if(job?.state!=='COMPLETED')return;
    setAnalyzing(true);setTestJob('');
    void api<Image[]>('/api/quick-preview').then(frames=>{
      const frame=frames.find(item=>item.job_id===job.id);
      if(!frame)throw new Error('Test exposure expired. Take a new test exposure.');
      setTemporary(frame);
      return api<NonNullable<typeof estimate>>(`/api/quick-preview/${job.id}/1/single-frame-exposure`);
    }).then(setEstimate).catch(e=>setError(e.message)).finally(()=>setAnalyzing(false));
  },[api,jobs,testJob]);

  const selected=selection?visible.find(item=>item.job_id===selection.job_id&&item.sequence===selection.sequence):undefined;
  const activeWorkspace=workspaceJobs(jobs,view).some(job=>!terminal.includes(job.state)&&job.state!=='SCHEDULED');
  const previewCamera=expanded??(view==='AutoRun'&&activeWorkspace
    ?visible[0]?.camera??null:null);
  const image=multiPreview&&previewCamera!==null?visible.find(i=>i.camera===previewCamera&&i.server_id===+server)
    :(view==='Exposure'?temporary:null)||selected||(activeWorkspace?visible[0]:editingCameraView(view)&&camera?visible.find(i=>i.camera===+camera&&i.server_id===+server):visible[0]);
  const imagePath = (item: Image) => '/api/'+(view==='Imaging'||temporary?.job_id===item.job_id?'quick-preview':'images')+'/'+item.job_id+'/'+item.sequence;
  const editing = planning || polar || view === 'Imaging' || view === 'AutoRun' || view === 'Calibration Frames' || view === 'Exposure' || view === 'Offset';
  const latestPolar=polar?jobs.find(job=>job.mode==='polar'):undefined;
  const polarJob=latestPolar?.state==='COMPLETED'&&latestPolar.detail&&JSON.parse(latestPolar.detail).reference?latestPolar:undefined;
  const polarBaseline=polarJob?{...JSON.parse(polarJob.detail!),camera:polarJob.camera,server_id:polarJob.server_id} as Baseline:null;
  const summary = view === 'Dashboard';
  const queueJobs=jobs.filter(job=>polar?job.mode==='polar':view==='Imaging'?job.mode==='preview':
    view==='Exposure'?job.mode==='preview'&&job.target==='Exposure measurement':planning||view==='AutoRun'?workspaceJobs([job],view).length>0:!['polar','preview'].includes(job.mode||''));
  const deleteFinished=canOperate&&<button type="button" className="danger" disabled={pending} onClick={()=>{
    if(confirm('Remove all completed, failed and aborted jobs from every acquisition queue? Saved images are kept.'))
      void act(()=>api('/api/acquisition/finished',{method:'DELETE'}));
  }}>Delete all finished jobs</button>;
  return <>
    {error && <p className="error-box" role="alert">{error}</p>}
    {canOperate&&view==='Calibration Frames'&&<UsbExport api={api} calibration refresh={()=>setSelection(null)}/>}
    {canOperate&&view==='Image Gallery'&&<CaptureFiles api={api}><UsbExport api={api} calibration={false} statusOnly refresh={()=>setSelection(null)}/></CaptureFiles>}
    <div className={view==='Image Gallery'?'gallery-preview':'two'}>
    {view==="Offset"&&<OffsetCalibration cameraSelector={rig.side&&<label>Camera<select value={camera} onChange={e=>setCamera(e.target.value)}>
      <option value="">Select a connected camera</option>{cameras.map(c=><option key={c.DeviceNumber} value={c.DeviceNumber}>{cameraName(rig,c)}</option>)}
    </select></label>} api={api} disabled={!server||!deviceName||!canOperate}
      settings={{server_id:+server,camera:+camera,binning:+groups[0].binning||1,gain:groups[0].gain===""?null:+groups[0].gain,
        temperature:groups[0].temperature===""?null:+groups[0].temperature}}
      apply={(offset,equipmentId)=>onOffsetSaved?.(equipmentId,offset)}/>}
      {((editing && view!=='Offset') || summary) && <section className="panel">
        <h2>{polar?'Automatic three-point polar alignment':planning?'Acquisition plan':editing ? 'Acquisition settings' : 'Acquisition activity'}</h2>
        {!editing&&deleteFinished}
        {view==='Exposure'&&<p>Frame your target, then take one test light with the filter and settings you intend to use. AstroApp reads the linear FITS and estimates a starting sub-exposure from the sky level and highlight headroom.</p>}
        {parallel&&<p>Side by Side · {slotNumbers.length} assigned cameras. Secondary cameras retain their driver gain and offset. {view==='Calibration Frames'?'A group temperature applies to every camera.':'Secondary cameras retain their cooling settings.'}</p>}
        {editing ? <form onSubmit={event => {
          event.preventDefault();
          void act(async () => {
            if(view==='Calibration Frames'&&referenceCameraUnavailable)throw new Error('Connect and assign the camera used for the selected reference frame.');
            if((planning||view==='AutoRun')&&startGuiding&&(!rig.slots.guide||!rig.slots.mount)){
              alert('Guiding is not configured for this plan. Assign a guide camera in Profile management.');
              throw new Error('Assign a guide camera before starting the plan.');
            }
            if(planning&&!framing){importFraming?.();return}
            if((polar||planning&&preTasks.center)&&!await confirmUnpark(api,mount))return;
            const refocus=['Imaging','AutoRun','Session Planner'].includes(view)&&groups.some(group=>group.frame==='Light')
              ? acquisitionRefocus(view==='Imaging',+camera,rig.slots.eaf):null;
            const plan={
            refocus,filterwheel:wheel?.DeviceNumber??null,focus_focuser:rig.slots.eaf?+rig.slots.eaf:null,
            ...((polar||planning)?{mount:{...mountRequest(mount),solve_focal_mm:planning?framing?.focalLength:undefined}}:{}),
            ...(polar?{polar:{degrees:+rotationStep,direction:+rotationDirection}}:{}),
            ...(planning?{pointings:framing?.panels.map(({ra,dec})=>({ra,dec})),after_completion:{...afterCompletion,cooler_off:canSwitchCooler&&afterCompletion.cooler_off},workspace:'planner',
              pre_tasks:{guide_camera:startGuiding?+rig.slots.guide:null,cooler_on:canSwitchCooler&&preTasks.cooler_on,center:preTasks.center,guide_profile:startGuiding?rig.guidingProfile??(Number(localStorage.getItem('astroapp.guide.profile'))||null):null},
              meridian_flip:flipEnabled?{...flip,minutes_after:+flip.minutes_after,max_minutes_after:+flip.max_minutes_after,
                pause_before:+flip.pause_before,settle_seconds:+flip.settle_seconds}:null}: {}),
            ...(view==='AutoRun'?{workspace:'autorun',pre_tasks:{guide_camera:startGuiding?+rig.slots.guide:null,
              guide_mount:startGuiding?+rig.slots.mount:null,guide_profile:startGuiding?rig.guidingProfile??(Number(localStorage.getItem('astroapp.guide.profile'))||null):null}}:{}),
            telescope_id:rig.telescope??null,optical_multiplier:rig.opticalMultiplier??1,
            server_id: Number(server), camera: Number(camera), target:planning?framing!.target:view==='Imaging'?'Preview':view==='Exposure'?'Exposure measurement':target,
            preview:['Imaging','Exposure'].includes(view),preview_loop:view==='Imaging'&&(event.nativeEvent as SubmitEvent).submitter?.getAttribute('value')==='loop',sky_angle:planning?framing!.rotation:null,
            rotator:rotatorFor(rig,camera)&&!polar?+rotatorFor(rig,camera):null,
            start: view!=='Imaging'&&start ? new Date(start).toISOString() : null,
            acknowledge_unmonitored_schedule: unmonitored,
            groups: groups.map(group => ({...group, flat_reference:group.auto_flat?group.flat_reference:null, filter_slot:group.filter_slot==null||group.filter_slot===''?null:+group.filter_slot, seconds: Number(group.seconds), count: view==='Imaging'?1:Number(group.count),
              gain: group.gain === '' || (tethered&&!iso.includes(+group.gain)) ? null : Number(group.gain), offset: tethered||group.offset === '' ? null : Number(group.offset),
              binning: tethered||group.binning === '' ? null : Number(group.binning),
              temperature: !canSetTemperature||group.temperature === '' ? null : Number(group.temperature),
              delay: Number(group.delay)}))
            };
            if(view==='Exposure') {
              const result=await api<{id:string}>('/api/acquisition',json({...plan,start:null,groups:[{...plan.groups[0],frame:'Light',count:1}]}));
              setEstimate(null);setTemporary(null);
              setTestJob(result.id);
            } else if(parallel&&slotNumbers.length>1) {
              const plans=slotNumbers.map((number,index)=>({...plan,camera:number,refocus:index===0?plan.refocus:null,rotator:rotatorFor(rig,number)?+rotatorFor(rig,number):null,
                groups:index===0?plan.groups:plan.groups.map(group=>({...group,flat_reference:null,gain:null,offset:null,temperature:view==='Calibration Frames'&&cameras.some(device=>device.DeviceNumber===number&&device.CanSetTemperature)?group.temperature:null}))}));
              try{await api('/api/acquisition/parallel',json({plans}))}
              catch(error){
                if(planning&&String(error).includes('Plan pointing mismatch.')&&confirm(String(error)+'\n\nIf you have verified the actual camera framing, press OK to image at the current position.')){
                  await api('/api/acquisition/parallel',json({plans:plans.map(item=>({...item,acknowledge_manual_pointing:true}))}));
                }else throw error;
              }
            } else {
              try{await api('/api/acquisition',json(plan))}
              catch(error){
                if(planning&&String(error).includes('Plan pointing mismatch.')){
                  const message=error instanceof Error?error.message:String(error);
                  if(confirm(message+'\n\nIf you have verified the actual camera framing, press OK to image at the current position. Cancel to review the plan.')){
                    await api('/api/acquisition',json({...plan,acknowledge_manual_pointing:true}));return;
                  }
                  onCorrectPlan?.();
                }else if(planning&&startGuiding&&String(error).includes('Guiding'))alert(error instanceof Error?error.message:String(error));
                throw error;
              }
            }
          });
        }}>
          {rig.side&&<label>Camera<select required value={parallel?'sbs':camera} onChange={e=>{setCamera(e.target.value);setReferenceImage(null);setReference(null)}}>
            {canBatch&&<option value="sbs">Side by Side · all assigned cameras</option>}
            <option value="">Select a connected camera</option>{cameras.map(c=><option key={c.DeviceNumber} value={c.DeviceNumber}>{cameraName(rig,c)}</option>)}
          </select></label>}
          {(!camera||((polar||planning)&&(!ready)))&&<p className="muted">Connect and assign the equipment in Profile management.</p>}
          {polar&&<><label>RA rotation per step (°)<NumberInput required min="5" max="30" value={rotationStep} onChange={e=>setRotationStep(e.target.value)}/></label>
            <label>RA direction<select value={rotationDirection} onChange={e=>setRotationDirection(e.target.value)}><option value="1">Increase right ascension</option><option value="-1">Decrease right ascension</option></select></label></>}
          {polar&&<p className="muted">The camera takes three solve exposures. The mount slews twice in right ascension with declination fixed. Adjust the mount mechanically after the result appears.</p>}
          {!polar&&!planning&&!['Imaging','Offset','Exposure'].includes(view)&&<label>Target or library name<input required maxLength={100} value={target} onChange={e => setTarget(e.target.value)}/></label>}
          {planning&&<>
            <button type="button" className="secondary" onClick={importFraming}>Import details from Framing Assistant</button>
            {framing?<><dl className="device-values"><div><dt>Target</dt><dd>{framing.target}</dd></div>
              <div><dt>Center RA / Dec</dt><dd>{framing.ra.toFixed(5)}°, {framing.dec.toFixed(5)}°</dd></div>
              <div><dt>Position angle</dt><dd>{framing.rotation.toFixed(2)}°</dd></div>
              <div><dt>Pointings</dt><dd>{framing.panels.length}</dd></div></dl>
              <SkyThumbnail ra={framing.ra} dec={framing.dec} label="Planned field"/>
            </>:<p>Import a framing to set the object, coordinates and angle.</p>}
            <p className="muted">{preTasks.center?'The plan slews to the imported coordinates and verifies centering before starting exposures.':'GoTo and Center is off. The mount must already be pointed at the planned coordinates.'}</p>
          </>}
          {!polar&&!grouped&&groups.map((group, index) => {
            function assign<K extends keyof Group>(key: K, value: Group[K]) {
              updateGroups(groups.map((item, i) => i === index ? {...item, [key]: value} : item));
            }
            return <fieldset key={index}>
              <legend>Exposure group {index + 1}</legend>
              <label>Frame type<select value={group.frame} onChange={e => assign('frame', e.target.value)}>
                {(view === 'Calibration Frames' ? ['Dark','Flat','Bias','Dark flat'] : ['Light','Dark','Flat','Bias','Dark flat']).map(frame => <option key={frame}>{frame}</option>)}
              </select></label>
              {([['seconds','Exposure (seconds)','0.001','any'],...(view==='Imaging'?[]:[['count','Exposure count','1','1'] as const]),
                ['gain','Gain','0','1'],['offset','Offset','0','1'],['binning','Binning (full-frame)','1','1'],
                ['temperature','Cooling setpoint (°C)','-15','any'],
                ...(view==='Imaging'?[]:[['delay','Delay between exposures (seconds)','0','any'] as const])] as const)
                .filter(([key])=>(key!=='temperature'||canSetTemperature)&&(!tethered||!['offset','binning','temperature','gain'].includes(key)))
                .map(([key, label, min, step]) => <label key={key}>{label}<NumberInput min={min} max={key==='temperature'?30:key==='binning'?16:undefined} step={step} required={key === 'seconds' || key === 'count'} value={group[key]} onChange={e => assign(key,e.target.value)}/></label>)}
              {tethered&&iso.length>0&&<label>ISO<select value={iso.includes(+group.gain)?group.gain:''} onChange={e=>assign('gain',e.target.value)}>
                <option value="">Current ISO</option>{iso.map(value=><option key={value}>{value}</option>)}
              </select></label>}
              {groups.length > 1 && <button type="button" className="secondary" onClick={() => updateGroups(groups.filter((_, i) => i !== index))}>Remove group</button>}
            </fieldset>;
          })}
          {view==='Calibration Frames'&&<><label>Match a light or flat from the gallery<select value={referenceImage?imageKey(referenceImage):''} onChange={e=>{
            const source=images.find(item=>imageKey(item)===e.target.value);
            setReferenceImage(source??null);
            if(!source){setReference(null);return}
            setCamera(String(source.camera));
            const m=source.metadata;
            setReference({...newGroup(m.IMAGETYP==='Flat'?'Dark flat':'Dark'),flat_reference:m.IMAGETYP==='Light'?imageKey(source):undefined,
              seconds:String(m.EXPTIME),temperature:String(m['SET-TEMP']??m['CCD-TEMP']??''),
              gain:String(m.GAIN??''),offset:String(m.OFFSET??''),binning:String(m.XBINNING??1)});
            setError('');
          }}><option value="">Select a reference frame</option>{referenceImage&&!images.some(item=>imageKey(item)===imageKey(referenceImage))&&
            <option value={imageKey(referenceImage)}>{referenceImage.metadata.OBJECT} · {referenceImage.metadata.IMAGETYP} · {referenceImage.metadata.FILTER||'Filter unknown'} · {referenceImage.metadata.EXPTIME} s</option>}
            {images.filter(item=>['Light','Flat'].includes(String(item.metadata.IMAGETYP))).map(item=>
            <option key={imageKey(item)} value={imageKey(item)}>{item.metadata.OBJECT} · {item.metadata.IMAGETYP} · {item.metadata.FILTER||'Filter unknown'} · {item.metadata.EXPTIME} s · {item.metadata['DATE-OBS']}</option>)}</select></label>
            {referenceImage&&<p role="status">Reference loaded from {referenceImage.metadata.INSTRUME}. Review the matched settings and add the exposure group.</p>}
            {referenceFilter&&<p role="status">{referenceFilterSlot!==''?'Matched filter: '+referenceFilter:wheel?'Reference filter '+referenceFilter+' has no unique matching wheel slot. Select the correct filter manually.':'Reference filter: '+referenceFilter+'. If using a manual filter, match it before capturing.'}</p>}
            {referenceImage&&referenceCameraUnavailable&&<div className="error-box" role="alert">Camera unavailable: {referenceImage.metadata.INSTRUME}. Connect and assign this camera in Profile management before starting calibration acquisition.</div>}</>}
          {view==='Calibration Frames'&&camera&&server&&<FlatSettings key={server+'/'+camera} api={api} server={String(server)} camera={camera} canOperate={canOperate}/>}
          {grouped&&<GroupTable groups={groups} update={updateGroups} lightOnly={lightOnly} iso={tethered?iso:undefined} canSetTemperature={canSetTemperature||!!(referenceImage&&referenceCameraUnavailable&&view==='Calibration Frames'&&reference?.temperature!=='')} calibration={view==='Calibration Frames'} reference={matchedReference} filters={filters}
            template={{...newGroup(view==='Calibration Frames'?'Dark':'Light'),gain:defaultGain,offset:defaultOffset,binning:defaultBinning,temperature:defaultTemperature}}/>}
          {hasLegacyFrames&&<p role="status">Quick Run captures Light frames only. Edit or delete saved calibration groups before starting.</p>}
          {!polar&&!['Exposure','Offset','Imaging'].includes(view)&&<label>Optional start time (browser local time)<input type="datetime-local" value={start} onChange={e => setStart(e.target.value)}/></label>}
          {start && view!=='Imaging' && !planning && <label className="check"><input type="checkbox" required checked={unmonitored} onChange={e=>setUnmonitored(e.target.checked)}/>I understand this scheduled acquisition has no automatic weather protection.</label>}
          {(planning||view==='AutoRun')&&<fieldset className="rig-device completion-tasks planner-card" disabled={pending||!canOperate}>
            <legend>{planning?'Pre-tasks':'Guiding'}</legend>
            {([['guide','Start guiding'],['cooler_on','Turn on cooler'],['center','GoTo and center object']] as const).filter(([key])=>(planning||key==='guide')&&(canSwitchCooler||key!=='cooler_on')).map(([key,label])=>
              <label key={key} className="check"><input type="checkbox" checked={key==='guide'?startGuiding:preTasks[key]} disabled={key==='guide'&&rig.guidingDisabled}
                onChange={e=>setPreTasks(current=>({...current,[key]:e.target.checked}))}/>{label}</label>)}
            {startGuiding&&<small className="muted">Dither settings come from the guiding profile.</small>}
            {rig.guidingDisabled&&<small className="muted">Guiding is off because the profile’s guide scope is set to None.</small>}
            {view==='AutoRun'&&rig.side&&!rig.guidingDisabled&&<small className="muted">Side by Side synchronizes dithering automatically when it is enabled in the guiding profile. All cameras finish their current exposure before one shared dither.</small>}
          </fieldset>}
          {planning&&<fieldset className="rig-device completion-tasks planner-card" disabled={pending||!canOperate}>
            <legend>Automated meridian flip</legend>
            <label className="check"><input type="checkbox" checked={flipEnabled} onChange={e=>setFlipEnabled(e.target.checked)}/>
              Enable meridian flip</label>
            {flipEnabled&&<>
              <div className="planner-flip-fields">
                {([['minutes_after','Minutes after meridian',120],['max_minutes_after','Maximum minutes after meridian',120],
                  ['pause_before','Pause before meridian (minutes)',120],['settle_seconds','Settle time (seconds)',300]] as const)
                  .map(([key,label,max])=><label key={key}>{label}<NumberInput required min={key==='max_minutes_after'?+flip.minutes_after:0}
                    max={max} step="any" value={flip[key]} onChange={e=>setFlip(current=>({...current,[key]:e.target.value}))}/></label>)}
              </div>
              {([['use_pier_side','Use telescope side of pier'],['recenter','Recenter after flip'],
                ['rotate_preview','Rotate displayed images after flip']] as const).map(([key,label])=>
                <label key={key} className="check"><input type="checkbox" checked={flip[key]}
                  onChange={e=>setFlip(current=>({...current,[key]:e.target.checked}))}/>{label}</label>)}
            </>}
          </fieldset>}
          {planning&&<fieldset className="rig-device completion-tasks planner-card" disabled={pending||!canOperate}>
            <legend>After completion</legend>
            <label>Mount action<select value={afterCompletion.mount}
              onChange={e=>setAfterCompletion(current=>({...current,mount:e.target.value as typeof current.mount}))}>
              <option value="none">Leave mount as is</option>
              <option value="home">Send to Home</option>
              <option value="park">Park</option>
            </select></label>
            {([['disconnect','Disconnect all equipment'],['cooler_off','Turn off camera cooler'],['shutdown','Shut down server']] as const).filter(([key])=>key!=='cooler_off'||canSwitchCooler).map(([key,label])=>
              <label key={key} className="check"><input type="checkbox" checked={afterCompletion[key]}
                disabled={key==='shutdown'&&!canShutdown}
                onChange={e=>setAfterCompletion(current=>({...current,[key]:e.target.checked}))}/>{label}</label>)}
            <small className="muted">After the last image is saved, AstroApp moves the mount, turns off cooling, disconnects equipment, then shuts down the server if selected.</small>
          </fieldset>}
          {view==='Imaging'&&<p>Preview frames stay in memory and are excluded from the Image Gallery.</p>}
          {planning&&<><button type="button" className="secondary" disabled={!canOperate||pending||!localStorage.getItem('astroapp.profile.id')} onClick={()=>void act(savePlanner)}>Save planner settings to profile</button>
            {plannerNotice&&<p role="status">{plannerNotice}</p>}</>}
          {view==='Exposure'&&(testJob||analyzing)&&<p role="status">{analyzing?'Analyzing test exposure…':
            testExposure?.state==='EXPOSING'&&testExposure.exposure_ends? 'Test exposure · '+Math.max(0,Math.ceil(testExposure.exposure_ends-now/1000))+' s remaining':
            testExposure?.state==='SCHEDULED'||!testExposure?'Test exposure queued. Waiting for the camera…':
            'Test exposure · '+testExposure.state.toLowerCase().replaceAll('_',' ')}</p>}
          {view==='Exposure'&&testJob&&<button type="button" className="secondary" onClick={()=>void act(()=>api('/api/acquisition/'+testJob+'/cancel',json({})))}>Cancel test exposure</button>}
          <button disabled={pending || view==='Exposure'&&(!!testJob||!!activeTest||analyzing) || hasLegacyFrames || (view==='Calibration Frames'&&referenceCameraUnavailable) || (grouped&&!groups.length) || !deviceName || !canOperate || ((planning||polar)&&(!ready)) || (planning&&!framing)}>{view==='Imaging'?'Take preview':view==='Exposure'?'Capture and estimate':polar?'Start three-point alignment':start?'Schedule acquisition':planning?'Start now':'Start Acquisition'}</button>
          {view==='Imaging'&&<button type="submit" value="loop" disabled={pending||!deviceName||!canOperate}>Loop preview</button>}
        </form> : jobs.length ? jobs.slice(0, 10).map(job => <div className="list-row" key={job.id}><span>{job.target} · {job.state.toLowerCase()} · {job.completed}/{job.total}</span>
          {canOperate&&removable.includes(job.state)&&<button className="danger" onClick={()=>{if(confirm('Remove this activity from history? Saved images are kept.'))void act(()=>api('/api/acquisition/'+job.id,{method:'DELETE'}))}}>Delete</button>}</div>) : <p>No acquisition history.</p>}
      </section>}
      <section className="panel">
        {multiPreview&&<div className="camera-tiles" style={{gridTemplateColumns:`repeat(${Math.max(1,slotNumbers.length)}, minmax(0,1fr))`}}>
          {slotNumbers.map((number,index)=>{
            const latest=visible.find(item=>item.camera===number&&item.server_id===+server);
            return <button className="secondary" key={number} aria-pressed={previewCamera===number} onClick={()=>setExpanded(expanded===number?null:number)}>
              {cameras.find(d=>d.DeviceNumber===number)?cameraName(rig,cameras.find(d=>d.DeviceNumber===number)!):'Main camera '+(index+1)}{latest?.preview_ready&&<img className={latest.metadata.FLIPVIEW?'flipped-exposure':undefined} src={imagePath(latest)+'/jpeg?t='+latest.created_at} alt={`Main camera ${index+1}`}/>}
            </button>;
          })}
        </div>}
        {view==='Exposure'&&visible.length>0&&<label>Or analyze an existing light<select defaultValue="" onChange={e=>{
          if(!e.target.value)return;
          const index=Number(e.target.value);
          const frame=visible[index];
          setTemporary(null);setSelection(frame);setEstimate(null);
          void api<NonNullable<typeof estimate>>(`/api/images/${frame.job_id}/${frame.sequence}/single-frame-exposure`).then(setEstimate).catch(err=>setError(err.message));
        }}><option value="">Choose a light frame</option>{visible.map((frame,index)=>
          <option key={imagePath(frame)} value={index}>{String(frame.metadata.OBJECT)} · {String(frame.metadata.EXPTIME)} s · {String(frame.metadata['DATE-OBS'])}</option>)}</select></label>}
        {estimate&&<div className="notice"><strong>Suggested exposure {estimate.suggested_seconds} s</strong>
          <p>From a {estimate.current_seconds} s light. Sky {estimate.sky_adu.toFixed(0)} ADU, background variation {estimate.background_noise_adu.toFixed(1)} ADU, {estimate.clipped_percent.toFixed(2)}% clipped. Main limit: {estimate.limit}.</p>
          <p>This is a testable starting point. A single light cannot separate the electronic offset, read noise and sky signal. Take a validation frame with the suggested time and check bright stars and tracking.</p>
        </div>}
        <h2>{selected ? 'Selected exposure' : 'Latest exposure'}</h2>
        {multiPreview&&previewCamera===null? <p>Select a camera tile to expand its image and controls.</p> : image ? <>
          <div className="preview-actions">
            <label>Zoom<input type="range" min="1" max="4" step=".25" value={zoom} onChange={e => setZoom(+e.target.value)}/></label>
            <button className="secondary" aria-pressed={crosshair} onClick={() => setCrosshair(!crosshair)}>Crosshair</button>
            {view!=='Imaging'&&temporary?.job_id!==image.job_id&&<a href={imagePath(image)+'/fits'}>Download FITS</a>}
            {view==='Image Gallery'&&canOperate&&<button className="danger" disabled={pending} onClick={()=>{
              if(!confirm('Permanently delete this FITS and its JPEG preview?'))return;
              void act(async()=>{
                await api(imagePath(image),{method:'DELETE'});
                setImages(current=>current.filter(item=>imagePath(item)!==imagePath(image)));
                checkImages([image],false);
                setSelection(null);
              });
            }}>Delete image</button>}
          </div>
          {image.preview_ready ? <div className={'image-preview'+(crosshair ? ' crosshair' : '')}><div>
            <div className="preview-frame" style={{width:`${zoom*100}%`}}><img className={image.metadata.FLIPVIEW?'flipped-exposure':undefined} src={imagePath(image)+'/jpeg?t='+image.created_at} alt={`Exposure of ${image.metadata.OBJECT}`}/>
            {crosshair&&<div className="alignment-reticle" aria-hidden="true"><i/><i/></div>}</div>
          </div></div> : <p>JPEG preview is not available yet.</p>}
          {!summary&&image.preview_ready&&<AduHistogram key={imagePath(image)+image.created_at} api={api} path={imagePath(image)}/>}
          <details><summary>FITS metadata</summary>{Object.entries(image.metadata).map(([key,value]) => <div className="result" key={key}><span>{key}</span><span>{value}</span></div>)}</details>
          {image.quality&&<BackgroundEstimate key={imagePath(image)} api={api} job={image.job_id} sequence={image.sequence}/>}
          {image.quality&&<details><summary>Linear image quality</summary>{Object.entries(image.quality).map(([key,value])=><div className="result" key={key}><span>{key.replaceAll('_',' ')}</span><span>{value===null?'Unavailable':Number(value.toFixed(3))}</span></div>)}</details>}
        </> : <p>No saved exposures.</p>}
      </section>
    </div>
    {polarBaseline&&<PolarCorrection key={polarJob?.id} api={api} baseline={polarBaseline} canOperate={canOperate}/>}
    {planning&&<section className="panel"><Projects kind="observing-plan" defaultName={framing?.target??''}
      data={framing?{framing,groups,preTasks,afterCompletion,flipEnabled,flip}:null} load={loadPlan}/></section>}
    {editing && <section className="panel"><div className="row"><h2>Acquisition queue</h2>{deleteFinished}</div>
      {queueJobs.length === 0 && <p>No queued jobs.</p>}
      {queueJobs.map(job => <div className="list-row" key={job.id}>
        <div><b>{job.target}</b><small>{job.state.toLowerCase()} · {job.completed} / {job.total} exposures
          {job.exposure_ends && ` · ${Math.max(0, Math.ceil(job.exposure_ends-now/1000))} s`}</small>
          <progress max={job.total} value={job.completed}/>{job.meridian&&<small className="meridian-queue-status" role="status">{meridianStatus(job.meridian,now)}</small>}{job.detail && job.mode==='polar'&&job.state==='COMPLETED'?<PolarResult detail={job.detail}/>:job.detail&&<small>{job.detail}</small>}</div>
        {planning&&job.detail?.includes("Plan pointing mismatch.")&&<button className="secondary" type="button" onClick={onCorrectPlan}>Update plan</button>}
        {job.mode!=='polar'&&job.mode!=='preview'&&<><a href={`/api/acquisition/${job.id}/report?format=csv`}>CSV</a><a href={`/api/acquisition/${job.id}/report`}>JSON</a></>}
        {canOperate&&removable.includes(job.state)&&<button className="danger" onClick={()=>{if(confirm('Remove this activity? Saved FITS files are kept.'))void act(()=>api('/api/acquisition/'+job.id,{method:'DELETE'}))}}>Delete</button>}
        {canOperate&&['WAITING_COVER','WAITING_LIGHT'].includes(job.state)&&<button type="button" disabled={pending} onClick={()=>void act(()=>api('/api/acquisition/'+job.id+'/covered',json({})))}>{job.state==='WAITING_COVER'?'Panel off and telescope covered':'Illumination restored'}</button>}
        {canOperate && !terminal.includes(job.state) && <div className="row"><button disabled={pending} className="secondary" hidden={job.state.startsWith('WAITING_')||job.mode==='polar'||job.mode==='preview'||job.parallel||job.state==='FINISHING'||job.state==='MERIDIAN_FLIP'} onClick={() =>
          void act(() => api(`/api/acquisition/${job.id}/${job.state==='PAUSED'?'resume':'pause'}`,json({})))}>
          {job.state==='PAUSED'?'Resume':'Pause after current frame'}</button><button disabled={pending} className="danger" onClick={() => void act(() => api(`/api/acquisition/${job.id}/cancel`, json({})))}>Cancel job</button></div>}
      </div>)}
    </section>}
    {view === 'Image Gallery' && <section className="panel"><h2>Saved exposures</h2>
      <label>Target name<input placeholder="For example, M 42" value={filterText} onChange={e=>{setFilterText(e.target.value);setPage(0)}}/></label>
      <p className="muted">Target is the name entered at capture. Camera model filters by the camera recorded in the FITS header. Edit the reported camera name in Equipment Database if its driver uses a different label.</p>
      <label>Camera model<select value={filterCamera} onChange={e=>{setFilterCamera(e.target.value);setPage(0)}}><option value="">All cameras</option>
        {[...cameraNames].map(([key,name])=><option key={key} value={key}>{name}</option>)}</select></label>
      <label>Frame type<select value={filterFrame} onChange={e=>{setFilterFrame(e.target.value);setPage(0)}}><option value="">All frames</option>
        {['Light','Dark','Bias','Flat','Dark flat'].map(frame=><option key={frame}>{frame}</option>)}
      </select></label>
      {canOperate&&<div className="gallery-selection">
        <label className="check"><input type="checkbox" checked={allPageChecked} disabled={!images.length||pending}
          ref={node=>{if(node)node.indeterminate=!allPageChecked&&images.some(item=>checked.has(imageKey(item)))}}
          onChange={e=>checkImages(images,e.target.checked)}/>Select all on this page</label>
        <div className="row">
          <button className="danger" disabled={!checked.size||pending} onClick={()=>{
            if(!confirm(`Permanently delete ${checked.size} selected FITS files and their JPEG previews?`))return;
            setDeleteNotice('');
            void act(async()=>{
              const result=await api<{deleted:ImageRef[];failed:(ImageRef&{reason:string})[]}>('/api/acquisition/delete-images',
                json({images:[...checked.values()]}));
              const deleted=new Set(result.deleted.map(imageKey));
              checkImages(result.deleted,false);
              setImages(current=>current.filter(item=>!deleted.has(imageKey(item))));
              setSelection(current=>current&&deleted.has(imageKey(current))?null:current);
              setPage(0);
              setDeleteNotice(`Deleted ${result.deleted.length} of ${checked.size} selected images.`);
              if(result.failed.length)setError([...new Set(result.failed.map(item=>item.reason))].join(' · '));
            });
          }}>Delete selected ({checked.size})</button>
          <button className="secondary" disabled={!checked.size||pending} onClick={()=>setChecked(new Map())}>Clear selection</button>
        </div>
        {checked.size===200&&<small>Selection limit reached (200 images).</small>}
        {deleteNotice&&<p role="status">{deleteNotice}</p>}
      </div>}
      {!images.length&&<p>No exposures match these filters.</p>}
      {images.map(item => <div className="list-row" key={imagePath(item)}>
      {canOperate&&<input className="gallery-checkbox" type="checkbox" aria-label={`Select ${item.metadata.OBJECT}, exposure ${item.sequence}, ${new Date(item.created_at*1000).toLocaleString()}`}
        checked={checked.has(imageKey(item))} disabled={pending||checked.size===200&&!checked.has(imageKey(item))}
        onChange={e=>checkImages([item],e.target.checked)}/>}
      <div className="gallery-exposure-label"><b>{item.metadata.OBJECT}</b><small>{item.metadata.IMAGETYP} · {item.metadata.EXPTIME} s · {new Date(item.created_at*1000).toLocaleString()}</small></div>
      <button className="secondary" onClick={() => {setSelection(item); setZoom(1)}}>Inspect</button>
      <a href={imagePath(item)+'/fits'}>FITS</a>
    </div>)}
    <div className="row"><button className="secondary" disabled={page===0} onClick={()=>setPage(page-1)}>Previous</button>
      <span>Page {page+1}</span><button className="secondary" disabled={images.length<40} onClick={()=>setPage(page+1)}>Next</button></div>
    </section>}
  </>;
}

function PolarResult({detail}:{detail:string}) {
  const adjustment=JSON.parse(detail);
  const altitude=Number(adjustment.increase_altitude_deg),azimuth=Number(adjustment.clockwise_azimuth_adjustment_deg);
  return <div><small>Total alignment error {Number(adjustment.total_error_arcmin).toFixed(2)}′</small>
    <small>{altitude>=0?'Raise':'Lower'} mount altitude by {Math.abs(altitude).toFixed(3)}°</small>
    <small>{azimuth>=0?'Increase':'Decrease'} mount azimuth by {Math.abs(azimuth).toFixed(3)}°</small></div>;
}
