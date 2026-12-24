import {PasswordInput} from './password-input';
import {useCallback,useEffect,useRef,useState} from 'react';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Job={kind:string;ssid:string;state:'running'|'done'|'failed';detail:string;at:number};
type Status={available:boolean;reason?:string;hostname?:string;mode?:'wifi'|'hotspot'|'connecting'|'offline';ssid?:string|null;address?:string|null;
  wired?:{interface:string;address:string}[];saved?:{uuid:string;ssid:string}[];job?:Job|null;busy?:boolean;
  hotspot?:{ssid:string;password?:string;auto:boolean;address:string;active:boolean}};
type Clock={time:number;synchronized:boolean};
type Vpn={installed:boolean;state?:string;url?:string;addresses?:string[];name?:string};
type Found={networks:{ssid:string;signal:number;security:string}[];scanned_at:number|null;live:boolean};
const send=(method:string,body:unknown={}):RequestInit=>({method,body:JSON.stringify(body)});

export function NetworkSettings({api,administrator,visible}:{api:Api;administrator:boolean;visible:boolean}) {
  const [status,setStatus]=useState<Status>();
  const [found,setFound]=useState<Found>();
  const [ssid,setSsid]=useState('');
  const [hidden,setHidden]=useState(false);
  const [password,setPassword]=useState('');
  const [hotspot,setHotspot]=useState<{ssid:string;password:string;auto:boolean}>();
  const [message,setMessage]=useState('');
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [unreachable,setUnreachable]=useState(false);
  const reported=useRef<number>(undefined);
  const refresh=useCallback(async()=>{
    try {
      const next=await api<Status>('/api/network');
      // A finished change replaces the earlier 'Switching to…' note.
      if(next.job&&next.job.state!=='running'&&next.job.at!==reported.current){
        if(reported.current!==undefined)setMessage('');
        reported.current=next.job.at;
      } else if(!next.job||reported.current===undefined)reported.current=0;
      setStatus(next);setUnreachable(false);
      setHotspot(current=>current??(next.hotspot?.password?{ssid:next.hotspot.ssid,password:next.hotspot.password,auto:next.hotspot.auto}:undefined));
    } catch {setUnreachable(true)}
  },[api]);
  useEffect(()=>{
    if(!visible)return;
    void refresh();
    const timer=setInterval(()=>void refresh(),4000);
    return()=>clearInterval(timer);
  },[visible,refresh]);
  async function perform(work:()=>Promise<string|void>) {
    setBusy(true);setError('');setMessage('');
    try {setMessage(await work()||'');await refresh()} catch(e) {setError(e instanceof Error?e.message:String(e))}
    finally {setBusy(false)}
  }
  const name=status?.hostname?`http://${status.hostname}.local/`:'';
  const secured=found?.networks.find(item=>item.ssid===ssid)?.security;
  const known=status?.saved?.some(item=>item.ssid===ssid);
  const working=busy||!!status?.busy;
  return <section className="panel"><h2>Network</h2>
    {unreachable&&<p className="notice" role="status">Waiting for the server. If it changed networks, join that network on this device{name&&<> and open <b>{name}</b></>}.
      If the change failed, the server goes back to its previous network. With no network at all, look for its hotspot after about a minute.</p>}
    {!status&&!unreachable&&<p role="status">Reading network status…</p>}
    {status&&<>
      {status.available&&<div className="result"><span>Wi-Fi</span><b style={{textTransform:'none'}}>{status.mode==='hotspot'?`Hosting hotspot ${status.ssid}`:
        status.mode==='wifi'?`Connected to ${status.ssid??'a network'}`:status.mode==='connecting'?'Connecting…':'Not connected'}{status.address&&` · ${status.address}`}</b></div>}
      {status.wired?.map(item=><div className="result" key={item.interface+item.address}><span>Wired</span><b style={{textTransform:'none'}}>{item.address}</b></div>)}
      {name&&<p className="muted">On most devices <b>{name}</b> opens AstroApp on any network. On the hotspot, use <b>http://{status.hotspot?.address}/</b>.</p>}
      {!status.available&&<p className="notice">{status.reason}</p>}
      {status.job&&<p className={status.job.state==='failed'?'error-box':'muted'} role="status">{status.job.state==='running'?`Working on ${status.job.ssid}…`:status.job.detail}</p>}
    </>}
    {message&&<p role="status">{message}</p>}
    {error&&<p className="error-box" role="alert">{error}</p>}
    {administrator&&status?.available&&<>
      <h2>Join a Wi-Fi network</h2>
      <button className="secondary" disabled={working} onClick={()=>void perform(async()=>{setFound(await api<Found>('/api/network/scan'))})}>Find networks</button>
      {found&&!found.live&&<p className="muted">The adapter cannot search while it hosts the hotspot. This list is from before the hotspot started. You can also type a name.</p>}
      {found&&!found.networks.length&&<p>No networks found.</p>}
      <form onSubmit={event=>{event.preventDefault();
        if(!confirm(`Switch the server to ${ssid}? This page will disconnect if this device is on a different network.`))return;
        void perform(async()=>{
          await api('/api/network/connect',send('POST',{ssid,password:password||null,hidden}));
          setPassword('');
          return `Switching to ${ssid}. Join ${ssid} on this device${name?` and open ${name}`:''}. If it fails, the server returns to its previous network.`;
        })}}>
        {!!found?.networks.length&&<label>Networks in range<select value={found.networks.some(item=>item.ssid===ssid)?ssid:''} onChange={event=>{setSsid(event.target.value);setHidden(false)}}>
          <option value="">Select a network</option>{found.networks.map(item=><option key={item.ssid} value={item.ssid}>{item.ssid} · {item.signal}%{item.security?'':' · open'}</option>)}
        </select></label>}
        <label>Network name<input required maxLength={32} autoComplete="off" value={ssid} onChange={event=>setSsid(event.target.value)}/></label>
        <label>Wi-Fi password<PasswordInput  autoComplete="off" minLength={8} maxLength={63} required={!!secured&&!known} value={password}
          placeholder={known?'Leave empty to use the saved password':''} onChange={event=>setPassword(event.target.value)}/></label>
        <label className="check"><input type="checkbox" checked={hidden} onChange={event=>setHidden(event.target.checked)}/>This network hides its name</label>
        <button disabled={working||!ssid}>Join network</button>
      </form>
      {!!status.saved?.length&&<><h2>Saved networks</h2>{status.saved.map(item=><div className="list-row" key={item.uuid}><span>{item.ssid}</span>
        <button className="danger" disabled={working} onClick={()=>{if(confirm(`Forget ${item.ssid}?${item.ssid===status.ssid?' The server is using it now and will disconnect.':''}`))
          void perform(async()=>{await api('/api/network/saved/'+item.uuid,{method:'DELETE'})})}}>Forget</button></div>)}</>}
      <h2>Hotspot</h2>
      <p className="muted">When the server has no Wi-Fi and no cable for about 45 seconds, it creates this network so you can still reach AstroApp. Note the password before you travel.</p>
      {hotspot&&<form onSubmit={event=>{event.preventDefault();void perform(async()=>{
        await api('/api/network/hotspot',send('PUT',hotspot));return 'Hotspot settings saved.'})}}>
        <label>Hotspot name<input required maxLength={32} value={hotspot.ssid} onChange={event=>setHotspot({...hotspot,ssid:event.target.value})}/></label>
        <label>Hotspot password<PasswordInput required minLength={8} maxLength={63} autoComplete="off" value={hotspot.password} onChange={event=>setHotspot({...hotspot,password:event.target.value})}/></label>
        <label className="check"><input type="checkbox" checked={hotspot.auto} onChange={event=>setHotspot({...hotspot,auto:event.target.checked})}/>Start automatically when no network is available</label>
        <button disabled={working}>Save hotspot settings</button>
      </form>}
      <button className="secondary" disabled={working} onClick={()=>{
        const stop=status.hotspot?.active;
        if(confirm(stop?'Stop the hotspot and join a saved network? Devices on the hotspot will disconnect.':'Start the hotspot now? The server will leave its Wi-Fi network.'))
          void perform(async()=>{await api(`/api/network/hotspot/${stop?'stop':'start'}`,send('POST'));
            return stop?'Stopping the hotspot. It stays on if no saved network is in range.':`Starting the hotspot. Join ${status.hotspot?.ssid} and open http://${status.hotspot?.address}/`});
      }}>{status.hotspot?.active?'Stop hotspot':'Start hotspot now'}</button>
    </>}
  </section>;
}

const span=(seconds:number)=>{const size=Math.abs(seconds);return size<120?`${Math.round(size)} seconds`:size<7200?`${Math.round(size/60)} minutes`:size<172800?`${Math.round(size/3600)} hours`:`${Math.round(size/86400)} days`};

export function ClockSettings({api,administrator,visible}:{api:Api;administrator:boolean;visible:boolean}) {
  const [clock,setClock]=useState<Clock&{offset:number}>();
  const [message,setMessage]=useState('');
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const read=useCallback(async()=>{
    const sent=Date.now();const value=await api<Clock>('/api/network/clock');
    setClock({...value,offset:value.time-(sent+Date.now())/2000});
  },[api]);
  useEffect(()=>{if(visible)void read().catch(()=>setClock(undefined))},[visible,read]);
  if(!clock)return null;
  async function change(body:object) {
    setBusy(true);setError('');setMessage('');
    try {await api('/api/network/clock',send('POST',body));await read();setMessage('Clock set. Reconnect the mount so it receives the new time.')}
    catch(e) {setError(e instanceof Error?e.message:String(e))} finally {setBusy(false)}
  }
  return <section className="panel"><h2>Server clock</h2>
    <p>{clock.synchronized?'Set automatically from the internet.':Math.abs(clock.offset)<3?'Matches this device. No internet time is available.':
      `The server is ${span(clock.offset)} ${clock.offset<0?'behind':'ahead of'} this device. A wrong clock moves GoTo positions and meridian flips.`}</p>
    {administrator&&!clock.synchronized&&<div className="row"><button disabled={busy} onClick={()=>void change({epoch:Date.now()/1000})}>Use this device's time</button>
      <button className="secondary" disabled={busy} onClick={()=>void change({})}>Use GPS time</button></div>}
    {message&&<p role="status">{message}</p>}{error&&<p className="error-box" role="alert">{error}</p>}
  </section>;
}

export function RemoteAccess({api,visible}:{api:Api;visible:boolean}) {
  const [vpn,setVpn]=useState<Vpn>();
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  useEffect(()=>{
    if(!visible)return;
    const refresh=()=>void api<Vpn>('/api/network/vpn').then(setVpn).catch(()=>setVpn(undefined));
    refresh();const timer=setInterval(refresh,5000);
    return()=>clearInterval(timer);
  },[api,visible]);
  if(!vpn)return null;
  const running=vpn.state==='Running';
  async function change(action:string) {
    setBusy(true);setError('');
    try {setVpn(await api<Vpn>('/api/network/vpn/'+action,send('POST')))} catch(e) {setError(e instanceof Error?e.message:String(e))} finally {setBusy(false)}
  }
  return <section className="panel"><h2>Remote access</h2>
    {!vpn.installed?<><p>Use AstroApp from anywhere through Tailscale, a private VPN. Your router needs no changes.</p>
      <p className="muted">Install it once on the server, from the AstroApp folder: <code>sudo bash ./install-vpn.sh</code></p></>:
    running?<><p>Connected. On a device signed in to the same Tailscale account, open <b>{(vpn.addresses??[]).map(address=>`http://${address}/`).join(' or ')}</b></p>
      <button className="secondary" disabled={busy} onClick={()=>{if(confirm('Disconnect the VPN? Remote devices, possibly including this one, will lose access.'))void change('disconnect')}}>Disconnect VPN</button></>:
    vpn.url?<><p>Open this link to add the server to your Tailscale account. This page updates when you finish.</p>
      <p><a href={vpn.url} target="_blank" rel="noreferrer">{vpn.url}</a></p></>:
    <><p>Tailscale is installed but not connected.</p><button disabled={busy} onClick={()=>void change('connect')}>{busy?'Connecting…':'Connect VPN'}</button></>}
    {error&&<p className="error-box" role="alert">{error}</p>}
  </section>;
}

export function ServerPower({api}:{api:Api}) {
  const [pending,setPending]=useState(false);
  const [message,setMessage]=useState('');
  const [error,setError]=useState('');
  async function requestPower(action:'poweroff'|'reboot') {
    const label=action==='reboot'?'Restart':'Shut down';
    if(!window.confirm(label+' the entire AstroApp server? Active imaging and guiding will stop, and all browsers will disconnect.'))return;
    setPending(true);setMessage('');setError('');
    try {
      await api('/api/settings/server-power',send('POST',{action,confirmed:true}));
      setMessage(action==='reboot'?'Restart requested. Allow the server time to boot, then reconnect.':'Shutdown requested. The server will turn off.');
    } catch(e) {
      setError(e instanceof Error?e.message:String(e));setPending(false);
    }
  }
  return <section className="panel"><h2>Server power</h2>
    <p>Shut down or restart the Ubuntu mini PC. Finish imaging and park the mount before turning off the server.</p>
    <div className="row">
      <button type="button" className="danger" disabled={pending} onClick={()=>void requestPower('poweroff')}>Shut down server</button>
      <button type="button" className="secondary" disabled={pending} onClick={()=>void requestPower('reboot')}>Restart server</button>
    </div>
    {message&&<p role="status">{message}</p>}
    {error&&<p className="error-box" role="alert">{error}</p>}
  </section>;
}
