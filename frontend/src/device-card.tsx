import {connectionLocation} from './mount-plan';
import {NumberInput} from './number-input';
import {PowerBox,PowerBoxSerial,type PowerChange,type PowerData} from './power-box';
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
  const [powerSaving,setPowerSaving]=useState(false);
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
      if(active)setReading(result.readings);
    }).catch(e=>{if(active)setError(e.message)});
    poll();
    const timer=setInterval(poll,2500);
    return ()=>{active=false;clearInterval(timer)};
  },[api,path,kind,visible]);
  async function send(action:string,body:unknown) {
    setBusy(true);setError('');
    try {
      const result=await api<{warnings?:string[]}>(path+'/'+action,{method:'PUT',body:JSON.stringify(body)});
      await refresh();
      if(result?.warnings?.length)setError(result.warnings.join(' · '));
    } catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  async function changePower(changes:PowerChange[]) {
    setPowerSaving(true);setError('');
    try {
      const status=await api<PowerData>(path+'/state',{method:'PUT',body:JSON.stringify({changes})});
      setReading(current=>({...current,powerstatus:{value:status,error:null}}));
      return true;
    } catch(e) {
      setError(e instanceof Error?e.message:String(e));
      return false;
    } finally {
      setPowerSaving(false);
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
      {canOperate&&<button className="secondary" disabled={busy||powerSaving} onClick={()=>void send('connection',{connected:!connected,location:kind==='telescope'&&!connected?connectionLocation():undefined})}>{connected?'Disconnect':'Connect'}</button>}
    </div>}
    {kind==='switch'&&canOperate&&reading&&!connected&&<PowerBoxSerial api={api} disabled={busy}
      port={typeof reading.serialport?.value==='string'?reading.serialport.value:''}
      save={port=>void send('serial',{port})}/>}
    {kind==='switch'&&<div hidden={!connected}>
      <PowerBox key={path} data={reading?.powerstatus?.value as PowerData|undefined}
        disabled={busy||!canOperate||!connected} saving={powerSaving} save={changePower}/>
    </div>}
    {connected&&reading&&<>
      {kind==='camera'&&<>
        {!dslr&&<><dl className="device-values">
          <div><dt>Sensor temperature</dt><dd>{typeof reading.ccdtemperature?.value==='number'?reading.ccdtemperature.value.toFixed(1)+' °C':reading.ccdtemperature?.error||'Unavailable'}</dd></div>
          {reading.canswitchcooler?.value===true&&<div><dt>Cooler</dt><dd>{reading.cooleron?.value===true?'On':reading.cooleron?.value===false?'Off':'Unavailable'}</dd></div>}
          {(reading.cansetccdtemperature?.value===true||reading.canswitchcooler?.value===true)&&<div><dt>Cooler power</dt><dd>{value('coolerpower','%')}</dd></div>}
          {reading.cansetccdtemperature?.value===true&&<div><dt>Cooling setpoint</dt><dd>{value('coolingsetpoint',' °C')}</dd></div>}
        </dl>
        {typeof reading.coolerpower?.value==='number'&&<progress aria-label="Cooler power" max={100} value={reading.coolerpower.value}/>}
        {canOperate&&(reading.cansetccdtemperature?.value===true||reading.canswitchcooler?.value===true)&&<Cooling api={api} path={path}
          canSet={reading.cansetccdtemperature?.value===true} canSwitch={reading.canswitchcooler?.value===true} setpoint={typeof reading.coolingsetpoint?.value==='number'?reading.coolingsetpoint.value:undefined} onChanged={refresh}/>}</>}
        <div className="camera-feature-switches">
          {!dslr&&typeof reading.auto_white_balance?.value==='boolean'&&<label className="check">
            <input type="checkbox" checked={reading.auto_white_balance.value} disabled={busy||!canOperate}
              onChange={e=>void send('camera-settings',{auto_white_balance:e.target.checked})}/>Auto white balance (JPEG preview)</label>}
          {typeof reading.antidew?.value==='boolean'&&<label className="check">
            <input type="checkbox" checked={reading.antidew.value} disabled={busy||!canOperate}
              onChange={e=>void send('camera-settings',{antidew:e.target.checked})}/>Enable anti-dew heater</label>}
        </div>
        {!dslr&&<small>White balance affects displayed previews only. The original FITS and SER pixels are preserved.</small>}
        {canOperate&&(typeof reading.gain?.value==='number'||typeof reading.offset?.value==='number'||
          (dslr&&Array.isArray(reading.isochoices?.value)&&reading.isochoices.value.length>0))&&<form onSubmit={e=>{
          e.preventDefault();void send('camera-settings',{gain:gain===''?null:+gain,offset:offset===''?null:+offset});
        }}>
          <div className="camera-parameters">
            {dslr&&Array.isArray(reading.isochoices?.value)&&reading.isochoices.value.length>0&&<label>ISO
              <select value={gain} onChange={e=>setGain(e.target.value)}><option value="">Current ISO</option>
                {(reading.isochoices.value as number[]).map(iso=><option key={iso} value={iso}>{iso}</option>)}
              </select></label>}
            {!dslr&&typeof reading.gain?.value==='number'&&<label>Gain<NumberInput min="0" step="1" placeholder={value('gain')} value={gain} onChange={e=>setGain(e.target.value)}/></label>}
            {typeof reading.offset?.value==='number'&&<label>Offset<NumberInput min="0" step="1" placeholder={value('offset')} value={offset} onChange={e=>setOffset(e.target.value)}/></label>}
          </div>
          <button type="submit" className="secondary" disabled={busy||(!gain&&!offset)}>Apply camera settings</button>
        </form>}
      </>}
      {kind==='telescope'&&<>
        <dl className="device-values"><div><dt>RA</dt><dd>{typeof reading.rightascension?.value==='number'?reading.rightascension.value.toFixed(4)+' h':value('rightascension',' h')}</dd></div>
          <div><dt>Declination</dt><dd>{typeof reading.declination?.value==='number'?reading.declination.value.toFixed(3)+'°':value('declination','°')}</dd></div>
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
        {kind==='filterwheel'&&<button type="button" className="secondary" onClick={()=>void refresh().then(()=>window.dispatchEvent(new Event("astro-filter-names-changed")))}>Refresh filter names</button>}
        {canOperate&&<AccessoryControls api={api} path={path} position={typeof savedSettings?.position==='number'?savedSettings.position:undefined} reading={reading} onChanged={refresh}/>}
      </>}
    </>}
    {error&&<p className="error-box" role="alert">{error}</p>}
  </>;
}
