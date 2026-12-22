import {NumberInput} from './number-input';
import {useEffect,useState} from 'react';
type Api=<T>(path:string, init?:RequestInit)=>Promise<T>;
type Settings={exposure:number;gain:number|null;narrowband:boolean;narrowband_exposure:number;narrowband_gain:number|null;retries:number;narrowband_retries:number};
export function CenteringSettings({api,canOperate}:{api:Api;canOperate:boolean}){
  const [draft,setDraft]=useState<Record<string,string>>({});
  const [nb,setNb]=useState(false);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState('');
  const path='/api/acquisition/centering-settings';
  useEffect(()=>{let active=true;void api<Settings>(path).then(data=>{if(active){setDraft(Object.fromEntries(Object.entries(data).map(([k,v])=>[k,v==null?'':String(v)])));setNb(data.narrowband)}}).catch(e=>setMessage(e.message));return()=>{active=false}},[api]);
  return <details className="panel centering-defaults"><summary>GoTo/Center plate-solving defaults</summary>
    <form onSubmit={event=>{event.preventDefault();setBusy(true);setMessage('');
      void api(path,{method:'PUT',body:JSON.stringify({...Object.fromEntries(Object.entries(draft).map(([k,v])=>[k,v===''?null:Number(v)])),narrowband:nb})}).then(()=>setMessage('Plate-solving defaults saved.')).catch(e=>setMessage(e.message)).finally(()=>setBusy(false))}}>
      <fieldset disabled={!canOperate||busy||!Object.keys(draft).length}>
        <label className="check"><input type="checkbox" checked={nb} onChange={e=>setNb(e.target.checked)}/>Use narrowband for manual filters</label>
        <div className="solve-default-grid">{[false,true].map(narrow=><fieldset key={String(narrow)}><legend>{narrow?'Narrowband':'Broadband'}</legend>
          {(['exposure','gain','retries'] as const).map(name=>{const key=(narrow?'narrowband_':'')+name;return <label key={key}>{name==='exposure'?'Exposure (s)':name==='gain'?'Gain':'Retries'}<NumberInput required={name!=='gain'} min={name==='exposure'?'.001':name==='gain'?0:1} max={name==='exposure'?120:name==='gain'?1000000:20} step={name==='exposure'?'any':1} value={draft[key]??''} onChange={e=>setDraft(old=>({...old,[key]:e.target.value}))}/></label>})}
        </fieldset>)}</div>
        <small className="field-help">An attached filter wheel selects broadband or narrowband using its NB checkbox. Blank filter overrides use these defaults.</small>
        <button>Save defaults</button>
      </fieldset>
    </form>{message&&<p role="status">{message}</p>}
  </details>
}
