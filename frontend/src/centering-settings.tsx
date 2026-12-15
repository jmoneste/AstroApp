import {NumberInput} from './number-input';
import {useEffect,useState} from 'react';

type Api=<T>(path:string, init?:RequestInit)=>Promise<T>;
type Settings={exposure:number;gain:number|null};

export function CenteringSettings({api,canOperate}:{api:Api;canOperate:boolean}){
  const [exposure,setExposure]=useState('');
  const [gain,setGain]=useState('');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [saved,setSaved]=useState(false);
  const path='/api/acquisition/centering-settings';
  useEffect(()=>{
    const request=new AbortController();
    void api<Settings>(path,{signal:request.signal}).then(settings=>{
      if(request.signal.aborted)return;
      setExposure(String(settings.exposure));
      setGain(settings.gain===null?'':String(settings.gain));
    }).catch(error=>{if(!request.signal.aborted)setError(error.message)});
    return ()=>request.abort();
  },[api]);
  return <section className="panel"><h2>GoTo/Center plate-solving defaults</h2>
    <form onSubmit={event=>{
      event.preventDefault();setBusy(true);setError('');setSaved(false);
      void api<Settings>(path,{method:'PUT',body:JSON.stringify({exposure:Number(exposure),gain:gain===''?null:Number(gain)})})
        .then(()=>setSaved(true)).catch(error=>setError(String(error))).finally(()=>setBusy(false));
    }}>
      <fieldset disabled={!canOperate||busy}>
        <label>Exposure (s)<NumberInput required min=".001" max="120" step="any" value={exposure} onChange={e=>{setExposure(e.target.value);setSaved(false)}}/></label>
        <label>Gain<NumberInput min="0" max="1000000" step="1" placeholder="Current camera gain" value={gain} onChange={e=>{setGain(e.target.value);setSaved(false)}}/></label>
        <button>Save defaults</button>
      </fieldset>
    </form>
    {saved&&<p role="status">Plate-solving defaults saved.</p>}
    {error&&<p className="error-box" role="alert">{error}</p>}
  </section>;
}
