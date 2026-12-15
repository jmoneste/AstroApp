import {NumberInput} from './number-input';
import {useState} from 'react';

type Api = <T>(path: string, init?: RequestInit)=>Promise<T>;
const inputFields = [
  ['bias_adu','Bias pedestal (ADU)',''],
  ['electrons_per_adu','Conversion gain (electrons/ADU)',''],
  ['dark_e_per_pixel_s','Dark current (electrons/pixel/s)',''],
  ['read_noise_e','Read noise (electrons RMS)',''],
  ['factor','Read-noise swamping factor','10'],
  ['max_exposure_s','Your exposure limit (seconds)','']
] as const;

export function BackgroundEstimate({api,job,sequence}: {api: Api; job: string; sequence: number}) {
  const [settings,setSettings]=useState<Record<string,string>>(Object.fromEntries(inputFields.map(([key,,value])=>[key,value])));
  const [result,setResult]=useState<Record<string,number|boolean>|null>(null);
  const [error,setError]=useState('');
  const [pending,setPending]=useState(false);
  return <details><summary>Background-limited exposure estimate</summary>
    <p>Use sensor characteristics for the gain and temperature of this frame. The estimate is a read-noise threshold using the sampled sky background.</p>
    <button disabled={pending} onClick={()=>{
      setPending(true);setResult(null);setError('');
      void api<Record<string,number|boolean>>(`/api/images/${job}/${sequence}/exposure-estimate`)
        .then(setResult).catch(e=>setError(e.message)).finally(()=>setPending(false));
    }}>Estimate from local calibration FITS</button>
    <details><summary>Enter measured sensor properties</summary><form onSubmit={e=>{
      e.preventDefault();setPending(true);setError('');
      void api<Record<string,number|boolean>>('/api/images/background-estimate',{method:'POST',body:JSON.stringify({
        job_id:job,sequence,...Object.fromEntries(Object.entries(settings).map(([key,value])=>[key,+value]))
      })}).then(setResult).catch(e=>setError(e.message)).finally(()=>setPending(false));
    }}>
      {inputFields.map(([key,label])=><label key={key}>{label}<NumberInput min="0" step="any" required
        value={settings[key]} onChange={e=>setSettings({...settings,[key]:e.target.value})}/></label>)}
      <button disabled={pending}>Estimate threshold</button>
    </form></details>
    {error&&<p className="error-box" role="alert">{error}</p>}
    {result&&Object.entries(result).map(([key,value])=><div className="result" key={key}><span>{key.replaceAll('_',' ')}</span><span>
      {typeof value==='number'?Number(value.toFixed(3)):value?'Yes':'No'}</span></div>)}
  </details>;
}
