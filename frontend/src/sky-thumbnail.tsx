import {useState} from 'react';

export function SkyThumbnail({ra,dec,label}:{ra:number;dec:number;label:string}) {
  const [failed,setFailed]=useState('');
  const url=`/api/astronomy/survey?ra=${ra}&dec=${dec}&fov=2&offline=true&thumbnail=true`;
  return failed===url?<small>No cached image</small>:
    <img className="target-thumb" loading="lazy" alt={label} src={url} onError={()=>setFailed(url)}/>;
}
