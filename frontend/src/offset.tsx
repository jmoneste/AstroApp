import {NumberInput} from './number-input';
import {useEffect,useState,type ReactNode} from 'react';
import {loadRig} from './rig';

type Api = <T>(path:string, init?:RequestInit)=>Promise<T>;
type Result = {offset:number|null; points:{offset:number;low_tail_adu:number;clipped_percent:number}[]};

export function OffsetCalibration({api, settings, disabled, apply, cameraSelector}: {api:Api;settings:Record<string,number|null>;disabled:boolean;cameraSelector?:ReactNode;apply:(offset:number,equipmentId:number)=>void}) {
  const [first,setFirst]=useState('0');
  const [step,setStep]=useState('5');
  const [points,setPoints]=useState('8');
  const [capped,setCapped]=useState(false);
  const [job,setJob]=useState(()=>localStorage.getItem('astroapp.offset.job')||'');
  const [error,setError]=useState('');
  const [result,setResult]=useState<Result|null>(null);
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState('');
  useEffect(()=>{
    if(!job||result)return;
    let current=true;
    const read=async()=>{
      try {
        const activity=await api<{id:string;state:string;detail?:string}[]>('/api/acquisition');
        const item=activity.find(row=>row.id===job);
        if(!current||!item)return;
        if(item.state==='FAILED'||item.state==='ABORTED'){
          setError(item.detail||'The offset sweep stopped.');
          return;
        }
        if(item.state==='COMPLETED'){
          const value=await api<Result>('/api/acquisition/'+job+'/offset-estimate');
          if(current)setResult(value);
        }
      } catch(e){if(current)setError(e instanceof Error?e.message:String(e))}
    };
    void read();
    const interval=setInterval(()=>void read(),2500);
    return ()=>{current=false;clearInterval(interval)};
  },[api,job,result]);
  return <section className="panel"><h2>Measure camera offset</h2>
    <p>Capture two 10-second dark frames at each offset. AstroApp recommends the lowest offset that keeps the bottom of the histogram above zero. The sweep uses the selected camera’s configured gain, binning and cooling setpoint.</p>
    {cameraSelector}
    <form onSubmit={event=>{
      event.preventDefault();
      setError('');
      setResult(null);
      setBusy(true);
      void api<{id:string}>('/api/acquisition/offset-sweep',{method:'POST',body:JSON.stringify({
        ...settings,first:+first,step:+step,points:+points,capped,
      })}).then(value=>{setJob(value.id);localStorage.setItem('astroapp.offset.job',value.id)})
        .catch(e=>setError(e.message)).finally(()=>setBusy(false));
    }}>
      <fieldset><legend>Advanced sweep range</legend><label>First offset<NumberInput required min="0" max="65535" value={first} onChange={e=>setFirst(e.target.value)}/></label>
      <label>Offset increment<NumberInput required min="1" max="1000" value={step} onChange={e=>setStep(e.target.value)}/></label>
      <label>Number of offsets<NumberInput required min="3" max="24" value={points} onChange={e=>setPoints(e.target.value)}/></label>
      </fieldset><label className="check"><input type="checkbox" required checked={capped} onChange={e=>setCapped(e.target.checked)}/>The camera is capped and ready for dark exposures</label>
      <button disabled={disabled||busy||!capped}>Start Offset calculation</button>
    </form>
    {job&&!result&&!error&&<p role="status">Waiting for the dark frames. The result will appear automatically.</p>}
    {result&&<><p>{result.offset===null?'The scan found no acceptable offset.':`Recommended offset ${result.offset}`}</p>
      {result.offset!==null&&<><button disabled={disabled||busy||!localStorage.getItem('astroapp.profile.id')} onClick={()=>{
        setBusy(true);setError('');setNotice('');
        void api<{offset:number;camera:number;equipment_id:number}>('/api/acquisition/'+job+'/save-offset',{method:'POST',
          body:JSON.stringify({profile_id:Number(localStorage.getItem('astroapp.profile.id'))})}).then(({offset,camera,equipment_id})=>{
          const rig=loadRig();
          rig.deviceSettings={...rig.deviceSettings,[camera]:{...rig.deviceSettings?.[camera],offset}};
          localStorage.setItem('astroapp.rig',JSON.stringify(rig));window.dispatchEvent(new Event('astro-rig'));
          apply(offset,equipment_id);setNotice('Offset applied to the camera and saved to the equipment database and active profile.');
        }).catch(e=>setError(e.message)).finally(()=>setBusy(false));
      }}>Save and apply offset</button>{!localStorage.getItem('astroapp.profile.id')&&<p>Select a saved profile to apply the result.</p>}</>}
      {result.points.map(point=><div className="result" key={point.offset}><span>Offset {point.offset}</span><span>Low tail {point.low_tail_adu.toFixed(1)} ADU · {point.clipped_percent.toFixed(3)}% clipped</span></div>)}
    </>}
    {notice&&<p role="status">{notice}</p>}
    {error&&<p className="error-box" role="alert">{error}</p>}
  </section>;
}
