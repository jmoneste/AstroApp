import {NumberInput} from './number-input';
import {MountSite,ProfileClock} from './mount-site';
import {MountPointing,mountDefaults,type FilterCentering} from './mount-plan';
import {AccessorySelect} from "./equipment-optics";
import type {Equipment} from './equipment-optics';
import {Profiles,profileSite,saveDeviceProfile} from "./profiles";
import {DeviceControls} from './device-card';
import {Guiding} from './guiding';
import {deviceMenus,type DeviceMenu} from './navigation';
import {useEffect,useState} from 'react';
type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
export type Rig={side:boolean; cameraCount?:number; slots:Record<string,string>;labels?:Record<string,string>;telescope?:number|null;opticalMultiplier?:number;opticalAccessory?:number|null;guideScope?:number|null;guidingDisabled?:boolean;guidingProfile?:number|null;
  centering?:{probe:string;tolerance:string;filters?:FilterCentering;solve_slot?:number|null};deviceSettings?:Record<string,Record<string,unknown>>;planner?:Record<string,unknown>;guideRate?:number};
const opticalSlots=['main','second','third'];
export function imagingSlots(rig:Rig){
  return opticalSlots.slice(0,rig.side?(rig.cameraCount??3):1);
}
export function activeRigSlot(rig:Rig,key:string){
  const cameraRole={second:'second',third:'third',caaSecond:'second',caaThird:'third'}[key];
  return !cameraRole||imagingSlots(rig).includes(cameraRole);
}
export const loadRig=():Rig=>{try{return JSON.parse(localStorage.getItem('astroapp.rig')||'null')||{side:false,slots:{}}}catch{return {side:false,slots:{}}}};
export function useProfileRig(){
  const [rig,setRig]=useState(loadRig);
  useEffect(()=>{
    const update=()=>setRig(loadRig());
    window.addEventListener('astro-rig',update);
    return ()=>window.removeEventListener('astro-rig',update);
  },[]);
  return rig;
}
export function RigDevices({api,server,canOperate,openMount,equipment,visible=true,menu}:{api:Api;server?:number;canOperate:boolean;openMount:()=>void;equipment:Equipment[];visible?:boolean;menu?:DeviceMenu}) {
  const [rig,setRig]=useState(loadRig);
  const [saving,setSaving]=useState(false);
  const [saveMessage,setSaveMessage]=useState('');
  const [saveError,setSaveError]=useState('');
  useEffect(()=>{
    const update=()=>setRig(loadRig());
    update();
    window.addEventListener('astro-rig',update);
    return ()=>window.removeEventListener('astro-rig',update);
  },[visible]);
  const [countDraft,setCountDraft]=useState<string|null>(null);
  const [refreshKey,setRefreshKey]=useState(0);
  const [devices,setDevices]=useState<{DeviceName:string;DeviceType:string;DeviceNumber:number;Connected:boolean;DSLR?:boolean}[]>([]);
  useEffect(()=>{
    if(!server||!visible)return;
    let active=true;
    const refresh=()=>void api<{devices:typeof devices}>(`/api/servers/${server}/devices`).then(data=>{if(active)setDevices(data.devices)}).catch(()=>{if(active)setDevices([])});
    refresh(); const timer=setInterval(refresh,3000);
    window.addEventListener("astro-drivers",refresh);
    return ()=>{active=false;clearInterval(timer);window.removeEventListener("astro-drivers",refresh)};
  },[api,server,refreshKey,visible]);
  function save(value:Rig){setRig(value);localStorage.setItem('astroapp.rig',JSON.stringify(value));window.dispatchEvent(new Event('astro-rig'))}
  const roles=[['main','Main camera','camera'],...(rig.side?[['second','Main camera 2','camera'],['third','Main camera 3','camera']]:[]),
    ['mount','Mount','telescope'],['eaf','EAF','focuser'],['caa','CAA · Main camera','rotator'],...(rig.side?[['caaSecond','CAA · Main camera 2','rotator'],['caaThird','CAA · Main camera 3','rotator']]:[]),['efw','EFW','filterwheel'],['guide','Guide camera','camera'],['power','Power box','switch']];
  const activeRoles=roles.filter(([key])=>activeRigSlot(rig,key));
  const countValid=countDraft===null||/^[23]$/.test(countDraft);
  const centering=rig.centering||{...mountDefaults(),filters:{} as FilterCentering};
  const [filterNames,setFilterNames]=useState<string[]>([]);
  const [filterNB,setFilterNB]=useState<boolean[]>([]);
  useEffect(()=>{
    const refresh=()=>setRefreshKey(n=>n+1);
    window.addEventListener('astro-filter-names-changed',refresh);
    return()=>window.removeEventListener('astro-filter-names-changed',refresh);
  },[]);
  const wheel=devices.find(item=>item.DeviceType==='filterwheel'&&item.Connected&&String(item.DeviceNumber)===rig.slots.efw);
  useEffect(()=>{
    if(menu!=='efw'||!visible||!server||!wheel){setFilterNames([]);return}
    const request=new AbortController();
    void api<{readings:{names?:{value?:string[]};filtersettings?:{value?:{narrowband:boolean}[]}}}>(`/api/servers/${server}/devices/filterwheel/${wheel.DeviceNumber}`,{signal:request.signal})
      .then(result=>{if(!request.signal.aborted){
        setFilterNames(result.readings.names?.value??[]);
        const values=result.readings.filtersettings?.value??[];
        setFilterNB(values.map(item=>item.narrowband));
        if(values.length){
          const current=loadRig(), centering=current.centering||mountDefaults();
          const previous=current.centering?.filters??{};
          const filters=Object.fromEntries(values.map((item,i)=>[i,{...(previous[i]??{exposure:'',gain:''}),narrowband:item.narrowband}]));
          if(JSON.stringify(previous)!==JSON.stringify(filters))save({...current,centering:{...centering,filters}});
        }
      }})
      .catch(()=>{if(!request.signal.aborted)setFilterNames([])});
    return ()=>request.abort();
  },[api,server,wheel?.DeviceNumber,refreshKey,menu,visible]);
  const activeSite=profileSite();
  const mainDslr=devices.some(device=>device.DSLR&&String(device.DeviceNumber)===rig.slots.main);
  const scope=equipment.find(item=>item.id===rig.guideScope&&['Guide scope','OAG'].includes(item.category));
  const guideOptics=scope?.category==='OAG'?equipment.find(item=>item.id===rig.telescope):scope;
  const guideFocal=Number(guideOptics?.properties.focal_length_mm)*(scope?.category==="OAG"?rig.opticalMultiplier??1:1)||undefined;
  async function saveCurrent(guidingProfile?:number){
    if(guidingProfile)save({...loadRig(),guidingProfile});
    setSaving(true);setSaveMessage('');setSaveError('');
    try {
      save(await saveDeviceProfile(api,loadRig()));
      window.dispatchEvent(new Event('astro-profile-saved'));
      setSaveMessage('Device settings saved to the current profile.');
    } catch(error) {setSaveError(error instanceof Error?error.message:String(error))}
    finally{setSaving(false)}
  }
  if(!menu)return <section className="panel device-workspace"><h2>Imaging rig</h2>
    <div className="profile-area"><Profiles api={api} rig={rig} apply={save} canOperate={canOperate&&!!server} onConnected={()=>{setCountDraft(null);setRefreshKey(key=>key+1)}}/>
      <section className="rig-device"><h3>Current location</h3>{activeSite?
        <p>{activeSite.latitude}°, {activeSite.longitude}°<br/>{activeSite.elevation} m · minimum altitude {activeSite.minimum_altitude}°</p>:<p>Select or save a profile.</p>}</section>
    </div>
    <ProfileClock api={api} canOperate={canOperate}/>
    <label>Telescope or lens<select value={rig.telescope??''} disabled={!canOperate}
      onChange={event=>save({...rig,telescope:event.target.value?+event.target.value:null})}>
      <option value="">Select from Equipment Database</option>
      {equipment.filter(item=>['Telescope','Camera lens'].includes(item.category)).map(item=>
        <option key={item.id} value={item.id}>{item.manufacturer} {item.model}</option>)}
    </select></label>
    <AccessorySelect label="Reducer or Barlow" items={equipment} factor={rig.opticalMultiplier??1} accessoryId={rig.opticalAccessory} onChange={(factor,id)=>save({...rig,opticalMultiplier:factor,opticalAccessory:id??null})}/>
    <label>Guide scope<select value={rig.guidingDisabled?'none':rig.guideScope??''} disabled={!canOperate}
      onChange={event=>{
        const selected=event.target.value;
        save({...rig,guidingDisabled:selected==='none',guideScope:selected&&selected!=='none'?+selected:null});
      }}>
      <option value="">Select from Equipment Database</option>
      <option value="none">None</option>
      {equipment.filter(item=>['Guide scope','OAG'].includes(item.category)).map(item=>
        <option key={item.id} value={item.id}>{item.manufacturer} {item.model}{item.category==='OAG'?' (off-axis guider)':''}</option>)}
    </select></label>
    {scope?.category==='OAG'&&<small>{guideFocal?'Guiding uses the main optics at '+guideFocal+' mm.':'Select main optics with a focal length to use this OAG.'}</small>}
    <div className="row"><button disabled={!canOperate||saving||!localStorage.getItem('astroapp.profile.id')} onClick={()=>void saveCurrent()}>Save to profile</button></div>
    {saveMessage&&<p role="status">{saveMessage}</p>}{saveError&&<p className="error-box" role="alert">{saveError}</p>}
  </section>;
  const menuRoles=activeRoles.filter(([role])=>role===menu||
    menu==='main'&&['second','third'].includes(role)||menu==='caa'&&['caaSecond','caaThird'].includes(role));
  const camerasAvailable=devices.some(device=>device.DeviceType==='camera'&&String(device.DeviceNumber)!==rig.slots.guide);
  return <section className="panel device-workspace">
    {menu==='main'&&<section className="rig-device side-by-side-card">
      <h3>Side by Side</h3>
      <label className="check"><input type="checkbox" checked={rig.side} disabled={!canOperate||!camerasAvailable||mainDslr&&!rig.side}
        onChange={e=>{setCountDraft(null);save({...rig,side:e.target.checked})}}/>Enable Side by Side</label>
      {rig.side&&<>
        <label>Number of main cameras<input type="text" inputMode="numeric" value={countDraft??String(rig.cameraCount??3)}
          disabled={!canOperate||!camerasAvailable} aria-invalid={!countValid} aria-describedby="side-by-side-limit"
          onChange={e=>{
            const value=e.target.value;
            setCountDraft(value);
            if(/^[23]$/.test(value))save({...rig,cameraCount:Number(value)});
          }} onBlur={()=>{if(countValid)setCountDraft(null)}}/></label>
        {!countValid&&<p className="error" role="alert">Enter 2 or 3 cameras.</p>}
        <p id="side-by-side-limit" className="muted">AstroApp supports up to 3 main cameras. Running more than 3 would depend on your mini PC’s performance and could cause acquisition or preview problems.</p>
      </>}
    </section>}
    <div className="device-workspace-cards">{menuRoles.map(([key,label,kind])=>{
      const list=devices.filter(d=>d.DeviceType.toLowerCase()===kind&&(!d.DSLR||key==='main'&&!rig.side)&&
        (!['camera','rotator'].includes(kind)||!activeRoles.some(([other,,type])=>other!==key&&type===kind&&rig.slots[other]===String(d.DeviceNumber))));
      const selected=list.find(d=>String(d.DeviceNumber)===rig.slots[key]);
      return <section className="rig-device" key={key}>
        <h3>{label}</h3>
        {rig.side&&['main','second','third'].includes(key)&&<label>Camera label<input disabled={!canOperate||!selected?.Connected} value={rig.labels?.[key]||''} maxLength={10}
          onChange={e=>save({...rig,labels:{...rig.labels,[key]:e.target.value.slice(0,10)}})}/></label>}
        <select aria-label={label} disabled={!canOperate||!list.length} value={selected?rig.slots[key]:''}
          onChange={e=>save({...rig,slots:{...rig.slots,[key]:e.target.value},
            ...(key==='efw'?{centering:{...centering,filters:{},solve_slot:null}}:{})})}>
          <option value="">Select {label.toLowerCase()}</option>{list.map(d=><option key={d.DeviceNumber} value={d.DeviceNumber}>
            {d.DeviceName}{d.Connected?"":" · disconnected"}
          </option>)}
        </select>
        {!selected&&<p className="muted">No {label.toLowerCase()} assigned or available.</p>}
        {selected&&<DeviceControls key={selected.DeviceNumber} api={api} kind={kind} dslr={selected.DSLR} canOperate={canOperate} visible={visible}
          path={`/api/servers/${server}/devices/${kind}/${selected.DeviceNumber}`} openMount={openMount}
          savedSettings={rig.deviceSettings?.[String(selected.DeviceNumber)]}
          profileId={localStorage.getItem('astroapp.profile.id')} guideRate={rig.guideRate}
          onGuideRate={rate=>save({...rig,guideRate:rate})}/>}
        {key==='mount'&&selected&&canOperate&&<MountSite api={api} server={server} number={selected.DeviceNumber} connected={selected.Connected}/>} 
        {key==='mount'&&<fieldset disabled={!canOperate||!selected?.Connected}><legend>Centering</legend>
          <MountPointing values={centering} update={change=>save({...rig,centering:{...centering,...change}})}/>
        </fieldset>}
        {key==='efw'&&<details className="filter-centering-menu"><summary>Centering by filter</summary><fieldset disabled={!canOperate||!selected?.Connected}>
          {!!filterNames.length&&<>
            <p className="muted">Blank fields use the GoTo/Center defaults from Plate Solving.</p>
            {filterNames.map((name,slot)=>{
              const settings=centering.filters?.[slot]??{exposure:'',gain:''};
              return <div key={slot} className="rig-device"><strong>{name||`Slot ${slot+1}`}</strong>{filterNB[slot]&&<small> · NB</small>}
                <div className="row">{(['exposure','gain'] as const).map(field=><label key={field}>
                  {field==='exposure'?'Exposure (s)':'Gain'}<NumberInput min={field==='exposure'?'.001':'0'}
                    max={field==='exposure'?'120':'1000000'} step={field==='exposure'?'any':'1'} value={settings[field]??''}
                    onChange={e=>save({...rig,centering:{...centering,filters:{...centering.filters,[slot]:{...settings,[field]:e.target.value}}}})}/>
                </label>)}</div>
              </div>;
            })}
          </>}
          {filterNames.length>0&&<label>Slew and center filter<select value={centering.solve_slot??''} onChange={e=>save({...rig,centering:{...centering,solve_slot:e.target.value===''?null:Number(e.target.value)}})}>
            <option value="">Keep current filter</option>{filterNames.map((name,slot)=><option key={slot} value={slot}>{name||'Slot '+(slot+1)}</option>)}
          </select></label>}
          {!filterNames.length&&<p className="muted">Connect the assigned filter wheel to read its slots.</p>}
        </fieldset></details>}
      </section>;
    })}</div>
    {menu==='guide'&&<Guiding api={api} server={server} canOperate={canOperate} visible={visible} settingsOnly
      guideFocalLength={guideFocal} formId="guide-device-settings" onSettingsSaved={id=>{
        if(localStorage.getItem('astroapp.profile.id'))void saveCurrent(id);
        else save({...loadRig(),guidingProfile:id});
      }}/>}
    <div className="row">
      <button type="button" disabled={!canOperate||saving||!localStorage.getItem('astroapp.profile.id')} onClick={()=>{
        const form=menu==='guide'?document.getElementById('guide-device-settings') as HTMLFormElement|null:null;
        const name=form?.elements.namedItem('guide-profile-name') as HTMLInputElement|null|undefined;
        if(form&&name?.value.trim()&&!name.matches(':disabled'))form.requestSubmit();
        else void saveCurrent();
      }}>Save to profile</button>
      {saveMessage&&<p role="status">{saveMessage}</p>}
      {saveError&&<p className="error-box" role="alert">{saveError}</p>}
    </div>
  </section>;
}
