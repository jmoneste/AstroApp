import {NumberInput} from './number-input';
import {useEffect,useRef,useState} from 'react';

type Fix = {latitude:number; longitude:number; elevation?:number|null};
export function LocationFields({values,update,api}:{
  values:Record<string,string>;update:(values:Record<string,string>)=>void;api:<T>(path:string,init?:RequestInit)=>Promise<T>;
}) {
  const [pending,setPending]=useState(false);
  const [status,setStatus]=useState('');
  const popup=useRef<Window|null>(null);
  const secureOrigin=`https://${window.location.hostname}`;
  useEffect(()=>{
    const receive=(event:MessageEvent)=>{
      const fix=event.data;
      if(event.origin!==secureOrigin||!popup.current||event.source!==popup.current||fix?.type!=='astroapp-location'
          ||!Number.isFinite(fix.latitude)||Math.abs(fix.latitude)>90||!Number.isFinite(fix.longitude)||Math.abs(fix.longitude)>180)return;
      update({latitude:fix.latitude.toFixed(7),longitude:fix.longitude.toFixed(7),
        ...(Number.isFinite(fix.elevation)?{elevation:fix.elevation.toFixed(1)}:{})});
      setStatus('Location from this browser device. Confirm it matches the observatory.');
      popup.current.close();
      popup.current=null;
    };
    window.addEventListener('message',receive);
    return ()=>window.removeEventListener('message',receive);
  },[secureOrigin,update]);
  async function locate() {
    setPending(true);
    setStatus('Looking for a location fix…');
    const apply=(fix:Fix,source:string)=>{
      update({latitude:fix.latitude.toFixed(7),longitude:fix.longitude.toFixed(7),
        ...(fix.elevation!=null?{elevation:fix.elevation.toFixed(1)}:{})});
      setStatus(source);
    };
    try {
      apply(await api<Fix>('/api/astronomy/location'),'Location from the observatory GPS.');
    } catch {
      if(!window.isSecureContext||!navigator.geolocation) {
        try {
          apply(await api<Fix>('/api/astronomy/location/saved'),'Saved observatory coordinates. GPS has no current fix.');
        } catch {
          setStatus('No receiver fix or saved site. Enter the observatory coordinates in a profile. This browser allows its own location only on HTTPS.');
        }
      } else {
        await new Promise<void>(resolve=>navigator.geolocation.getCurrentPosition(({coords})=>{
          apply({latitude:coords.latitude,longitude:coords.longitude,elevation:coords.altitude},'Location from this browser device. Confirm it matches the observatory.');
          resolve();
        },()=>{
          setStatus('No GPS fix was available. Enter the observatory coordinates manually.');
          resolve();
        },{timeout:8000,enableHighAccuracy:true}));
      }
    } finally {setPending(false)}
  }
  return <fieldset><legend>Observatory location</legend>
    <label>Latitude<input required placeholder="9.934 or 9° 56′ 2″ N" value={values.latitude} onChange={e=>update({latitude:e.target.value})}/></label>
    <label>Longitude<input required placeholder="-84.09 or 84° 5′ 24″ W" value={values.longitude} onChange={e=>update({longitude:e.target.value})}/></label>
    <label>Elevation (m)<NumberInput step="any" value={values.elevation} onChange={e=>update({elevation:e.target.value})}/></label>
    <button type="button" className="secondary" disabled={pending} onClick={()=>void locate()}>Location</button>
    {!window.isSecureContext&&<button type="button" className="secondary" onClick={()=>{
      popup.current=window.open(secureOrigin+'/?location-permission=1','astroapp-location','popup,width=540,height=420');
      setStatus(popup.current?'Allow location in the HTTPS window. The coordinates will appear here.':'Allow pop-ups to use this device’s location.');
    }}>Use this device’s location</button>}
    {status&&<p className="muted" role="status">{status}</p>}
  </fieldset>;
}

export function LocationPermission() {
  const [status,setStatus]=useState('');
  return <main className="login"><section className="login-card">
    <h1>Use this device’s location</h1>
    <p>Share the coordinates with the AstroApp tab that opened this window.</p>
    <button disabled={!window.isSecureContext||!window.opener} onClick={()=>{
      if(!navigator.geolocation){setStatus('This browser has no location provider.');return}
      navigator.geolocation.getCurrentPosition(({coords})=>{
        window.opener.postMessage({type:'astroapp-location',latitude:coords.latitude,longitude:coords.longitude,
          elevation:coords.altitude},`http://${window.location.hostname}`);
        setStatus('Coordinates sent. You can close this window.');
      },error=>setStatus(error.message),{timeout:12000,enableHighAccuracy:true});
    }}>Share location</button>
    {status&&<p role="status">{status}</p>}
  </section></main>;
}
