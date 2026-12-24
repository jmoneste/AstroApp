import {useEffect,useRef,useState} from 'react';

export function PlanetarySimulation(){
  const [running,setRunning]=useState(false);
  const [target,setTarget]=useState('planet');
  const [guiding,setGuiding]=useState(true);
  const [limb,setLimb]=useState(false);
  const [average,setAverage]=useState(1);
  const [deadband,setDeadband]=useState(3);
  const [correction,setCorrection]=useState(70);
  const [rate,setRate]=useState(.5);
  const [exposure,setExposure]=useState(10);
  const [focus,setFocus]=useState(0);
  const [result,setResult]=useState({dx:0,dy:0,error:0,pulses:0});
  const state=useRef({x:24,y:-16,t:0,dx:0,dy:0,pulses:0,elapsed:0});
  useEffect(()=>{
    if(!running)return;
    const timer=window.setInterval(()=>{
      const model=state.current,dt=.1;
      model.t+=dt;model.elapsed+=dt;
      model.x+=3*dt;model.y+=1.5*dt;
      const weight=1-Math.exp(-dt/average);
      model.dx+=weight*(model.x+2*Math.sin(14*model.t)-model.dx);
      model.dy+=weight*(model.y+2*Math.cos(12*model.t)-model.dy);
      const error=Math.hypot(model.dx,model.dy);
      if(guiding&&model.elapsed>=average&&error>deadband){
        model.elapsed=0;
        const amount=Math.min(correction/100,rate*30/error);
        model.x-=model.dx*amount;model.y-=model.dy*amount;model.pulses++;
      }
      setResult({dx:model.x,dy:model.y,error,pulses:model.pulses});
    },100);
    return()=>window.clearInterval(timer);
  },[running,guiding,average,correction,deadband,rate]);
  const x=240+result.dx,y=135+result.dy+(target==='sun'&&limb?98:0);
  const radius=target==='planet'?28:target==='moon'?88:120;
  const illumination=Math.min(1,.15+exposure/40);
  return <details className="panel"><summary>Local guiding simulation</summary>
    <p>Synthetic target and mount response. These controls operate only inside this simulation.</p>
    <div className="row"><button type="button" onClick={()=>setRunning(value=>!value)}>{running?'Pause simulation':'Start simulation'}</button>
      <button type="button" className="secondary" onClick={()=>{state.current={x:24,y:-16,t:0,dx:0,dy:0,pulses:0,elapsed:0};setResult({dx:24,dy:-16,error:0,pulses:0})}}>Reset drift</button></div>
    <label>Target<select value={target} onChange={e=>setTarget(e.target.value)}><option value="planet">Planet</option><option value="moon">Moon</option><option value="sun">Sun</option></select></label>
    <div className="guide-settings">
      {([
        ['Averaging window (s)',average,setAverage,.25,10,.25],['Deadband (px)',deadband,setDeadband,1,25,1],
        ['Correction per pulse (%)',correction,setCorrection,10,100,5],['Guide rate (×)',rate,setRate,.25,1,.25],
        ['Exposure (ms)',exposure,setExposure,1,100,1],['Focus offset (steps)',focus,setFocus,-100,100,1],
      ] as const).map(([label,value,set,min,max,step])=><label key={label}>{label} · {value}<input type="range" value={value}
        min={min} max={max} step={step} onChange={event=>set(Number(event.target.value))}/></label>)}
    </div>
    <label className="check"><input type="checkbox" checked={guiding} onChange={e=>setGuiding(e.target.checked)}/>Apply simulated corrections</label>
    {target==='sun'&&<label className="check"><input type="checkbox" checked={limb} onChange={e=>setLimb(e.target.checked)}/>Prominence view</label>}
    <svg viewBox="0 0 480 270" className="planetary-simulation" aria-label="Simulated target drift and guiding">
      <rect width="480" height="270" fill="#090f13"/>
      <g style={{opacity:illumination,filter:`blur(${Math.abs(focus)/24}px)`}}>
        <circle cx={x} cy={y} r={radius} fill={target==='sun'?(limb?'#0a0b10':'#d59243'):target==='moon'?'#acb8bb':'#ce9a80'}/>
        {target==='sun'&&limb&&<path d={`M ${x-50} ${y-109} Q ${x-29} ${y-161}, ${x-12} ${y-119}`} fill="none" stroke="#fff0cd" strokeWidth="4"/>}
        {target==='moon'&&[[-23,-35,13],[26,20,17],[-14,25,8],[43,-20,12]].map(([dx,dy,r])=><circle key={dx} cx={x+dx} cy={y+dy} r={r} fill="#79858e"/>)}
        {target==='planet'&&[-12,0,12].map(d=><line key={d} x1={x-22} x2={x+22} y1={y+d} y2={y+d} stroke="#936550" strokeWidth="4"/>)}
      </g>
      <circle cx="240" cy="135" r="34" fill="none" stroke="#ffae87" strokeDasharray="4 5"/>
      <circle cx={x} cy={y} r={radius+3} fill="none" stroke="#8bffe2"/>
    </svg>
    <p role="status">Averaged error {result.error.toFixed(1)} px · {result.pulses} simulated corrections · Relative detail {(1/(1+(focus/25)**2)).toFixed(2)}</p>
  </details>;
}
