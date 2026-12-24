import {NumberInput} from './number-input';
import {useEffect,useRef,useState} from 'react';

export function AccessoryControls({api,path,reading,onChanged,position}:{
  api:<T>(path:string,init?:RequestInit)=>Promise<T>;path:string;
  position?:number;
  onChanged?:()=>Promise<void>;
  reading:Record<string,{value:unknown;error:string|null}>;
}) {
  const [value,setValue]=useState(()=>position===undefined||position<0?'':String(position));
  useEffect(()=>{if(!path.includes('/focuser/'))setValue(position===undefined||position<0?'':String(position))},[path,position]);
  const [pending,setPending]=useState(false);
  const [status,setStatus]=useState('');
  const [step,setStep]=useState('50');
  const [travelLimit,setTravelLimit]=useState('');
  const [stopping,setStopping]=useState(false);
  const held=useRef<{released:boolean;started:number}|null>(null);
  const busyMove=useRef(false);
  const focuser=path.includes('/focuser/');
  const wheel=path.includes('/filterwheel/');
  const rotator=path.includes('/rotator/');
  useEffect(()=>{
    const cancel=()=>release(true);
    window.addEventListener('blur',cancel);window.addEventListener('pagehide',cancel);
    document.addEventListener('visibilitychange',cancel);
    return()=>{window.removeEventListener('blur',cancel);window.removeEventListener('pagehide',cancel);
      document.removeEventListener('visibilitychange',cancel);release(true)};
  },[path]);
  if(reading.connected?.value!==true||
    !(focuser&&reading.absolute?.value===true||wheel&&Array.isArray(reading.names?.value)||rotator&&typeof reading.position?.value==='number'))return null;
  function move(position:number) {
    setPending(true);busyMove.current=true;setStatus('');
    void api<{position:number;stopped?:boolean}>(path+'/position',{method:'PUT',body:JSON.stringify({position})})
      .then(result=>setStatus(result.stopped?`Stopped at ${result.position} steps`:`Position verified: ${result.position}`))
      .catch(error=>setStatus(error.message))
      .finally(()=>{busyMove.current=false;setPending(false);void onChanged?.()});
  }
  const current=typeof reading.position?.value==='number'?reading.position.value:null;
  const limit=typeof reading.maxstep?.value==='number'?reading.maxstep.value:0;
  const moving=pending||reading.ismoving?.value===true;
  const steps=Number(step);
  const maxIncrement=typeof reading.maxincrement?.value==='number'?reading.maxincrement.value:limit;
  const validStep=Number.isInteger(steps)&&steps>0&&steps<=maxIncrement;
  async function stopMove(){
    setStopping(true);
    try {await api(path+'/focus-stop',{method:'PUT',keepalive:true})}
    catch(error){setStatus(error instanceof Error?error.message:String(error))}
    finally{setStopping(false)}
  }
  function release(force=false){
    const session=held.current;
    if(!session)return;
    session.released=true;held.current=null;
    // A short tap completes one configured step. Releasing a hold stops motion.
    if(force||performance.now()-session.started>=220)void stopMove();
  }
  async function press(direction:number){
    if(held.current||busyMove.current||reading.ismoving?.value===true){
      if(held.current)release(true);
      else await stopMove();
      return;
    }
    if(!validStep||current===null)return;
    const session={released:false,started:performance.now()};
    held.current=session;busyMove.current=true;setPending(true);setStatus('');
    let position=current;
    try{
      do{
        const result=await api<{position:number;stopped?:boolean}>(path+'/focus-step',{
          method:'PUT',body:JSON.stringify({direction,step:steps})});
        position=result.position;
        if(result.stopped||session.released||held.current!==session||(direction<0?position<=0:position>=limit))break;
        // A completed fast step must not become a second step on a tap.
        await new Promise(resolve=>setTimeout(resolve,Math.max(60,220-(performance.now()-session.started))));
      }while(!session.released&&held.current===session);
      setStatus('Position verified: '+position+' steps');
    }catch(error){setStatus(error instanceof Error?error.message:String(error))}
    finally{
      if(held.current===session)held.current=null;
      busyMove.current=false;setPending(false);void onChanged?.();
    }
  }
  return <>{focuser&&<form onSubmit={e=>{e.preventDefault();setPending(true);void api<{limit:number}>(path+'/travel-limit',{method:'PUT',body:JSON.stringify({limit:Number(travelLimit)})}).then(result=>{setTravelLimit('');setStatus('Travel limit saved: '+result.limit+' steps');void onChanged?.()}).catch(e=>setStatus(e.message)).finally(()=>setPending(false))}}><label>Maximum travel (steps)<NumberInput min="1" step="1" required placeholder={String(limit)} value={travelLimit} onChange={e=>setTravelLimit(e.target.value)}/></label><button disabled={moving||!travelLimit}>Save travel limit</button></form>}<form onSubmit={e=>{e.preventDefault();move(Number(value))}}>
    {focuser&&current!==null&&limit>0&&<>
      <p>Current position {current} steps</p>
      <label>Step size<NumberInput min="1" max={maxIncrement} step="1" value={step}
        onChange={event=>setStep(event.target.value)}/></label>
      <div className="row">
        {([-1,1] as const).map(direction=><button key={direction} type="button" className="secondary focus-motion-button"
          disabled={!moving&&(!validStep||(direction<0?current<=0:current>=limit))}
          onContextMenu={event=>event.preventDefault()}
          onPointerDown={event=>{event.preventDefault();event.currentTarget.setPointerCapture(event.pointerId);void press(direction)}}
          onPointerUp={()=>release()} onPointerCancel={()=>release(true)} onLostPointerCapture={()=>release()}
          onKeyDown={event=>{if((event.key===' '||event.key==='Enter')&&!event.repeat){event.preventDefault();void press(direction)}}}
          onKeyUp={event=>{if(event.key===' '||event.key==='Enter'){event.preventDefault();release()}}}
          >{direction<0?'In':'Out'}</button>)}
      </div>
    </>}
    {focuser?<label>Absolute focus position<NumberInput required min="0" step="1"
      max={typeof reading.maxstep?.value==='number'?reading.maxstep.value:undefined}
      placeholder={String(reading.position?.value??'')} value={value} onChange={e=>setValue(e.target.value)}/></label>
    :rotator?<label>Rotator angle (°)<NumberInput required min="0" max="359.99" step="any"
      value={value} onChange={e=>setValue(e.target.value)}/></label>
    :<label>Filter slot<select required value={value} onChange={e=>setValue(e.target.value)}>
      <option value="">Choose a filter slot</option>
      {(reading.names.value as string[]).map((name,index)=><option key={index} value={index}>{index+1}. {name}</option>)}
    </select></label>}
    <button disabled={moving||value===''}>{focuser?'Move focuser':rotator?'Rotate camera':'Select filter'}</button>
    {focuser&&reading.canstop?.value===true&&<button type="button" className="danger" disabled={!moving||stopping}
      onClick={()=>{if(held.current)release(true);else void stopMove()}}>Stop focuser</button>}
    {focuser?<p className="accessory-status" role="status">{status}</p>:status&&<p role="status">{status}</p>}
  </form>
    {wheel&&Array.isArray(reading.names?.value)&&<FilterNameEditor key={path} api={api} names={reading.names.value as string[]}
      settings={Array.isArray(reading.filtersettings?.value)?reading.filtersettings.value as FilterSlot[]:[]}
      disabled={pending||current===null||current<0} save={async (names,filter_ids,positions)=>{
        await api(path+'/filter-names',{method:'PUT',body:JSON.stringify({names,filter_ids,positions})});
        await onChanged?.();
        window.dispatchEvent(new Event("astro-filter-names-changed"));
      }}/>}
  </>;
}

type FilterSlot={name:string;filter_id:number|null;position:number|null;narrowband:boolean};
type FilterItem={id:number;category:string;manufacturer:string;model:string;properties:{narrowband?:boolean}};

function FilterNameEditor({api,names,settings,disabled,save}:{
  api:<T>(path:string,init?:RequestInit)=>Promise<T>;names:string[];settings:FilterSlot[];disabled:boolean;
  save:(names:string[],ids:(number|null)[],positions:(number|null)[])=>Promise<void>;
}) {
  const [inventory,setInventory]=useState<FilterItem[]>([]);
  const [draft,setDraft]=useState<{id:string;position:string}[]|null>(null);
  const [busy,setBusy]=useState(false);
  const [open,setOpen]=useState(false);
  const [notice,setNotice]=useState('');
  const [error,setError]=useState('');
  const title=(item:FilterItem)=>[item.manufacturer,item.model].filter(Boolean).join(' ');
  useEffect(()=>{
    let active=true;
    const refresh=()=>void api<FilterItem[]>('/api/equipment').then(items=>{
      if(active)setInventory(items.filter(item=>item.category==='Filter'));
    }).catch(e=>{if(active)setError(e.message)});
    refresh();
    window.addEventListener('astro-equipment-changed',refresh);
    return()=>{active=false;window.removeEventListener('astro-equipment-changed',refresh)};
  },[api,open]);
  const slots=draft??names.map((name,index)=>{
    const saved=settings[index];
    const item=inventory.find(item=>item.id===saved?.filter_id)||inventory.find(item=>title(item).toLowerCase()===name.toLowerCase());
    return {id:item?String(item.id):name.toUpperCase()==='NONE'?'none':'',position:saved?.position==null?'':String(saved.position)};
  });
  function change(index:number,patch:Partial<{id:string;position:string}>){
    setDraft(slots.map((slot,i)=>i===index?{...slot,...patch}:slot));setNotice('');setError('');
  }
  return <details className="filter-editor-menu" open={open} onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary>Edit filter slots and focus positions</summary>
    <form onSubmit={async event=>{
      event.preventDefault();
      setBusy(true);setNotice('');setError('');
      try{
        await save(slots.map(slot=>slot.id==='none'?'NONE':title(inventory.find(item=>String(item.id)===slot.id)!)),
          slots.map(slot=>slot.id==='none'?null:Number(slot.id)),slots.map(slot=>slot.id==='none'||slot.position===''?null:Number(slot.position)));
        setDraft(null);setNotice('Filter slots and focus positions saved.');
      } catch(cause){setError(cause instanceof Error?cause.message:String(cause))}
      finally{setBusy(false)}
    }}>
      <fieldset className="filter-slots" disabled={disabled||busy}>
        <legend>{names.length} filter slots</legend>
        {slots.map((slot,index)=><div className="filter-slot" key={index}><label>Slot {index+1}
          <select required value={slot.id} onChange={event=>change(index,{id:event.target.value,position:''})}>
            <option value="">Choose filter ({names[index]})</option><option value="none">NONE</option>
            {inventory.map(item=><option key={item.id} value={item.id}>{title(item)}</option>)}
          </select>
        </label><label>Focus position (steps)<NumberInput min="0" max="100000000" step="1" disabled={!slot.id||slot.id==='none'} value={slot.position} onChange={e=>change(index,{position:e.target.value})}/></label></div>)}
        <p className="muted">Select filters from Equipment Database. NONE is an empty slot. Quick Run and Session Planner move to the saved absolute focus position when changing filters. Leave a position blank until measured.</p>
        <div className="row">
          <button disabled={slots.some(slot=>slot.id!=='none'&&!inventory.some(item=>String(item.id)===slot.id))}>Save filter settings</button>
          <button type="button" className="secondary" onClick={()=>{setDraft(null);setNotice('');setError('');setOpen(false)}}>Cancel</button>
        </div>
      </fieldset>
      {notice&&<p role="status">{notice}</p>}
      {error&&<p role="alert">{error}</p>}
    </form>
  </details>;
}
