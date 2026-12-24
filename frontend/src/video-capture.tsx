import {readPreference,writePreference} from './profile-preferences';
import {ExposureRuler} from './exposure-ruler';
import {PlanetarySimulation} from './planetary-simulation';
import {useEffect,useRef,useState,type PointerEvent} from 'react';
import {NumberInput} from './number-input';
import {cameraName,useRigDevices} from './rig-state';
import {mountRequest,confirmUnpark} from './mount-plan';
import type {Equipment} from './equipment-optics';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
export const videoModes=['Planetary','Lunar','Solar'] as const;
export const solarWarning='WARNING: Solar observation and imaging require a certified solar telescope or a properly secured, undamaged front-aperture solar filter. Looking at or imaging the Sun without proper filtration will cause permanent eye damage and destroy your camera sensor.';
type Mode=typeof videoModes[number];
const planets=['Mercury','Venus','Mars','Jupiter','Saturn','Uranus','Neptune'];
export const solarTargets=[...planets,'Moon','Sun'];
type Camera={name:string;width:number;height:number;pitch:number;streaming:boolean;gain:number|null;alignment:number[];full_depth:boolean};
type FocusResult={state:string;position:number;best?:number;error?:string;samples:{position:number;score:number}[]};
type Status={focus?:FocusResult|null;histogram?:{bins:number[];clipped_percent:number}|null;
  prominence?:{enabled:boolean;limb:[number,number,number]|null}|null;current_filter?:string|null;pause_until?:number|null;recording?:boolean;completed_videos?:number;total_videos?:number;state:string;exposure_ms?:number|null;preview_note?:string;error:string;tracking:string;frames:number;dropped:number;fps:number|null;version:number;last_file:string|null;
  mode:string|null;crop:[number,number,number,number]|null;position:[number,number]|null;
  lock?:{state:string;method:string;corrections:number;error_px:number|null;active:boolean;point?:[number,number]|null;anchor?:[number,number]|null;radius_px?:number|null;guide_rates?:{ra?:number;dec?:number}|null}|null};
type PointResult={ra_hours:number;dec_degrees:number;centering_error_pixels?:number;centering_method?:string;estimated_center?:boolean;
  finder_assist?:boolean;preview_warning?:string;pointing_error_arcmin?:number;mount_sync?:string;search_fields?:number;pointing_correction?:string;
  lock?:{state:string};lock_warning?:string};
type Point={x:number;y:number};
type VideoGroup={filter_slot:string;seconds:string;count:string;exposure_ms:string;gain:string};
type CaptureMode='single'|'series'|'filters';
const resolutions=[['1080p',1920,1080],['960p',1280,960],['720p',1280,720],['640p',640,480]] as const;
const post=(body:unknown):RequestInit=>({method:'POST',body:JSON.stringify(body)});

export function VideoCapture({api,server,canOperate,visible,equipment,requested}:{api:Api;server?:number;canOperate:boolean;visible:boolean;
  equipment:Equipment[];requested?:{target:string;sequence:number}}){
  const {rig,mount,ready,cameras,devices}=useRigDevices(api,server,visible);
  const [saved]=useState(()=>readPreference('astroapp.video.settings',{
    mode:'Planetary' as Mode,target:'Jupiter',method:'planet',camera:0,preset:'Native',roi:{width:'',height:''},
    cropOrigin:undefined as Point|undefined,track:false,exposure:'10',gain:'',duration:'60',count:'1',interval:'0',tolerance:'10',
    searchRadius:'2',lockAfter:true,guideAverage:'1',guideDeadband:'3',guidePercent:'70',captureMode:undefined as CaptureMode|undefined,groups:[] as VideoGroup[]
  }));
  const [mode,setMode]=useState<Mode>(saved.mode==='Solar'?'Planetary':saved.mode);
  const [target,setTarget]=useState(saved.mode==='Solar'?'Jupiter':saved.target);
  const [method,setMethod]=useState(saved.mode==='Solar'?'planet':saved.method);
  const [permit,setPermit]=useState('');
  const [pointing,setPointing]=useState('');
  const [error,setError]=useState('');
  const [rate,setRate]=useState<string|null>(null);
  const [rateWarning,setRateWarning]=useState('');
  const [busy,setBusy]=useState(false);
  const [camera,setCamera]=useState<Camera>();
  const [selected,setSelected]=useState<number|undefined>(saved.camera||undefined);
  const [preset,setPreset]=useState('Native');
  const [roi,setROI]=useState({width:'',height:''})
  const [cropOrigin,setCropOrigin]=useState<Point>();;
  const [track,setTrack]=useState(false);
  const [exposure,setExposure]=useState(saved.exposure);
  const [gain,setGain]=useState('');
  const initializedCamera=useRef('');
  const [duration,setDuration]=useState(saved.duration);
  const [count,setCount]=useState(saved.count??"1");
  const [interval,setIntervalSeconds]=useState(saved.interval??"0");
  const [captureMode,setCaptureMode]=useState<CaptureMode>(saved.captureMode??(+count>1?'series':'single'));
  const [groups,setGroups]=useState<VideoGroup[]>(saved.groups??[]);
  const [group,setGroup]=useState<VideoGroup>({filter_slot:'',seconds:'60',count:'1',exposure_ms:'10',gain:''});
  const [editingGroup,setEditingGroup]=useState<number|null>(null);
  const [filters,setFilters]=useState<string[]>([]);
  const wheel=devices.find(device=>device.Connected&&device.DeviceType==='filterwheel'&&String(device.DeviceNumber)===rig.slots.efw);
  useEffect(()=>{
    let live=true;
    const refresh=()=>{if(server&&wheel&&visible)void api<{readings:{names?:{value:string[]}}}>(`/api/servers/${server}/devices/filterwheel/${wheel.DeviceNumber}`)
      .then(value=>{if(live)setFilters(value.readings.names?.value??[])}).catch(()=>{if(live)setFilters([])});else setFilters([])};
    refresh();window.addEventListener('astro-filter-names-changed',refresh);
    return()=>{live=false;window.removeEventListener('astro-filter-names-changed',refresh)};
  },[api,server,wheel?.DeviceNumber,visible]);
  const [override,setOverride]=useState<string>();
  const [tolerance,setTolerance]=useState(saved.tolerance);
  const [searchRadius,setSearchRadius]=useState(String(saved.searchRadius??'2'));
  const [lockAfter,setLockAfter]=useState(saved.lockAfter??true);
  const [guideAverage,setGuideAverage]=useState(saved.guideAverage);
  const [guideDeadband,setGuideDeadband]=useState(saved.guideDeadband);
  const [guidePercent,setGuidePercent]=useState(saved.guidePercent);
  const [finder,setFinder]=useState(false);
  const [finderExposure,setFinderExposure]=useState('100');
  const [prominenceGamma,setProminenceGamma]=useState('0.45');
  const [diskLevel,setDiskLevel]=useState('0');
  const [focusStep,setFocusStep]=useState('30');
  const [focusSamples,setFocusSamples]=useState('5');
  const [focusSpan,setFocusSpan]=useState('3');
  const [focusBacklash,setFocusBacklash]=useState('0');
  const [focusMetric,setFocusMetric]=useState('edges');
  const [status,setStatus]=useState<Status>();
  const [feature,setFeature]=useState<Point>();
  const [selectionTool,setSelectionTool]=useState('crop');
  const [box,setBox]=useState<{start:Point;end:Point}>();
  const anchor=useRef<Point|undefined>(undefined);
  const handledRequest=useRef<number|undefined>(undefined);
  const reenterSolar=useRef(false);
  const previousMode=useRef({mode:'Planetary' as Mode,target:'Jupiter',method:'planet'});
  const dialog=useRef<HTMLDialogElement>(null);
  const active=['Starting','Preview','Snapshot Preview','Recording','Waiting between videos','Changing filter'].includes(status?.state??'');
  const previewing=status?.state==='Preview'||status?.state==='Snapshot Preview';
  const focusing=status?.focus?.state==='Preparing'||status?.focus?.state==='Measuring';
  const focuser=devices.find(item=>item.Connected&&item.DeviceType==='focuser'&&String(item.DeviceNumber)===rig.slots.eaf);
  const guideCamera=devices.find(item=>item.Connected&&item.DeviceType==='camera'&&String(item.DeviceNumber)===rig.slots.guide);
  const guideScope=equipment.find(item=>item.id===rig.guideScope&&item.category==='Guide scope');
  const guideFocal=Number(guideScope?.properties.focal_length_mm);
  const exposureUpdate=useRef(false);
  const cameraOptions=cameras.filter(item=>!item.DSLR);
  const number=cameraOptions.some(item=>item.DeviceNumber===selected)?selected:cameraOptions[0]?.DeviceNumber;
  const optics=equipment.find(item=>item.id===rig.telescope);
  const focal=override??String(optics?.properties.focal_length_mm?Number(optics.properties.focal_length_mm)*(rig.opticalMultiplier??1):'');
  const allow=canOperate&&!busy&&(!active)&&(mode!=='Solar'||!!permit);
  const rateMode=mode.toLowerCase();
  const normalTargets=mode==='Planetary'?planets:mode==='Lunar'?['Moon']:['Sun'];
  const closeSolar=()=>{
    dialog.current?.close();
    if(mode==='Solar'&&!permit){
      const previous=previousMode.current;
      setMode(previous.mode);setTarget(previous.target);setMethod(previous.method);
    }
  };

  useEffect(()=>{
    if(!visible){dialog.current?.close();reenterSolar.current=mode==='Solar';return}
    if(reenterSolar.current){
      reenterSolar.current=false;
      if(mode==='Solar'&&!active){
        setPermit('');
        dialog.current?.showModal();
      }
    }
    if(requested&&requested.sequence!==handledRequest.current){
      handledRequest.current=requested.sequence;
      if(requested.target==='Sun')dialog.current?.showModal();
      else {
        const lunar=requested.target==='Moon';setMode(lunar?'Lunar':'Planetary');
        setPermit('');setMethod(lunar?'disk':'planet');setTarget(requested.target);
      }
    }
  },[visible,requested,mode,active]);
  useEffect(()=>{
    if(!visible)return;
    let live=true;
    const read=()=>void api<Status>('/api/video/status').then(value=>{if(live)setStatus(value)}).catch(e=>{if(live)setError(e.message)});
    read();const timer=setInterval(read,300);
    return()=>{live=false;clearInterval(timer)};
  },[visible,api]);
  useEffect(()=>{
    if(!visible||!number||!server){if(visible)setCamera(undefined);return}
    let live=true;
    setCamera(undefined);
    void api<Camera>(`/api/video/camera/${server}/${number}`).then(value=>{
      if(live){
        setCamera(value);
        const key=`${server}:${number}`;
        if(initializedCamera.current!==key){
          initializedCamera.current=key;
          const same = saved.camera===number;
          const [ax,ay,aw,ah]=value.alignment;
          const width=Number(saved.roi.width),height=Number(saved.roi.height);
          const x=saved.cropOrigin?.x??0,y=saved.cropOrigin?.y??0;
          const valid=same&&saved.preset!=='Native'&&width>=aw&&height>=ah&&width%aw===0&&height%ah===0&&
            x>=0&&y>=0&&x%ax===0&&y%ay===0&&x+width<=value.width&&y+height<=value.height;
          setGain(same?saved.gain:value.gain===null?'':String(value.gain));
          setPreset(valid?saved.preset:'Native');setTrack(valid&&saved.track);
          setROI(valid?saved.roi:{width:String(value.width),height:String(value.height)});
          setCropOrigin(valid?saved.cropOrigin:undefined);setFeature(undefined);
        }
      }
    }).catch(e=>{if(live)setError(e.message)});
    return()=>{live=false};
  },[visible,number,server,api]);
  useEffect(()=>{
    if(!visible||!camera||!number||initializedCamera.current!==`${server}:${number}`||!roi.width||!roi.height)return;
    writePreference('astroapp.video.settings',JSON.stringify({mode,target,method,camera:number,preset,roi,cropOrigin,
      track,exposure,gain,duration,count,interval,tolerance,searchRadius,lockAfter,captureMode,groups,guideAverage,guideDeadband,guidePercent}));
  },[visible,camera,number,server,mode,target,method,preset,roi,cropOrigin,track,exposure,gain,duration,count,interval,tolerance,searchRadius,lockAfter,captureMode,groups,guideAverage,guideDeadband,guidePercent]);
  useEffect(()=>{
    if(!visible||!canOperate||!status?.lock?.active||mode==='Solar'&&!permit)return;
    const values=[Number(guideAverage),Number(guideDeadband),Number(guidePercent)];
    if(values[0]<.25||values[0]>15||values[1]<.5||values[1]>50||values[2]<10||values[2]>100)return;
    const timer=setTimeout(()=>void api('/api/video/lock/settings',{method:'PUT',body:JSON.stringify({
      averaging_seconds:values[0],deadband:values[1],correction_fraction:values[2]/100,solar_permit:permit||null
    })}).catch(e=>setError(e.message)),300);
    return()=>clearTimeout(timer);
  },[api,visible,canOperate,mode,permit,status?.lock?.active,guideAverage,guideDeadband,guidePercent]);
  const lastRate=useRef('');
  useEffect(()=>{
    if(!visible){lastRate.current='';return}
    if(!ready||!server){setRate(null);setRateWarning('Mount disconnected or unassigned');lastRate.current='';return}
    let live=true;
    const command=`${server}:${mount.number}:${rateMode}:${permit}`;
    async function read(){
      try {
        const value=await api<{readings:{motioncontrols?:{value?:{tracking_mode:string}}}}>(`/api/servers/${server}/devices/telescope/${mount.number}`);
        if(live)setRate(value.readings.motioncontrols?.value?.tracking_mode??null);
      } catch {if(live)setRate(null)}
    }
    if(canOperate&&!active&&(mode!=='Solar'||permit)&&lastRate.current!==command){
      lastRate.current=command;setRateWarning('');
      void api<{mode:string|null;warning:string}>('/api/video/tracking',post({
        server,mount:Number(mount.number),mode:rateMode,solar_permit:permit||null
      })).then(value=>{if(live){setRate(value.mode);setRateWarning(value.warning)}})
        .catch(e=>{if(live){setRateWarning(e.message);void read()}});
    }else void read();
    const timer=setInterval(()=>void read(),2500);
    return()=>{live=false;clearInterval(timer)};
  },[visible,ready,server,mount.number,rateMode,mode,permit,canOperate,active,api]);

  useEffect(()=>{
    if(!visible||!previewing||!canOperate||!exposureUpdate.current)return;
    const timer=setTimeout(()=>{
      exposureUpdate.current=false;
      void api<{exposure_ms:number}>('/api/video/exposure',post({
        exposure_ms:Number(exposure),solar_permit:permit||null
      })).then(result=>setStatus(current=>current?{...current,exposure_ms:result.exposure_ms}:current))
        .catch(e=>setError(e.message));
    },180);
    return ()=>clearTimeout(timer);
  },[api,canOperate,exposure,permit,previewing,visible]);

  function selectMode(next:Mode){
    if(next==='Solar'){
      if(mode!=='Solar')previousMode.current={mode,target,method};
      dialog.current?.showModal();return;
    }
    setPermit('');setTarget(next==='Lunar'?'Moon':'Jupiter');setMode(next);setMethod(next==='Lunar'?'disk':'planet');setFeature(undefined);
  }
  async function action(fn:()=>Promise<void>){
    setError('');setBusy(true);
    try{await fn()}catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  function dimensions(name:string,width:number,height:number){
    if(!camera)return;
    const [,,aw,ah]=camera.alignment;
    const w=name==='Native'?camera.width:Math.floor(width/aw)*aw;
    const h=name==='Native'?camera.height:Math.floor(height/ah)*ah;
    setROI({width:String(w),height:String(h)});
    setCropOrigin(undefined);setBox(undefined);setFeature(undefined);
    setPreset(name);setTrack(false);
  }
  const choices=camera?[...resolutions,['480p',camera.width/camera.height>=1.6?854:640,480] as const]:resolutions;
  function numeric(text:string, label:string){
    if(text.trim()===''||!Number.isFinite(+text))throw new Error('Enter '+label+'.');
    return +text;
  }
  const guideTuning=()=>({averaging_seconds:numeric(guideAverage,'averaging window'),deadband:numeric(guideDeadband,'deadband'),
    correction_fraction:numeric(guidePercent,'correction percentage')/100});
  async function setProminence(enabled:boolean){
    await api('/api/video/prominence',{method:'PUT',body:JSON.stringify({enabled,gamma:numeric(prominenceGamma,'prominence gamma'),
      disk_level:numeric(diskLevel,'disk brightness')/100,solar_permit:permit})});
  }
  function config(){
    let site=null;
    try{site=mountRequest(mount)}catch{}
    let window=null;
    if(preset!=='Native'&&camera){
      const width=numeric(roi.width,'width'),height=numeric(roi.height,'height');
      const [ax,ay]=camera.alignment;
      const center={x:Math.max(0,Math.floor((camera.width-width)/2/ax)*ax),
        y:Math.max(0,Math.floor((camera.height-height)/2/ay)*ay)};
      window={...(cropOrigin??center),width,height};
    }
    return {server,camera:number,mode:rateMode,target:target.toLowerCase(),method,solar_permit:permit||null,
      exposure_ms:numeric(exposure,'video exposure'),gain:gain===''?null:numeric(gain,'gain'),bit_depth:16,
      mount:site,focal_length:focal===''?null:numeric(focal,'effective focal length'),
      roi:window,
      track_roi:track&&preset==='Custom', feature_x:feature?.x??null, feature_y:feature?.y??null};
  }
  const start=(kind:'preview'|'record')=>void action(async()=>{
    const data=config();
    const filtered=kind==='record'&&captureMode==='filters';
    const series=kind==='record'&&captureMode==='series';
    if(filtered&&(!wheel||!groups.length))throw Error('Connect the EFW and add filter exposure groups.');
    const videoGroups=filtered?groups.map(item=>{
      const slot=numeric(item.filter_slot,'filter slot');
      if(!filters[slot]||filters[slot].toUpperCase()==='NONE')throw Error('Select an installed filter for every group.');
      return {filter_slot:slot,seconds:numeric(item.seconds,'duration'),count:numeric(item.count,'count'),
        exposure_ms:numeric(item.exposure_ms,'exposure'),gain:item.gain===''?null:numeric(item.gain,'gain')};
    }):[];
    setStatus(await api<Status>('/api/video/start/'+kind,post({...data,
      filterwheel:filtered?wheel?.DeviceNumber:null,groups:videoGroups,
      seconds:kind==='record'&&!filtered&&duration!==''?numeric(duration,'duration'):null,
      count:series?numeric(count,'video count'):1,
      interval_seconds:series||filtered?numeric(interval,'pause between videos'):0})));

  });
  function describe(result:PointResult){
    const parts=[result.centering_error_pixels===undefined?
      `GoTo confirmed · RA ${result.ra_hours.toFixed(4)} h · Dec ${result.dec_degrees.toFixed(4)}°`:
      `${result.estimated_center?'Estimated center from the limb':'Centering confirmed'} · ${result.centering_error_pixels.toFixed(1)} px from center · ${result.centering_method??'visual verification'}`];
    if(result.finder_assist)parts.push('Aligned guide camera assisted; main camera verified the target');
    if(result.search_fields)parts.push(`found after searching ${result.search_fields} field${result.search_fields===1?'':'s'}`);
    if(result.pointing_error_arcmin!==undefined)parts.push(`mount pointing error ${result.pointing_error_arcmin.toFixed(1)} arcmin`);
    if(result.pointing_correction)parts.push(result.pointing_correction);
    if(result.mount_sync)parts.push(result.mount_sync.startsWith('not synced')?result.mount_sync:`corrected by ${result.mount_sync}`);
    if(result.lock)parts.push(`lock: ${result.lock.state}`);
    if(result.lock_warning)parts.push(`lock not started: ${result.lock_warning}`);
    if(result.preview_warning)parts.push('Preview: '+result.preview_warning);
    return parts.join(' · ');
  }
  function point(center:boolean, useFeature=false,slewFirst=true){
    void action(async()=>{
      const data=config();
      if(!data.mount)throw new Error('Set the observing location in Profile management.');
      if(!confirm(slewFirst?`Move the mount toward ${target}${center?', search for it if needed and center it':''}?`:'Make short mount moves to center the current camera field?'))return;
      if(!await confirmUnpark(api,mount))return;
      setPointing(slewFirst?`Slewing to ${target}…`:'Centering…');
      const result=await api<PointResult>('/api/video/point',post({...data,
        center,slew_first:slewFirst,
        tolerance:numeric(tolerance,'centering tolerance'),search_radius:numeric(searchRadius,'search radius'),
        lock:center&&lockAfter&&!useFeature,guiding:guideTuning(),
        ...(slewFirst&&finder&&guideCamera&&guideFocal&&mode!=='Solar'?{
          guide_camera:guideCamera.DeviceNumber,guide_focal_length:guideFocal,guide_exposure_ms:numeric(finderExposure,'finder exposure')
        }:{}),
        feature_x:useFeature?feature?.x:null,feature_y:useFeature?feature?.y:null}));
      setPointing(describe(result));
    });
  }
  function lockTarget(enabled:boolean){
    void action(async()=>{
      const data=config();
      if(!data.mount)throw new Error('Set the observing location in Profile management.');
      if(data.focal_length===null)throw new Error('Enter the effective focal length.');
      await api('/api/video/lock',post({server:data.server,camera:data.camera,mount:data.mount,mode:data.mode,target:data.target,
        method:data.method,focal_length:data.focal_length,solar_permit:data.solar_permit,enabled,...guideTuning(),feature_x:feature?.x,feature_y:feature?.y}));
    });
  }
  function syncMount(){
    void action(async()=>{
      const data=config();
      if(!data.mount)throw new Error('Set the observing location in Profile management.');
      if(!confirm(`Is ${target} centered in the camera right now? The mount will be synced so it knows it points at ${target}.`))return;
      const result=await api<{pointing_error_arcmin:number;mount_sync:string}>('/api/video/sync',post({
        mode:data.mode,target:data.target,mount:data.mount,solar_permit:data.solar_permit}));
      setPointing(`Mount synced on ${target} · it was ${result.pointing_error_arcmin.toFixed(1)} arcmin off · ${result.mount_sync}`);
    });
  }
  function pointer(e:PointerEvent<HTMLImageElement>){
    const bounds=e.currentTarget.getBoundingClientRect();
    return {x:Math.max(0,Math.min(1,(e.clientX-bounds.left)/bounds.width)),y:Math.max(0,Math.min(1,(e.clientY-bounds.top)/bounds.height))};
  }
  function endDrag(e:PointerEvent<HTMLImageElement>){
    const startPoint=anchor.current;anchor.current=undefined;
    if(!startPoint||!status?.crop||!camera)return;
    const finish=pointer(e);
    const [x,y,w,h]=status.crop;
    if(selectionTool==='feature'){
      const selectedPoint={x:x+finish.x*w,y:y+finish.y*h};
      setFeature(selectedPoint);
      if(active)void action(async()=>{await api('/api/video/feature',post(selectedPoint))});
    }else{
      const [ax,ay,aw,ah]=camera.alignment;
      const sx=Math.floor((x+Math.min(startPoint.x,finish.x)*w)/ax)*ax;
      const sy=Math.floor((y+Math.min(startPoint.y,finish.y)*h)/ay)*ay;
      const width=Math.floor(Math.abs(finish.x-startPoint.x)*w/aw)*aw;
      const height=Math.floor(Math.abs(finish.y-startPoint.y)*h/ah)*ah;
      if(width>=aw&&height>=ah){setPreset('Custom');setCropOrigin({x:sx,y:sy});setROI({width:String(width),height:String(height)})}
    }
    setBox(undefined);
  }

  return <>
    <dialog ref={dialog} onCancel={closeSolar} className="video-dialog" aria-labelledby="solar-safety-heading">
      <h2 id="solar-safety-heading">Solar safety</h2><p>{solarWarning}</p>
      <div className="row"><button type="button" className="secondary" onClick={closeSolar}>Cancel</button>
        <button type="button" disabled={!canOperate||busy||active} onClick={()=>void action(async()=>{
          const data=await api<{permit:string}>('/api/video/solar/acknowledge',post({}));
          setPermit(data.permit);
          if(mode!=='Solar'){setMode('Solar');setTarget('Sun');setMethod('disk');setFeature(undefined)}
          dialog.current?.close();
        })}>I Acknowledge - Solar Filter is Installed</button></div>
      {error&&<p role="alert">{error}</p>}
    </dialog>
    <section className="panel">
      <div className="row" role="group" aria-label="Video capture mode">{videoModes.map(name=>
        <button type="button" className={mode===name?'':'secondary'} key={name} disabled={active||busy}
          aria-pressed={mode===name} onClick={()=>selectMode(name)}>{name}</button>)}</div>
      <p role="status">Mount tracking · {rate??'Unavailable'}{rateWarning?' · '+rateWarning:''}</p>
      {(error||status?.error)&&<p className="error-box" role="alert">{error||status?.error}</p>}
    </section>
    <div className="video-workspace"><section className="panel">
      <h2>Video settings</h2>
      <fieldset disabled={!allow}>
        <label>Main camera<select value={number??''} onChange={event=>setSelected(+event.target.value)}>
          {!cameraOptions.length&&<option value="">Connect a main camera</option>}
          {cameraOptions.map(item=><option key={item.DeviceNumber} value={item.DeviceNumber}>{cameraName(rig,item)}</option>)}
        </select></label>
        {camera&&!camera.streaming&&<p role="status">This camera driver does not expose INDI video streaming.</p>}
        <label>Target<select value={target} onChange={event=>{setTarget(event.target.value);setFeature(undefined)}}>
          {normalTargets.map(body=><option key={body}>{body}</option>)}</select></label>
        {mode!=='Planetary'&&<label>Tracking method<select value={method} onChange={event=>{setMethod(event.target.value);setFeature(undefined)}}>
          <option value="disk">Full disk</option><option value="partial">Partial disk</option>
          <option value="feature">Surface features</option>{mode==='Solar'&&<option value="prominence">Solar limb and prominences</option>}
        </select></label>}
        <label>Resolution<select value={preset} onChange={event=>{
          const name=event.target.value;const choice=choices.find(item=>item[0]===name);
          if(name==='Native'&&camera)dimensions(name,camera.width,camera.height);
          else if(choice)dimensions(choice[0],choice[1],choice[2]);
          else if(camera)dimensions('Custom',camera.width,camera.height);
        }}>
          <option value="Native">Native (Full Sensor){camera?` · ${camera.width} × ${camera.height}`:''}</option>
          {choices.map(([name,w,h])=><option key={name} disabled={!camera||w>camera.width||h>camera.height}>{name}</option>)}
          <option>Custom</option></select></label>
        {preset==='Custom'&&<><div className="guide-settings">{(['width','height'] as const).map((key,index)=>
          <label key={key}>{key.toUpperCase()} (px)<NumberInput min={camera?.alignment[index+2]??2} step={camera?.alignment[index+2]??2}
            value={roi[key]} onChange={event=>{setCropOrigin(undefined);setROI({...roi,[key]:event.target.value})}}/></label>)}</div>
          <label className="check"><input type="checkbox" checked={track} onChange={event=>setTrack(event.target.checked)}/>Center &amp; Track within ROI</label></>}
        <div className="guide-settings">
          <label>Gain<NumberInput min="0" step="1" placeholder="Current driver gain" value={gain} onChange={e=>setGain(e.target.value)}/></label>
          <p className="muted">16-bit raw video</p>
        </div>
      </fieldset>
      <fieldset className="video-sequence-settings" disabled={!allow}><legend>Acquisition settings</legend>
        <label>Capture mode<select value={captureMode} onChange={e=>setCaptureMode(e.target.value as CaptureMode)}>
          <option value="single">Single video</option><option value="series">Video sequence</option><option value="filters">Filter sequence (RGBL or custom)</option>
        </select></label>
        {captureMode!=='filters'&&<label>Recording duration (s)<NumberInput min="1" max="3600" step="1" value={duration} placeholder="Until stopped" onChange={e=>setDuration(e.target.value)}/></label>}
        {captureMode==='series'&&<label>Number of videos<NumberInput min="1" max="1000" step="1" value={count} onChange={e=>setCount(e.target.value)}/></label>}
        {captureMode!=='single'&&<label>Pause between videos (s)<NumberInput min="0" max="86400" step="any" value={interval} onChange={e=>setIntervalSeconds(e.target.value)}/></label>}
        {captureMode==='filters'&&<>
          {!wheel&&<p className="error-box">Connect and assign the EFW before recording a filter sequence.</p>}
          <label>Filter<select value={group.filter_slot} onChange={e=>setGroup({...group,filter_slot:e.target.value})}><option value="">Select filter</option>
            {filters.map((name,i)=>name.toUpperCase()!=='NONE'&&<option key={i} value={i}>{name}</option>)}</select></label>
          <div className="guide-settings">{([['seconds','Duration (s)',1,3600],['count','Videos',1,1000],['exposure_ms','Exposure (ms)',1,2000],['gain','Gain',0,1000000]] as const).map(([key,label,min,max])=>
            <label key={key}>{label}<NumberInput min={min} max={max} step={key==='exposure_ms'?'any':1} value={group[key]} onChange={e=>setGroup({...group,[key]:e.target.value})}/></label>)}</div>
          <button type="button" className="secondary" disabled={group.filter_slot===''||!group.seconds||!group.count||!group.exposure_ms}
            onClick={()=>{setGroups(old=>editingGroup===null?[...old,group]:old.map((item,i)=>i===editingGroup?group:item));setEditingGroup(null)}}>{editingGroup===null?'Add video group':'Update video group'}</button>
          <div className="group-table"><table><thead><tr><th>Filter</th><th>Duration</th><th>Count</th><th>Exposure</th><th>Gain</th><th>Actions</th></tr></thead><tbody>
            {groups.map((item,i)=><tr key={i}><td>{filters[+item.filter_slot]??'Unavailable'}</td><td>{item.seconds}s</td><td>{item.count}</td><td>{item.exposure_ms} ms</td><td>{item.gain||'Current'}</td><td>
              <button type="button" className="secondary" onClick={()=>{setGroup(item);setEditingGroup(i)}}>Edit</button>
              <button type="button" className="secondary" onClick={()=>{setGroups(old=>old.filter((_,index)=>index!==i));setEditingGroup(null)}}>Delete</button></td></tr>)}
          </tbody></table></div>
        </>}
        <p className="muted">Each SER file is finalized before the pause or filter change. Filter groups run in table order.</p>
      </fieldset>
      <div className="video-exposure-control">
      <ExposureRuler value={Number(exposure)}
        disabled={focusing||!(allow||canOperate&&previewing&&(mode!=='Solar'||!!permit))}
        onChange={milliseconds=>{
          exposureUpdate.current=previewing;
          setError('');
          setExposure(String(milliseconds));
        }}/>
      {previewing&&status?.exposure_ms!=null&&<p className="muted">Preview exposure · {status.exposure_ms} ms</p>}
      </div>
      <div className="row video-record-actions"><button type="button" disabled={!allow||!camera?.streaming} onClick={()=>start('preview')}>Start video preview</button>
        <button type="button" disabled={!allow||!camera?.streaming||captureMode==='filters'&&(!wheel||!groups.length)} onClick={()=>start('record')}>Record SER</button>
        <button type="button" className="danger" disabled={!canOperate||!active} onClick={()=>void action(async()=>{await api('/api/video/stop',post({}))})}>Stop video</button></div>
    </section>
    <section className="panel"><h2>Live video</h2>
      <p role="status">{status?.state??'Idle'} · {status?.fps?.toFixed(1)??'—'} FPS · {status?.frames??0} frames · {status?.dropped??0} skipped</p>
      {status?.state==='Snapshot Preview'&&<p>Native video was unavailable. Showing full-resolution preview exposures.</p>}
      {status?.preview_note&&<p>{status.preview_note}</p>}
      {status?.crop&&<p>Camera preview · {status.crop[2]} × {status.crop[3]}</p>}
      {status?.tracking&&<p>{status.tracking}</p>}
      {status?.lock&&<p role="status">Target lock · {status.lock.state}{status.lock.active&&status.lock.corrections?` · ${status.lock.corrections} corrections`:''}</p>}
      {status?.crop&&<><label>Preview selection<select value={selectionTool} onChange={e=>setSelectionTool(e.target.value)}>
        <option value="crop">Draw custom ROI for next start</option><option value="feature">Select tracking feature</option></select></label>
        <div className="video-preview"><img src={'/api/video/preview?v='+status.version} alt="Latest camera stream frame"
          draggable={false} onContextMenu={e=>e.preventDefault()} onPointerDown={e=>{e.currentTarget.setPointerCapture(e.pointerId);anchor.current=pointer(e);setBox({start:anchor.current,end:anchor.current})}}
          onPointerMove={e=>{if(anchor.current)setBox({start:anchor.current,end:pointer(e)})}} onPointerUp={endDrag}
          onPointerCancel={()=>{anchor.current=undefined;setBox(undefined)}}/>
          <svg className="planetary-overlay" viewBox={status.crop.join(' ')} preserveAspectRatio="none" aria-label="Target tracking overlay">
            {status.prominence?.limb&&<circle cx={status.prominence.limb[0]} cy={status.prominence.limb[1]} r={status.prominence.limb[2]} className="planetary-limb"/>}
            {status.lock?.active&&status.lock.anchor&&<circle cx={status.lock.anchor[0]} cy={status.lock.anchor[1]} r={Math.min(status.crop[2],status.crop[3])*.09} className="planetary-anchor"/>}
            {status.lock?.active&&status.lock.point&&<circle cx={status.lock.point[0]} cy={status.lock.point[1]}
              r={Math.max(status.crop[2]*.012,status.lock.radius_px??0)} className="planetary-target"/>}
          </svg>
          {box&&selectionTool==='crop'&&<span className="video-roi" style={{left:100*Math.min(box.start.x,box.end.x)+'%',top:100*Math.min(box.start.y,box.end.y)+'%',
            width:100*Math.abs(box.start.x-box.end.x)+'%',height:100*Math.abs(box.start.y-box.end.y)+'%'}}/>}</div></>}
      {status?.histogram&&<div className="planetary-histogram"><h3>Live histogram</h3>
        <svg viewBox="0 0 64 30" preserveAspectRatio="none" aria-label="Raw intensity histogram"><polyline points={status.histogram.bins.map((v,i)=>`${i},${30-29*Math.log1p(v)/Math.max(1,Math.log1p(Math.max(...status.histogram!.bins)))}`).join(' ')}/></svg>
        <p>{status.histogram.clipped_percent}% clipped</p></div>}
      {feature&&<p>Selected feature at {feature.x.toFixed(0)}, {feature.y.toFixed(0)} sensor pixels.</p>}
      {status?.current_filter&&<p>Current filter: {status.current_filter}</p>}
      {status?.recording&&<p>Videos completed: {status.completed_videos??0} / {status.total_videos??1}</p>}
      {status?.state==='Waiting between videos'&&status.pause_until!=null&&<p role="status">Next video in {Math.max(0,Math.ceil(status.pause_until-Date.now()/1000))} seconds</p>}
      {status?.last_file&&<p><a href="/api/video/recording">Download latest SER</a> · {status.last_file}</p>}
    </section></div>
    <details className="panel video-centering"><summary>GoTo and visual centering</summary>
      <p role="status">{(busy&&status?.tracking)||pointing||'GoTo looks for the target in the camera. If the mount missed, it plate-solves the field (wide fields at night) or searches around the target, centers it on the disk or limb, and syncs the mount so the next GoTo lands close.'}</p>
      <fieldset disabled={!canOperate||busy||focusing||!ready||mode==='Solar'&&!permit}><div className="guide-settings">
        <label>Effective focal length (mm)<NumberInput min="1" step="any" value={focal} onChange={e=>setOverride(e.target.value)}/></label>
        <label>Centering tolerance (pixels)<NumberInput min="2" max="100" step="any" value={tolerance} onChange={e=>setTolerance(e.target.value)}/></label>
        <label>Search radius (°)<NumberInput min="0" max="15" step="any" value={searchRadius} onChange={e=>setSearchRadius(e.target.value)}/></label>
      </div>
      {mode!=='Solar'&&guideCamera&&guideFocal>0&&<><label className="check"><input type="checkbox" checked={finder} onChange={e=>setFinder(e.target.checked)}/>Use aligned guide-scope camera if the main camera misses</label>
        {finder&&<label>Finder exposure (ms)<NumberInput min="1" max="2000" step="1" value={finderExposure} onChange={e=>setFinderExposure(e.target.value)}/></label>}</>}
      <label className="check"><input type="checkbox" checked={lockAfter} onChange={e=>setLockAfter(e.target.checked)}/>Lock tracking on the target after centering (mount guiding on the disk, limb or surface)</label>
      <div className="row">
        <button type="button" disabled={!camera?.streaming||!focal||(active&&status?.recording===true)} onClick={()=>point(true)}>GoTo and center</button>
        <button type="button" disabled={!camera?.streaming||!focal||!feature} onClick={()=>point(true,true,false)}>Center selected feature</button>
        <button type="button" disabled={!camera?.streaming||!focal||method==='feature'||mode==='Planetary'&&(active&&status?.recording===true)} onClick={()=>point(true,false,false)}>Center current field</button>
        <button type="button" className="secondary" onClick={syncMount}>Sync mount on target</button>
      </div></fieldset>
      <button type="button" className="danger" disabled={!canOperate||!busy} onClick={()=>{void api('/api/acquisition/mount/abort',post({})).catch(e=>setError(e.message))}}>Abort slew</button>
    </details>
    <div className="two"><section className="panel"><h2>Target guiding</h2>
      <p>Corrections hold the planet or full disk at the frame center. For a partial limb or surface feature, guiding holds the current framing. Start a live preview to enable target guiding.</p>
      <div className="guide-settings">
        <label>Averaging window (s)<NumberInput min=".25" max="15" step=".25" value={guideAverage} onChange={e=>setGuideAverage(e.target.value)}/></label>
        <label>Deadband (px)<NumberInput min=".5" max="50" step=".5" value={guideDeadband} onChange={e=>setGuideDeadband(e.target.value)}/></label>
        <label>Correction per pulse (%)<NumberInput min="10" max="100" step="1" value={guidePercent} onChange={e=>setGuidePercent(e.target.value)}/></label>
      </div>
      <p>Mount guide rate · RA {status?.lock?.guide_rates?.ra??'—'}× · Dec {status?.lock?.guide_rates?.dec??'—'}×</p>
      <div className="row"><button type="button" disabled={!canOperate||busy||!ready||!active||!focal||focusing||!!status?.lock?.active} onClick={()=>lockTarget(true)}>Start target guiding</button>
        <button type="button" className="secondary" disabled={!canOperate||!status?.lock?.active} onClick={()=>lockTarget(false)}>Stop target guiding</button></div>
    </section><section className="panel"><h2>Video autofocus</h2>
      <p>Focus on disk edges or surface detail in the live preview. Select a feature for a smaller focus region. Start a live preview to enable video autofocus.</p>
      <fieldset disabled={!canOperate||busy||!previewing||!focuser||focusing}>
        <label>Focus measurement<select value={focusMetric} onChange={e=>setFocusMetric(e.target.value)}>
          <option value="edges">Edge contrast</option><option value="fourier">Fine detail</option></select></label>
        <div className="guide-settings">
          <label>Step size<NumberInput min="1" max="10000" value={focusStep} onChange={e=>setFocusStep(e.target.value)}/></label>
          <label>Steps per side<NumberInput min="2" max="6" value={focusSpan} onChange={e=>setFocusSpan(e.target.value)}/></label>
          <label>Frames per position<NumberInput min="3" max="20" value={focusSamples} onChange={e=>setFocusSamples(e.target.value)}/></label>
          <label>Backlash (steps)<NumberInput min="0" max="10000" value={focusBacklash} onChange={e=>setFocusBacklash(e.target.value)}/></label>
        </div>
        <button type="button" onClick={()=>void action(async()=>{await api('/api/video/autofocus',post({
          server,camera:number,focuser:focuser?.DeviceNumber,step:numeric(focusStep,'focus step'),
          steps_each_side:numeric(focusSpan,'steps per side'),frames:numeric(focusSamples,'frames per position'),
          backlash:numeric(focusBacklash,'backlash'),method:focusMetric,feature_x:feature?.x,feature_y:feature?.y,solar_permit:permit||null
        }))})}>Start video autofocus</button>
      </fieldset>
      {focusing&&<button type="button" className="danger" onClick={()=>void action(async()=>{await api('/api/video/autofocus/stop',post({}))})}>Stop autofocus</button>}
      {status?.focus&&<p role="status">{status.focus.state} · Position {status.focus.position}{status.focus.error?' · '+status.focus.error:''}</p>}
      {status?.focus?.samples.length? <div className="planetary-histogram"><svg viewBox={`0 0 ${Math.max(1,status.focus.samples.length-1)} 30`} preserveAspectRatio="none" aria-label="Autofocus detail by sweep position"><polyline points={status.focus.samples.map((sample,i)=>`${i},${30-29*sample.score/Math.max(.00000001,...status.focus!.samples.map(item=>item.score))}`).join(' ')}/></svg></div>:null}
    </section></div>
    {mode==='Solar'&&<details className="panel"><summary>Prominence view</summary>
      <p>Darken the solar disk and stretch off-limb detail in the preview. SER recordings retain the original pixels. Use solar-safe H-alpha optics to capture prominences.</p>
      <div className="guide-settings">
        <label>Prominence gamma<NumberInput min=".2" max="1.5" step=".05" value={prominenceGamma} onChange={e=>setProminenceGamma(e.target.value)}/></label>
        <label>Disk brightness (%)<NumberInput min="0" max="100" step="1" value={diskLevel} onChange={e=>setDiskLevel(e.target.value)}/></label>
      </div>
      <div className="row"><button type="button" disabled={!active||!canOperate||!permit||busy} onClick={()=>void action(()=>setProminence(true))}>Apply prominence view</button>
        <button type="button" className="secondary" disabled={!status?.prominence?.enabled||!canOperate} onClick={()=>void action(()=>setProminence(false))}>Show normal preview</button></div>
      {status?.prominence?.enabled&&!status.prominence.limb&&<p role="status">Waiting for a visible solar limb.</p>}
    </details>}
    <PlanetarySimulation/>
  </>;
}
