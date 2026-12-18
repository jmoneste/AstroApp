import {useEffect,useState} from 'react';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Session={id:number;profile:string;mode:string;started:number;ended:number|null;detail:string|null;samples:number;dropped:number};
type Detail=Session&{history:{utc:number;ra:number;dec:number}[];rms:{ra:number|null;dec:number|null};events:{utc:number;event:string;detail:string}[]};
const format=(stamp:number)=>new Date(stamp*1000).toLocaleString();

export function GuidingLogs({api,visible}:{api:Api;visible:boolean}){
  const [sessions,setSessions]=useState<Session[]>([]);
  const [selected,setSelected]=useState('');
  const [detail,setDetail]=useState<Detail>();
  const [error,setError]=useState('');
  const refresh=()=>api<Session[]>('/api/guiding/logs').then(setSessions).catch(e=>setError(e.message));
  useEffect(()=>{if(visible)void refresh()},[visible,api]);
  useEffect(()=>{
    setDetail(undefined);
    if(!visible||!selected)return;
    let active=true;
    const poll=()=>void api<Detail>('/api/guiding/logs/'+selected).then(d=>{if(active)setDetail(d)}).catch(e=>{if(active)setError(e.message)});
    poll();
    const timer=setInterval(poll,10000);
    return ()=>{active=false;clearInterval(timer)};
  },[api,visible,selected]);
  const history=detail?.history??[];
  const range=Math.max(1,...history.flatMap(s=>[Math.abs(s.ra),Math.abs(s.dec)]));
  const line=(axis:'ra'|'dec')=>history.map(s=>`${45+(s.utc-history[0].utc)*530/Math.max(1,history[history.length-1].utc-history[0].utc)},${85-s[axis]*65/range}`).join(' ');
  return <section className="panel"><h2>Guiding logs</h2>
    <p>Review recorded guiding sessions and download a guide log for PHD2 Log Viewer.</p>
    <div className="row"><label>Session<select value={selected} onChange={e=>setSelected(e.target.value)}>
      <option value="">Select a session</option>{sessions.map(s=><option key={s.id} value={s.id}>{format(s.started)} · {s.profile} · {s.mode} · {s.samples} samples</option>)}
    </select></label><button className="secondary" onClick={()=>void refresh()}>Refresh logs</button></div>
    {error&&<p className="error-box" role="alert">{error}</p>}
    {detail&&<><p>{detail.samples} samples · {detail.dropped} lost-star frames · {detail.ended?format(detail.ended):'Active'}</p>
      {detail.detail&&<p className="error-box">{detail.detail}</p>}
      {history.length>0&&<><svg viewBox="0 0 600 170" role="img" aria-label="Historical right ascension and declination guiding errors in arcseconds" style={{width:'100%'}}>
        {[20,85,150].map((y,i)=><g key={y}><line x1="45" x2="575" y1={y} y2={y} stroke="currentColor" opacity=".3"/><text x="0" y={y+4} fill="currentColor" fontSize="11">{((1-i)*range).toFixed(1)}″</text></g>)}
        <polyline points={line('ra')} fill="none" stroke="#65a8ff" strokeWidth="1.5"/><polyline points={line('dec')} fill="none" stroke="#f47a83" strokeWidth="1.5"/>
      </svg><p><strong className="guide-ra">RA RMS {detail.rms.ra?.toFixed(2)}″</strong> · <strong className="guide-dec">DEC RMS {detail.rms.dec?.toFixed(2)}″</strong></p></>}
      <div className="row"><a href={'/api/guiding/logs/'+selected+'/phd2'}>Download PHD2-compatible log</a><a href={'/api/guiding/sessions/'+selected+'/csv'}>Download CSV</a></div>
      {detail.events.length>0&&<div className="group-table"><table><thead><tr><th>Time</th><th>Event</th></tr></thead><tbody>
        {detail.events.map((e,i)=><tr key={i}><td>{format(e.utc)}</td><td>{e.detail}</td></tr>)}
      </tbody></table></div>}
    </>}
  </section>;
}
