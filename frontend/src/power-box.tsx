import {useEffect,useState} from 'react';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Bank='dc'|'usb'|'restore';
type Data={voltage?:number;current?:number;watts?:number;restore:boolean|null;
  channels:{bank:Bank;id:string;label:string;enabled:boolean}[]};

export function PowerBoxSerial({api,port,disabled,save}:{api:Api;port:string;disabled:boolean;save:(port:string)=>void}) {
  const [ports,setPorts]=useState<string[]>([]);
  const [selected,setSelected]=useState('');
  const [error,setError]=useState('');
  useEffect(()=>{
    let active=true;
    const refresh=()=>void api<string[]>('/api/local/serial-ports')
      .then(value=>{if(active){setPorts(value);setError('')}}).catch(e=>{if(active)setError(e.message)});
    refresh();
    const timer=setInterval(refresh,3000);
    return ()=>{active=false;clearInterval(timer)};
  },[api]);
  const choice=selected||port;
  return <><label>Power box serial port<select value={choice} disabled={disabled} onChange={event=>setSelected(event.target.value)}>
    <option value="">Select a serial port</option>{ports.map(path=><option key={path} value={path}>{path.split('/').at(-1)}</option>)}
  </select></label>
  <button type="button" className="secondary" disabled={disabled||!ports.includes(choice)||choice===port}
    onClick={()=>save(choice)}>Save serial port</button>
  {error&&<p role="alert">{error}</p>}</>;
}

export function PowerBox({data,disabled,pending,save}:{data:Data;disabled:boolean;pending:ReadonlySet<string>;save:(bank:Bank,channel:string,enabled:boolean)=>void}) {
  return <>
    <dl className="device-values">
      <div><dt>Input voltage</dt><dd>{data.voltage===undefined?'Awaiting reading':data.voltage.toFixed(2)+' V'}</dd></div>
      {data.current!==undefined&&<div><dt>Current</dt><dd>{data.current.toFixed(2)} A</dd></div>}
      {data.watts!==undefined&&<div><dt>Power</dt><dd>{data.watts.toFixed(2)} W</dd></div>}
    </dl>
    {(['dc','usb'] as const).map(bank=>{
      const ports=data.channels.filter(port=>port.bank===bank);
      return ports.length>0&&<fieldset key={bank} disabled={disabled}>
        <legend>{bank==='dc'?'DC outlets':'USB ports'}</legend>
        {ports.map(port=><label className="check power-outlet" key={port.id}>
          <input type="checkbox" checked={port.enabled} disabled={pending.has(port.id)} onChange={event=>{
            const next=event.target.checked;
            if(next||confirm('Turn off '+port.label+'? Connected equipment will lose power.'))save(port.bank,port.id,next);
          }}/>{port.label}
        </label>)}
      </fieldset>;
    })}
    {data.restore!==null&&<label className="check power-outlet"><input type="checkbox" checked={data.restore} disabled={disabled||pending.has("restore")}
      onChange={event=>save('restore','',event.target.checked)}/>Restore outlet states after power-off</label>}
  </>;
}
