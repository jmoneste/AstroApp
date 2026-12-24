import {useEffect, useState} from 'react';
import {NumberInput} from './number-input';

type Settings = {
  target_percent: number|null; minimum: number|null; maximum: number|null; panel_seconds: number|null;
  default_percent: number; panel: string|null; cap: string|null;
};
type Api = <T>(path:string,init?:RequestInit)=>Promise<T>;

export function FlatSettings({api,server,camera,canOperate}:{api:Api;server:string;camera:string;canOperate:boolean}) {
  const path = '/api/acquisition/flat-settings/'+server+'/'+camera;
  const [settings,setSettings] = useState<Settings>();
  const [values,setValues] = useState<Record<string,string>>({});
  const [message,setMessage] = useState('');
  const [pending,setPending] = useState(false);
  useEffect(()=>{
    let current=true;
    api<Settings>(path).then(data=>{
      if(!current)return;
      setSettings(data);
      setValues(Object.fromEntries(Object.entries(data).map(([key,value])=>[key,String(value??'')])));
    }).catch(error=>{if(current)setMessage(error.message)});
    return ()=>{current=false};
  },[api,path]);

  async function save(){
    setPending(true);
    setMessage('');
    try {
      const data=Object.fromEntries(['target_percent','minimum','maximum','panel_seconds'].map(key=>[key,values[key]?Number(values[key]):null]));
      await api(path,{method:'PUT',body:JSON.stringify(data)});
      setMessage('Automatic flat settings saved for this camera.');
    } catch(error) {
      setMessage(String(error));
    } finally {
      setPending(false);
    }
  }

  return <details className="panel"><summary>Automatic flat settings</summary>
    {settings&&<>
      <p>Leave fields blank for camera defaults. The central third of the raw frame must average within 5% of the target before capture. Saved flats allow 10% variation. Each channel must stay at or below 80% of full scale.</p>
      <p>{settings.panel?'Panel · '+settings.panel:'Manual illumination'} · {settings.cap?'Cover · '+settings.cap:'Manual cover'}</p>
      <div className="guide-settings">
        {([['target_percent','Target (% of full scale)',settings.default_percent.toFixed(2)],
           ['minimum','Minimum exposure (s)','Camera minimum'],['maximum','Maximum exposure (s)','Camera maximum'],
           ['panel_seconds','Fixed panel exposure (s)',settings.default_percent<40?'5':'Group exposure']] as const).map(([key,label,placeholder])=>
          <label key={key}>{label}<NumberInput min=".000001" max={key==='target_percent'?80:86400} step="any"
            value={values[key]??''} placeholder={placeholder} disabled={!canOperate||pending}
            onChange={e=>{setValues({...values,[key]:e.target.value});setMessage('')}}/></label>)}
      </div>
      <div className="row" style={{marginBlockStart:'1rem'}}><button type="button" disabled={!canOperate||pending} onClick={()=>void save()}>Save flat settings</button></div>
    </>}
    {message&&<p role="status">{message}</p>}
  </details>;
}
