import {readPreference,writePreference} from './profile-preferences';
import {NumberInput} from './number-input';
import {SurveySourceSelect,surveyURL,surveyError,useSurveySource} from './survey';
import {VisibleTargetCard,type CatalogObject,type VisibilityList} from './visible-target-card';
import {AccessorySelect,cameraCategories,profileCamera,type Equipment} from './equipment-optics';
import {profileFields,profileSite} from './profiles';
import {useEffect,useState} from 'react';
import {LocationFields} from './location';
import {siteAngle} from './coordinates';
import {loadRig} from './rig';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Point={utc:string;altitude:number;astronomical_darkness:boolean};
type SolvedObject={id:string;name:string|null;ra:number;dec:number};
type Exposure = {job_id: string; sequence: number; metadata: Record<string, string>};

const schemas = {
  'Sky Atlas and GoTo': [['ra','RA (ICRS degrees)','0'],['dec','Declination (degrees)','0'],
    ['min_altitude','Minimum altitude (degrees)','25']],
  'Plate Solving': [['timeout','Timeout (seconds)','120'],['downsample','Downsample factor','2'],
    ['scale','Approximate scale (arcsec/pixel, optional)','']]
} as const;

export type AstronomyView = keyof typeof schemas;
export type FramingTarget={ra:number;dec:number;name:string;rotation?:number;fov?:[number,number];common_name?:string|null; object_type?:string;constellation?:string|null;major_arcmin?:number|null;minor_arcmin?:number|null};
export function Astronomy({view, api, equipment=[],onFraming}: {view: AstronomyView; api: Api; equipment?:Equipment[];onFraming?:(target:FramingTarget)=>void}) {
  const favoritesKey='astroapp.favorite-objects';
  const [favorites,setFavorites]=useState<FramingTarget[]>(()=>{
    try {return JSON.parse(localStorage.getItem(favoritesKey)??'[]')}catch{return []}
  });
  const favoriteKey=(target:FramingTarget)=>[target.name,target.ra,target.dec].join('/');
  function toggleFavorite(target:FramingTarget){
    const key=favoriteKey(target);
    const next=favorites.some(item=>favoriteKey(item)===key)?favorites.filter(item=>favoriteKey(item)!==key):[...favorites,target];
    writePreference(favoritesKey,JSON.stringify(next));setFavorites(next);
  }
  const fields = schemas[view];
  const [values, setValues] = useState<Record<string,string>>(() => Object.fromEntries(fields.map(([key,,value]) => [key,key==='min_altitude'?String(profileSite()?.minimum_altitude??value):value])));
  const [start, setStart] = useState('');
  const [query, setQuery] = useState('');
  const [objects, setObjects] = useState<CatalogObject[]>([]);
  const [source,setSource]=useSurveySource();
  const [calculatedTarget,setCalculatedTarget]=useState<FramingTarget|null>(null);
  const [catalogTarget,setCatalogTarget]=useState<FramingTarget|null>(null);
  const [imageCenter,setImageCenter]=useState<{ra:number;dec:number}|null>(null);
  const [failedImage,setFailedImage]=useState('');
  const imageUrl=imageCenter?surveyURL(imageCenter.ra,imageCenter.dec,2,source):'';
  const [site,setSite]=useState(profileFields);
  const [exposures, setExposures] = useState<Exposure[]>([]);
  const [exposure, setExposure] = useState('');
  const [file,setFile]=useState<File|null>(null);
  const [annotation,setAnnotation]=useState('');
  const [solvedObjects,setSolvedObjects]=useState<SolvedObject[]>([]);
  useEffect(()=>()=>{if(annotation.startsWith('blob:'))URL.revokeObjectURL(annotation)},[annotation]);
  const [result, setResult] = useState<unknown>(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [coverage,setCoverage]=useState<{name:string;objects:number;north:number;south:number}[]>([]);
  useEffect(()=>{
    if(view==='Sky Atlas and GoTo')void api<typeof coverage>('/api/catalog/coverage').then(setCoverage).catch(()=>{});
  },[api,view]);
  const [visible,setVisible]=useState<VisibilityList|null>(null);
  const [avoidMoon,setAvoidMoon]=useState(()=>localStorage.getItem('astroapp.fullMoonAvoidance')==='true');
  const [moonSeparation,setMoonSeparation]=useState(()=>localStorage.getItem('astroapp.moonSeparation')||'60');
  useEffect(()=>{writePreference('astroapp.fullMoonAvoidance',String(avoidMoon));writePreference('astroapp.moonSeparation',moonSeparation)},[avoidMoon,moonSeparation]);
  const [visibilitySettings]=useState(()=>readPreference('astroapp.visibility.settings',{targetFilter:'',objectType:'all',minSize:'',maxSize:'',order:'popularity',filterField:false,minimumHours:'0'}));
  const [minimumHours,setMinimumHours]=useState(visibilitySettings.minimumHours??'0');
  const [targetFilter,setTargetFilter]=useState(visibilitySettings.targetFilter);
  const [resultPage,setResultPage]=useState(0);
  const [objectType,setObjectType]=useState(visibilitySettings.objectType);
  const [minSize,setMinSize]=useState(visibilitySettings.minSize);
  const [maxSize,setMaxSize]=useState(visibilitySettings.maxSize);
  const [order,setOrder]=useState(visibilitySettings.order);
  const [filterField,setFilterField]=useState(visibilitySettings.filterField);
  useEffect(()=>{if(view==='Sky Atlas and GoTo')writePreference('astroapp.visibility.settings',JSON.stringify({targetFilter,objectType,minSize,maxSize,order,filterField,minimumHours}))},[view,targetFilter,objectType,minSize,maxSize,order,filterField,minimumHours]);
  const [opticsId,setOpticsId]=useState(()=>String(loadRig().telescope??''));
  const [fieldFill,setFieldFill]=useState(()=>localStorage.getItem('astroapp.target-field-fill')||'50');
  useEffect(()=>{if(+fieldFill>=1&&+fieldFill<=100)writePreference('astroapp.target-field-fill',fieldFill)},[fieldFill]);
  const initialCamera=profileCamera(equipment,loadRig().deviceSettings?.[loadRig().slots.main]?.device_name);
  const [cameraId,setCameraId]=useState(()=>String(initialCamera?.id??''));
  useEffect(()=>{if(initialCamera)setCameraId(String(initialCamera.id))},[initialCamera]);
  const [multiplier,setMultiplier]=useState(loadRig().opticalMultiplier??1);
  useEffect(()=>{
    const update=()=>{const rig=loadRig();setOpticsId(String(rig.telescope??''));setMultiplier(rig.opticalMultiplier??1)};
    window.addEventListener('astro-rig',update);
    return()=>window.removeEventListener('astro-rig',update);
  },[]);
  const [visibleRequest,setVisibleRequest]=useState<Record<string,unknown>|null>(null);
  const [now,setNow]=useState(Date.now);
  const pageSize=20;
  useEffect(()=>{
    if(!visible)return;
    setNow(Date.now());
    const timer=window.setInterval(()=>setNow(Date.now()),30_000);
    return ()=>window.clearInterval(timer);
  },[visible]);
  const focal=Number(equipment.find(item=>String(item.id)===opticsId)?.properties.focal_length_mm)*multiplier;
  const sensor=equipment.find(item=>String(item.id)===cameraId)?.properties;
  const sensorWidth=Number(sensor?.sensor_width_mm),sensorHeight=Number(sensor?.sensor_height_mm);
  const field=focal>0&&sensorWidth>0&&sensorHeight>0?{
    width_deg:360/Math.PI*Math.atan(sensorWidth/(2*focal)),
    height_deg:360/Math.PI*Math.atan(sensorHeight/(2*focal)),
  }:null;
  async function listVisible(page:number,reuse=false) {
    setError('');
    setPending(true);
    try {
      const selectedTime=start?new Date(start):new Date();
      const windowStart=new Date(selectedTime);
      windowStart.setHours(12,0,0,0);
      if(windowStart>selectedTime)windowStart.setDate(windowStart.getDate()-1);
      if(!reuse&&filterField&&!field)throw new Error('Choose a camera and telescope with sensor dimensions and focal length.');
      const valuesToSend=reuse&&visibleRequest?visibleRequest:{
        latitude:siteAngle(site.latitude,true),longitude:siteAngle(site.longitude,false),
        elevation:Number(site.elevation),name:targetFilter.trim(),min_altitude:Number(values.min_altitude),
        start:windowStart.toISOString(),at:selectedTime.toISOString(),minimum_hours:Number(minimumHours),avoid_full_moon:avoidMoon,
        moon_separation:Number(moonSeparation),object_type:objectType,order,
        min_size_arcmin:minSize===''?null:+minSize,max_size_arcmin:maxSize===''?null:+maxSize,
        field:filterField?field:null,minimum_field_fill:+fieldFill,limit:pageSize,
      };
      const data=await api<VisibilityList>('/api/astronomy/visible-targets',{
        method:'POST',body:JSON.stringify({...valuesToSend,offset:page*pageSize}),
      });
      setVisible(data);setVisibleRequest(valuesToSend);setResultPage(page);
    } catch(e) {setError(e instanceof Error?e.message:String(e))}
    finally {setPending(false)}
  }
  useEffect(() => {
    if (view !== 'Plate Solving') return;
    const refresh=()=>void api<Exposure[]>('/api/images').then(setExposures).catch(e=>setError(e.message));
    refresh();
    const timer=setInterval(refresh,5000);
    return ()=>clearInterval(timer);
  }, [view, api]);
  const solved=result as {ra_icrs_deg?:number;dec_icrs_deg?:number;positive_y_angle_at_center_deg_east_of_north?:number;fov_deg?:[number,number]}|null;
  const path = view==='Sky Atlas and GoTo'?'/api/astronomy/visibility':'/api/astronomy/solve';
  async function submit() {
    setError('');
    setPending(true);
    try {
      const body: Record<string, number|string|boolean> = Object.fromEntries(Object.entries(values)
        .filter(([,v]) => v !== '').map(([k,v]) => [k, Number(v)]));
      if (view === 'Sky Atlas and GoTo') {
        body.start=start?new Date(start).toISOString():new Date().toISOString();
        body.latitude=siteAngle(site.latitude,true);
        body.longitude=siteAngle(site.longitude,false);
        body.elevation=Number(site.elevation);
      }
      if (view === 'Plate Solving') {
        setAnnotation('');setSolvedObjects([]);setResult(null);
        if(file){
          if(file.size>128*1024**2)throw new Error('The image upload limit is 128 MiB.');
          const params=new URLSearchParams(Object.entries(body).map(([key,value])=>[key,String(value)]));
          const response=await fetch('/api/astronomy/solve-upload?'+params,{method:'POST',body:file,
            headers:{'Content-Type':'application/octet-stream'},credentials:'same-origin'});
          if(!response.ok){
            const problem=await response.json().catch(()=>null);
            throw new Error(problem?.detail||`Upload failed (HTTP ${response.status}).`);
          }
          const data=await response.json() as {image:string;objects:SolvedObject[];solution:unknown};
          setResult(data.solution);
          const bytes=Uint8Array.from(atob(data.image),character=>character.charCodeAt(0));
          setAnnotation(URL.createObjectURL(new Blob([bytes],{type:'image/jpeg'})));
          setSolvedObjects(data.objects);
          return;
        }
        const [job, sequence] = exposure.split('/');
        body.job = job;
        body.sequence = +sequence;
      }
      const data=await api(path, {method:'POST',body:JSON.stringify(body)});
      if(view==='Plate Solving'){
        const {objects,...solution}=data as Record<string,unknown>&{objects:SolvedObject[]};
        setResult(solution);setSolvedObjects(objects);setAnnotation('/api/astronomy/solve/'+exposure+'/annotated');
      }else setResult(data);
      if(view==='Sky Atlas and GoTo'){
        const ra=Number(body.ra),dec=Number(body.dec);
        setImageCenter({ra,dec});
        setCalculatedTarget(catalogTarget?.ra===ra&&catalogTarget.dec===dec?catalogTarget:{name:'Custom coordinates',ra,dec});
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setPending(false);
    }
  }
  const points = (view === 'Sky Atlas and GoTo' && result ? result : []) as Point[];
  return <><div className="two">
    <section className="panel"><h2>{view === 'Sky Atlas and GoTo' ? 'Target visibility by coordinates' : view}</h2>
      {error && <p className="error-box" role="alert">{error}</p>}
      {view === 'Sky Atlas and GoTo' && <form onSubmit={e => {
        e.preventDefault();
        void api<CatalogObject[]>('/api/catalog/objects?q='+encodeURIComponent(query))
          .then(found => {setObjects(found); setError(found.length ? '' : 'No catalog matches')})
          .catch(e => setError(e.message));
      }}>
        <label>Search the offline catalog<input placeholder="M 42, NGC 7000, IC 342, or Caldwell 92" required value={query} onChange={e => setQuery(e.target.value)}/></label>
        <button className="secondary">Search</button>
        {objects.map(object => <button type="button" className="secondary" key={object.name}
          title={object.aliases} onClick={() => {setValues({...values,ra:String(object.ra),dec:String(object.dec)});setObjects([]);setQuery(object.name);setCatalogTarget(object);setImageCenter({ra:object.ra,dec:object.dec})}}>
          {object.name} · {object.constellation} · {object.object_type}
        </button>)}
      </form>}
      {view==='Sky Atlas and GoTo'&&<section>
        <h3>Favorite objects</h3>
        {catalogTarget&&<button type="button" className="secondary" onClick={()=>toggleFavorite(catalogTarget)}>
          {favorites.some(item=>favoriteKey(item)===favoriteKey(catalogTarget))?'Remove from favorites':'Save to favorites'}
        </button>}
        {favorites.map(item=><div className="row" key={favoriteKey(item)}>
          <button type="button" className="secondary" onClick={()=>onFraming?.(item)}>{item.name}</button>
          <button type="button" className="secondary" aria-label={'Remove '+item.name+' from favorites'} onClick={()=>toggleFavorite(item)}>Remove</button>
        </div>)}
      </section>}
      <form onSubmit={e => {e.preventDefault(); void submit()}}>
        {view === 'Plate Solving' && <label>Saved FITS exposure<select required={!file} disabled={!!file} value={exposure} onChange={e => setExposure(e.target.value)}>
          <option value="">Select exposure</option>{exposures.map(item => {
            const id = item.job_id+'/'+item.sequence;
            return <option key={id} value={id}>{item.metadata.OBJECT} · {item.metadata['DATE-OBS']}</option>;
          })}
        </select></label>}
        {view==='Plate Solving'&&<label>Or select a FITS, JPEG or PNG from this device (up to 128 MiB)<input type="file" accept=".fits,.fit,.fts,.jpeg,.jpg,.png" onChange={e=>setFile(e.target.files?.[0]??null)}/></label>}
        {fields.filter(([key])=>key!=='min_altitude').map(([key,label]) => <label key={key}>{label}<NumberInput step="any" required={key !== 'scale'}
          value={values[key]} onChange={e => setValues({...values,[key]:e.target.value})}/></label>)}
        {view === 'Sky Atlas and GoTo' && <label>Start time (browser local time)<input type="datetime-local" value={start} onChange={e => setStart(e.target.value)}/></label>}
        {view === 'Sky Atlas and GoTo'&&<LocationFields values={site} update={change=>setSite(current=>({...current,...change}))} api={api}/>}
        <button disabled={pending}>{pending ? 'Processing…' : view === 'Plate Solving' ? 'Solve exposure' : 'Calculate'}</button>
      </form>
      {view==='Sky Atlas and GoTo'&&<section className="visible-target-filters"><h3>Visible targets</h3>
        {coverage.map(c=><p className="muted" key={c.name}>{c.name} offline · {c.objects.toLocaleString()} records</p>)}
        <form onSubmit={event=>{event.preventDefault();void listVisible(0)}}>
          <label>Filter target name<input maxLength={100} value={targetFilter} onChange={e=>setTargetFilter(e.target.value)}/></label>
          <div className="visible-target-filter-grid">
            <label>Minimum altitude (°)<NumberInput required min="0" max="90" step="any" value={values.min_altitude}
              onChange={e=>setValues(current=>({...current,min_altitude:e.target.value}))}/></label>
            <label>Visibility time (local, blank = now)<input type="datetime-local" value={start} onChange={e=>setStart(e.target.value)}/></label>
            <label>Hours above minimum altitude<NumberInput min="0" max="24" step="0.5" value={minimumHours} onChange={e=>setMinimumHours(e.target.value)}/></label>
            <label>Object type<select value={objectType} onChange={e=>setObjectType(e.target.value)}>
              <option value="all">All types</option><option value="nebula">Nebula</option>
              <option value="galaxy">Galaxy</option><option value="cluster">Cluster</option>
            </select></label>
            <label>Sort by<select value={order} onChange={e=>setOrder(e.target.value)}>
              <option value="popularity">Popularity</option><option value="altitude">Peak altitude</option>
              <option value="hours">Hours above minimum altitude</option><option value="size">Angular size</option>
            </select></label>
            <label>Minimum size (arcmin)<NumberInput min="0" max="10800" step="any" value={minSize}
              onChange={e=>setMinSize(e.target.value)}/></label>
            <label>Maximum size (arcmin)<NumberInput min="0" max="10800" step="any" value={maxSize}
              onChange={e=>setMaxSize(e.target.value)}/></label>
          </div>
          <label className="check"><input type="checkbox" checked={filterField} onChange={e=>setFilterField(e.target.checked)}/>
            Filter by imaging frame fill</label>
          {filterField&&<div className="visible-target-filter-grid">
            <label>Telescope or lens<select required value={opticsId} onChange={e=>setOpticsId(e.target.value)}>
              <option value="">Choose equipment</option>{equipment.filter(item=>['Telescope','Camera lens'].includes(item.category)&&Number(item.properties.focal_length_mm)>0)
                .map(item=><option key={item.id} value={item.id}>{item.manufacturer} {item.model}</option>)}
            </select></label>
            <label>Camera<select required value={cameraId} onChange={e=>setCameraId(e.target.value)}>
              <option value="">Choose equipment</option>{equipment.filter(item=>cameraCategories.includes(item.category)&&Number(item.properties.sensor_width_mm)>0&&Number(item.properties.sensor_height_mm)>0)
                .map(item=><option key={item.id} value={item.id}>{item.manufacturer} {item.model}</option>)}
            </select></label>
            <label>Minimum frame fill (%)<NumberInput required min="1" max="100" step="any" value={fieldFill}
              onChange={e=>setFieldFill(e.target.value)}/></label>
            <AccessorySelect label="Reducer or Barlow" items={equipment} factor={multiplier} onChange={setMultiplier}/>
            {field&&<p className="muted">{field.width_deg.toFixed(2)}° × {field.height_deg.toFixed(2)}° field</p>}
          </div>}
          <label className="check"><input type="checkbox" checked={avoidMoon} onChange={e=>setAvoidMoon(e.target.checked)}/>Avoid targets near a full moon</label>
          {avoidMoon&&<label>Minimum separation (°) when the Moon is at least 90% lit<NumberInput min="0" max="180" value={moonSeparation} onChange={e=>setMoonSeparation(e.target.value)}/></label>}
          <button disabled={pending}>Find visible targets</button>
        </form>
      </section>}
    </section>
    <section className="panel"><h2>Results</h2>
      {view==='Plate Solving'&&solved?.ra_icrs_deg!==undefined&&solved.dec_icrs_deg!==undefined&&
        <button type="button" onClick={()=>onFraming?.({name:file?.name||exposures.find(item=>item.job_id+'/'+item.sequence===exposure)?.metadata.OBJECT||'Solved frame',
          ra:solved.ra_icrs_deg!,dec:solved.dec_icrs_deg!,rotation:solved.positive_y_angle_at_center_deg_east_of_north,fov:solved.fov_deg})}>
          Use solved framing
        </button>}
      {annotation&&<>
        <img className="compare-image solved-image" src={annotation} alt="Plate-solved image with catalog annotations"/>
        <p><a href={annotation} download="astroapp-annotated.jpg">Download annotated image</a></p>
      </>}
      {view==='Sky Atlas and GoTo'&&<>
        <SurveySourceSelect source={source} change={setSource}/>
        {imageUrl&&failedImage!==imageUrl&&<img className="compare-image" key={imageUrl} src={imageUrl}
          alt="Survey image at the selected coordinates" onError={()=>setFailedImage(imageUrl)}/>}
        {imageUrl&&failedImage===imageUrl&&<p className="muted">{surveyError(source)}</p>}
        {!imageUrl&&<p className="muted">Choose a target or calculate visibility to load its image.</p>}
      </>}
      {calculatedTarget&&onFraming&&<button className="secondary" onClick={()=>onFraming(calculatedTarget)}>Send to Framing and Mosaic</button>}
      {points.length > 0 && <>
        <svg viewBox="0 0 480 240" width="100%" role="img" aria-label="Target altitude over the next 24 hours">
          {points.map((p,i) => p.astronomical_darkness ? <rect key={p.utc} x={25+i*4.5} y="10" width="4.5" height="190" fill="#182244"/> : null)}
          {[90,45,0,-45,-90].map(level => <g key={level}><text x="0" y={105-level} fill="currentColor" fontSize="10">{level}°</text><line x1="25" x2="462" y1={105-level} y2={105-level} stroke="#46536a"/></g>)}
          <polyline fill="none" stroke="#84d9d0" strokeWidth="2" points={points.map((p,i)=>`${25+i*4.5},${105-p.altitude}`).join(' ')}/>
          {[0,16,32,48,64,80,96].map(i=><text key={i} x={25+i*4.5} y="225" textAnchor="middle" fill="currentColor" fontSize="9">
            {new Date(points[i]?.utc+'Z').toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',hour12:false})}
          </text>)}
        </svg>
        <p>Peak altitude {Math.max(...points.map(p=>p.altitude)).toFixed(1)}°. Hours are shown in your browser time zone. Shading indicates astronomical darkness.</p>
      </>}
      {result !== null && !Array.isArray(result) && Object.entries(result as Record<string, unknown>).map(([key,value]) =>
        <div className="result" key={key}><span>{key.replaceAll('_',' ')}</span><span>{typeof value === 'number' ? value.toFixed(5) : JSON.stringify(value)}</span></div>)}
      {annotation&&<><h3>Objects in the solved field</h3>
        {solvedObjects.length?<div className="group-table"><table><thead><tr><th>Name</th><th>Object ID</th><th>Coordinates (ICRS)</th></tr></thead>
          <tbody>{solvedObjects.map(object=><tr key={object.id+object.ra+object.dec}><td>{object.name||'—'}</td><td>{object.id}</td>
            <td>RA {object.ra.toFixed(5)}° · Dec {object.dec.toFixed(5)}°</td></tr>)}</tbody></table></div>:<p>No catalog objects were found in this field.</p>}
      </>}
    </section>
  </div>
  {visible&&view==='Sky Atlas and GoTo'&&<section className="panel"><h2>Visible targets</h2>
    <p>{visible.total.toLocaleString()} matches above {visible.minimum_altitude}° · Moon {Math.round(visible.moon_illumination*100)}% illuminated</p>
    {visible.targets.length===0&&<p>No objects match these filters.</p>}
    <div className="visible-target-card-list">{visible.targets.map(target=><VisibleTargetCard key={target.name+target.ra+target.dec}
      target={target} result={visible} now={now} source={source}
      favorite={favorites.some(item=>favoriteKey(item)===favoriteKey(target))}
      toggleFavorite={()=>toggleFavorite(target)} useCoordinates={()=>onFraming?.(target)}/>)}</div>
    {visible.total>pageSize&&<div className="row"><button disabled={pending||resultPage===0} onClick={()=>void listVisible(resultPage-1,true)}>Previous</button>
      <span>Page {resultPage+1} of {Math.ceil(visible.total/pageSize)}</span>
      <button disabled={pending||(resultPage+1)*pageSize>=visible.total} onClick={()=>void listVisible(resultPage+1,true)}>Next</button></div>}
  </section>}</>;
}
