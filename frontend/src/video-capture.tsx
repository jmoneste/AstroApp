import {readPreference,writePreference} from './profile-preferences';
import {ExposureRuler} from './exposure-ruler';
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
type Status={pause_until?:number|null;recording?:boolean;completed_videos?:number;total_videos?:number;state:string;exposure_ms?:number|null;preview_note?:string;error:string;tracking:string;frames:number;dropped:number;fps:number|null;version:number;last_file:string|null;
  mode:string|null;crop:[number,number,number,number]|null;position:[number,number]|null;
  lock?:{state:string;method:string;corrections:number;error_px:number|null;active:boolean}|null};
type PointResult={ra_hours:number;dec_degrees:number;centering_error_pixels?:number;centering_method?:string;estimated_center?:boolean;
  preview_warning?:string;pointing_error_arcmin?:number;mount_sync?:string;search_fields?:number;pointing_correction?:string;
  lock?:{state:string};lock_warning?:string};
type Point={x:number;y:number};
const resolutions=[['1080p',1920,1080],['960p',1280,960],['720p',1280,720],['640p',640,480]] as const;
const post=(body:unknown):RequestInit=>({method:'POST',body:JSON.stringify(body)});

export function VideoCapture({api,server,canOperate,visible,equipment,requested}:{api:Api;server?:number;canOperate:boolean;visible:boolean;
  equipment:Equipment[];requested?:{target:string;sequence:number}}){
  const {rig,mount,ready,cameras}=useRigDevices(api,server,visible);
  const [saved]=useState(()=>readPreference('astroapp.video.settings',{
    mode:'Planetary' as Mode,target:'Jupiter',method:'planet',camera:0,preset:'Native',roi:{width:'',height:''},
    cropOrigin:undefined as Point|undefined,track:false,exposure:'10',gain:'',duration:'60',count:'1',interval:'0',tolerance:'10',
    searchRadius:'2',lockAfter:true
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
  const [override,setOverride]=useState<string>();
  const [tolerance,setTolerance]=useState(saved.tolerance);
  const [searchRadius,setSearchRadius]=useState(String(saved.searchRadius??'2'));
  const [lockAfter,setLockAfter]=useState(saved.lockAfter??true);
  const [status,setStatus]=useState<Status>();
  const [feature,setFeature]=useState<Point>();
  const [selectionTool,setSelectionTool]=useState('crop');
  const [box,setBox]=useState<{start:Point;end:Point}>();
  const anchor=useRef<Point|undefined>(undefined);
  const handledRequest=useRef<number|undefined>(undefined);
  const reenterSolar=useRef(false);
  const previousMode=useRef({mode:'Planetary' as Mode,target:'Jupiter',method:'planet'});
  const dialog=useRef<HTMLDialogElement>(null);
  const active=['Starting','Preview','Snapshot Preview','Recording','Waiting between videos'].includes(status?.state??'');
  const previewing=status?.state==='Preview'||status?.state==='Snapshot Preview';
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
      track,exposure,gain,duration,count,interval,tolerance,searchRadius,lockAfter}));
  },[visible,camera,number,server,mode,target,method,preset,roi,cropOrigin,track,exposure,gain,duration,count,interval,tolerance,searchRadius,lockAfter]);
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
    setStatus(await api<Status>('/api/video/start/'+kind,post({...data,seconds:kind==='record'&&duration!==''?numeric(duration,'duration'):null,count:kind==='record'?numeric(count,'video count'):1,interval_seconds:kind==='record'&&+count>1?numeric(interval,'pause between videos'):0})));
  });
  function describe(result:PointResult){
    const parts=[result.centering_error_pixels===undefined?
      `GoTo confirmed · RA ${result.ra_hours.toFixed(4)} h · Dec ${result.dec_degrees.toFixed(4)}°`:
      `${result.estimated_center?'Estimated center from the limb':'Centering confirmed'} · ${result.centering_error_pixels.toFixed(1)} px from center · ${result.centering_method??'visual verification'}`];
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
        center,slew_first:slewFirst,method:slewFirst&&mode!=='Planetary'?'disk':data.method,
        tolerance:numeric(tolerance,'centering tolerance'),search_radius:numeric(searchRadius,'search radius'),
        lock:center&&lockAfter&&!useFeature,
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
        method:data.method,focal_length:data.focal_length,solar_permit:data.solar_permit,enabled}));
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
          {mode==='Lunar'?<option value="feature">Surface features</option>:<option value="prominence">Solar flares and prominences</option>}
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
        <fieldset className="video-sequence-settings"><legend>Video sequence</legend>
          <label>Number of videos<NumberInput min="1" max="1000" step="1" value={count} onChange={e=>setCount(e.target.value)}/></label>
          <label>Pause between videos (s)<NumberInput min="0" max="86400" step="any" value={interval} disabled={+count<=1} onChange={e=>setIntervalSeconds(e.target.value)}/></label>
          <label>Recording duration (s)<NumberInput min="1" max="3600" step="1" value={duration} placeholder="Until stopped" onChange={e=>setDuration(e.target.value)}/></label>
          <p className="muted">Each video is saved before the pause begins. The next video starts automatically when the pause ends.</p>
        </fieldset>
      </fieldset>
      <div className="video-exposure-control">
      <ExposureRuler value={Number(exposure)}
        disabled={!(allow||canOperate&&previewing&&(mode!=='Solar'||!!permit))}
        onChange={milliseconds=>{
          exposureUpdate.current=previewing;
          setError('');
          setExposure(String(milliseconds));
        }}/>
      {previewing&&status?.exposure_ms!=null&&<p className="muted">Preview exposure · {status.exposure_ms} ms</p>}
      </div>
      <div className="row video-record-actions"><button type="button" disabled={!allow||!camera?.streaming} onClick={()=>start('preview')}>Start video preview</button>
        <button type="button" disabled={!allow||!camera?.streaming} onClick={()=>start('record')}>Record SER</button>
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
          {box&&selectionTool==='crop'&&<span className="video-roi" style={{left:100*Math.min(box.start.x,box.end.x)+'%',top:100*Math.min(box.start.y,box.end.y)+'%',
            width:100*Math.abs(box.start.x-box.end.x)+'%',height:100*Math.abs(box.start.y-box.end.y)+'%'}}/>}</div></>}
      {feature&&<p>Selected feature at {feature.x.toFixed(0)}, {feature.y.toFixed(0)} sensor pixels.</p>}
      {status?.recording&&<p>Videos completed: {status.completed_videos??0} / {status.total_videos??1}</p>}
      {status?.state==='Waiting between videos'&&status.pause_until!=null&&<p role="status">Next video in {Math.max(0,Math.ceil(status.pause_until-Date.now()/1000))} seconds</p>}
      {status?.last_file&&<p><a href="/api/video/recording">Download latest SER</a> · {status.last_file}</p>}
    </section></div>
    <section className="panel video-centering"><h2>GoTo and visual centering</h2>
      <p role="status">{(busy&&status?.tracking)||pointing||'GoTo looks for the target in the camera. If the mount missed, it plate-solves the field (wide fields at night) or searches around the target, centers it on the disk or limb, and syncs the mount so the next GoTo lands close.'}</p>
      <fieldset disabled={!canOperate||busy||!ready||mode==='Solar'&&!permit}><div className="guide-settings">
        <label>Effective focal length (mm)<NumberInput min="1" step="any" value={focal} onChange={e=>setOverride(e.target.value)}/></label>
        <label>Centering tolerance (pixels)<NumberInput min="2" max="100" step="any" value={tolerance} onChange={e=>setTolerance(e.target.value)}/></label>
        <label>Search radius (°)<NumberInput min="0" max="15" step="any" value={searchRadius} onChange={e=>setSearchRadius(e.target.value)}/></label>
      </div>
      <label className="check"><input type="checkbox" checked={lockAfter} onChange={e=>setLockAfter(e.target.checked)}/>Lock tracking on the target after centering (mount guiding on the disk, limb or surface)</label>
      <div className="row">
        <button type="button" disabled={!camera?.streaming||!focal||(active&&status?.recording===true)} onClick={()=>point(true)}>GoTo and center</button>
        <button type="button" disabled={!camera?.streaming||!focal||!feature} onClick={()=>point(true,true,false)}>Center selected feature</button>
        <button type="button" disabled={!camera?.streaming||!focal||method==='feature'||mode==='Planetary'&&(active&&status?.recording===true)} onClick={()=>point(true,false,false)}>Center current field</button>
        <button type="button" className="secondary" onClick={syncMount}>Sync mount on target</button>
      </div><div className="row">
        <button type="button" disabled={!active||!focal||!!status?.lock?.active} onClick={()=>lockTarget(true)}>Lock on target</button>
        <button type="button" className="secondary" disabled={!status?.lock?.active} onClick={()=>lockTarget(false)}>Release lock</button>
      </div></fieldset>
      <button type="button" className="danger" disabled={!canOperate||!busy} onClick={()=>{void api('/api/acquisition/mount/abort',post({})).catch(e=>setError(e.message))}}>Abort slew</button>
    </section>
  </>;
}
