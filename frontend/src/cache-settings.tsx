import {useEffect,useState} from 'react';
type Cache={folder:string;tiles:number};
export function CacheSettings({api,administrator}:{api:<T>(path:string,init?:RequestInit)=>Promise<T>;administrator:boolean}) {
  const [folder,setFolder]=useState('');
  const [value,setValue]=useState<Cache>();
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const path='/api/astronomy/cache-folder';
  useEffect(()=>{void api<Cache>(path).then(result=>{setValue(result);setFolder(result.folder)}).catch(e=>setError(e.message))},[api]);
  return <section className="panel"><h2>Offline sky cache</h2>
    <p className="muted">Point AstroApp to the folder on Ubuntu that contains N.I.N.A.’s CacheInfo.xml and JPEG tiles.</p>
    {value&&<p>{value.tiles?value.tiles.toLocaleString()+' indexed sky tiles':'No usable sky tiles indexed'}</p>}
    {administrator&&<form onSubmit={e=>{e.preventDefault();setBusy(true);setError('');
      void api<Cache>(path,{method:'PUT',body:JSON.stringify({folder})}).then(result=>{setValue(result);setFolder(result.folder)})
        .catch(e=>setError(e.message)).finally(()=>setBusy(false))}}>
      <label>N.I.N.A. cache folder<input value={folder} placeholder="/srv/astroapp/nina-cache" onChange={e=>setFolder(e.target.value)}/></label>
      <button disabled={busy}>Save cache folder</button>
    </form>}
    {error&&<p className="error-box" role="alert">{error}</p>}
  </section>;
}
