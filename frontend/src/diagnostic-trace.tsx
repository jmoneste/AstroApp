import {useEffect, useState} from 'react';

type Trace = {started_at:string|null; events:number};
const path = '/api/diagnostics/trace';

export function DiagnosticTrace({api}:{api:<T>(path:string,init?:RequestInit)=>Promise<T>}) {
  const [trace,setTrace]=useState<Trace|null>(null);
  const [pending,setPending]=useState(false);
  const [message,setMessage]=useState('');
  useEffect(()=>{
    let mounted=true;
    const refresh=()=>void api<Trace>(path).then(value=>{if(mounted)setTrace(value)})
      .catch(error=>{if(mounted)setMessage(error.message)});
    refresh();
    const interval=setInterval(refresh,3000);
    return()=>{mounted=false;clearInterval(interval)};
  },[api]);

  async function capture(collect:boolean) {
    setPending(true);
    setMessage('');
    try {
      if (collect) {
        const response=await fetch(path+'/collect',{method:'POST'});
        if (!response.ok) throw new Error((await response.json()).detail);
        setTrace({started_at:null,events:0});
        const url=URL.createObjectURL(await response.blob());
        const link=document.createElement('a');
        link.href=url;
        link.download='astroapp-trace.json';
        link.click();
        setTimeout(()=>URL.revokeObjectURL(url),1000);
        setMessage('Logs downloaded. Tracing has stopped.');
      } else {
        setTrace(await api<Trace>(path,{method:'POST'}));
      }
    } catch (error) {
      setMessage(error instanceof Error?error.message:String(error));
    } finally {
      setPending(false);
    }
  }

  return <section className="panel">
    <h2>Diagnostic trace</h2>
    <p>Enable tracing, reproduce the problem in any AstroApp menu, then collect and share the downloaded log. Collecting logs stops tracing automatically. A server restart clears the trace.</p>
    <p>{trace?.started_at?`Tracing is on · ${trace.events} events captured`:'Tracing is off'}</p>
    <div className="row">
      <button type="button" disabled={pending||!trace||!!trace.started_at} onClick={()=>void capture(false)}>Enable tracing</button>
      <button type="button" disabled={pending||!trace?.started_at} onClick={()=>void capture(true)}>Collect logs and stop</button>
    </div>
    {message&&<p role="status">{message}</p>}
  </section>;
}
