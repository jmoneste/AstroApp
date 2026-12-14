import {useEffect,useState} from 'react';
type Check={name:string;ready:boolean;detail:string};
export function Requirements({api}:{api:<T>(path:string)=>Promise<T>}) {
  const [checks,setChecks]=useState<Check[]>([]);
  const [status,setStatus]=useState('Checking components…');
  const [run,setRun]=useState(0);
  useEffect(()=>{
    let current=true;
    setStatus('Checking components…');
    void api<Check[]>('/api/astronomy/requirements').then(result=>{
      if(current){setChecks(result);setStatus('')}
    }).catch(e=>{if(current)setStatus(e.message)});
    return()=>{current=false};
  },[api,run]);
  return <section className="panel"><h2>Component requirements</h2>
    <p className="muted">Availability checks use installed commands, local services and read-only local INDI management requests.</p>
    <button className="secondary" onClick={()=>setRun(run+1)}>Run checks</button>
    {status&&<p role="status">{status}</p>}
    {checks.map((item,index)=><div className="list-row" key={index}><div><b>{item.name}</b><small>{item.detail}</small></div>
      <span>{item.ready?'Available':'Needs setup'}</span></div>)}
  </section>;
}
