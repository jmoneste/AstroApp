import {useCallback, useEffect, useState} from 'react';

type Drive = {id:string; path:string; usb:boolean; writable:boolean};
type Speed = {mb_per_second:number; seconds:number; slow:boolean};
type Api = <T>(path:string, init?:RequestInit)=>Promise<T>;

export function UsbSpeed({api}:{api:Api}) {
  const [drives,setDrives] = useState<Drive[]>([]);
  const [selected,setSelected] = useState('');
  const [pending,setPending] = useState(false);
  const [result,setResult] = useState<Speed|null>(null);
  const [message,setMessage] = useState('');
  const [error,setError] = useState('');

  const refresh = useCallback(async()=>{
    setError('');
    setMessage('');
    setResult(null);
    try {
      const {mounts} = await api<{mounts:Drive[]}>('/api/storage');
      const usb = mounts.filter(mount=>mount.usb);
      setDrives(usb);
      setSelected(current=>usb.some(drive=>drive.id===current) ? current : usb.find(drive=>drive.writable)?.id ?? usb[0]?.id ?? '');
    } catch (err) {
      setError(String(err));
    }
  },[api]);
  useEffect(()=>{void refresh()},[refresh]);

  async function run(action:'test'|'eject') {
    setPending(true);
    setError('');
    setMessage(action==='eject'?'Ejecting USB drive…':'Testing write speed…');
    try {
      const request = {method:'POST', body:JSON.stringify({mount_id:selected})};
      if(action==='eject') {
        const response = await api<{message:string}>('/api/acquisition/usb-eject',request);
        setDrives(current=>current.filter(drive=>drive.id!==selected));
        setSelected('');
        setResult(null);
        setMessage(response.message);
      } else {
        setResult(null);
        setResult(await api<Speed>('/api/acquisition/files/usb-speed',request));
        setMessage('');
      }
    } catch (err) {
      setMessage('');
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setPending(false);
    }
  }

  return <section className="panel">
    <h2>USB write speed</h2>
    <p>Writes 100 MiB, flushes it to the drive and removes the test file. USB 3.0 drives below 100 MB/s are slow for copying captures.</p>
    <label>USB drive
      <select disabled={pending||!drives.length} value={selected} onChange={event=>{
        setSelected(event.target.value); setResult(null); setError(''); setMessage('');
      }}>
        <option value="">{drives.length?'Select a drive':'No USB drive mounted'}</option>
        {drives.map(drive=><option key={drive.id} value={drive.id}>
          {drive.path}{drive.writable?'':' (read-only)'}
        </option>)}
      </select>
    </label>
    <div className="row" style={{marginBlockStart:"1rem"}}>
      <button type="button" disabled={pending||!drives.find(drive=>drive.id===selected)?.writable} onClick={()=>void run('test')}>Test write speed</button>
      <button type="button" disabled={pending} onClick={()=>void refresh()}>Refresh drives</button>
      <button type="button" className="secondary" disabled={pending||!selected} onClick={()=>void run('eject')}>Safely eject USB</button>
    </div>
    {message&&<p role="status">{message}</p>}
    {result&&<p role="status" className={result.slow?'error-box':''}>
      <strong>{result.mb_per_second.toFixed(2)} MB/s</strong> · {result.seconds.toFixed(2)} s · {result.slow?'Slow. Use a faster USB drive for copies.':'Meets the USB 3.0 speed target.'}
    </p>}
    {error&&<p className="error-box" role="alert">{error}</p>}
  </section>;
}
