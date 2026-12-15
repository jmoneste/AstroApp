import {useEffect,useRef,useState,type PointerEvent} from 'react';
import {NumberInput} from './number-input';
import {cameraName,useRigDevices} from './rig-state';
import {mountRequest} from './mount-plan';
import type {Equipment} from './equipment-optics';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
export const videoModes=['Planetary','Lunar','Solar'] as const;
export const solarWarning='WARNING: Solar observation and imaging require a certified solar telescope or a properly secured, undamaged front-aperture solar filter. Looking at or imaging the Sun without proper filtration will cause permanent eye damage and destroy your camera sensor.';
type Mode=typeof videoModes[number];
const planets=['Mercury','Venus','Mars','Jupiter','Saturn','Uranus','Neptune'];
export const solarTargets=[...planets,'Moon','Sun'];
type Camera={name:string;width:number;height:number;pitch:number;streaming:boolean;gain:number|null;alignment:number[];full_depth:boolean};
type Status={state:string;error:string;tracking:string;frames:number;dropped:number;fps:number|null;version:number;last_file:string|null;
  mode:string|null;crop:[number,number,number,number]|null;position:[number,number]|null};
type Point={x:number;y:number};
const resolutions=[['1080p',1920,1080],['960p',1280,960],['720p',1280,720],['640p',640,480]] as const;
const post=(body:unknown):RequestInit=>({method:'POST',body:JSON.stringify(body)});

export function VideoCapture({api,server,canOperate,visible,equipment,requested}:{api:Api;server?:number;canOperate:boolean;visible:boolean;
  equipment:Equipment[];requested?:{target:string;sequence:number}}){
  const {rig,mount,ready,cameras}=useRigDevices(api,server,visible);
  const [mode,setMode]=useState<Mode>('Planetary');
  const [target,setTarget]=useState('Jupiter');
  const [method,setMethod]=useState('planet');
  const [permit,setPermit]=useState('');
  const [error,setError]=useState('');
  const [rate,setRate]=useState<string|null>(null);
  const [rateWarning,setRateWarning]=useState('');
  const [busy,setBusy]=useState(false);
  const [camera,setCamera]=useState<Camera>();
  const [selected,setSelected]=useState<number>();
  const [preset,setPreset]=useState('Native');
  const [roi,setROI]=useState({x:'0',y:'0',width:'',height:''});
  const [track,setTrack]=useState(false);
  const [exposure,setExposure]=useState('10');
  const [gain,setGain]=useState('');
  const [depth,setDepth]=useState(8);
  const [duration,setDuration]=useState('60');
  const [override,setOverride]=useState<string>();
  const [angle,setAngle]=useState('0');
  const [mirrored,setMirrored]=useState(false);
  const [tolerance,setTolerance]=useState('10');
  const [status,setStatus]=useState<Status>();
  const [feature,setFeature]=useState<Point>();
  const [selectionTool,setSelectionTool]=useState('crop');
  const [box,setBox]=useState<{start:Point;end:Point}>();
  const anchor=useRef<Point|undefined>(undefined);
  const handledRequest=useRef<number|undefined>(undefined);
  const reenterSolar=useRef(false);
  const dialog=useRef<HTMLDialogElement>(null);
  const active=['Starting','Preview','Recording'].includes(status?.state??'');
  const cameraOptions=cameras.filter(item=>!item.DSLR);
  const number=cameraOptions.some(item=>item.DeviceNumber===selected)?selected:cameraOptions[0]?.DeviceNumber;
  const optics=equipment.find(item=>item.id===rig.telescope);
  const focal=override??String(optics?.properties.focal_length_mm??'');
  const allow=canOperate&&!busy&&(!active)&&(mode!=='Solar'||!!permit);
  const rateMode=mode.toLowerCase();
  const normalTargets=mode==='Planetary'?planets:mode==='Lunar'?['Moon']:['Sun'];
  const closeSolar=()=>dialog.current?.close();

  useEffect(()=>{
    if(!visible){dialog.current?.close();reenterSolar.current=mode==='Solar';return}
    if(reenterSolar.current){
      reenterSolar.current=false;
      if(mode==='Solar'&&!active){
        setMode('Planetary');setTarget('Jupiter');setMethod('planet');setPermit('');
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
      if(live){setCamera(value);setGain(value.gain===null?'':String(value.gain));setPreset('Native');setTrack(false);setDepth(8);
        setROI({x:'0',y:'0',width:String(value.width),height:String(value.height)});setFeature(undefined)}
    }).catch(e=>{if(live)setError(e.message)});
    return()=>{live=false};
  },[visible,number,server,api]);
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

  function selectMode(next:Mode){
    if(next==='Solar'){dialog.current?.showModal();return}
    setPermit('');setTarget(next==='Lunar'?'Moon':'Jupiter');setMode(next);setMethod(next==='Lunar'?'disk':'planet');setFeature(undefined);
  }
  async function action(fn:()=>Promise<void>){
    setError('');setBusy(true);
    try{await fn()}catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  function dimensions(name:string,width:number,height:number){
    if(!camera)return;
    const [ax,ay,aw,ah]=camera.alignment;
    const w=name==='Native'?camera.width:Math.floor(width/aw)*aw;
    const h=name==='Native'?camera.height:Math.floor(height/ah)*ah;
    setROI({x:String(Math.floor((camera.width-w)/2/ax)*ax),y:String(Math.floor((camera.height-h)/2/ay)*ay),width:String(w),height:String(h)});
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
    return {server,camera:number,mode:rateMode,target:target.toLowerCase(),method,solar_permit:permit||null,
      exposure_ms:numeric(exposure,'video exposure'),gain:gain===''?null:numeric(gain,'gain'),bit_depth:depth,
      mount:site,focal_length:focal===''?null:numeric(focal,'effective focal length'),
      roi:preset==='Native'?null:Object.fromEntries(Object.entries(roi).map(([key,value])=>[key,numeric(value,key)])),
      track_roi:track&&preset==='Custom', feature_x:feature?.x??null, feature_y:feature?.y??null};
  }
  const start=(kind:'preview'|'record')=>void action(async()=>{
    const data=config();
    setStatus(await api<Status>('/api/video/start/'+kind,post({...data,seconds:kind==='record'&&duration!==''?numeric(duration,'duration'):null})));
  });
  function point(center:boolean, useFeature=false){
    void action(async()=>{
      const data=config();
      if(!data.mount)throw new Error('Set the observing location in Profile management.');
      if(!confirm(`Move the mount toward ${target}${center?' and make visual centering corrections':''}?`))return;
      await api('/api/video/point',post({...data,center,tolerance:numeric(tolerance,'centering tolerance'),
        angle:numeric(angle,'camera position angle'),mirrored,feature_x:useFeature?feature?.x:null,feature_y:useFeature?feature?.y:null}));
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
      if(width>=aw&&height>=ah){setPreset('Custom');setROI({x:String(sx),y:String(sy),width:String(width),height:String(height)})}
    }
    setBox(undefined);
  }

  return <>
    <dialog ref={dialog} onCancel={closeSolar} className="video-dialog" aria-labelledby="solar-safety-heading">
      <h2 id="solar-safety-heading">Solar safety</h2><p>{solarWarning}</p>
      <div className="row"><button type="button" className="secondary" onClick={closeSolar}>Cancel</button>
        <button type="button" disabled={!canOperate||busy||active} onClick={()=>void action(async()=>{
          const data=await api<{permit:string}>('/api/video/solar/acknowledge',post({}));
          setPermit(data.permit);setMode('Solar');setTarget('Sun');setMethod('disk');setFeature(undefined);closeSolar();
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
          else setPreset('Custom');
        }}>
          <option value="Native">Native (Full Sensor){camera?` · ${camera.width} × ${camera.height}`:''}</option>
          {choices.map(([name,w,h])=><option key={name} disabled={!camera||w>camera.width||h>camera.height}>{name}</option>)}
          <option>Custom</option></select></label>
        {preset==='Custom'&&<><div className="guide-settings">{(['x','y','width','height'] as const).map((key,index)=>
          <label key={key}>{key.toUpperCase()} (px)<NumberInput min={index<2?0:camera?.alignment[index]??2} step={camera?.alignment[index]??2}
            value={roi[key]} onChange={event=>setROI({...roi,[key]:event.target.value})}/></label>)}</div>
          <label className="check"><input type="checkbox" checked={track} onChange={event=>setTrack(event.target.checked)}/>Center &amp; Track within ROI</label></>}
        <div className="guide-settings">
          <label>Exposure (ms)<NumberInput min=".001" max="1000" step="any" value={exposure} onChange={e=>setExposure(e.target.value)}/></label>
          <label>Gain<NumberInput min="0" step="1" placeholder="Current driver gain" value={gain} onChange={e=>setGain(e.target.value)}/></label>
          <label>Stream depth<select value={depth} onChange={e=>setDepth(+e.target.value)}><option value="8">8-bit</option>
            <option value="16" disabled={!camera?.full_depth}>16-bit</option></select></label>
          <label>Recording duration (s)<NumberInput min="1" max="3600" step="1" value={duration} placeholder="Until stopped" onChange={e=>setDuration(e.target.value)}/></label>
        </div>
      </fieldset>
      <div className="row"><button type="button" disabled={!allow||!camera?.streaming} onClick={()=>start('preview')}>Start video preview</button>
        <button type="button" disabled={!allow||!camera?.streaming} onClick={()=>start('record')}>Record SER</button>
        <button type="button" className="danger" disabled={!canOperate||!active} onClick={()=>void action(async()=>{await api('/api/video/stop',post({}))})}>Stop video</button></div>
    </section>
    <section className="panel"><h2>Live video</h2>
      <p role="status">{status?.state??'Idle'} · {status?.fps?.toFixed(1)??'—'} FPS · {status?.frames??0} frames · {status?.dropped??0} skipped</p>
      {status?.tracking&&<p>{status.tracking}</p>}
      {status?.crop&&<><label>Preview selection<select value={selectionTool} onChange={e=>setSelectionTool(e.target.value)}>
        <option value="crop">Draw custom ROI for next start</option><option value="feature">Select tracking feature</option></select></label>
        <div className="video-preview"><img src={'/api/video/preview?v='+status.version} alt="Latest camera stream frame"
          draggable={false} onContextMenu={e=>e.preventDefault()} onPointerDown={e=>{e.currentTarget.setPointerCapture(e.pointerId);anchor.current=pointer(e);setBox({start:anchor.current,end:anchor.current})}}
          onPointerMove={e=>{if(anchor.current)setBox({start:anchor.current,end:pointer(e)})}} onPointerUp={endDrag}
          onPointerCancel={()=>{anchor.current=undefined;setBox(undefined)}}/>
          {box&&selectionTool==='crop'&&<span className="video-roi" style={{left:100*Math.min(box.start.x,box.end.x)+'%',top:100*Math.min(box.start.y,box.end.y)+'%',
            width:100*Math.abs(box.start.x-box.end.x)+'%',height:100*Math.abs(box.start.y-box.end.y)+'%'}}/>}</div></>}
      {feature&&<p>Selected feature at {feature.x.toFixed(0)}, {feature.y.toFixed(0)} sensor pixels.</p>}
      {status?.last_file&&<p><a href="/api/video/recording">Download latest SER</a> · {status.last_file}</p>}
    </section></div>
    <section className="panel"><h2>GoTo and visual centering</h2>
      <fieldset disabled={!allow||!ready}><div className="guide-settings">
        <label>Effective focal length (mm)<NumberInput min="1" step="any" value={focal} onChange={e=>setOverride(e.target.value)}/></label>
        <label>Camera top edge direction (° east of north)<NumberInput min="-360" max="360" step="any" value={angle} onChange={e=>setAngle(e.target.value)}/></label>
        <label>Centering tolerance (pixels)<NumberInput min="2" max="100" step="any" value={tolerance} onChange={e=>setTolerance(e.target.value)}/></label>
        <label className="check"><input type="checkbox" checked={mirrored} onChange={e=>setMirrored(e.target.checked)}/>Image east is left at 0°</label>
      </div><div className="row">
        <button type="button" onClick={()=>point(false)}>GoTo {target}</button>
        <button type="button" disabled={!camera?.streaming||!focal||method==='feature'} onClick={()=>point(true)}>GoTo and center</button>
        <button type="button" disabled={!camera?.streaming||!focal||!feature} onClick={()=>point(true,true)}>Center selected feature</button>
      </div></fieldset>
      <button type="button" className="danger" disabled={!canOperate||!busy} onClick={()=>{void api('/api/acquisition/mount/abort',post({})).catch(e=>setError(e.message))}}>Abort slew</button>
    </section>
  </>;
}
