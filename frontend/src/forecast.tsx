import {useEffect,useState} from 'react';
import {profileSite} from './profiles';

type Site={latitude:number;longitude:number};
type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;

export function Forecast({api}:{api:Api}) {
  const [site,setSite]=useState<Site|null>(profileSite);
  const [days,setDays]=useState<{day:string;hours:string[];rows:Record<string,string[]>}[]>([]);
  const [hourlyError,setHourlyError]=useState('');
  const [width,setWidth]=useState<number>();
  const [error,setError]=useState(false);
  useEffect(()=>{
    if(!site)void api<Site>('/api/astronomy/location/saved').then(setSite).catch(()=>{});
  },[api,site]);
  const coordinates=site&&Number.isFinite(site.latitude)&&Number.isFinite(site.longitude)?
    site.latitude.toFixed(2)+'/'+site.longitude.toFixed(2):null;
  useEffect(()=>{
    if(!site)return;
    const abort=new AbortController();
    const params=new URLSearchParams({latitude:site.latitude.toFixed(2),longitude:site.longitude.toFixed(2)});
    void api<typeof days>('/api/forecast/hourly?'+params,{signal:abort.signal}).then(setDays)
      .catch(e=>{if(!abort.signal.aborted)setHourlyError(e.message)});
    return ()=>abort.abort();
  },[api,site]);
  return <section className="panel">
    <h2>Clear Outside forecast</h2>
    <p>Internet access is required. Clear Outside receives your observing coordinates rounded to two decimal places.</p>
    {coordinates?<><p>See the full hourly forecast for total, low, medium, and high cloud cover, precipitation probability, wind speed and direction, frost, temperature, dew point, fog, and humidity.</p>
      <a className="secondary" href={'https://clearoutside.com/forecast/'+coordinates} target="_blank" rel="noreferrer">Open full hourly forecast</a>
      {error?<p role="status">The forecast preview is unavailable. Open the full forecast to retry.</p>:
        <div style={{overflowX:'auto',marginTop:'1rem'}}><img style={{display:'block',maxWidth:'none',width}} onLoad={e=>setWidth(e.currentTarget.naturalWidth*1.5)}
          src={'https://clearoutside.com/forecast_image_large/'+coordinates+'/forecast.png'}
          alt="Clear Outside forecast summary" referrerPolicy="no-referrer" onError={()=>setError(true)}/></div>}
      {hourlyError&&<p role="alert">{hourlyError}</p>}
      {days.map((day,index)=><details key={day.day} open={index===0}><summary>{day.day} · Hourly report</summary>
        <div className="group-table"><table><thead><tr><th scope="col">Local time</th>
          {day.hours.map(hour=><th scope="col" key={hour}>{hour}:00</th>)}</tr></thead>
          <tbody>{Object.entries(day.rows).map(([name,values])=><tr key={name}><th scope="row">{name}</th>
            {values.map((value,hour)=><td key={hour}>{value}</td>)}</tr>)}</tbody>
        </table></div>
      </details>)}
    </>:<p>Save an observing location in Profile management to open its forecast.</p>}
  </section>;
}
