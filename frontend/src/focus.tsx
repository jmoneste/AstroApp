import {flushPreferences,writePreference} from './profile-preferences';
import {NumberInput} from './number-input';
import {RefocusSettings} from './refocus-settings';
import {useEffect,useState} from 'react';
import {cameraName,useRigDevices} from './rig-state';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Star={x:number;y:number;hfd:number;fwhm:number;roundness:number;snr:number};
type Measurement=Star&{position:number;direction?:number};
type Status={state:string;action?:string;position?:number;camera?:number;focuser?:number;star?:Star|null;frame?:number;width?:number;height?:number;
  samples?:Measurement[];best?:number;error?:string;backlash_result?:{steps:number;recommended:number;outward_minimum:number;inward_minimum:number;fit_error:number}};
type Settings={fine:number;coarse:number;exposure:number;step:number;initial_steps:number;backlash:number;limit:string;reverse:boolean};
const defaults:Settings={fine:5,coarse:100,exposure:2,step:50,initial_steps:4,backlash:0,limit:'',reverse:false};
const terminal=['Idle','Stopped','Completed','Failed'];

function FocusCurve({samples,best,backlash=false}:{samples:Measurement[];best?:number;backlash?:boolean}){
  if(samples.length<2)return null;
  const xmin=Math.min(...samples.map(p=>p.position)),xmax=Math.max(...samples.map(p=>p.position));
  const ymin=Math.min(...samples.map(p=>p.hfd)),ymax=Math.max(...samples.map(p=>p.hfd));
  const x=(value:number)=>45+400*(value-xmin)/Math.max(1,xmax-xmin);
  const y=(value:number)=>125-100*(value-ymin)/Math.max(.1,ymax-ymin);
  const positions=[...samples].sort((a,b)=>a.position-b.position);
  return <section className="rig-device focus-curve"><h3>{backlash?"Backlash measurement curves":"Autofocus curve"}</h3>
    <svg role="img" aria-label="Half-flux diameter in pixels by focuser position" viewBox="0 0 480 162">
      {[ymin,(ymin+ymax)/2,ymax].map((value,index)=><g key={index}>
        <text x="2" y={y(value)+4} fill="currentColor" fontSize="11">{value.toFixed(2)}</text>
        <line x1="45" x2="445" y1={y(value)} y2={y(value)} stroke="#547078" strokeDasharray="3 3"/>
      </g>)}
      {best!=null&&<line x1={x(best)} x2={x(best)} y1="20" y2="128" stroke="#9ee3bd" strokeDasharray="4 4"/>}
      {(backlash?[1,-1]:[undefined]).map(direction=><polyline key={String(direction)} points={positions.filter(p=>p.direction===direction).map(p=>`${x(p.position)},${y(p.hfd)}`).join(' ')} fill="none" stroke={direction===-1?"#f9aa85":"#90cfda"}/>)}
      {positions.map((p,i)=><circle key={i} cx={x(p.position)} cy={y(p.hfd)} r="4" fill={p.direction===-1?"#f9aa85":"#9ee3bd"}><title>{p.position} steps · HFD {p.hfd.toFixed(2)} px</title></circle>)}
      <text x="45" y="150" fill="currentColor" fontSize="11">{xmin}</text>
      <text x="445" y="150" textAnchor="end" fill="currentColor" fontSize="11">{xmax}</text>
    </svg>
    {best!=null&&<p>Verified focus position <strong>{best} steps</strong></p>}
  </section>;
}

export function Focus({api,server,canOperate,visible=true,backlashOnly=false}:{api:Api;server?:number;canOperate:boolean;visible?:boolean;backlashOnly?:boolean}){
  const {rig,cameras,devices}=useRigDevices(api,server,visible);
  const [cameraId,setCameraId]=useState(0);
  const camera=cameras.find(device=>device.DeviceNumber===cameraId)||cameras[0];
  const focuser=devices.find(device=>device.DeviceType==='focuser'&&String(device.DeviceNumber)===rig.slots.eaf&&device.Connected);
  const [settings,setSettings]=useState<Settings>(()=>{
    try{return {...defaults,...JSON.parse(localStorage.getItem('astroapp.focus.settings')||'{}')}}catch{return defaults}
  });
  const [status,setStatus]=useState<Status>({state:'Idle'});
  const [reading,setReading]=useState<{position:number;maximum:number;temperature:number|null}>();
  const [error,setError]=useState('');
  const [pending,setPending]=useState(false);
  const [absolute,setAbsolute]=useState('');
  const [chosen,setChosen]=useState<{x:number;y:number}|null>(null);
  useEffect(()=>{if(visible)setSettings(old=>({...old,...JSON.parse(localStorage.getItem('astroapp.focus.settings')||'{}')}))},[visible]);
  function changeSettings(next:Settings){setSettings(next);writePreference('astroapp.focus.settings',JSON.stringify(next))}
  const [saved,setSaved]=useState('');
  async function applyBacklash(){
    setPending(true);setError('');setSaved('');
    try{
      await flushPreferences();
      const id=localStorage.getItem('astroapp.profile.id');
      if(!id)throw Error('Select a saved equipment profile first.');
      const result=await api<{backlash:number;settings:Partial<Settings>}>('/api/focus/apply-backlash/'+id,{method:'POST'});
      changeSettings({...settings,...result.settings,backlash:result.backlash});
      await flushPreferences();
      setSaved('Backlash compensation saved to profile and applied to autofocus.');
    }catch(e){setError(String(e))}finally{setPending(false)}
  }
  useEffect(()=>{
    if(!visible)return;
    let open=true;
    const refresh=()=>{
      void api<Status>('/api/focus').then(result=>{if(open)setStatus(result)}).catch(e=>{if(open)setError(e.message)});
      if(server&&focuser)void api<NonNullable<typeof reading>>(`/api/focus/devices?server=${server}&focuser=${focuser.DeviceNumber}`)
        .then(result=>{if(open)setReading(result)}).catch(()=>{if(open)setReading(undefined)});
    };
    refresh();const timer=setInterval(refresh,900);
    return ()=>{open=false;clearInterval(timer)};
  },[api,server,focuser?.DeviceNumber,visible]);
  const active=!terminal.includes(status.state);
  const applies=status.camera===camera?.DeviceNumber&&(status.focuser??null)===(focuser?.DeviceNumber??null);
  const frame=applies&&status.frame?status.frame:null;
  const star=applies?status.star:null;
  const disabled=!canOperate||pending||active||!camera;
  const movingDisabled=!canOperate||pending||!camera||!focuser||(active&&!(applies&&status.action==='loop'&&status.state!=='Stopping'));
  const sign=settings.reverse?-1:1;
  const valid=Number.isFinite(settings.exposure)&&settings.exposure>=.05&&settings.exposure<=30&&
    [settings.fine,settings.coarse,settings.step].every(n=>Number.isInteger(n)&&n>=1&&n<=10000)&&
    Number.isInteger(settings.initial_steps)&&settings.initial_steps>=1&&settings.initial_steps<=8&&
    Number.isInteger(settings.backlash)&&settings.backlash>=0&&settings.backlash<=10000&&
    (!settings.limit||Number.isInteger(+settings.limit)&&+settings.limit>=1);
  async function submit(action:string,step=settings.step,direction=sign){
    setPending(true);setError('');
    try{
      const data=await api<Status>(action==='stop'?'/api/focus/stop':'/api/focus/start',{method:'POST',body:action==='stop'?undefined:JSON.stringify({
        server,camera:camera?.DeviceNumber,focuser:focuser?.DeviceNumber,action,step,direction,exposure:settings.exposure,
        initial_steps:settings.initial_steps,backlash:settings.backlash,limit:settings.limit===''?null:+settings.limit,
        position:action==='goto'?+absolute:null,star_x:chosen?.x,star_y:chosen?.y,
      })});
      setStatus(old=>action==='stop'?{...old,state:data.state}:data);
    }catch(e){setError(e instanceof Error?e.message:String(e))}finally{setPending(false)}
  }
  return <div className="two">
    <section className="panel"><h2>{backlashOnly?"EAF Backlash Calculator":"Focus controls"}</h2>
      {!camera&&<p>Connect and assign an imaging camera in Profile management.</p>}{camera&&!focuser&&<p>Manual focus: adjust the telescope focus by hand while looping exposures.</p>}
      <label>Imaging camera<select disabled={active||!cameras.length} value={camera?.DeviceNumber??''} onChange={e=>{setCameraId(+e.target.value);setChosen(null)}}>
        {!cameras.length&&<option value="">No connected imaging camera</option>}
        {cameras.map(device=><option key={device.DeviceNumber} value={device.DeviceNumber}>{cameraName(rig,device)}</option>)}
      </select></label>
      <p>{focuser?.DeviceName}{reading&&` · ${reading.position} steps · limit ${reading.maximum} steps`}
        {reading?.temperature!=null&&` · ${reading.temperature.toFixed(1)} °C`}</p>
      {!backlashOnly&&<fieldset disabled={movingDisabled}><legend>Manual focus</legend>
        <div className="guide-settings">
          {([['fine','Fine step',1,10000],['coarse','Coarse step',1,10000],['limit','Travel limit (steps)',1,reading?.maximum]] as const).map(([key,label,min,max])=>
            <label key={key}>{label}<NumberInput min={min} max={max} step="1" value={settings[key]}
              onChange={e=>changeSettings({...settings,[key]:key==='limit'?e.target.value:Number(e.target.value)})}/></label>)}
        </div>
        <label className="check"><input type="checkbox" checked={settings.reverse} onChange={e=>changeSettings({...settings,reverse:e.target.checked})}/>Reverse direction</label>
        <div className="row focus-actions">
          {([['In · coarse',settings.coarse,-sign],['In · fine',settings.fine,-sign],['Out · fine',settings.fine,sign],['Out · coarse',settings.coarse,sign]] as const)
            .map(([label,step,direction])=><button key={label} className="secondary" disabled={movingDisabled||!valid} onClick={()=>void submit('move',step,direction)}>{label}</button>)}
        </div>
        <label>Go to position (steps)<NumberInput min="0" max={settings.limit?+settings.limit:reading?.maximum} step="1"
          value={absolute} onChange={e=>setAbsolute(e.target.value)}/></label>
        <button className="secondary" disabled={movingDisabled||!valid||absolute===''||+absolute<0||!Number.isInteger(+absolute)}
          onClick={()=>void submit('goto')}>Move and preview</button>
      </fieldset>}
      <fieldset disabled={active||!canOperate}><legend>{backlashOnly?"Measurement settings":"Autofocus"}</legend>
        <div className="guide-settings">
          {([['exposure','Exposure (seconds)',.05,30,'any'],['step','Autofocus step size',1,10000,1],
            ['initial_steps','Initial offset (steps × step size)',1,8,1],['backlash','Backlash (motor steps)',0,10000,1]] as const)
            .filter(([key])=>!backlashOnly||key!=='backlash').map(([key,label,min,max,step])=><label key={key}>{label}<NumberInput min={min} max={max} step={step}
              value={settings[key]} onChange={e=>changeSettings({...settings,[key]:Number(e.target.value)})}/></label>)}
        </div>
        <p className="muted">{backlashOnly?"Start from rough focus with visible stars. AstroApp takes exposures while moving in both directions, measures the difference between the focus curves and recommends overshoot in motor steps.":"Start from rough focus. AstroApp tracks one unsaturated star, measures both sides of focus, then verifies the best position."}</p>
        <button disabled={disabled||!focuser||!valid} onClick={()=>void submit(backlashOnly?'backlash':'autofocus')}>{backlashOnly?'Start EAF B/S calculation':'Start autofocus'}</button>
      </fieldset>
      {!backlashOnly&&<RefocusSettings canOperate={canOperate}/>}
      {backlashOnly&&applies&&status.backlash_result&&status.state==='Completed'&&<section className="rig-device"><h3>Backlash result</h3>
        <p>Measured backlash: {status.backlash_result.steps} steps</p>
        <p>Recommended autofocus compensation: <strong>{status.backlash_result.recommended} steps</strong></p>
        <p>Fit error: {status.backlash_result.fit_error} px HFD</p>
        <button disabled={!canOperate||pending||!localStorage.getItem('astroapp.profile.id')} onClick={()=>void applyBacklash()}>Apply to autofocus and save profile</button>
        {saved&&<p role="status">{saved}</p>}
      </section>}
    </section>
    <section className="panel"><h2>Focus preview</h2>
      <p role="status">{status.state}{status.position!=null&&applies?` · ${status.position} steps`:''}</p>
      {(error||status.error)&&<p className="error-box" role="alert">{error||status.error}</p>}
      <div className="row focus-actions">
        <button className="secondary" disabled={disabled||!valid} onClick={()=>void submit('preview')}>Take preview</button>
        <button className="secondary" disabled={disabled||!valid} onClick={()=>void submit('loop')}>Loop preview</button>
        <button className="danger" disabled={!active||pending||!canOperate} onClick={()=>void submit('stop')}>Stop</button>
        {chosen&&<button className="secondary" disabled={active} onClick={()=>setChosen(null)}>Auto-select star</button>}
      </div>
      {frame&&status.width&&status.height?<div className="guide-frame focus-preview-frame" onClick={event=>{
        if(active||!canOperate)return;
        const rect=event.currentTarget.getBoundingClientRect();
        setChosen({x:(event.clientX-rect.left)*status.width!/rect.width,y:(event.clientY-rect.top)*status.height!/rect.height});
      }}>
        <img src={'/api/focus/frame?t='+frame} alt="Focus exposure. Select a star to measure."/>
        {(chosen||star)&&<i style={{left:100*(chosen??star)!.x/status.width+'%',top:100*(chosen??star)!.y/status.height+'%'}}/>}
      </div>:<p>No focus preview yet.</p>}
      {frame&&(star?<div className="focus-star"><img src={'/api/focus/star?t='+frame} alt="Enlarged focus star"/><p>Star HFD <strong>{star.hfd.toFixed(2)} px</strong> · FWHM {star.fwhm.toFixed(2)} px · Roundness {(star.roundness*100).toFixed(0)}% · SNR {star.snr.toFixed(1)}</p></div>:
        <p>No usable star detected. Choose a bright, unsaturated star and adjust exposure.</p>)}
      {applies&&<FocusCurve samples={status.samples??[]} best={status.best} backlash={status.action==='backlash'}/>}
    </section>
  </div>;
}
