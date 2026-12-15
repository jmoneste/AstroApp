import {NumberInput} from './number-input';
import {useEffect,useState} from 'react';

export function AccessoryControls({api,path,reading,onChanged,position}:{
  api:<T>(path:string,init?:RequestInit)=>Promise<T>;path:string;
  position?:number;
  onChanged?:()=>Promise<void>;
  reading:Record<string,{value:unknown;error:string|null}>;
}) {
  const [value,setValue]=useState(()=>position===undefined||position<0?'':String(position));
  useEffect(()=>setValue(position===undefined||position<0?'':String(position)),[position]);
  const [pending,setPending]=useState(false);
  const [status,setStatus]=useState('');
  const focuser=path.includes('/focuser/');
  const wheel=path.includes('/filterwheel/');
  const rotator=path.includes('/rotator/');
  if(reading.connected?.value!==true||
    !(focuser&&reading.absolute?.value===true||wheel&&Array.isArray(reading.names?.value)||rotator&&typeof reading.position?.value==='number'))return null;
  function move(position:number) {
    setPending(true);setStatus('');
    void api<{position:number}>(path+'/position',{method:'PUT',body:JSON.stringify({position})})
      .then(result=>setStatus(`Position verified: ${result.position}`))
      .catch(error=>setStatus(error.message))
      .finally(()=>setPending(false));
  }
  const current=typeof reading.position?.value==='number'?reading.position.value:null;
  const limit=typeof reading.maxstep?.value==='number'?reading.maxstep.value:0;
  return <><form onSubmit={e=>{e.preventDefault();move(Number(value))}}>
    {focuser&&current!==null&&limit>0&&<div className="row">
      <button type="button" className="secondary" disabled={pending||current<50} onClick={()=>move(current-50)}>In · 50 steps</button>
      <button type="button" className="secondary" disabled={pending||current+50>limit} onClick={()=>move(current+50)}>Out · 50 steps</button>
    </div>}
    {focuser?<label>Absolute focus position<NumberInput required min="0" step="1"
      max={typeof reading.maxstep?.value==='number'?reading.maxstep.value:undefined}
      placeholder={String(reading.position?.value??'')} value={value} onChange={e=>setValue(e.target.value)}/></label>
    :rotator?<label>Rotator angle (°)<NumberInput required min="0" max="359.99" step="any"
      value={value} onChange={e=>setValue(e.target.value)}/></label>
    :<label>Filter slot<select required value={value} onChange={e=>setValue(e.target.value)}>
      <option value="">Choose a filter slot</option>
      {(reading.names.value as string[]).map((name,index)=><option key={index} value={index}>{index+1}. {name}</option>)}
    </select></label>}
    <button disabled={pending||value===''}>{pending?'Waiting for device…':focuser?'Move focuser':rotator?'Rotate camera':'Select filter'}</button>
    {status&&<p role="status">{status}</p>}
  </form>
    {wheel&&Array.isArray(reading.names?.value)&&<FilterNameEditor key={path} names={reading.names.value as string[]}
      offsets={Array.isArray(reading.focusoffsets?.value)?reading.focusoffsets.value as number[]:[]}
      disabled={pending||current===null||current<0} save={async (names,offsets)=>{
        await api(path+'/filter-names',{method:'PUT',body:JSON.stringify({names,offsets})});
        await onChanged?.();
      }}/>}
  </>;
}

function FilterNameEditor({names,offsets,disabled,save}:{
  names:string[];offsets:number[];disabled:boolean;save:(names:string[],offsets:number[])=>Promise<void>;
}) {
  const [draft,setDraft]=useState<string[]|null>(null);
  const [busy,setBusy]=useState(false);
  const [draftOffsets,setDraftOffsets]=useState<number[]|null>(null);
  const focus=names.map((_,index)=>draftOffsets?.[index]??offsets[index]??0);
  const [notice,setNotice]=useState('');
  const [error,setError]=useState('');
  const slots=draft?.length===names.length?draft:names;
  return <details>
    <summary>Edit filter names and focus offsets</summary>
    <form onSubmit={async event=>{
      event.preventDefault();
      setBusy(true);setNotice('');setError('');
      try{await save(slots.map(name=>name.trim()),focus);setDraft(null);setDraftOffsets(null);setNotice('Filter names and offsets saved.')}
      catch(cause){setError(cause instanceof Error?cause.message:String(cause))}
      finally{setBusy(false)}
    }}>
      <fieldset className="filter-slots" disabled={disabled||busy}>
        <legend>{names.length} filter slots</legend>
        {slots.map((name,index)=><div className="filter-slot" key={index}><label>Slot {index+1}
          <input required maxLength={64} value={name} onChange={event=>{
            const next=[...slots];next[index]=event.target.value;setDraft(next);setNotice('');setError('');
          }}/>
        </label><label>Focus offset (steps)<NumberInput step="1" value={focus[index]} onChange={e=>{
          const next=[...focus];next[index]=Number(e.target.value);setDraftOffsets(next);
        }}/></label></div>)}
        <button disabled={slots.some(name=>!name.trim())}>Save filter settings</button>
      </fieldset>
      {notice&&<p role="status">{notice}</p>}
      {error&&<p role="alert">{error}</p>}
    </form>
  </details>;
}
