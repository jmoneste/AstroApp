import {NumberInput} from './number-input';
import {useState} from 'react';

export function Cooling({api,path,setpoint,canSet,canSwitch,onChanged}: {
  api:<T>(path:string,init?:RequestInit)=>Promise<T>;path:string;setpoint?:number;
  canSet:boolean;canSwitch:boolean;onChanged?:()=>Promise<void>;
}) {
  const [draft,setDraft]=useState<string|null>(null);
  const temperature=draft??(setpoint===undefined?'':String(setpoint));
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState('');
  async function command(body:{temperature:number}|{enabled:boolean}) {
    setBusy(true);setMessage('');
    try {
      const reply=await api<{message:string}>(path+'/cooling',{method:'PUT',body:JSON.stringify(body)});
      await onChanged?.();
      if('temperature' in body&&onChanged)setDraft(null);
      setMessage(reply.message);
    } catch(error){setMessage(error instanceof Error?error.message:String(error))}
    finally{setBusy(false)}
  }
  return <form onSubmit={event=>{event.preventDefault();if(canSet&&temperature!=='')void command({temperature:Number(temperature)})}}>
    {canSet&&<label>Cooling setpoint (°C)<NumberInput required min="-15" max="30" step="any"
      placeholder="Enter setpoint" value={temperature} onChange={event=>setDraft(event.target.value)}/></label>}
    <div className="row">
      {canSet&&<button disabled={busy||temperature===''}>Set temperature</button>}
      {canSwitch&&<>
        <button type="button" className="secondary" disabled={busy} onClick={()=>void command({enabled:true})}>Turn cooler on</button>
        <button type="button" className="secondary" disabled={busy} onClick={()=>void command({enabled:false})}>Turn cooler off</button>
      </>}
    </div>
    {message&&<p role="status">{message}</p>}
  </form>;
}
