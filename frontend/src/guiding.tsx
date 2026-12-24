import {writePreference} from './profile-preferences';
import {GuidingLogs} from './guiding-logs';
import {NumberInput} from './number-input';
import {useEffect,useId,useRef,useState} from 'react';
import {useRigDevices} from './rig-state';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type DitherSettings={dither_enabled?:boolean;dither_pixels?:number;dither_stability?:number;dither_settle?:number;
  dither_timeout?:number;dither_timeout_action?:'continue'|'halt';dither_every?:number;dither_ra_only?:boolean};
type Profile=DitherSettings&{id?:number;calibration_saved?:boolean;calibration_created?:number|null;name:string;camera:number;mount:number;focal_length:number;exposure:number;binning:number;roi_x?:number;roi_y?:number;roi_width?:number;roi_height?:number;gain?:number;offset?:number;
  max_ra_ms?:number;max_dec_ms?:number;settle_arcsec?:number;restore_calibration?:boolean;use_darks?:boolean;aggressiveness_ra?:number;aggressiveness_dec?:number;
  measure_backlash?:boolean;multi_star:boolean;assume_dec_orthogonal?:boolean;reverse_dec_after_flip?:boolean;
  ra_hysteresis?:number;resist_fast_switch?:boolean;search_radius?:number;auto_exposure:boolean;min_exposure:number;max_exposure:number;snr_target:number;
  ra_algorithm:string;dec_algorithm:string;dec_mode:string;calibration_ms:number;calibration_dec_ms?:number;calibration_steps:number;dec_backlash_ms:number;
  min_move:number;max_pulse:number;period:number;settle_pixels:number;settle_seconds:number;settle_timeout:number;frame_delay:number;timeout:number};
type Status={calibration_verified?:boolean;tracking_only?:boolean;no_stars_seconds?:number;backlash_ms:number|null;dark:string|null;session:number|null;state:string;profile:number;error:string;profiles:Profile[];calibrated:boolean;scale:number|null;frame_stamp:number;width:number;height:number;
  stars:{x:number;y:number;snr:number;hfd:number;fwhm:number}[];history:{utc:number;ra:number;dec:number;snr:number;ra_ms:number;dec_ms:number;ra_correction?:number;dec_correction?:number}[];
  calibration_result?:{ra_ms:number;dec_ms:number;steps:number;saved:boolean;ra_steps?:number;dec_steps?:number;
    ra_rate?:number;dec_rate?:number;rate_ratio?:number;expected_rate_ratio?:number|null;ra_angle?:number;dec_angle?:number;orthogonality_error?:number;backlash_ms?:number;
    warnings?:string[];declination?:number;guide_rate?:number;scale?:number};
  guide_stars?:{x:number;y:number;primary:boolean;lost:boolean}[];promotions?:number;
  rms:{ra:number|null;dec:number|null};calibration:{axis:number;step:number;x:number;y:number}[]};
const initial:Profile={name:'',camera:0,mount:0,focal_length:200,exposure:1.5,binning:1,multi_star:true,auto_exposure:false,
  min_exposure:.2,max_exposure:5,snr_target:25,ra_algorithm:'hysteresis',dec_algorithm:'resist',dec_mode:'auto',
  calibration_ms:600,calibration_steps:12,dec_backlash_ms:0,min_move:.2,max_pulse:2500,period:480,
  aggressiveness_ra:.7,aggressiveness_dec:1,ra_hysteresis:.1,resist_fast_switch:true,search_radius:15,
  assume_dec_orthogonal:false,reverse_dec_after_flip:true,
  settle_pixels:1.5,settle_seconds:6,settle_timeout:60,frame_delay:.1,timeout:20};
const numeric=[['focal_length','Guide scope focal length (mm)',1,20000],['exposure','Guide exposure (s)',.05,20],
  ['gain','Gain',0,65535],['max_ra_ms','Max RA correction (ms)',25,5000],['max_dec_ms','Max DEC correction (ms)',25,5000],
  ['search_radius','Search region (px)',5,75],
  ['settle_arcsec','Stability tolerance (arcsec)',.1,30],['settle_seconds','Stability duration (s)',1,30],
  ['settle_timeout','Stability timeout (s)',10,180]] as const;
export function Guiding({api,server,canOperate,visible=true,settingsOnly=false,guideFocalLength,onSettingsSaved,formId}:{
  api:Api;server?:number;canOperate:boolean;visible?:boolean;settingsOnly?:boolean;
  guideFocalLength?:number;onSettingsSaved?:(id:number)=>void;formId?:string}){
  const {rig,devices,ready}=useRigDevices(api,server,visible);
  const [useCurrentPier,setUseCurrentPier]=useState(()=>localStorage.getItem('astroapp.guiding.current-pier')==='true');
  const [status,setStatus]=useState<Status>();
  const [profile,setProfile]=useState<Profile>(initial);
  const [profileId,setProfileId]=useState(()=>Number(localStorage.getItem('astroapp.guide.profile'))||0);
  const [creating,setCreating]=useState(false);
  useEffect(()=>{
    if(!visible)return;
    const id=rig.guidingProfile??(Number(localStorage.getItem('astroapp.guide.profile'))||0);
    if(id){setProfileId(id);setCreating(false)}
  },[visible,rig.guidingProfile]);
  function selectProfile(id:number){
    setProfileId(id);
    setCreating(!id);
    if(id)localStorage.setItem('astroapp.guide.profile',String(id));

  }
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [capped,setCapped]=useState(false);
  const [darkCount,setDarkCount]=useState(5);
  const [zoom,setZoom]=useState(1);
  const [black,setBlack]=useState(0);
  const [white,setWhite]=useState(100);
  const [gamma,setGamma]=useState(1);
  const filterId=useId();
  const viewport=useRef<HTMLDivElement>(null);
  const transfer=Array.from({length:96},(_,i)=>
    Math.pow(Math.max(0,Math.min(1,(100*i/95-black)/(white-black))),1/gamma).toFixed(4)).join(' ');
  const [selection,setSelection]=useState<{x:number;y:number}|null>(null);
  const guide=devices.find(device=>device.DeviceType==='camera'&&!device.DSLR&&device.DeviceNumber===Number(rig.slots.guide));
  const mount=Number(rig.slots.mount);
  const mountDevice=devices.find(device=>device.DeviceType==='telescope'&&device.DeviceNumber===mount);
  const onstep=mountDevice?.DeviceName==='LX200 OnStep';
  const available=status?.profiles.filter(p=>p.camera===guide?.DeviceNumber&&p.mount===mount)??[];
  const active=status&& !['Idle','Error'].includes(status.state);
  const refresh=()=>api<Status>('/api/guiding').then(setStatus);
  useEffect(()=>{
    if(!visible)return;
    void refresh().catch(e=>setError(e.message));
    const timer=setInterval(()=>void refresh().catch(e=>setError(e.message)),1500);
    return ()=>clearInterval(timer);
  },[api,visible]);
  async function run(action:string,values:unknown={}){
    setBusy(true);setError('');
    try{
      return await api<{id?:number}>('/api/guiding/'+action,{method:'POST',body:JSON.stringify(values)});
    }catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false);await refresh().catch(()=>{})}
  }
  const selectedProfile=creating?undefined:available.find(item=>item.id===profileId)
    ??available.find(item=>item.id===status?.profile)??available[0];
  useEffect(()=>{
    if(selectedProfile?.id&&selectedProfile.id!==profileId){
      setProfileId(selectedProfile.id);
      localStorage.setItem('astroapp.guide.profile',String(selectedProfile.id));
    }
  },[selectedProfile?.id,profileId]);
  const draft=profile.camera===guide?.DeviceNumber&&profile.mount===mount?profile:selectedProfile??{...initial};
  const useProfile=guideFocalLength?{...draft,focal_length:guideFocalLength}:draft;
  const stepProfileId=selectedProfile?.id;
  const [calibrationStep,setCalibrationStep]=useState<{id:number;ra_ms:number;dec_ms:number;scale?:number;guide_rate?:number;declination?:number}>();
  useEffect(()=>{
    if(!visible||!stepProfileId||!guide?.Connected||!ready)return;
    let active=true;
    const update=()=>void api<{ra_ms:number;dec_ms:number;scale?:number;guide_rate?:number;declination?:number}>(`/api/guiding/calibration/step/${stepProfileId}`)
      .then(value=>{if(active)setCalibrationStep({...value,id:stepProfileId})})
      .catch(()=>{if(active)setCalibrationStep(undefined)});
    update();
    const timer=setInterval(update,3000);
    return ()=>{active=false;clearInterval(timer)};
  },[api,stepProfileId,guide?.Connected,ready,visible]);
  const calculatedStep=status?.profile===stepProfileId&&active&&status?.calibration_result
    ?status.calibration_result
    :guide?.Connected&&ready&&calibrationStep?.id===stepProfileId?calibrationStep:undefined;
  const [showCorrections,setShowCorrections]=useState(true);
  const [windowSize,setWindowSize]=useState(50);
  const [graphStart,setGraphStart]=useState(0);
  const handle=(next:Partial<Profile>)=>setProfile({...useProfile,camera:guide?.DeviceNumber??0,mount,...next});
  const disabled=!canOperate||busy;
  const history=(status?.history??[]).filter(step=>step.utc>graphStart).slice(-windowSize);
  const scale=Math.max(1,Math.ceil(Math.max(0,...history.flatMap(step=>[Math.abs(step.ra),Math.abs(step.dec),
    ...(showCorrections?[Math.abs(step.ra_correction??0),Math.abs(step.dec_correction??0)]:[])]))));
  const horizontal=(i:number)=>45+i*430/Math.max(1,history.length-1);
  const vertical=(value:number)=>76-value*60/scale;
  const graph=(axis:'ra'|'dec')=>history.map((step,i)=>`${horizontal(i)},${vertical(step[axis])}`).join(' ');
  const recent=history[history.length-1];
  const rms=(axis:'ra'|'dec')=>Math.sqrt(history.reduce((sum,step)=>sum+step[axis]**2,0)/Math.max(1,history.length));
  return <>
    {!settingsOnly&&<section className="panel"><h2>Guiding</h2>
      <p role="status">{status?.state??'Connecting'} · {guide?.DeviceName??'Assign a guide camera in Profile management → Guide Camera'}</p>
      {status?.state==='Guiding'&&status.calibration_verified===false&&!status.tracking_only&&<p role="status">Checking the saved calibration against the mount’s response before guiding.</p>}
      {status?.tracking_only&&status.state!=='Error' &&<p role="alert" className="error-box">No usable guide stars. Tracking only. After 30 minutes acquisition stops and the mount parks or goes home ({Math.floor((status.no_stars_seconds??0)/60)} minutes elapsed).</p>}
      {(error||status?.error)&&<p role="alert" className="error-box">{error||status?.error}</p>}
      {status && status.frame_stamp > 0 && <>
        <div className="guide-settings">
          <label>Zoom<input type="range" min="1" max="4" step=".25" value={zoom} onChange={e=>setZoom(+e.target.value)}/></label>
          <label>Black point<input type="range" min="0" max={white-1} value={black} onChange={e=>setBlack(+e.target.value)}/></label>
          <label>White point<input type="range" min={black+1} max="100" value={white} onChange={e=>setWhite(+e.target.value)}/></label>
          <label>Gamma<input type="range" min=".25" max="4" step=".05" value={gamma} onChange={e=>setGamma(+e.target.value)}/></label>
        </div>
        <div className="row"><button className="secondary" onClick={()=>{setBlack(0);setWhite(100);setGamma(1)}}>Auto stretch</button>
          <button className="secondary" onClick={()=>setZoom(1)}>Fit image</button>
          <button className="secondary" onClick={()=>void viewport.current?.requestFullscreen?.().catch(e=>setError(e.message))}>Full screen</button>
        </div>
        <svg aria-hidden="true" width="0" height="0"><defs><filter id={filterId} colorInterpolationFilters="sRGB">
          <feComponentTransfer><feFuncR type="table" tableValues={transfer}/><feFuncG type="table" tableValues={transfer}/>
            <feFuncB type="table" tableValues={transfer}/></feComponentTransfer>
        </filter></defs></svg>
        <div className="guide-viewport" ref={viewport}><div className="guide-frame" style={{width:zoom*100+'%'}} onClick={event=>{
        if(disabled||!['Looping','Idle'].includes(status.state))return;
        const bounds=event.currentTarget.getBoundingClientRect();
        const point={x:(event.clientX-bounds.left)/bounds.width*status.width,y:(event.clientY-bounds.top)/bounds.height*status.height};
        setSelection(point); void run('select',point);
      }}>
        <img src={'/api/guiding/frame/jpeg?t='+status.frame_stamp} style={{filter:`url(#${filterId}) brightness(var(--preview-brightness,1))`}} alt="Last guide exposure"/>
        {(status.guide_stars?.length?status.guide_stars:status.stars.slice(0,8).map(star=>({...star,primary:false,lost:false})))
          .map((star,index)=><i key={index} aria-hidden="true" className={star.primary?'guide-primary':star.lost?'guide-lost':undefined}
            title={star.primary?'Primary guide star':'Backup guide star'}
            style={{left:100*star.x/status.width+'%',top:100*star.y/status.height+'%'}}/>)}
        {selection&&<b aria-hidden="true" style={{left:100*selection.x/status.width+'%',top:100*selection.y/status.height+'%'}}>+</b>}
      </div></div><p><a href="/api/guiding/frame/fits">Download guide FITS</a></p></>}
      {rig.guidingDisabled?<p role="status">Guiding is off because the profile’s guide scope is set to None.</p>:
        !useProfile.id&&<p role="status">Save a guiding profile under Guide Camera to enable Loop.</p>}
      <div className="row">
        {([['loop','Loop'],['start','Start guiding']] as const).map(([action,label])=>
          <button key={action} className="secondary" disabled={disabled||rig.guidingDisabled||!!active||!useProfile.id||!guide?.Connected||(action!=='loop'&&!ready)}
            onClick={()=>void run(action,{profile:useProfile.id})}>{label}</button>)}
        {['Guiding','Paused'].includes(status?.state??'')&&<button className="secondary" disabled={disabled}
          onClick={()=>void run(status?.state==='Paused'?'resume':'pause')}>{status?.state==='Paused'?'Resume':'Pause'}</button>}
        <button className="danger" disabled={disabled||!active} onClick={()=>void run('stop')}>Stop</button>
      </div>
      {status?.session&&<p><a href={`/api/guiding/sessions/${status.session}/csv`}>Download guiding session CSV</a></p>}
      <section className="rig-device"><h3>Guiding Assistant</h3>
        <p>AstroApp uses the saved observing location to point near the meridian on the celestial equator. It measures West and North motion and saves the calibration to this profile.</p>
        <label className="check"><input type="checkbox" checked={useCurrentPier} disabled={!!active} onChange={event=>{
          setUseCurrentPier(event.target.checked);
          writePreference('astroapp.guiding.current-pier',String(event.target.checked));
        }}/>Use current side of pier</label>
        <div className="row guiding-calibration-actions">
        <button className="secondary" disabled={disabled||rig.guidingDisabled||!!active||!useProfile.id||!guide?.Connected||!ready} onClick={()=>{
          if(confirm('The mount will slew near the celestial equator and meridian, then move West and North during calibration. Confirm the mount has clearance.')){
            void run('calibration/assist',{profile:useProfile.id,confirm_slew:true,use_current_pier:useCurrentPier,rig_profile:Number(localStorage.getItem('astroapp.profile.id'))||null});
          }
        }}>Slew and calibrate</button>
        <button className="secondary" disabled={disabled||rig.guidingDisabled||!!active||!useProfile.id||!guide?.Connected||!ready} onClick={()=>void run('calibrate',{profile:useProfile.id})}>Calibrate in current position</button>
        </div>
        <label>Calibration step (calculated as PHD2: 25 px in about 12 steps)
          <input readOnly value={calculatedStep
            ?`${calculatedStep.ra_ms} ms`+(calculatedStep.scale?` · ${calculatedStep.scale.toFixed(2)}″/px`:'')
              +(calculatedStep.guide_rate?` · guide rate ${calculatedStep.guide_rate}×`:'')
              +(calculatedStep.declination!==undefined?` · Dec ${calculatedStep.declination.toFixed(0)}°`:'')
            :'Awaiting guide camera and mount rate'}/>
        </label>
        {status?.calibration_result?.ra_steps!==undefined&&<div role="status">
          <p>Last calibration · RA {status.calibration_result.ra_steps} steps, {status.calibration_result.ra_rate?.toFixed(2)}″/s at {status.calibration_result.ra_angle}°
            · Dec {status.calibration_result.dec_steps} steps, {status.calibration_result.dec_rate?.toFixed(2)}″/s at {status.calibration_result.dec_angle}°
            · orthogonality error {status.calibration_result.orthogonality_error}° · Dec backlash cleared after {status.calibration_result.backlash_ms} ms</p>
          {status.calibration_result.rate_ratio!==undefined&&<p>RA/DEC measured rate ratio {status.calibration_result.rate_ratio.toFixed(2)}{status.calibration_result.expected_rate_ratio!=null?` · expected ${status.calibration_result.expected_rate_ratio.toFixed(2)}`:''}</p>}
          {status.calibration_result.warnings?.map(warning=><p key={warning} className="warning">Advisory: {warning}</p>)}
        </div>}
        {selectedProfile?.calibration_saved?<div className="row"><p role="status">Calibration saved to profile</p>
          <button type="button" className="danger" disabled={disabled||!!active} onClick={async()=>{
            if(!confirm('Delete the saved calibration for this guiding profile?'))return;
            try {await api('/api/guiding/calibration/'+selectedProfile.id,{method:'DELETE'});await refresh()}
            catch(e){setError(String(e))}
          }}>Delete calibration</button></div>:<p>No saved calibration for this profile.</p>}
      </section>
      <section className="rig-device"><h3>Meridian flip</h3>
        <p>After a meridian flip the calibration is flipped automatically, also when the mount flips by itself while guiding. RA always reverses; Dec reverses only when the option below is on (PHD2 “Reverse Dec output after meridian flip”).</p>
        <label className="check"><input type="checkbox" disabled={disabled||!useProfile.id||onstep}
          checked={onstep||!!(selectedProfile?.reverse_dec_after_flip??useProfile.reverse_dec_after_flip)}
          onChange={e=>{if(useProfile.id)void run('meridian',{profile:useProfile.id,reverse_dec_after_flip:e.target.checked})}}/>
          Auto flip DEC after meridian flip{onstep?' (required for OnStep, always on)':' (optional; enable if Dec runs away after a flip)'}</label>
      </section>
      {status?.scale&&<p>{status.scale.toFixed(2)}″/px · {status.stars.length} stars{status.guide_stars?.length?` · locked on 1 primary + ${status.guide_stars.length-1} backup stars${status.promotions?` · ${status.promotions} backup promotions`:''}`:''}{status.stars[0]&&` · SNR ${status.stars[0].snr.toFixed(1)} · HFD ${status.stars[0].hfd.toFixed(2)} px · FWHM ${status.stars[0].fwhm.toFixed(2)} px`}</p>}
      {status&&(history.length>0||status.state==='Guiding'||graphStart>0)&&<section className="guide-graph">
        <h3>Guiding graph</h3>
        <div className="row guide-graph-actions">
          <label>Samples<select value={windowSize} onChange={e=>setWindowSize(+e.target.value)}>
            {[25,50,100,200].map(size=><option key={size}>{size}</option>)}
          </select></label>
          <label className="check"><input type="checkbox" checked={showCorrections} onChange={e=>setShowCorrections(e.target.checked)}/>Corrections</label>
          <button className="secondary" onClick={()=>setGraphStart(Date.now()/1000)}>Clear graph</button>
        </div>
        <svg role="img" aria-label="RA and DEC tracking errors and guide corrections in arcseconds" viewBox="0 0 480 156">
          {[scale,scale/2,0,-scale/2,-scale].map(value=><g key={value}>
            <text x="3" y={vertical(value)+3} fill="currentColor" fontSize="10">{value}″</text>
            <line x1="42" x2="476" y1={vertical(value)} y2={vertical(value)} stroke="#547078" strokeDasharray={value?'3 3':undefined}/>
          </g>)}
          {showCorrections&&history.map((step,i)=><g key={step.utc}>
            <line x1={horizontal(i)-1} x2={horizontal(i)-1} y1="76" y2={vertical(step.ra_correction??0)} stroke="#62bafa" opacity=".7"/>
            <line x1={horizontal(i)+1} x2={horizontal(i)+1} y1="76" y2={vertical(step.dec_correction??0)} stroke="#f58d84" opacity=".7"/>
          </g>)}
          <polyline points={graph('ra')} fill="none" stroke="#62bafa" strokeWidth="2"/>
          <polyline points={graph('dec')} fill="none" stroke="#f58d84" strokeWidth="2"/>
        </svg>
        {status.profile===useProfile.id&&['Guiding','Paused'].includes(status.state)&&<form onSubmit={e=>{
          e.preventDefault();void run('tune',{aggressiveness_ra:useProfile.aggressiveness_ra??.7,
            aggressiveness_dec:useProfile.aggressiveness_dec??1,dec_mode:useProfile.dec_mode});
        }}>
          <div className="guide-settings">
            {([['aggressiveness_ra','RA aggressiveness (%)'],['aggressiveness_dec','DEC aggressiveness (%)']] as const).map(([key,label])=>
              <label key={key}>{label}<NumberInput required min="10" max="100" step="1"
                value={Math.round((useProfile[key]??(key==='aggressiveness_dec'?1:.7))*100)} onChange={e=>handle({[key]:+e.target.value/100})}/></label>)}
            <label>DEC mode<select value={useProfile.dec_mode} onChange={e=>handle({dec_mode:e.target.value})}>
              {['auto','north','south','off'].map(mode=><option key={mode}>{mode}</option>)}</select></label>
          </div>
          <button className="secondary" disabled={disabled}>Apply guiding corrections</button>
        </form>}
        {recent&&<><p><strong className="guide-ra">RA {rms('ra').toFixed(2)}″</strong> · <strong className="guide-dec">DEC {rms('dec').toFixed(2)}″</strong>
          {' · Total RMS '+Math.hypot(rms('ra'),rms('dec')).toFixed(2)+'″'}</p>
          <p>Last correction · RA {(recent.ra_correction??0).toFixed(2)}″ ({recent.ra_ms} ms) · DEC {(recent.dec_correction??0).toFixed(2)}″ ({recent.dec_ms} ms)</p></>}
      </section>}
      {status?.calibration.length ? <details><summary>Calibration samples</summary><div className="group-table"><table><thead><tr><th>Axis</th><th>Step</th><th>X (px)</th><th>Y (px)</th></tr></thead>
        <tbody>{status.calibration.map(p=><tr key={p.axis+':'+p.step}><td>{p.axis?'DEC':'RA'}</td><td>{p.step}</td><td>{p.x.toFixed(2)}</td><td>{p.y.toFixed(2)}</td></tr>)}</tbody></table></div></details>:null}
      <details><summary>Guide dark library</summary>
        <p>Cover the guide camera and select a saved profile. Dark collection uses that profile’s exposure, gain, offset and binning.</p>
        <form onSubmit={e=>{e.preventDefault();void run('collect-dark',{profile:useProfile.id,capped,dark_count:darkCount})}}>
          <label>Dark exposures<NumberInput required min="3" max="15" step="1" value={darkCount} onChange={e=>setDarkCount(+e.target.value)}/></label>
          <label className="check"><input type="checkbox" checked={capped} onChange={e=>setCapped(e.target.checked)}/>Guide camera is covered</label>
          <button disabled={disabled||rig.guidingDisabled||!!active||!guide?.Connected||!capped||!useProfile.id}>Collect guide darks</button>
        </form>
        {status?.dark&&<a href={'/api/guiding/dark/'+status.dark}>Download master dark FITS</a>}
      </details>
      {status?.state==='Guiding'&&<button className="secondary" disabled={disabled}
        onClick={()=>void run('dither')}>Dither now</button>}
    </section>}
    {!settingsOnly&&<GuidingLogs api={api} visible={visible}/>}
    {settingsOnly&&<section className="rig-device"><h2>Guiding profile</h2>
      {error&&<p role="alert" className="error-box">{error}</p>}
      <form key={profileId+':'+creating} id={formId} onSubmit={e=>{
        e.preventDefault();
        void run('profile',{...useProfile,dither_enabled:!!useProfile.dither_enabled}).then(result=>{if(result?.id){selectProfile(result.id);setProfile({...useProfile,id:result.id});onSettingsSaved?.(result.id)}});
      }}>
        <fieldset disabled={disabled||!!active||!guide?.Connected||!mount}>
          <label>Saved profile<select value={useProfile.id??''} onChange={e=>{selectProfile(+e.target.value);setProfile(available.find(p=>p.id===+e.target.value)??{...initial,camera:guide?.DeviceNumber??0,mount})}}>
            <option value="">New profile</option>{available.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
          </select></label>
          <label>Profile name<input name="guide-profile-name" required maxLength={80} value={useProfile.name} onChange={e=>handle({name:e.target.value})}/></label>
          <div className="guide-settings">{numeric.map(([name,label,min,max])=><label key={name}>{label}<NumberInput min={min} max={max}
            step={['gain','max_ra_ms','max_dec_ms'].includes(name)?1:'any'}
            required={name==='focal_length'||name==='exposure'} readOnly={name==='focal_length'&&!!guideFocalLength} value={useProfile[name]??(name==='max_ra_ms'||name==='max_dec_ms'?useProfile.max_pulse:name==='settle_arcsec'?2:'')}
            onChange={e=>handle({[name]:e.target.value===''?undefined:+e.target.value})}/></label>)}</div>
          <div className="guide-settings">
            {([['aggressiveness_ra','RA aggressiveness (%)'],['aggressiveness_dec','DEC aggressiveness (%)']] as const).map(([key,name])=>
              <label key={key}>{name}<NumberInput min="10" max="100" step="1" value={Math.round((useProfile[key]??(key==='aggressiveness_dec'?1:.7))*100)}
                onChange={e=>handle({[key]:+e.target.value/100})}/></label>)}
            <label>DEC mode<select value={useProfile.dec_mode} onChange={e=>handle({dec_mode:e.target.value})}>
              {['auto','north','south','off'].map(mode=><option key={mode}>{mode}</option>)}</select></label>
            <label>Guide camera binning<select value={useProfile.binning} onChange={e=>handle({binning:+e.target.value})}>
              <option value="1">1×1</option><option value="2">2×2</option></select></label>
          </div>

          <label className="check"><input type="checkbox" checked={useProfile.use_darks??true} onChange={e=>handle({use_darks:e.target.checked})}/>Use guide dark library</label>
          <label className="check"><input type="checkbox" checked={useProfile.multi_star??true} onChange={e=>handle({multi_star:e.target.checked})}/>Multi-star guiding (1 primary star, up to 8 backups ready if it is lost)</label>
          <div className="guide-settings">
            <label>RA hysteresis (%)<NumberInput min="0" max="50" step="1" value={Math.round((useProfile.ra_hysteresis??.1)*100)}
              onChange={e=>handle({ra_hysteresis:+e.target.value/100})}/></label>
          </div>
          <label className="check"><input type="checkbox" checked={useProfile.resist_fast_switch??true} onChange={e=>handle({resist_fast_switch:e.target.checked})}/>DEC ResistSwitch: fast switch for large deflections</label>
          <label className="check"><input type="checkbox" checked={!!useProfile.assume_dec_orthogonal} onChange={e=>handle({assume_dec_orthogonal:e.target.checked})}/>Assume Dec orthogonal to RA during calibration</label>
          <label className="check"><input type="checkbox" checked={onstep||!!useProfile.reverse_dec_after_flip} disabled={onstep} onChange={e=>handle({reverse_dec_after_flip:e.target.checked})}/>Auto flip DEC after meridian flip{onstep?' (required for OnStep)':''}</label>
          <fieldset className="guide-dither">
            <legend>Dither</legend>
            <label className="check"><input type="checkbox" checked={!!useProfile.dither_enabled}
              onChange={e=>handle({dither_enabled:e.target.checked})}/>Dither between light frames</label>
            <p className="muted">With Side by Side, every camera finishes its current exposure before the mount dithers.</p>
            <div className="guide-settings">
              {([['dither_pixels','Maximum distance (guide pixels)',[1,2,3,5,10],3],
                ['dither_stability','Stability (arcseconds)',[.6,1,2,3,4],2],
                ['dither_settle','Settle time (seconds)',[1,3,5,10,15],5]] as const).map(([key,label,options,defaultValue])=>
                <label key={key}>{label}<select value={useProfile[key]??defaultValue} onChange={e=>handle({[key]:+e.target.value})}>
                  {options.map(option=><option key={option}>{option}</option>)}
                </select></label>)}
              <label>Dither every N light frames<NumberInput required min="1" max="1000" step="1"
                value={useProfile.dither_every??1} onChange={e=>handle({dither_every:+e.target.value})}/></label>
              <label>Timeout (seconds)<NumberInput required min="30" max="600" step="1"
                value={useProfile.dither_timeout??60} onChange={e=>handle({dither_timeout:+e.target.value})}/></label>
              <label>On dither settle timeout<select value={useProfile.dither_timeout_action??'continue'}
                onChange={e=>handle({dither_timeout_action:e.target.value==='halt'?'halt':'continue'})}>
                <option value="continue">Continue</option><option value="halt">Halt</option>
              </select></label>
              <label className="check"><input type="checkbox" checked={!!useProfile.dither_ra_only}
                onChange={e=>handle({dither_ra_only:e.target.checked})}/>RA only</label>
            </div>
            <small className="muted">At timeout, acquisition continues if guide stars are still tracked. If guiding fails or stars are lost, acquisition stops.</small>
          </fieldset>
          {!formId&&<button>Save guiding profile</button>}
        </fieldset>
      </form>
    </section>}
  </>;
}
