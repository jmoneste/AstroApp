import {useEffect,useState} from 'react';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Bank='dc'|'usb'|'restore';
export type PowerChange={bank:Bank;channel:string;enabled:boolean};
export type PowerData={voltage?:number;current?:number;watts?:number;restore:boolean|null;
  channels:{bank:Bank;id:string;label:string;enabled:boolean|null}[]};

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

export function PowerBox({data,disabled,saving,save}:{data?:PowerData;disabled:boolean;saving:boolean;save:(changes:PowerChange[])=>Promise<boolean>}) {
  const [draft,setDraft]=useState<Record<string,PowerChange>>({});
  const [lastChannels,setLastChannels]=useState<PowerData['channels']>([]);
  useEffect(()=>{
    if(data?.channels.length)setLastChannels(data.channels);
  },[data]);
  const channels=data?.channels.length?data.channels:lastChannels.map(port=>({...port,enabled:null}));
  const key=(bank:Bank,channel:string)=>bank+':'+channel;
  function edit(bank:Bank,channel:string,enabled:boolean,actual:boolean|null) {
    const id=key(bank,channel);
    setDraft(current=>{
      const next={...current};
      if(enabled===actual)delete next[id];
      else next[id]={bank,channel,enabled};
      return next;
    });
  }
  function checkbox(bank:Bank,channel:string,label:string,actual:boolean|null) {
    const staged=draft[key(bank,channel)];
    return <label className="check power-outlet" key={key(bank,channel)}>
      <input type="checkbox" checked={staged?.enabled??actual??false}
        ref={input=>{if(input)input.indeterminate=!staged&&actual===null}}
        disabled={disabled||saving||!data} onChange={event=>edit(bank,channel,event.target.checked,actual)}/>
      {label}{staged?' (unsaved)':actual===null?' (state unconfirmed)':''}
    </label>;
  }
  const changes=Object.values(draft);
  async function apply() {
    if(changes.some(change=>change.bank!=='restore'&&!change.enabled)&&
      !confirm('Apply these power settings? Equipment on outlets being turned off will lose power.'))return;
    if(await save(changes))setDraft({});
  }
  return <>
    <dl className="device-values">
      <div><dt>Input voltage</dt><dd>{data?.voltage===undefined?'Awaiting reading':data.voltage.toFixed(2)+' V'}</dd></div>
      {data?.current!==undefined&&<div><dt>Current</dt><dd>{data.current.toFixed(2)} A</dd></div>}
      {data?.watts!==undefined&&<div><dt>Power</dt><dd>{data.watts.toFixed(2)} W</dd></div>}
    </dl>
    {(['dc','usb'] as const).map(bank=>{
      const ports=channels.filter(port=>port.bank===bank);
      return ports.length>0&&<fieldset key={bank}>
        <legend>{bank==='dc'?'DC outlets':'USB ports'}</legend>
        {ports.map(port=>checkbox(bank,port.id,port.label,port.enabled))}
      </fieldset>;
    })}
    {data?.restore!=null&&checkbox('restore','','Restore outlet states after power-off',data.restore)}
    <p role="status">{changes.length?changes.length+' unsaved power change(s).':'Outlet changes take effect when you save.'}</p>
    <button type="button" className="secondary" disabled={disabled||saving||!data||!changes.length||
      changes.some(change=>change.bank==='restore'?data.restore===null:
        !data.channels.some(port=>port.bank===change.bank&&port.id===change.channel))}
      onClick={()=>void apply()}>{saving?'Applying power settings…':'Save power settings'}</button>
  </>;
}
