import {NumberInput} from './number-input';
import {profileFields,profileSite} from './profiles';
import {loadRig} from './rig';
import {siteAngle} from './coordinates';

export type FilterCentering=Record<string,{exposure:string|number|null;gain:string|number|null;narrowband?:boolean}>;

export type MountValues={server:string;number:string;latitude:string;longitude:string;elevation:string;
  probe:string;tolerance:string;degrees:string;direction:string};
const key=(number:string)=>'astroapp.mount-pointing.'+number;

export function mountDefaults():MountValues {
  const rig=loadRig();
  const number=rig.slots.mount||'';
  let saved:Partial<MountValues>={};
  try{saved=JSON.parse(localStorage.getItem(key(number))||localStorage.getItem('astroapp.mount-safety.'+number)||'{}')}catch{}
  const site=profileFields();
  const location=site.latitude?site:{latitude:saved.latitude??'',longitude:saved.longitude??'',elevation:saved.elevation??'0'};
  return {server:'',number,...location,probe:rig.centering?.probe??saved.probe??'3',tolerance:rig.centering?.tolerance??saved.tolerance??'30',degrees:'10',direction:'1'};
}
export function connectionLocation(values=mountDefaults()) {
  if(!values.latitude.trim()||!values.longitude.trim())return undefined;
  try {
    return {latitude:siteAngle(values.latitude,true),longitude:siteAngle(values.longitude,false),
      elevation:values.elevation.trim()?Number(values.elevation):null};
  } catch {return undefined}
}

export function mountRequest(values:MountValues) {
  if(!values.server||!values.number)throw new Error('Connect a mount in Profile management.');
  return {server_id:+values.server,number:+values.number,
    latitude:siteAngle(values.latitude,true),longitude:siteAngle(values.longitude,false),elevation:+values.elevation,
    telescope_id:loadRig().telescope??null,optical_multiplier:loadRig().opticalMultiplier??1,
    minimum_altitude:profileSite()?.minimum_altitude??null,
    solve_filterwheel:Number(loadRig().slots.efw)||null,
    solve_filter_slot:loadRig().centering?.solve_slot??null,
    solve_filters:Object.fromEntries(Object.entries(loadRig().centering?.filters??{}).map(([slot,item])=>[slot,{
      exposure:item.exposure===''||item.exposure==null?null:Number(item.exposure),
      narrowband:item.narrowband===true,
      gain:item.gain===''||item.gain==null?null:Number(item.gain),
    }])),
    solve_exposure:+values.probe,pointing_tolerance_arcsec:+values.tolerance};
}

export function MountPointing({values,update}:{values:{probe:string;tolerance:string};
  update:(change:Partial<{probe:string;tolerance:string}>)=>void}) {
  return <>
    <label>Centering tolerance (arcseconds)<NumberInput step="any" min="1" max="1800" required value={values.tolerance}
      onChange={e=>update({tolerance:e.target.value})}/></label>
  </>;
}

export async function confirmUnpark(api:<T>(path:string,init?:RequestInit)=>Promise<T>, mount:{server:string;number:string}){
  const path=`/api/servers/${mount.server}/devices/telescope/${mount.number}`;
  const state=await api<{readings:{atpark?:{value:boolean}}}>(path);
  if(state.readings.atpark?.value!==true)return true;
  if(!confirm('The mount is parked. Unpark it and continue?'))return false;
  await api(path+'/state',{method:'PUT',body:JSON.stringify({action:'unpark'})});
  return true;
}
