import {writePreference} from './profile-preferences';
import {useState} from 'react';

type RecordFile={version:1;kind:string;name:string;data:unknown};
export function object(value:unknown):Record<string,unknown> {
  if(!value||typeof value!=='object'||Array.isArray(value))throw new Error('Invalid project data.');
  return value as Record<string,unknown>;
}
export function range(value:unknown,min:number,max:number){
  if(typeof value!=='number'||!Number.isFinite(value)||value<min||value>max)throw new Error('Project coordinates or settings are invalid.');
  return value;
}
function saved(key:string):RecordFile[]{
  try{return JSON.parse(localStorage.getItem(key)??'[]')}catch{return []}
}
export function Projects({kind,data,load,defaultName,accept=[kind]}:{
  kind:string;data:unknown;load:(data:unknown,kind:string)=>void;defaultName:string;accept?:string[];
}) {
  const key='astroapp.projects.'+kind;
  const [list,setList]=useState(()=>saved(key));
  const [name,setName]=useState('');
  const [chosen,setChosen]=useState('');
  const [note,setNote]=useState('');
  const record=():RecordFile=>({version:1,kind,name:(name.trim()||defaultName||kind).slice(0,100),data});
  function persist(items:RecordFile[]){writePreference(key,JSON.stringify(items));setList(items)}
  function use(item:unknown){
    const file=object(item);
    if(file.version!==1||typeof file.kind!=='string'||!accept.includes(file.kind))throw new Error('Choose an AstroApp JSON file for this workspace.');
    load(file.data,file.kind);
    setName(typeof file.name==='string'?file.name.slice(0,100):'');
    setNote('Project loaded.');
  }
  function action(work:()=>void){try{work()}catch(e){setNote(String(e))}}
  return <fieldset><legend>Saved projects</legend>
    <label>Project name<input maxLength={100} value={name} placeholder={defaultName} onChange={e=>setName(e.target.value)}/></label>
    <div className="row">
      <button type="button" disabled={!data} onClick={()=>action(()=>{const item=record();persist([...list.filter(x=>x.name!==item.name),item]);setChosen(item.name);setNote('Project saved.');})}>Save project</button>
      <button type="button" className="secondary" disabled={!data} onClick={()=>action(()=>{
        const item=record(),url=URL.createObjectURL(new Blob([JSON.stringify(item,null,2)],{type:'application/json'}));
        const link=document.createElement('a');link.href=url;link.download=item.name.replace(/[^a-z0-9-]+/gi,'-')+'.json';link.click();
        setTimeout(()=>URL.revokeObjectURL(url),1000);
      })}>Export JSON</button>
    </div>
    <label>Saved project<select value={chosen} onChange={e=>setChosen(e.target.value)}><option value="">Select a project</option>
      {list.map(item=><option key={item.name}>{item.name}</option>)}</select></label>
    <div className="row">
      <button type="button" className="secondary" disabled={!chosen} onClick={()=>action(()=>use(list.find(item=>item.name===chosen)))}>Load project</button>
      <button type="button" className="secondary" disabled={!chosen} onClick={()=>action(()=>{persist(list.filter(item=>item.name!==chosen));setChosen('');setNote('Project deleted.');})}>Delete project</button>
    </div>
    <label>Import JSON<input type="file" accept=".json,application/json" onChange={e=>{
      const input=e.currentTarget,file=input.files?.[0];input.value='';
      if(!file)return;
      if(file.size>1024*1024){setNote('Choose a JSON file under 1 MB.');return}
      void file.text().then(value=>action(()=>use(JSON.parse(value)))).catch(error=>setNote(String(error)));
    }}/></label>
    {note&&<p role="status">{note}</p>}
  </fieldset>;
}
