/// <reference types="vite/client" />
import {useState} from 'react';
import Markdown from 'react-markdown';
import {DslrHelp} from './dslr-help';
import {names} from './navigation';
import manual from './manual.md?raw';

const [intro,...sections]=manual.split(/^## /m);
const topics=sections.map(section=>{
  const end=section.indexOf('\n');
  const title=section.slice(0,end).trim();
  const tab=title==="GoTo"?"AutoRun":Object.keys(names).find(key=>names[key]===title)??title;
  return {title,tab,body:section.slice(end+1).trim()};
});

export function Help({open,api}:{open:(tab:string)=>void;api:<T>(path:string,init?:RequestInit)=>Promise<T>}){
  const [query,setQuery]=useState('');
  const terms=query.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const matches=topics.filter(topic=>terms.every(term=>(topic.title+' '+topic.body).toLowerCase().includes(term)));
  return <section className="panel astro-manual">
    <Markdown>{intro}</Markdown>
    <label>Search the manual<input type="search" value={query} onChange={e=>setQuery(e.target.value)}
      placeholder="Try dither, filter, gain or offline cache"/></label>
    {terms.length>0&&<p role="status">{matches.length} matching {matches.length===1?'section':'sections'}</p>}
    {matches.map(({tab,title,body})=><details key={title} open={terms.length?true:undefined}>
      <summary>{title}</summary>
      <div className="manual-topic"><Markdown urlTransform={url=>url.startsWith('../../')
        ?'https://github.com/jmoneste/AstroApp/blob/main/'+url.slice(6):url}>{body}</Markdown>
      {tab==='Devices'&&<DslrHelp api={api}/>}
      {tab!=='Help'&&<button className="secondary" onClick={()=>open(tab)}>Open workspace</button>}</div>
    </details>)}
  </section>;
}
