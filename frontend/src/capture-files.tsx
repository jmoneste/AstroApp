import {useEffect,useState,type ReactNode} from 'react';

type Api = <T>(url:string, options?:RequestInit)=>Promise<T>;
type Root = {path:string;current:boolean};
type Entry = {name:string;directory:boolean;size:number};
type Drive = {id:string;path:string;usb:boolean};
const url='/api/acquisition/files';

export function CaptureFiles({api,children}:{api:Api;children?:ReactNode}) {
  const [open,setOpen]=useState(false);
  const [roots,setRoots]=useState<Root[]>([]);
  const [root,setRoot]=useState('');
  const [folder,setFolder]=useState('');
  const [entries,setEntries]=useState<Entry[]>([]);
  const [selected,setSelected]=useState<string[]>([]);
  const [drives,setDrives]=useState<Drive[]>([]);
  const [drive,setDrive]=useState('');
  const [action,setAction]=useState<'move'|'delete'|null>(null);
  const [message,setMessage]=useState('');
  const [errors,setErrors]=useState<string[]>([]);
  const [pending,setPending]=useState(false);
  const [transferring,setTransferring]=useState(false);
  const busy=pending||transferring;

  useEffect(()=>{
    if(!open)return;
    let active=true;
    let wasMoving=false;
    let polling=false;
    async function poll(){
      if(polling)return;
      polling=true;
      try {
        const [archive,storage,transfer]=await Promise.all([
          api<{roots:Root[]}>(url),api<{mounts:Drive[]}>('/api/storage'),
          api<{state?:string}>('/api/acquisition/usb-export'),
        ]);
        if(!active)return;
        setRoots(archive.roots);
        if(!archive.roots.some(item=>item.path===root)){
          setRoot(archive.roots[0]?.path||'');
          setFolder('');
        }
        setDrives(storage.mounts.filter(item=>item.usb));
        const moving=transfer.state==='moving'||transfer.state==='cancelling';
        setTransferring(moving);
        if(wasMoving&&!moving)await loadEntries();
        wasMoving=moving;
      }catch(error){if(active)setErrors([String(error)])}
      finally{polling=false}
    }
    void poll();
    const timer=setInterval(poll,2000);
    return ()=>{active=false;clearInterval(timer)};
  },[api,open,root,folder]);

  async function loadEntries(signal?:AbortSignal){
    if(!root)return;
    const query=new URLSearchParams({root,folder});
    try {
      const data=await api<{entries:Entry[]}>(url+'?'+query,{signal});
      if(!signal?.aborted)setEntries(data.entries);
    } catch(error){if(!signal?.aborted){setEntries([]);setErrors([String(error)])}}
  }

  useEffect(()=>{
    if(!open)return;
    const controller=new AbortController();
    setEntries([]);
    setSelected([]);
    void loadEntries(controller.signal);
    return ()=>controller.abort();
  },[api,open,root,folder]);

  async function run(request:'copy'|'move'|'delete'){
    setAction(null);
    setPending(true);setMessage('');setErrors([]);
    try {
      const paths=selected.map(name=>folder?folder+'/'+name:name);
      const result=await api<{removed?:number;errors?:string[]}>(url,{
        method:'POST',body:JSON.stringify({root,paths,action:request,mount_id:drive}),
      });
      setSelected([]);
      if(request==='delete') {
        setMessage(`${result.removed} files and folders deleted.`);
        await loadEntries();
      } else {
        setTransferring(true);
        setMessage('USB transfer started. See the progress bar above.');
      }
      setErrors(result.errors??[]);
    } catch(error){setErrors([String(error)])}
    finally{setPending(false)}
  }

  return <details className="panel" onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary>File Browser</summary>
    {open&&children}
    <label>Capture folder<select value={root} disabled={busy} onChange={e=>{setRoot(e.target.value);setFolder('');setErrors([])}}>
      <option value="">Select a capture folder</option>
      {roots.map(item=><option value={item.path} key={item.path}>
        {item.path}{item.current?' · Current':''}
      </option>)}
    </select></label>
    {root&&<>
      <div className="row"><button type="button" className="secondary" disabled={busy||!folder}
        onClick={()=>setFolder(folder.split('/').slice(0,-1).join('/'))}>Parent folder</button>
        <code>{root}{folder&&'/'+folder}</code>
        <button type="button" className="secondary" disabled={busy} onClick={()=>void loadEntries()}>Refresh</button></div>
      <div className="group-table"><table><thead><tr><th>Select</th><th>Name</th><th>Size</th></tr></thead><tbody>
        {entries.map(entry=><tr key={entry.name}><td><input type="checkbox" aria-label={'Select '+entry.name}
          checked={selected.includes(entry.name)} disabled={busy}
          onChange={event=>setSelected(current=>event.target.checked?[...current,entry.name]:current.filter(name=>name!==entry.name))}/></td>
          <td>{entry.directory?<button className="secondary" type="button" disabled={busy}
            onClick={()=>setFolder(folder?folder+'/'+entry.name:entry.name)}>{entry.name}/</button>:entry.name}</td>
          <td>{entry.directory?'Folder':entry.size<1e6?`${(entry.size/1024).toFixed(1)} KB`:`${(entry.size/1e6).toFixed(1)} MB`}</td></tr>)}
      </tbody></table></div>
      {!entries.length&&<p>No files or folders to display.</p>}
      <label>Destination USB drive<select value={drive} disabled={busy} onChange={event=>setDrive(event.target.value)}>
        <option value="">Select a USB drive</option>{drives.map(item=><option key={item.id} value={item.id}>{item.path}</option>)}
      </select></label>
      <div className="row">
        <button type="button" disabled={busy||!selected.length||!drives.some(item=>item.id===drive)} onClick={()=>void run('copy')}>Copy to USB</button>
        <button type="button" disabled={busy||!selected.length||!drives.some(item=>item.id===drive)} onClick={()=>setAction('move')}>Move to USB</button>
        <button type="button" className="danger" disabled={busy||!selected.length} onClick={()=>setAction('delete')}>Delete selected</button>
      </div>
    </>}
    {action&&<div role="alertdialog" aria-label="Confirm file operation" className="panel">
      <p>{action==='move'?'Moving removes the selected files and folders from their original location.':'Deleting permanently removes the selected files and folders.'} This cannot be reversed.</p>
      <div className="row"><button type="button" className="danger" onClick={()=>void run(action)}>OK</button>
        <button type="button" className="secondary" onClick={()=>setAction(null)}>Cancel</button></div>
    </div>}
    {message&&<p role="status">{message}</p>}
    {errors.map((error,index)=><p key={index} role="alert">{error}</p>)}
  </details>;
}
