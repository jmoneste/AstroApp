import {PolarCorrection,type Baseline,type Correction} from './polar-correction';
import {profileFields} from './profiles';
import {LocationFields} from './location';
import {siteAngle} from './coordinates';
import {useEffect,useState} from 'react';

type Plate = {job: string; sequence: number; ra_icrs_deg: number; dec_icrs_deg: number; date_obs: string;midpoint:string;camera:number;server_id:number;parity:string;positive_y_angle_at_center_deg_east_of_north:number};
type Api = <T>(path: string, init?: RequestInit) => Promise<T>;
const id = (plate: Plate) => `${plate.job}/${plate.sequence}`;

export function PolarAlignment({api,canOperate}: {api: Api;canOperate:boolean}) {
  const [plates,setPlates] = useState<Plate[]>([]);
  const [selections,setSelections] = useState(['','','']);
  const [site,setSite] = useState(profileFields);
  const [result,setResult] = useState<Baseline|null>(null);
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(false);
  useEffect(() => {
    const refresh=()=>void api<Plate[]>('/api/astronomy/solutions').then(setPlates).catch(e=>setError(e.message));
    refresh();
    const timer=setInterval(refresh,5000);
    return ()=>clearInterval(timer);
  },[api]);
  return <><div className="two"><section className="panel">
    <h2>Three-point measurement</h2>
    <p>Capture and solve three light frames with the mount rotated in right ascension between frames. Move approximately 10° in RA between shots. Keep declination and the mechanical altitude and azimuth settings fixed across all three frames.</p>
    {error && <p className="error-box" role="alert">{error}</p>}
    {!plates.length && <p>Solve three saved frames in Plate Solving to populate the selectors.</p>}
    <form onSubmit={e => {
      e.preventDefault();
      const ordered = selections.map(selection => plates.find(item=>id(item)===selection)!);
      const last = ordered[2];
      const samples = selections.map(selection => {
        const plate = plates.find(item => id(item) === selection)!;
        return {ra:plate.ra_icrs_deg,dec:plate.dec_icrs_deg,observed_at:plate.midpoint||plate.date_obs};
      });
      let latitude:number,longitude:number;
      try {
        latitude=siteAngle(site.latitude,true);
        longitude=siteAngle(site.longitude,false);
      } catch(e) {setError(e instanceof Error?e.message:String(e));return}
      if(ordered.some(plate=>plate.camera!==last.camera||plate.server_id!==last.server_id||plate.parity!==last.parity)){
        setError('Use three plate solutions from the same camera with unchanged orientation.');return;
      }
      setError(''); setBusy(true);
      void api<Correction>('/api/astronomy/polar', {method:'POST',body:JSON.stringify({
        latitude,longitude,elevation:+site.elevation,samples
      })}).then(estimate=>setResult({...estimate,latitude,longitude,elevation:+site.elevation,camera:last.camera,server_id:last.server_id,
        reference:{ra:last.ra_icrs_deg,dec:last.dec_icrs_deg,angle:last.positive_y_angle_at_center_deg_east_of_north,
          parity:last.parity,observed_at:last.midpoint||last.date_obs}})).catch(e=>setError(e.message)).finally(()=>setBusy(false));
    }}>
      <LocationFields api={api} values={site} update={change=>setSite(current=>({...current,...change}))}/>
      {selections.map((selection,index) => <label key={index}>Solved pointing {index+1}<select required value={selection}
        onChange={e=>setSelections(selections.map((s,i)=>i===index?e.target.value:s))}>
        <option value="">Select a solution</option>
        {plates.filter(item=>!selections.includes(id(item))||id(item)===selection).map(item=><option key={id(item)} value={id(item)}>
          {item.date_obs} · {item.ra_icrs_deg.toFixed(2)}°, {item.dec_icrs_deg.toFixed(2)}°
        </option>)}
      </select></label>)}
      <button disabled={busy||selections.some(s=>!plates.some(plate=>id(plate)===s))}>Calculate adjustment</button>
    </form></section>
    <section className="panel"><h2>Mechanical correction</h2>
      {result && <><div className="result"><span>Total alignment error</span><b>{result.total_error_arcmin.toFixed(2)}′</b></div>
        <div className="result"><span>{result.increase_altitude_deg>=0?'Raise altitude':'Lower altitude'}</span><b>{Math.abs(result.increase_altitude_deg).toFixed(3)}°</b></div>
        <div className="result"><span>{result.clockwise_azimuth_adjustment_deg>=0?'Increase azimuth':'Decrease azimuth'}</span><b>{Math.abs(result.clockwise_azimuth_adjustment_deg).toFixed(3)}°</b></div>
      </>}
    </section></div>
    {result&&<PolarCorrection key={result.reference.observed_at} api={api} baseline={result} canOperate={canOperate}/>}
  </>;
}
