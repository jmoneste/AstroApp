import {solarTargets} from './video-capture';
import {NumberInput} from './number-input';
import {SkyThumbnail} from './sky-thumbnail';
import {useEffect,useRef,useState} from 'react';
import {mountRequest} from './mount-plan';
import {useRigDevices} from './rig-state';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type ObjectMatch={name:string;ra:number;dec:number;object_type:string};
type MotionControls={can_go_home:boolean;slew_rates:{id:string;label:string;selected:boolean}[];directions:string[];tracking_modes:string[];tracking_mode:string|null;guide_rates:number[];guide_rate:number|null};
const oppositeDirection:Record<string,string>={up:'down',down:'up',left:'right',right:'left'};
type Hold={id?:string;timer?:ReturnType<typeof setTimeout>;stopped:boolean};
type Readings=Record<string,{value:unknown;error:string|null}>;

export function GoTo({api,servers,canOperate,visible=true,onSolarSystem}: {api:Api;servers:{id:number;name:string}[];canOperate:boolean;visible?:boolean;onSolarSystem:(target:string)=>void}) {
  const {rig,mount,ready}=useRigDevices(api,servers[0]?.id,visible);
  const [target,setTarget]=useState({ra:'',dec:''});
  const [query,setQuery]=useState('');
  const popup=useRef<HTMLDialogElement>(null);
  const [enlarged,setEnlarged]=useState(false);
  const [matches,setMatches]=useState<ObjectMatch[]>([]);
  const [state,setState]=useState<Readings|null>(null);
  const [rate,setRate]=useState('');
  const [holding,setHolding]=useState(false);
  const [inverted,setInverted]=useState(()=>localStorage.getItem('astroapp.goto.invert-slew')==='true');
  const slewDirection=(direction:string)=>inverted?oppositeDirection[direction]:direction;
  const hold=useRef<Hold|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [message,setMessage]=useState('');
  const path=visible&&ready?`/api/servers/${mount.server}/devices/telescope/${mount.number}`:'';
  useEffect(()=>{
    let current=true;
    setState(null);
    if(!path)return;
    const read=()=>void api<{readings:Readings}>(path).then(result=>{if(current)setState(result.readings)})
      .catch(()=>{if(current&&!hold.current)setState(null)});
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
  const savedRates=(rig.deviceSettings?.[mount.number]?.motioncontrols as MotionControls|undefined)?.slew_rates;
  const savedRate=savedRates?.find(item=>item.selected)?.id;
  const selectedRate=controls?.slew_rates.find(item=>item.id===(rate||savedRate))?.id||
    controls?.slew_rates.find(item=>item.label.replace('×','x')==='60x')?.id||
    controls?.slew_rates[0]?.id||'';
  function finishHold(session=hold.current) {
    if(!session||session.stopped)return;
    session.stopped=true;clearTimeout(session.timer);
    if(hold.current===session){hold.current=null;setHolding(false)}
    if(session.id)void api('/api/acquisition/mount/hold/'+session.id+'/stop',{method:'PUT',keepalive:true})
      .catch(error=>setError(String(error)));
  }
  useEffect(()=>{
    const stop=()=>finishHold();
    window.addEventListener('blur',stop);window.addEventListener('pagehide',stop);
    document.addEventListener('visibilitychange',stop);
    return ()=>{
      window.removeEventListener('blur',stop);window.removeEventListener('pagehide',stop);
      document.removeEventListener('visibilitychange',stop);stop();
    };
  },[api,path]);
  async function beginHold(direction:string) {
    if(hold.current)return;
    const session:Hold={stopped:false};hold.current=session;setHolding(true);setError('');
    try {
      const result=await api<{id:string}>('/api/acquisition/mount/hold/'+mount.server+'/'+mount.number,{
        method:'POST',body:JSON.stringify({direction:slewDirection(direction),rate:selectedRate||null})
      });
      session.id=result.id;
      if(session.stopped){
        await api('/api/acquisition/mount/hold/'+session.id+'/stop',{method:'PUT',keepalive:true});
        return;
      }
      const renew=async()=>{
        if(session.stopped)return;
        try{
          await api('/api/acquisition/mount/hold/'+session.id+'/keep',{method:'PUT'});
          if(!session.stopped)session.timer=setTimeout(()=>void renew(),400);
        }catch(error){finishHold(session);setError(String(error))}
      };
      session.timer=setTimeout(()=>void renew(),400);
    }catch(error){finishHold(session);setError(String(error))}
  }
  return <div className="two">
    <section className="panel"><h2>Choose a target</h2>
      <label>Solar system target<select value="" onChange={event=>{if(event.target.value)onSolarSystem(event.target.value)}}>
        <option value="">Select a target for video GoTo</option>{solarTargets.map(body=><option key={body}>{body}</option>)}
      </select></label>
      <form onSubmit={event=>{
        event.preventDefault();
        void act(async()=>setMatches(await api<ObjectMatch[]>('/api/catalog/objects?q='+encodeURIComponent(query.trim()))));
      }}>
        <label>Catalog object<input value={query} required onChange={e=>setQuery(e.target.value)} placeholder="M 42, NGC 7000, IC 342, or Caldwell 92"/></label>
        <button className="secondary" disabled={busy}>Find target</button>
      </form>
      {matches.map(item=><button className="secondary" key={item.name} onClick={()=>{
        setTarget({ra:String(item.ra),dec:String(item.dec)});setQuery(item.name);setMatches([]);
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
          const result=await api<{ra_hours:number;dec_degrees:number}>('/api/acquisition/mount/goto',{method:'PUT',
            body:JSON.stringify({target:{ra:+target.ra,dec:+target.dec},mount:mountRequest(mount)})});
          setMessage(`GoTo finished at RA ${result.ra_hours.toFixed(4)} h, Dec ${result.dec_degrees.toFixed(4)}°.`);
        });
      }}>
        <label>RA (ICRS degrees)<NumberInput required min="0" max="359.999999" step="any" value={target.ra} onChange={e=>setTarget({...target,ra:e.target.value})}/></label>
        <label>Declination (ICRS degrees)<NumberInput required min="-90" max="90" step="any" value={target.dec} onChange={e=>setTarget({...target,dec:e.target.value})}/></label>
        <button disabled={busy||!connected||parked||moving||!canOperate}>GoTo target</button>
      </form>
      {error&&<p className="error-box" role="alert">{error}</p>}
      {message&&<p role="status">{message}</p>}
    </section>
    <section className="panel"><h2>Telescope controls</h2>
      <p>{connected?'Mount connected':'Connect and assign the mount in Profile management.'}</p>
      {connected&&state&&Object.entries(state).filter(([key])=>!['connected','motioncontrols'].includes(key)).map(([key,reading])=>
        <div className="result" key={key}><span>{key==='rightascension'?'RA (hours)':key==='declination'?'Declination (°)':key}</span>
          <b>{reading.error?'Unavailable':String(reading.value)}</b></div>)}
      {canOperate&&<div className="row">
        <button className="secondary" disabled={!connected||busy||moving||parked} onClick={()=>command(state?.tracking?.value===true?'tracking-off':'tracking-on')}>
          {state?.tracking?.value===true?'Stop tracking':'Start tracking'}</button>
        {state?.canpark?.value===true&&<button className="secondary" disabled={!connected||busy||moving} onClick={()=>command(parked?'unpark':'park')}>{parked?'Unpark':'Park'}</button>}
        <button className="secondary" disabled={!connected||busy||holding||moving||parked||!controls?.can_go_home}
          onClick={()=>void act(async()=>{
            await api('/api/acquisition/mount/home/'+mount.server+'/'+mount.number,{method:'PUT'});
            setMessage('Mount reached home.');
          })}>GoTo Home</button>
        <button className="danger" disabled={!connected&&!busy} onClick={()=>void api('/api/acquisition/mount/abort',{method:'POST'}).then(()=>setMessage('Abort requested.')).catch(e=>setError(e.message))}>Stop mount motion</button>
      </div>}
      {canOperate&&<section><h3>Manual mount control</h3>
        {!!controls?.slew_rates.length&&<label>Manual slew speed<select value={selectedRate} disabled={holding||busy||moving}
          onChange={e=>setRate(e.target.value)}>
          {controls.slew_rates.map(item=><option key={item.id} value={item.id}>{item.label}</option>)}
        </select></label>}
        <div className="mount-pad goto-pad" onContextMenu={e=>e.preventDefault()} onDragStart={e=>e.preventDefault()}>{[['up','↑'],['left','←'],['right','→'],['down','↓']].map(([direction,arrow])=>
          <button key={direction} className={direction} aria-label={'Move '+direction}
            disabled={!holding&&(!connected||busy||parked||!controls?.directions.includes(slewDirection(direction))||moving)}
            onPointerDown={e=>{
              if(!e.isPrimary||(e.pointerType==='mouse'&&e.button!==0))return;
              e.preventDefault();
              e.currentTarget.focus({preventScroll:true});
              e.currentTarget.setPointerCapture(e.pointerId);
              void beginHold(direction);
            }}
            onPointerUp={()=>finishHold()} onPointerCancel={()=>finishHold()} onLostPointerCapture={()=>finishHold()}
            onKeyDown={e=>{if(e.key===' '||e.key==='Enter'){e.preventDefault();if(!e.repeat)void beginHold(direction)}}}
            onKeyUp={e=>{if(e.key===' '||e.key==='Enter'){e.preventDefault();finishHold()}}}
            onBlur={()=>finishHold()}>{arrow}</button>)}</div>
        <label className="check"><input type="checkbox" checked={inverted} disabled={holding} onChange={event=>{
          setInverted(event.target.checked);
          localStorage.setItem('astroapp.goto.invert-slew',String(event.target.checked));
        }}/>Invert slew controls</label>
        <p className="muted">Press and hold to move. Release to stop. Available rates come from the connected mount driver.</p>
      </section>}
      <p className="muted">GoTo sends the coordinates to the connected, unparked mount.</p>
    </section>
  </div>;
}
