import {NumberInput} from './number-input';
import {AduHistogram} from './adu-histogram';
import {useCallback,useEffect,useRef,useState} from 'react';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
export type Correction={axis_altitude_deg:number;axis_azimuth_deg:number;increase_altitude_deg:number;
  clockwise_azimuth_adjustment_deg:number;total_error_arcmin:number};
export type Baseline=Correction&{latitude:number;longitude:number;elevation:number;camera:number;server_id:number;
  reference:{ra:number;dec:number;angle:number;parity:string;observed_at:string}};
type Job={id:string;state:string;detail?:string};

function angle(value:number){
  const seconds=Math.round(Math.abs(value)*3600);
  return `${Math.floor(seconds/3600)}° ${Math.floor(seconds/60)%60}′ ${seconds%60}″`;
}

function PolarOverlay({result,tolerance,good}:{result:Correction;tolerance:number;good:boolean}){
  const total=result.total_error_arcmin*60;
  const radians=Math.PI/180;
  const altitude=result.axis_altitude_deg*radians;
  const poleAltitude=(result.axis_altitude_deg+result.increase_altitude_deg)*radians;
  const deltaAz=-result.clockwise_azimuth_adjustment_deg*radians;
  const east=Math.cos(altitude)*Math.sin(deltaAz);
  const up=Math.cos(poleAltitude)*Math.sin(altitude)-Math.sin(poleAltitude)*Math.cos(altitude)*Math.cos(deltaAz);
  const bearing=Math.atan2(east,up);
  const stepTarget=Math.max(total*1.15,tolerance)/3;
  const decade=10**Math.floor(Math.log10(stepTarget));
  const step=([1,2,5,10].find(value=>value*decade>=stepTarget)??10)*decade;
  const center=150, radius=114, pixelsPerArcsec=radius/(step*3);
  const x=center+Math.sin(bearing)*total*pixelsPerArcsec;
  const y=center-Math.cos(bearing)*total*pixelsPerArcsec;
  return <svg className="polar-overlay" viewBox="0 0 300 300" role="img"
    aria-label={`Polar alignment error ${angle(total/3600)}. Center is the celestial pole.`}>
    <title>Polar alignment error relative to the celestial pole</title>
    <g className="polar-overlay-grid">
      <path d="M36 150H264 M150 36V264"/>
      {[1,2,3].map(ring=><circle key={ring} cx={center} cy={center} r={radius*ring/3}/>)}
    </g>
    <g className="polar-overlay-labels">
      {[1,2,3].map(ring=><text key={ring} x={center+radius*ring/3/Math.SQRT2+4}
        y={center-radius*ring/3/Math.SQRT2-4}>{angle(step*ring/3600)}</text>)}
    </g>
    <circle className="polar-overlay-tolerance" cx={center} cy={center} r={tolerance*pixelsPerArcsec}/>
    <path className="polar-overlay-distance" d={`M${center} ${center} L${x} ${y}`}/>
    <circle className="polar-overlay-pole" cx={center} cy={center} r="4"/>
    <circle className={`polar-overlay-axis${good?' aligned':''}`} cx={x} cy={y} r="8"/>
  </svg>;
}

export function PolarCorrection({api,baseline,canOperate}:{api:Api;baseline:Baseline;canOperate:boolean}) {
  const [result,setResult]=useState<Correction>(baseline);
  const [preview,setPreview]=useState('');
  const [solvedPreview,setSolvedPreview]=useState('');
  const [exposure,setExposure]=useState(3);
  const [seconds,setSeconds]=useState(15);
  const [tolerance,setTolerance]=useState(60);
  const [running,setRunning]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const pending=useRef<AbortController|null>(null);
  const reference=useRef(baseline).current;

  useEffect(()=>()=>pending.current?.abort(),[]);

  const measure=useCallback(async()=>{
    if(pending.current||!canOperate)return;
    const request=new AbortController();
    pending.current=request;
    setBusy(true);setError('');
    const post=(payload:unknown)=>({method:'POST',body:JSON.stringify(payload),signal:request.signal});
    try {
      const {id}=await api<{id:string}>('/api/acquisition',post({
        server_id:reference.server_id,camera:reference.camera,target:'Polar correction preview',preview:true,
        groups:[{seconds:exposure,count:1,frame:'Light'}],
      }));
      const deadline=Date.now()+180_000;
      while(Date.now()<deadline&&!request.signal.aborted){
        const jobs=await api<Job[]>('/api/acquisition',{signal:request.signal});
        const job=jobs.find(item=>item.id===id);
        if(job?.state==='COMPLETED'){
          setPreview(id);
          setResult(await api<Correction>('/api/acquisition/preview/'+id+'/polar-correction',post(reference)));
          setSolvedPreview(id);
          return;
        }
        if(job&&['FAILED','ABORTED'].includes(job.state))throw Error(job.detail||'Preview did not complete.');
        await new Promise(resolve=>setTimeout(resolve,700));
      }
      if(!request.signal.aborted)throw Error('Preview timed out. Check the acquisition queue.');
    } catch(e) {
      if(!request.signal.aborted){setError(e instanceof Error?e.message:String(e));setRunning(false)}
    } finally {
      pending.current=null;
      if(!request.signal.aborted)setBusy(false);
    }
  },[api,canOperate,exposure,reference]);

  useEffect(()=>{
    if(!running||busy||!canOperate||seconds<2||seconds>120||exposure<.1||exposure>30)return;
    const timer=setTimeout(()=>void measure(),seconds*1000);
    return ()=>clearTimeout(timer);
  },[running,busy,canOperate,seconds,exposure,measure]);

  const total=result.total_error_arcmin*60;
  const good=total<=tolerance;
  return <section className="panel polar-correction">
    <h3>Refine polar alignment</h3>
    <p>Keep the camera angle and declination axis fixed. Adjust only the mount’s altitude and azimuth knobs, then take a fresh preview. Sidereal tracking may stay on.</p>
    <div className="two">
      <div>
        <dl className="device-values">
          <div><dt>Altitude knob</dt><dd>{result.increase_altitude_deg>=0?'Raise':'Lower'} {angle(result.increase_altitude_deg)}</dd></div>
          <div><dt>Azimuth knob</dt><dd>{result.clockwise_azimuth_adjustment_deg>=0?'Clockwise':'Counterclockwise'} {angle(result.clockwise_azimuth_adjustment_deg)}</dd></div>
          <div><dt>Total error</dt><dd>{angle(total/3600)}</dd></div>
        </dl>
        <p role="status"><strong>{good?'Within tolerance':'Adjust the mount'}</strong> · {solvedPreview?(solvedPreview===preview?'Latest solved measurement':'Previous solved measurement'):'Three-point baseline'}</p>
        <div className="row">
          <label>Exposure (s)<NumberInput min=".1" max="30" step=".1" value={exposure} onChange={e=>setExposure(+e.target.value)}/></label>
          <label>Refresh interval (s)<NumberInput min="2" max="120" step="1" value={seconds} onChange={e=>setSeconds(+e.target.value)}/></label>
          <label>Tolerance (arcsec)<NumberInput min="5" max="600" step="1" value={tolerance} onChange={e=>setTolerance(+e.target.value)}/></label>
        </div>
        <div className="row">
          <button type="button" disabled={!canOperate||busy||exposure<.1||exposure>30} onClick={()=>void measure()}>{busy?'Capturing or solving…':'Take correction exposure'}</button>
          <button type="button" className="secondary" disabled={!canOperate||(!running&&(seconds<2||seconds>120||exposure<.1||exposure>30))}
            onClick={()=>setRunning(!running)}>{running?'Stop auto refresh':'Start auto refresh'}</button>
        </div>
        {running&&<p className="muted">The next exposure starts {seconds} s after the last measurement finishes.</p>}
        {error&&<p className="error-box" role="alert">{error}</p>}
      </div>
      <div>{preview?<div className="polar-preview">
        <img className="compare-image" alt="Latest polar alignment preview" src={'/api/quick-preview/'+preview+'/1/jpeg'}/>
        {solvedPreview===preview&&<PolarOverlay result={result} tolerance={Math.max(5,Math.min(600,tolerance))} good={good}/>}
      </div>:<p>Take a correction exposure to see the latest image here.</p>}
        {preview&&solvedPreview===preview&&<p className="polar-overlay-legend muted">
          <span><i className="pole-dot"/>Celestial pole</span>
          <span><i className={good?'axis-dot aligned':'axis-dot'}/>Mount RA axis</span>
          <span><i className="tolerance-dot"/>Tolerance</span>
          <span>Alt/az error scale</span>
        </p>}
        {preview&&<AduHistogram key={preview} api={api} path={'/api/quick-preview/'+preview+'/1'}/>}</div>
    </div>
  </section>;
}
