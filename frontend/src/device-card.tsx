import {PowerBox,PowerBoxSerial} from './power-box';
import {useEffect,useState} from 'react';
import {Cooling} from './cooling';
import {AccessoryControls} from './accessories';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Readings=Record<string,{value:unknown;error:string|null}>;

export function DeviceControls({api,path,kind,dslr=false,canOperate,openMount,visible=true,savedSettings,profileId,guideRate,onGuideRate}:{
  api:Api;path:string;kind:string;dslr?:boolean;canOperate:boolean;visible?:boolean;openMount:()=>void;savedSettings?:Record<string,unknown>;profileId?:string|null;guideRate?:number;onGuideRate?:(rate:number)=>void;
}) {
  const [reading,setReading]=useState<Readings>();
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [powerPending,setPowerPending]=useState<Set<string>>(new Set());
  const [gain,setGain]=useState('');
  const [offset,setOffset]=useState(()=>typeof savedSettings?.offset==='number'?String(savedSettings.offset):'');
  useEffect(()=>{
    setGain('');
    setOffset(typeof savedSettings?.offset==='number'?String(savedSettings.offset):'');
  },[savedSettings]);
  const refresh=()=>api<{readings:Readings}>(path).then(result=>{setReading(result.readings);setError('')});
  useEffect(()=>{
    if(!visible)return;
    let active=true;
    const poll=()=>void api<{readings:Readings}>(path).then(result=>{
      if(active){setReading(result.readings);if(kind!=='switch')setError('')}
    }).catch(e=>{if(active)setError(e.message)});
    poll();
    const timer=setInterval(poll,2500);
    return ()=>{active=false;clearInterval(timer)};
  },[api,path,kind,visible]);
  async function send(action:string,body:unknown) {
    setBusy(true);setError('');
    try {
      await api(path+'/'+action,{method:'PUT',body:JSON.stringify(body)});
      await refresh();
    } catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  async function changePower(bank:'dc'|'usb'|'restore',channel:string,enabled:boolean) {
    const key=channel||bank;
    setPowerPending(current=>new Set(current).add(key));
    setError('');
    try {
      await api(path+'/state',{method:'PUT',body:JSON.stringify({bank,channel,enabled})});
      const result=await api<{readings:Readings}>(path);
      setReading(result.readings);
    } catch(e) {
      setError(e instanceof Error?e.message:String(e));
    } finally {
      setPowerPending(current=>{
        const next=new Set(current);next.delete(key);return next;
      });
    }
  }
  async function mountRate(kind:'tracking'|'guiding', body:{mode:string}|{rate:number}) {
    setBusy(true);setError('');
    try {
      const [, , , server, , , number]=path.split('/');
      await api('/api/acquisition/mount/rate/'+server+'/'+number+'/'+kind,{method:'PUT',body:JSON.stringify(body)});
      if('rate' in body){
        if(profileId)await api('/api/profiles/'+profileId+'/guide-rate',{method:'PUT',body:JSON.stringify(body)});
        onGuideRate?.(body.rate);
      }
      await refresh();
    }catch(error){setError(String(error))}finally{setBusy(false)}
  }
  const motion=reading?.motioncontrols?.value as {tracking_modes:string[];tracking_mode:string|null;guide_rates:number[];guide_rate:number|null}|undefined;
  const connected=reading?.connected?.value===true;
  const value=(key:string,unit='')=>{
    const item=reading?.[key];
    return item?.error||item?.value==null?'Unavailable':`${item.value}${unit}`;
  };
  return <>
    {reading&&<div className="row">
      <span className="device-status" data-connected={connected}>{connected?'Connected':'Disconnected'}</span>
      {canOperate&&<button className="secondary" disabled={busy||powerPending.size>0} onClick={()=>void send('connection',{connected:!connected})}>{connected?'Disconnect':'Connect'}</button>}
    </div>}
    {kind==='switch'&&canOperate&&reading&&!connected&&<PowerBoxSerial api={api} disabled={busy}
      port={typeof reading.serialport?.value==='string'?reading.serialport.value:''}
      save={port=>void send('serial',{port})}/>}
    {kind==='switch'&&connected&&reading?.powerstatus?.value!=null&&
      <PowerBox data={reading.powerstatus.value as Parameters<typeof PowerBox>[0]['data']} disabled={busy||!canOperate} pending={powerPending}
        save={(bank,channel,enabled)=>void changePower(bank,channel,enabled)}/>}
    {connected&&reading&&<>
      {kind==='camera'&&<>
        {!dslr&&<><dl className="device-values">
          <div><dt>Sensor temperature</dt><dd>{typeof reading.ccdtemperature?.value==='number'?reading.ccdtemperature.value.toFixed(1)+' °C':reading.ccdtemperature?.error||'Unavailable'}</dd></div>
          <div><dt>Cooler</dt><dd>{reading.cooleron?.value===true?'On':reading.cooleron?.value===false?'Off':'Unavailable'}</dd></div>
          <div><dt>Cooler power</dt><dd>{value('coolerpower','%')}</dd></div>
          <div><dt>Cooling setpoint</dt><dd>{value('coolingsetpoint',' °C')}</dd></div>
        </dl>
        {typeof reading.coolerpower?.value==='number'&&<progress aria-label="Cooler power" max={100} value={reading.coolerpower.value}/>}
        {canOperate&&(reading.cansetccdtemperature?.value===true||reading.canswitchcooler?.value===true)&&<Cooling api={api} path={path}
          canSet={reading.cansetccdtemperature?.value===true} canSwitch={reading.canswitchcooler?.value===true} setpoint={typeof reading.coolingsetpoint?.value==='number'?reading.coolingsetpoint.value:undefined} onChanged={refresh}/>}</>}
        {canOperate&&(typeof reading.gain?.value==='number'||typeof reading.offset?.value==='number'||
          (dslr&&Array.isArray(reading.isochoices?.value)&&reading.isochoices.value.length>0))&&<form onSubmit={e=>{
          e.preventDefault();void send('camera-settings',{gain:gain===''?null:+gain,offset:offset===''?null:+offset});
        }}>
          <div className="camera-parameters">
            {dslr&&Array.isArray(reading.isochoices?.value)&&reading.isochoices.value.length>0&&<label>ISO
              <select value={gain} onChange={e=>setGain(e.target.value)}><option value="">Current ISO</option>
                {(reading.isochoices.value as number[]).map(iso=><option key={iso} value={iso}>{iso}</option>)}
              </select></label>}
            {!dslr&&typeof reading.gain?.value==='number'&&<label>Gain<input type="number" min="0" step="1" placeholder={value('gain')} value={gain} onChange={e=>setGain(e.target.value)}/></label>}
            {typeof reading.offset?.value==='number'&&<label>Offset<input type="number" min="0" step="1" placeholder={value('offset')} value={offset} onChange={e=>setOffset(e.target.value)}/></label>}
          </div>
          <button type="submit" className="secondary" disabled={busy||(!gain&&!offset)}>Apply camera settings</button>
        </form>}
      </>}
      {kind==='telescope'&&<>
        <dl className="device-values"><div><dt>RA</dt><dd>{value('rightascension',' h')}</dd></div>
          <div><dt>Declination</dt><dd>{value('declination','°')}</dd></div>
          <div><dt>Tracking</dt><dd>{reading.tracking?.value===true?'On':reading.tracking?.value===false?'Off':'Unavailable'}</dd></div></dl>
        {canOperate&&motion&&<div className="mount-card-rates">
          <label>Tracking mode<select disabled={busy||!motion.tracking_modes.length} value={motion.tracking_mode??''}
            onChange={e=>void mountRate('tracking',{mode:e.target.value})}><option value="" disabled>Select mode</option>
            {motion.tracking_modes.map(mode=><option key={mode} value={mode}>{mode[0].toUpperCase()+mode.slice(1)}</option>)}
          </select></label>
          <label>Guiding rate<select disabled={busy||!motion.guide_rates.length} value={motion.guide_rate??guideRate??.5}
            onChange={e=>void mountRate('guiding',{rate:+e.target.value})}>
            {motion.guide_rates.map(rate=><option key={rate} value={rate}>{rate}×</option>)}
          </select></label>
        </div>}
        <div className="row">
          {canOperate&&typeof reading.tracking?.value==='boolean'&&reading.atpark?.value!==true&&
            <button className="secondary" disabled={busy||reading.slewing?.value===true}
              onClick={()=>void send('state',{action:reading.tracking.value?'tracking-off':'tracking-on'})}>{reading.tracking.value?'Stop tracking':'Start tracking'}</button>}
          <button className="secondary" onClick={openMount}>GoTo and manual mount control</button>
        </div>
      </>}
      {['focuser','filterwheel','rotator'].includes(kind)&&<>
        <dl className="device-values"><div><dt>{kind==='filterwheel'?'Active filter':'Current position'}</dt><dd>{
          kind==='filterwheel'&&Array.isArray(reading.names?.value)&&typeof reading.position?.value==='number'
            ?reading.names.value[reading.position.value]??'Moving'
            :value('position',kind==='rotator'?'°':'')
        }</dd></div>{kind==='focuser'&&<div><dt>Temperature</dt><dd>{value('temperature',' °C')}</dd></div>}</dl>
        {canOperate&&<AccessoryControls api={api} path={path} position={typeof savedSettings?.position==='number'?savedSettings.position:undefined} reading={reading} onChanged={refresh}/>}
      </>}
    </>}
    {error&&<p className="error-box" role="alert">{error}</p>}
  </>;
}
