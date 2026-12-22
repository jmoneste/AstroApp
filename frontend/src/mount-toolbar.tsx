import {useEffect,useRef,useState} from 'react';
import {useRigDevices} from './rig-state';
import {confirmUnpark} from './mount-plan';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Controls={can_go_home?:boolean;slew_rates:{id:string;label:string;selected:boolean}[];directions:string[]};
type Readings=Record<string,{value:unknown}>;
type Hold={id?:string;timer?:ReturnType<typeof setTimeout>;stopped:boolean};

export function MountToolbar({api,server,workspace,open,setOpen}:{api:Api;server?:number;workspace:string;open:boolean;setOpen:(open:boolean)=>void}) {
  const {rig,mount,ready}=useRigDevices(api,server,open);
  const [state,setState]=useState<Readings>();
  const [holding,setHolding]=useState(false);
  const [busy,setBusy]=useState(false);
  const [rate,setRate]=useState('');
  const [error,setError]=useState('');
  const hold=useRef<Hold|null>(null);
  const path=open&&ready?`/api/servers/${mount.server}/devices/telescope/${mount.number}`:'';
  useEffect(()=>{
    if(!path){setState(undefined);return}
    let live=true;
    const read=()=>void api<{readings:Readings}>(path).then(response=>{if(live)setState(response.readings)})
      .catch(()=>{if(live&&!hold.current)setState(undefined)});
    read();const timer=setInterval(read,1300);
    return()=>{live=false;clearInterval(timer)};
  },[api,path]);
  const connected=state?.connected?.value===true;
  const parked=state?.atpark?.value===true;
  const moving=state?.slewing?.value===true;
  const controls=state?.motioncontrols?.value as Controls|undefined;
  const savedRates=(rig.deviceSettings?.[mount.number]?.motioncontrols as Controls|undefined)?.slew_rates;
  const savedRate=savedRates?.find(item=>item.selected)?.id;
  const selectedRate=controls?.slew_rates.find(item=>item.id===(rate||savedRate))?.id||
    controls?.slew_rates.find(item=>item.label.replace('×','x')==='60x')?.id||
    controls?.slew_rates[0]?.id||'';
  async function command(action:string){
    setBusy(true);setError('');
    try{
      if(action==='home'){
        if(!await confirmUnpark(api,mount))return;
        await api('/api/acquisition/mount/home/'+mount.server+'/'+mount.number,{method:'PUT'});
      }else await api(path+'/state',{method:'PUT',body:JSON.stringify({action})});
      setState((await api<{readings:Readings}>(path)).readings);
    }catch(error){setError(String(error))}
    finally{setBusy(false)}
  }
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
  },[api,path,workspace]);
  async function beginHold(direction:string) {
    if(hold.current)return;
    const session:Hold={stopped:false};hold.current=session;setHolding(true);setError('');
    try {
      const result=await api<{id:string}>('/api/acquisition/mount/hold/'+mount.server+'/'+mount.number,{
        method:'POST',body:JSON.stringify({direction:direction,rate:selectedRate||null})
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
  return <div className="mount-toolbar">
    {open&&<div className="panel mount-toolbar-panel">
      <div className="row"><strong>Mount controls</strong>
      <button className="secondary" type="button" aria-label="Close mount controls" onClick={()=>{finishHold();setOpen(false)}}>Close</button></div>
      <p role="status">{!connected?'Connect and assign a mount':parked?'Mount parked':moving&&!holding?'Mount slewing':'Mount connected'}</p>
      <div className="row">
        <button className="secondary" disabled={!connected||parked||moving||holding||busy} onClick={()=>void command(state?.tracking?.value===true?'tracking-off':'tracking-on')}>{state?.tracking?.value===true?'Tracking off':'Tracking on'}</button>
        <button className="secondary" disabled={!connected||moving||holding||busy||!controls?.can_go_home} onClick={()=>void command('home')}>Home</button>
        <button className="secondary" disabled={!connected||moving||holding||busy||state?.canpark?.value!==true} onClick={()=>void command(parked?'unpark':'park')}>{parked?'Unpark':'Park'}</button>
      </div>
      <section aria-label="Manual mount control">
        {!!controls?.slew_rates.length&&<label>Manual slew speed<select value={selectedRate} disabled={holding||moving}
          onChange={e=>setRate(e.target.value)}>
          {controls.slew_rates.map(item=><option key={item.id} value={item.id}>{item.label}</option>)}
        </select></label>}
        <div className="mount-pad goto-pad" onContextMenu={e=>e.preventDefault()} onDragStart={e=>e.preventDefault()}>{[['up','↑'],['left','←'],['right','→'],['down','↓']].map(([direction,arrow])=>
          <button key={direction} className={direction} aria-label={'Move '+direction}
            disabled={!holding&&(!connected||parked||!controls?.directions.includes(direction)||moving)}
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
        <p className="muted">Press and hold to move. Release to stop.</p>
      </section>

      <button className="danger" type="button" disabled={!connected&&!holding} onClick={()=>{
        finishHold();void api('/api/acquisition/mount/abort',{method:'POST'}).catch(e=>setError(e.message));
      }}>Stop mount motion</button>
      {error&&<p role="alert" className="error-box">{error}</p>}
    </div>}
    {!open&&<button className="secondary" type="button" onClick={()=>{setError('');setOpen(true)}}>Mount controls</button>}
  </div>;
}
