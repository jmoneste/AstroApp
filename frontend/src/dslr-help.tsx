import {useEffect,useState} from 'react';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Support={models:string[];source:string;available:boolean};

export function DslrHelp({api}:{api:Api}) {
  const [open,setOpen]=useState(false);
  const [support,setSupport]=useState<Support|null>(null);
  const [error,setError]=useState('');
  const [search,setSearch]=useState('');
  useEffect(()=>{
    if(open&&!support)void api<Support>('/api/local/dslr-support').then(setSupport).catch(e=>setError(e.message));
  },[api,open,support]);
  return <details onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary>Connect a Canon, Nikon, or Sony camera</summary>
    <p>Before connecting, set the camera to Manual (M) mode, select Bulb for exposures longer than 30 seconds if the model supports remote Bulb, and choose RAW only and the largest image size (L). Turn off autofocus, lens stabilization, sleep or power saving, Wi-Fi, mirror lockup, and long-exposure noise reduction.</p>
    <ul>
      <li><b>Canon</b> — Use a data-capable USB cable and close EOS Utility or any other tethering application. Models with a separate B mode may require the mode dial set to B for Bulb.</li>
      <li><b>Nikon</b> — Select PTP/MTP where the camera offers a USB mode. Some older bodies require a separate shutter cable for Bulb. Check the model’s remote-capture notes.</li>
      <li><b>Sony</b> — Select PC Remote or USB Remote Shooting where available. Use the camera’s USB tethering mode and close Imaging Edge. Remote Bulb availability varies by model.</li>
    </ul>
    <p>Power on the camera, plug it into the server, and choose <b>Refresh local devices</b> under Profile management → Driver connection and diagnostics. Assign it as the main camera with Side by Side off. Supported cameras can expose ISO controls. Large RAW transfers can delay plate solving, polar alignment previews, and consecutive captures.</p>
    <p>Models absent from this list are unsupported by this AstroApp integration. Exposure, remote Bulb, and ISO support vary by model.</p>
    {error&&<p role="alert">{error}</p>}
    {open&&!support&&!error&&<p>Checking the installed Linux camera SDK…</p>}
    {support&&!support.available&&<p>The Linux camera SDK is unavailable on this server.</p>}
    {support?.available&&<>
      <label>Filter supported camera models<input type="search" value={search} onChange={event=>setSearch(event.target.value)}/></label>
      <ul>{support.models.filter(name=>name.toLowerCase().includes(search.trim().toLowerCase())).map(name=><li key={name}>{name}</li>)}</ul>
      <p><a href={support.source} target="_blank" rel="noreferrer">libgphoto2 camera capabilities</a></p>
    </>}
  </details>;
}
