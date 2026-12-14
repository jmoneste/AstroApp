import {useRigDevices} from './rig-state';
import {useEffect, useRef, useState} from 'react';

type Drive = {id:string;path:string;writable:boolean;usb:boolean};
const nameFields={filter:"Filter",bin:"Bin",exposure:"Exposure time",temperature:"Temperature",gain:"Gain"};
type FilenameOptions=Record<keyof typeof nameFields,boolean>&{manual_filter:string};
type Storage = {root:string;mounts:Drive[]};
type Api = <T>(path:string, init?:RequestInit)=>Promise<T>;

export function StorageSettings({api, server, administrator, show}: {api:Api;server?:number;administrator:boolean;show:boolean}) {
  const {devices}=useRigDevices(api,server,show);
  const wheel=devices.some(device=>device.DeviceType==='filterwheel');
  const [storage,setStorage]=useState<Storage|null>(null);
  const [folder,setFolder]=useState('');
  const [error,setError]=useState('');
  const [offers,setOffers]=useState<Drive[]>([]);
  const [busy,setBusy]=useState(false);
  const [names,setNames]=useState<FilenameOptions|null>(null);
  const [nameStatus,setNameStatus]=useState('');
  useEffect(()=>{
    if(show)void api<FilenameOptions>('/api/storage/filenames').then(setNames).catch(e=>setError(e.message));
  },[show,api]);

  async function saveNames() {
    setNameStatus('');
    setBusy(true);
    try {
      setNames(await api<FilenameOptions>('/api/storage/filenames',{method:'PUT',body:JSON.stringify(names)}));
      setNameStatus('Filename settings saved for all cameras.');
    } catch (e) {
      setNameStatus(e instanceof Error?e.message:String(e));
    } finally {setBusy(false)}
  }
  const previous=useRef<Set<string>|null>(null);
  const modal=useRef<HTMLDialogElement>(null);

  useEffect(()=>{
    if(!administrator&&!show)return;
    let active=true;
    let timer:ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const value=await api<Storage>('/api/storage');
        if(!active)return;
        const usb=value.mounts.filter(drive=>drive.usb);
        const current=new Set(usb.map(drive=>drive.id));
        const seen=previous.current;
        previous.current=current;
        if(administrator&&seen){
          const added=usb.filter(drive=>!seen.has(drive.id)&&value.root!==drive.path&&!value.root.startsWith(drive.path+'/'));
          setOffers(pending=>[...pending.filter(drive=>current.has(drive.id)),...added]);
        }
        setStorage(value);
      } catch(err) {if(active&&show)setError(err instanceof Error?err.message:String(err))}
      finally {if(active&&administrator)timer=setTimeout(()=>void refresh(),4000)}
    }
    void refresh();
    return ()=>{active=false;clearTimeout(timer)};
  },[administrator,api,show]);

  const offered=administrator?offers[0]:undefined;
  useEffect(()=>{
    const dialog=modal.current;
    if(offered&&dialog&&!dialog.open)dialog.showModal();
  },[offered]);

  function dismiss(id:string) {
    setOffers(current=>current.filter(drive=>drive.id!==id));
    setError('');
  }

  async function save(root:string, drive?:Drive) {
    setBusy(true);setError('');
    try {
      const value=await api<Storage>('/api/storage',{method:'PUT',body:JSON.stringify({root})});
      setStorage(value);
      setFolder('');
      if(drive)dismiss(drive.id);
    } catch(err){setError(err instanceof Error?err.message:String(err))}
    finally {setBusy(false)}
  }

  return <>
    {show&&<section className="panel">
      <h2>Image storage</h2>
      {storage&&<p>Current capture folder <code>{storage.root}</code></p>}
      {administrator&&<form onSubmit={e=>{e.preventDefault();void save(folder)}}>
        <p className="muted">Choose an existing parent folder on Ubuntu. AstroApp creates an Astro Captures subfolder with shared permissions.</p>
        <label>Capture folder on Ubuntu<input value={folder} required onChange={e=>setFolder(e.target.value)}/></label>
        <button disabled={busy}>Use this folder</button>
      </form>}
      {names&&<fieldset disabled={!administrator||busy}>
        <legend>Capture filenames</legend>
        {(Object.keys(nameFields) as (keyof typeof nameFields)[]).map(key=><label className="check" key={key}>
          <input type="checkbox" checked={names[key]} onChange={event=>setNames({...names,[key]:event.target.checked})}/>{nameFields[key]}
        </label>)}
        <label>Manual filter name<input maxLength={20} disabled={wheel} value={names.manual_filter}
          onChange={event=>setNames({...names,manual_filter:event.target.value})}/></label>
        <p className="muted">Enable Filter to place the current EFW filter, or the manual name when no wheel is detected, after the date and before the gain. The filter is also recorded in the FITS header.</p>
        <p><code>{['Camera-model','Object-name',names.bin&&'Bin1',names.exposure&&'120s',names.temperature&&'-10C','2026-12-11_21:34:56',names.filter&&(wheel?'H-alpha':names.manual_filter),names.gain&&'Gain100','00001.fits'].filter(Boolean).join('_')}</code></p>
        {administrator&&<button type="button" onClick={()=>void saveNames()}>Save filename settings</button>}
      </fieldset>}
      {nameStatus&&<p role="status">{nameStatus}</p>}
      {error&&!offered&&<p className="error-box" role="alert">{error}</p>}
    </section>}
    {offered&&<dialog ref={modal} className="usb-prompt" aria-labelledby="usb-title"
      onCancel={e=>{e.preventDefault();if(!busy)dismiss(offered.id)}}>
      <h2 id="usb-title">USB drive connected</h2>
      <p>Save new captures to <code>{offered.path}</code>?</p>
      {error&&<p className="error-box" role="alert">{error}</p>}
      <div className="row">
        <button className="secondary" disabled={busy} onClick={()=>dismiss(offered.id)}>Keep current folder</button>
        <button disabled={busy} onClick={()=>void save(offered.path,offered)}>Use USB drive</button>
      </div>
    </dialog>}
  </>;
}
