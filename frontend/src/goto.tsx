import {readPreference,writePreference} from './profile-preferences';
import {NumberInput} from './number-input';
import {SkyThumbnail} from './sky-thumbnail';
import {useEffect,useRef,useState} from 'react';
import {mountRequest,confirmUnpark} from './mount-plan';
import {useRigDevices} from './rig-state';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type ObjectMatch={name:string;ra:number;dec:number;object_type:string};
type MotionControls={can_go_home:boolean;slew_rates:{id:string;label:string;selected:boolean}[];directions:string[];tracking_modes:string[];tracking_mode:string|null;guide_rates:number[];guide_rate:number|null};
type Readings=Record<string,{value:unknown;error:string|null}>;

export function GoTo({api,servers,canOperate,visible=true,onTarget}: {api:Api;servers:{id:number;name:string}[];canOperate:boolean;visible?:boolean;onTarget?:(target:string)=>void}) {
  const {mount,ready}=useRigDevices(api,servers[0]?.id,visible);
  const [saved]=useState(()=>readPreference('astroapp.goto.settings',{target:{ra:'',dec:''},query:''}));
  const [target,setTarget]=useState(saved.target);
  const [query,setQuery]=useState(saved.query);
  useEffect(()=>writePreference('astroapp.goto.settings',JSON.stringify({target,query})),[target,query]);
  const popup=useRef<HTMLDialogElement>(null);
  const [enlarged,setEnlarged]=useState(false);
  const [matches,setMatches]=useState<ObjectMatch[]>([]);
  const [state,setState]=useState<Readings|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [message,setMessage]=useState('');
  const path=visible&&ready?`/api/servers/${mount.server}/devices/telescope/${mount.number}`:'';
  useEffect(()=>{
    let current=true;
    setState(null);
    if(!path)return;
    const read=()=>void api<{readings:Readings}>(path).then(result=>{if(current)setState(result.readings)})
      .catch(()=>{if(current)setState(null)});
    read();
    const timer=setInterval(read,2500);
    return ()=>{current=false;clearInterval(timer)};
  },[api,path]);
  async function act(work:()=>Promise<void>) {
    setBusy(true);setError('');setMessage('');
    try {await work()} catch(e) {setError(e instanceof Error?e.message:String(e))}
    finally {setBusy(false)}
  }
  const command=(action:string)=>void act(async()=>{
    await api(path+'/state',{method:'PUT',body:JSON.stringify({action})});
    setMessage('Mount confirmed the command.');
  });
  const connected=state?.connected?.value===true;
  const parked=state?.atpark?.value===true;
  const moving=state?.slewing?.value===true;
  const controls=state?.motioncontrols?.value as MotionControls|undefined;
  return <div className="goto-layout">
    <section className="panel"><h2>Choose a target</h2>
      <form onSubmit={event=>{
        event.preventDefault();
        void act(async()=>setMatches(await api<ObjectMatch[]>('/api/catalog/objects?q='+encodeURIComponent(query.trim()))));
      }}>
        <label>Catalog object<input value={query} required onChange={e=>setQuery(e.target.value)} placeholder="M 42, NGC 7000, IC 342, or Caldwell 92"/></label>
        <button className="secondary" disabled={busy}>Find target</button>
      </form>
      {matches.map(item=><button className="secondary" key={item.name} onClick={()=>{
        setTarget({ra:String(item.ra),dec:String(item.dec)});setQuery(item.name);onTarget?.(item.name);setMatches([]);
      }}>{item.name} · {item.object_type}</button>)}
      {target.ra!==''&&target.dec!==''&&+target.ra>=0&&+target.ra<360&&Math.abs(+target.dec)<=90&&
        <>
        <button className="secondary goto-thumbnail" type="button" onClick={()=>{setEnlarged(true);popup.current?.showModal()}} aria-label="Enlarge target image"><SkyThumbnail ra={+target.ra} dec={+target.dec} label="Target sky image"/></button>
        <dialog ref={popup} className="goto-popup" onClose={()=>setEnlarged(false)}><button type="button" className="secondary" onClick={()=>popup.current?.close()}>Close</button>
          <img src={enlarged?'/api/astronomy/survey?ra='+target.ra+'&dec='+target.dec+'&fov=2':undefined} alt="Enlarged target"/></dialog>
        </>}
      <form onSubmit={event=>{
        event.preventDefault();
        void act(async()=>{
          if(!await confirmUnpark(api,mount))return;
          onTarget?.(query);
          const result=await api<{ra_hours:number;dec_degrees:number}>('/api/acquisition/mount/goto',{method:'PUT',
            body:JSON.stringify({target:{ra:+target.ra,dec:+target.dec},mount:mountRequest(mount)})});
          setMessage(`GoTo finished at RA ${result.ra_hours.toFixed(4)} h, Dec ${result.dec_degrees.toFixed(4)}°.`);
        });
      }}>
        <label>RA (ICRS degrees)<NumberInput required min="0" max="359.999999" step="any" value={target.ra} onChange={e=>setTarget({...target,ra:e.target.value})}/></label>
        <label>Declination (ICRS degrees)<NumberInput required min="-90" max="90" step="any" value={target.dec} onChange={e=>setTarget({...target,dec:e.target.value})}/></label>
        <button disabled={busy||!connected||moving||!canOperate}>GoTo target</button>
      </form>
      {error&&<p className="error-box" role="alert">{error}</p>}
      {message&&<p role="status">{message}</p>}
    </section>
    <section className="panel"><h2>Telescope controls</h2>
      <p>{connected?'Mount connected':'Connect and assign the mount in Profile management.'}</p>
      {connected&&state&&Object.entries(state).filter(([key])=>!['connected','motioncontrols','interfaceversion','canpark','atpark'].includes(key)).map(([key,reading])=>
        <div className="result" key={key}><span>{key==='rightascension'?'RA (hours)':key==='declination'?'Declination (°)':key}</span>
          <b>{reading.error?'Unavailable':typeof reading.value==='number'?reading.value.toFixed(key==='rightascension'?4:2):typeof reading.value==='boolean'?(reading.value?'Yes':'No'):String(reading.value)}</b></div>)}
      {canOperate&&<div className="row">
        <button className="secondary" disabled={!connected||busy||moving||parked} onClick={()=>command(state?.tracking?.value===true?'tracking-off':'tracking-on')}>
          {state?.tracking?.value===true?'Stop tracking':'Start tracking'}</button>
        {state?.canpark?.value===true&&<button className="secondary" disabled={!connected||busy||moving} onClick={()=>command(parked?'unpark':'park')}>{parked?'Unpark':'Park'}</button>}
        <button className="secondary" disabled={!connected||busy||moving||!controls?.can_go_home}
          onClick={()=>void act(async()=>{
            if(!await confirmUnpark(api,mount))return;
            await api('/api/acquisition/mount/home/'+mount.server+'/'+mount.number,{method:'PUT'});
            setMessage('Mount reached home.');
          })}>GoTo Home</button>
        <button className="danger" disabled={!connected&&!busy} onClick={()=>void api('/api/acquisition/mount/abort',{method:'POST'}).then(()=>setMessage('Abort requested.')).catch(e=>setError(e.message))}>Stop mount motion</button>
      </div>}
      <p className="muted">GoTo uses sky coordinates. Use Mount controls in the lower-left corner for manual motion.</p>
    </section>
  </div>;
}
