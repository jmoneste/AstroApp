import {useEffect,useRef,useState} from 'react';

const ticks=Array.from({length:2000},(_,index)=>index+1).filter(value=>
  value<=50||value<=200&&value%5===0||value>200&&value%25===0);
const tickWidth=48;

export function ExposureRuler({value,disabled,onChange}:{value:number;disabled:boolean;onChange:(value:number)=>void}){
  const dialog=useRef<HTMLDialogElement>(null);
  const rail=useRef<HTMLDivElement>(null);
  const lastIndex=useRef(0);
  const [open,setOpen]=useState(false);
  useEffect(()=>{
    if(disabled)dialog.current?.close();
  },[disabled]);
  function openRuler(){
    dialog.current?.showModal();
    setOpen(true);
    const nearest=ticks.reduce((best,tick,index)=>Math.abs(tick-value)<Math.abs(ticks[best]-value)?index:best,0);
    lastIndex.current=nearest;
    if(rail.current)rail.current.scrollLeft=nearest*tickWidth;
  }
  return <>
    <button type="button" className="secondary" disabled={disabled} onClick={openRuler}>Exposure · {value} ms</button>
    <dialog ref={dialog} className="video-dialog exposure-ruler" onClose={()=>setOpen(false)} aria-labelledby="exposure-ruler-title">
      <div className="row"><h3 id="exposure-ruler-title">Exposure</h3>
        <button type="button" className="secondary" onClick={()=>dialog.current?.close()}>Done</button></div>
      <div className="row exposure-ruler-value">
        <button type="button" className="secondary" aria-label="Decrease exposure by 1 ms" disabled={value<=1} onClick={()=>onChange(value-1)}>−</button>
        <output>{value} ms</output>
        <button type="button" className="secondary" aria-label="Increase exposure by 1 ms" disabled={value>=2000} onClick={()=>onChange(value+1)}>+</button>
      </div>
      <div className="exposure-ruler-track">
        <div ref={rail} className="exposure-ruler-scroll" aria-label="Exposure presets in milliseconds" onScroll={event=>{
          const index=Math.max(0,Math.min(ticks.length-1,Math.round(event.currentTarget.scrollLeft/tickWidth)));
          if(index===lastIndex.current)return;
          lastIndex.current=index;
          if(open&&ticks[index]!==value)onChange(ticks[index]);
        }}>
          {ticks.map(tick=><button type="button" key={tick} tabIndex={-1} aria-pressed={tick===value} onClick={event=>{
            onChange(tick);
            event.currentTarget.scrollIntoView({block:'nearest',inline:'center'});
          }}><span>{tick}</span></button>)}
        </div>
      </div>
    </dialog>
  </>;
}
