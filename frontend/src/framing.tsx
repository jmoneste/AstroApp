import {writePreference} from './profile-preferences';
import {NumberInput} from './number-input';
import {Projects,object,range} from './projects';
import type {FramingTarget} from './astronomy';
import {useRigDevices} from './rig-state';
import {FramingPointing} from './framing-pointing';
import {SurveySourceSelect,surveyURL,surveyError,useSurveySource} from './survey';
import {useCameraAngle} from './camera-angle';
import {useEffect,useState} from 'react';
import {AccessorySelect,EquipmentSelect,cameraCategories,profileCamera,type Equipment} from './equipment-optics';

type Api=<T>(path:string, init?:RequestInit)=>Promise<T>;
export type FramingSelection={target:string;ra:number;dec:number;panels:Panel[];rotation:number;focalLength?:number;fromFraming?:boolean};
export type Panel={row:number;column:number;ra:number;dec:number;plane_corners:[number,number][]};
type CatalogObject={name:string;aliases:string;ra:number;dec:number};
type Values=Record<string,string>;
const defaultFields:Values={ra:'',dec:'',fov_x:'2',fov_y:'1.5',rotation:'0',rows:'2',columns:'2',overlap:'18'};
const radians=Math.PI/180;
const draftKey='astroapp.framing.settings';
type Draft={values:Values;catalog:CatalogObject[];target:string;importedTarget:FramingTarget|null;query:string;
  mosaic:boolean;serpentine:boolean;cameraChoice:number|null;focal:number|null;multiplier:number};
function readDraft():Partial<Draft>{
  try{return JSON.parse(localStorage.getItem(draftKey)??'{}')??{}}catch{return {}}
}

function offsetSky(ra:number,dec:number,x:number,y:number) {
  const a=ra*radians,d=dec*radians;
  const east=x*radians,north=y*radians;
  const delta=Math.atan2(east,Math.cos(d)-north*Math.sin(d));
  return {ra:((a+delta)/radians+360)%360,
    dec:Math.atan2(Math.sin(d)+north*Math.cos(d),Math.hypot(east,Math.cos(d)-north*Math.sin(d)))/radians};
}

export function Framing({api,items,onPlan,onDraft,onClear,servers,canOperate,visible,incoming}:{incoming?:FramingTarget|null;api:Api;items:Equipment[];servers:{id:number;name:string}[];canOperate:boolean;visible:boolean;onPlan:(selection:FramingSelection)=>void;onDraft:(selection:FramingSelection|null)=>void;onClear:()=>void}) {
  const [saved]=useState(readDraft);
  const {rig,cameras,devices}=useRigDevices(api,servers[0]?.id,visible);
  const connectedCamera=cameras.find(item=>String(item.DeviceNumber)===rig.slots.main)??cameras[0]
    ??devices.find(item=>item.Connected&&item.DeviceType==='camera'&&String(item.DeviceNumber)!==rig.slots.guide);
  const defaultCamera=profileCamera(items,connectedCamera?.DeviceName??rig.deviceSettings?.[rig.slots.main]?.device_name);
  const [cameraChoice,setCameraChoice]=useState<number|null>(saved.cameraChoice??null);
  const chosenCamera=items.find(item=>item.id===cameraChoice)??defaultCamera;
  const [reset,setReset]=useState(0);
  const [values,setValues]=useState<Values>(()=>({...defaultFields,...saved.values}));
  const [catalog,setCatalog]=useState<CatalogObject[]>(saved.catalog??[]);
  const [target,setTarget]=useState(saved.target??'');
  const [importedTarget,setImportedTarget]=useState<FramingTarget|null>(saved.importedTarget??null);
  const [query,setQuery]=useState(saved.query??'');
  const [mosaic,setMosaic]=useState(saved.mosaic??false);
  const [serpentine,setSerpentine]=useState(saved.serpentine??true);
  const [source,setSource]=useSurveySource();
  const [layout,setLayout]=useState<{panels:Panel[]; ra:number;dec:number}|null>(null);
  const [error,setError]=useState('');
  const [reframe,setReframe]=useState(false);
  const [drag,setDrag]=useState<{x:number;y:number}|null>(null);
  const [multiplier,setMultiplier]=useState(rig.opticalMultiplier??saved.multiplier??1);
  useEffect(()=>setMultiplier(rig.opticalMultiplier??1),[rig.opticalMultiplier]);
  const [focal,setFocal]=useState<number|null>(saved.focal??null);
  const [sensor,setSensor]=useState<{sensor_width_mm:number;sensor_height_mm:number}|null>(null);
  useEffect(()=>{
    try{writePreference(draftKey,JSON.stringify({values,catalog,target,importedTarget,query,mosaic,serpentine,cameraChoice,focal,multiplier}))}catch{}
  },[values,catalog,target,importedTarget,query,mosaic,serpentine,cameraChoice,focal,multiplier]);
  const sensorWidth=Number(chosenCamera?.properties.sensor_width_mm);
  const sensorHeight=Number(chosenCamera?.properties.sensor_height_mm);
  useEffect(()=>{
    if(sensorWidth>0&&sensorHeight>0)setSensor({sensor_width_mm:sensorWidth,sensor_height_mm:sensorHeight});
    else setSensor(null);
  },[chosenCamera?.id,sensorWidth,sensorHeight]);
  useEffect(()=>{
    if(cameraChoice!==null||sensorWidth>0&&sensorHeight>0||!connectedCamera||!servers[0]?.id||!visible)return;
    const request=new AbortController();
    void api<{readings:Record<string,{value?:number}>}>(`/api/servers/${servers[0].id}/devices/camera/${connectedCamera.DeviceNumber}`,{signal:request.signal})
      .then(({readings:r})=>{
        if(request.signal.aborted)return;
        const sensor_width_mm=Number(r.camerasizex?.value)*Number(r.pixelsizex?.value)/1000;
        const sensor_height_mm=Number(r.camerasizey?.value)*Number(r.pixelsizey?.value)/1000;
        if(sensor_width_mm>0&&sensor_height_mm>0)setSensor({sensor_width_mm,sensor_height_mm});
      }).catch(()=>{});
    return ()=>request.abort();
  },[api,cameraChoice,sensorWidth,sensorHeight,connectedCamera?.DeviceNumber,servers[0]?.id,visible]);
  const patch=(change:Values)=>setValues(current=>({...current,...change}));
  useEffect(()=>{
    if(!incoming)return;
    if(incoming.fov){setSensor(null);setFocal(null);setMosaic(false);}
    setValues(current=>({...current,ra:String(incoming.ra),dec:String(incoming.dec),
      ...(incoming.rotation===undefined?{}:{rotation:String(incoming.rotation)}),
      ...(incoming.fov?{fov_x:String(incoming.fov[0]),fov_y:String(incoming.fov[1])}:{})}));
    setImportedTarget(incoming);setTarget(incoming.common_name||incoming.name);setQuery(incoming.name);setCatalog([]);setError('');
  },[incoming]);
  useEffect(()=>{
    if(!sensor||!focal)return;
    const abort=new AbortController();
    void api<{width_deg:number;height_deg:number}>('/api/calculations/fov',{method:'POST',signal:abort.signal,body:JSON.stringify({...sensor,focal_mm:focal*multiplier})})
      .then(result=>{if(!abort.signal.aborted)setValues(current=>({...current,fov_x:result.width_deg.toFixed(5),fov_y:result.height_deg.toFixed(5)}))})
      .catch(e=>{if(!abort.signal.aborted)setError(e.message)});
    return ()=>abort.abort();
  },[api,sensor,focal,multiplier]);
  useEffect(()=>{
    if(values.ra===''||values.dec===''||values.fov_x===''||values.fov_y===''||values.rotation===''||
      (mosaic&&(!values.rows||!values.columns||!values.overlap))) {setLayout(null);return}
    const abort=new AbortController();
    const body={ra:+values.ra,dec:+values.dec,fov_x:+values.fov_x,fov_y:+values.fov_y,rotation:+values.rotation,
      rows:mosaic?+values.rows:1,columns:mosaic?+values.columns:1,overlap:mosaic?+values.overlap/100:0,serpentine};
    setLayout(null);
    const timer=setTimeout(()=>{
      void api<Panel[]>('/api/astronomy/mosaic',{method:'POST',body:JSON.stringify(body),signal:abort.signal}).then(panels=>{
        if(!abort.signal.aborted){setLayout({panels,ra:body.ra,dec:body.dec});setError('')}
      }).catch(e=>{if(!abort.signal.aborted)setError(e.message)});
    },250);
    return ()=>{clearTimeout(timer);abort.abort()};
  },[values,mosaic,serpentine,api]);
  useEffect(()=>{
    onDraft(layout?{target:target||query||'Custom framing',ra:layout.ra,dec:layout.dec,panels:layout.panels,
      rotation:((+values.rotation%360)+360)%360,focalLength:focal?focal*multiplier:undefined}:null);
  },[layout,target,query,values.rotation,focal,multiplier,onDraft]);
  function clear(){
    setValues({...defaultFields});setCatalog([]);setTarget('');setImportedTarget(null);setQuery('');setLayout(null);
    setMosaic(false);setSerpentine(true);setDrag(null);setMultiplier(rig.opticalMultiplier??1);setFocal(null);setCameraChoice(null);setSensor(sensorWidth>0&&sensorHeight>0?{sensor_width_mm:sensorWidth,sensor_height_mm:sensorHeight}:null);
    setReframe(false);setDrag(null);setError('');setFailedImage('');setReset(value=>value+1);onClear();
  }
  function loadProject(data:unknown,kind:string){
    const project=object(data), input=object(project.values);
    const coordinate=(key:string,min:number,max:number)=>String(range(Number(input[key]),min,max));
    const next={ra:coordinate('ra',0,359.99999999),dec:coordinate('dec',-90,90),rotation:coordinate('rotation',-360,360),
      fov_x:coordinate('fov_x',.001,120),fov_y:coordinate('fov_y',.001,120),
      rows:coordinate('rows',1,15),columns:coordinate('columns',1,15),overlap:coordinate('overlap',0,90)};
    const name=typeof project.target==='string'?project.target.slice(0,100):'Custom framing';
    setFocal(null);setSensor(null);setImportedTarget(null);setValues(next);setTarget(name);setQuery(name);
    setMosaic(kind==='mosaic');setSerpentine(project.serpentine!==false);
  }
  const extent=layout?Math.max(...layout.panels.flatMap(panel=>panel.plane_corners.flatMap(([x,y])=>[Math.abs(x),Math.abs(y)]))):1;
  const half=Math.max(.03,extent*1.18);
  const fov=2*Math.atan(half*radians)/radians;
  const angle=useCameraAngle({api,servers,canOperate,visible,target:layout?{name:target||query||'Custom framing',
    ra:layout.ra,dec:layout.dec,rotation:((+values.rotation%360)+360)%360,half}:null});
  const imageUrl=layout?surveyURL(layout.ra,layout.dec,+fov.toFixed(6),source):'';
  const [failedImage,setFailedImage]=useState('');
  const imageFailed=failedImage===imageUrl&&!!imageUrl;
  const toPoints=(panel:Panel)=>panel.plane_corners.map(([x,y])=>`${384-384*x/half},${384-384*y/half}`).join(' ');
  const fields=[['ra','Center RA (ICRS degrees)'],['dec','Center declination (degrees)'],['fov_x','Horizontal field (°)'],
    ['fov_y','Vertical field (°)'],['rotation','Camera angle (° east of north)'],...(mosaic?[['rows','Rows'],['columns','Columns'],['overlap','Panel overlap (%)']]:[])];
  return <div className="two"><section className="panel"><h2>Framing settings</h2><button type="button" className="secondary" onClick={clear}>Clear all</button>
    <form onSubmit={e=>{e.preventDefault();void api<CatalogObject[]>('/api/catalog/objects?q='+encodeURIComponent(query))
      .then(results=>{setCatalog(results);setError(results.length?'':'No catalog matches')}).catch(e=>setError(e.message))}}>
      {importedTarget&&<p className="muted">{[importedTarget.common_name,importedTarget.name,importedTarget.constellation,
        importedTarget.major_arcmin!=null?importedTarget.major_arcmin+'′'+(importedTarget.minor_arcmin!=null?' × '+importedTarget.minor_arcmin+'′':''):null].filter(Boolean).join(' · ')}</p>}
      <label>Search for a target<input placeholder="M 42, NGC 7000, IC 342, or Caldwell 92" required value={query} onChange={e=>setQuery(e.target.value)}/></label>
      <button className="secondary">Search</button>
      {catalog.map(item=><button type="button" className="secondary" key={item.name} title={item.aliases} onClick={()=>{
        patch({ra:String(item.ra),dec:String(item.dec)});setImportedTarget(item);setTarget(item.name);setQuery(item.name);setCatalog([]);
      }}>{item.name} {item.aliases.split(' ')[0]}</button>)}
    </form>
    <EquipmentSelect profileId={rig.telescope} key={'optics'+reset} label="Telescope or lens" items={items} categories={['Telescope','Camera lens']} select={item=>{
      const value=Number(item.properties.focal_length_mm);
      setFocal(value>0?value:null);
      if(!(value>0))setError('This equipment needs a focal length in the database.');
    }}/>
    <label>Camera<select aria-label="Framing camera" value={chosenCamera?.id??''} onChange={e=>setCameraChoice(e.target.value?Number(e.target.value):null)}>
      <option value="">{connectedCamera?'Connected · '+connectedCamera.DeviceName:'Choose a camera'}</option>
      {items.filter(item=>cameraCategories.includes(item.category)).map(item=><option key={item.id} value={item.id}>{item.manufacturer} {item.model}</option>)}
    </select></label>
    <AccessorySelect key={'accessory'+reset} label="Reducer or Barlow" items={items} factor={multiplier} onChange={setMultiplier}/>
    <div className="form-fields">
      <label className="check"><input type="checkbox" checked={mosaic} onChange={e=>setMosaic(e.target.checked)}/>Mosaic</label>
      {fields.map(([key,label])=><label key={key}>{label}<NumberInput step={['rows','columns'].includes(key)?1:'any'}
         value={values[key]} onChange={e=>patch({[key]:e.target.value})}/></label>)}
      {mosaic&&<label>Panel order<select value={serpentine?'snake':'row'} onChange={e=>setSerpentine(e.target.value==='snake')}>
        <option value="snake">Serpentine</option><option value="row">Row by row</option></select></label>}
      <SurveySourceSelect source={source} change={setSource}/>
    </div>
    {error&&<p className="error-box" role="alert">{error}</p>}
  </section><div>
    <section className="panel"><h2>{mosaic?'Mosaic footprint':'Camera framing'}</h2>
    {layout?<><label className="check"><input type="checkbox" checked={reframe} onChange={e=>{setReframe(e.target.checked);setDrag(null)}}/>Reframe</label><div className={"sky-framing"+(reframe?" reframe-enabled":"")}>
      {!imageFailed&&fov<=120&&<img key={imageUrl} src={imageUrl} onError={()=>setFailedImage(imageUrl)} alt="Survey image of the selected field"/>}
      <svg viewBox="0 0 768 768" aria-label={mosaic?'Overlapping mosaic panel outlines':'Camera field outline'}
        onPointerDown={e=>{if(!reframe)return;e.currentTarget.setPointerCapture(e.pointerId);setDrag({x:e.clientX,y:e.clientY})}}
        onPointerUp={e=>{
          if(!reframe||!drag)return;
          const bounds=e.currentTarget.getBoundingClientRect();
          const shiftX=(e.clientX-drag.x)*2*half/bounds.width,shiftY=(e.clientY-drag.y)*2*half/bounds.height;
          if(Math.hypot(e.clientX-drag.x,e.clientY-drag.y)>3){
            const next=offsetSky(layout.ra,layout.dec,shiftX,shiftY);
            patch({ra:next.ra.toFixed(6),dec:next.dec.toFixed(6)});
          }
          setDrag(null);
        }} onPointerCancel={()=>setDrag(null)}>
        {layout.panels.map((panel,index)=>{
          const center=panel.plane_corners.reduce(([x,y],[dx,dy])=>[x+dx/4,y+dy/4],[0,0]);
          return <g key={`${panel.row}-${panel.column}`}>
            <polygon points={toPoints(panel)} fill="#76eac8" fillOpacity=".08" stroke="#88ffe0" strokeWidth="3" strokeDasharray={mosaic?'4 7':undefined}/>
            {mosaic&&<text x={384-384*center[0]/half} y={384-384*center[1]/half} textAnchor="middle" fill="white" fontSize="20">{index+1}</text>}
          </g>;
        })}
        {angle.overlay}
      </svg>
    </div>{angle.controls}{angle.details}<p className="muted">Drag to shift the framing center. North is up and east is left. {mosaic?`Adjacent panels overlap by ${values.overlap}% along each panel axis.`:''}</p>
    {fov>120?<p className="muted">Footprint exceeds the survey cutout limit.</p>:imageFailed&&<p className="muted">{surveyError(source)}</p>}</>:<p>Choose a target or enter ICRS coordinates to see the frame.</p>}
    </section>
    <section className="panel"><Projects key={mosaic?'mosaic':'framing'} kind={mosaic?'mosaic':'framing'}
      accept={['framing','mosaic']} data={layout?{values,target:target||query,serpentine}:null}
      defaultName={target||query} load={loadProject}/></section>
    <FramingPointing api={api} servers={servers} visible={visible} reset={reset} canOperate={canOperate} focalLength={focal?focal*multiplier:undefined}
      target={layout?{ra:layout.ra,dec:layout.dec,name:target||query||'Custom framing'}:null}/>
    {layout&&<section className="panel"><h2>Coordinates</h2>
      {layout.panels.map((panel,index)=><div className="result" key={`${panel.row}-${panel.column}`}>
        <span>{mosaic?`Panel ${index+1} · row ${panel.row}, column ${panel.column}`:'Frame center'}</span>
        <b>{panel.ra.toFixed(5)}°, {panel.dec.toFixed(5)}°</b></div>)}
      <div className="row"><button className="secondary" onClick={()=>{
        const link=document.createElement('a');link.href=URL.createObjectURL(new Blob([JSON.stringify(layout.panels,null,2)],{type:'application/json'}));
        link.download=mosaic?'mosaic-panels.json':'framing-coordinates.json';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
      }}>Export coordinates</button><button onClick={()=>onPlan({target:target||query||'Custom framing',ra:layout.ra,dec:layout.dec,panels:layout.panels,rotation:((+values.rotation%360)+360)%360,focalLength:focal?focal*multiplier:undefined})}>Send to Session planner</button></div>
    </section>}
  </div></div>;
}
