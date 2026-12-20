// Server-owned profile settings, with a synchronous browser cache for form initialization.
const exact=new Set([
  'astroapp.focus.settings','astroapp.refocus.settings','astroapp.capture.target','astroapp.capture.camera',
  'astroapp.survey-source','astroapp.mount.zone','astroapp.mount.dst','astroapp.mount.manual','astroapp.fullMoonAvoidance',
  'astroapp.moonSeparation','astroapp.target-field-fill','astroapp.guiding.current-pier','astroapp.favorite-objects',
  'astroapp.planner.framing','astroapp.visibility.settings','astroapp.camera-angle.settings','astroapp.video.settings','astroapp.framing.settings','astroapp.goto.settings','astroapp.comet.settings','astroapp.polar.settings',
]);
const allowed=(key:string)=>exact.has(key)||key.startsWith('astroapp.exposure-groups.')||key.startsWith('astroapp.projects.')||key.startsWith('astroapp.capture.filter.')||key.startsWith('astroapp.capture.camera.');
type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
let client:Api|undefined, writable=false;
let profileId:number|null=null;
const pending=new Map<number,Record<string,string>>();
let timer:ReturnType<typeof setTimeout>|undefined;
let inflight=Promise.resolve();
export function configurePreferences(api:Api,canWrite:boolean){client=api;writable=canWrite}
window.addEventListener('pagehide',()=>void flushPreferences());
export function flushPreferences(){
  if(timer)clearTimeout(timer);
  timer=undefined;
  if(!client||!writable)return inflight;
  const batches=[...pending.entries()];pending.clear();
  inflight=inflight.catch(()=>{}).then(async()=>{
    for(const [id,values] of batches){
      try{await client!('/api/profiles/'+id+'/preferences',{method:'PUT',body:JSON.stringify(values),keepalive:JSON.stringify(values).length<32000})}
      catch(error){
        pending.set(id,{...values,...pending.get(id)});
        window.dispatchEvent(new CustomEvent('astro-preference-error',{detail:String(error)}));
      }
    }
  });
  return inflight;
}
export function writePreference(key:string,value:string){
  if(localStorage.getItem(key)===value)return;
  localStorage.setItem(key,value);
  if(!profileId||!writable||!allowed(key))return;
  pending.set(profileId,{...pending.get(profileId),[key]:value});
  if(timer)clearTimeout(timer);
  timer=setTimeout(()=>void flushPreferences(),250);
}
export function loadPreferences(id:number|null,values:Record<string,string>,migrate=false){
  const previous:Record<string,string>={};
  for(let i=0;i<localStorage.length;i++){
    const key=localStorage.key(i);
    if(key&&allowed(key))previous[key]=localStorage.getItem(key)!;
  }
  for(const key of Object.keys(previous))localStorage.removeItem(key);
  profileId=id;
  for(const [key,value] of Object.entries(values))if(allowed(key))localStorage.setItem(key,value);
  if(migrate)for(const [key,value] of Object.entries(previous))if(!(key in values))writePreference(key,value);
}
export function readPreference<T>(key:string,defaults:T):T{
  try{return {...defaults,...JSON.parse(localStorage.getItem(key)||'{}')}}catch{return defaults}
}
