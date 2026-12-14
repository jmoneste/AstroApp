import {useEffect,useState} from 'react';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Bins={edges:number[];counts:number[]};
type Histogram={pixels:number;minimum:number;maximum:number;full:Bins;detail:Bins};

export function AduHistogram({api,path}:{api:Api;path:string}) {
  const [histogram,setHistogram]=useState<Histogram>();
  const [zoomed,setZoomed]=useState(false);
  const [error,setError]=useState('');
  const [hover,setHover]=useState<number|null>(null);
  useEffect(()=>{
    const abort=new AbortController();
    void api<Histogram>(path+'/histogram',{signal:abort.signal})
      .then(value=>{if(!abort.signal.aborted)setHistogram(value)})
      .catch(()=>{if(!abort.signal.aborted)setError('Histogram unavailable for this image.')});
    return ()=>abort.abort();
  },[api,path]);
  const bins=histogram?.[zoomed?'detail':'full'];
  const format=(value:number)=>value.toLocaleString(undefined,{maximumFractionDigits:2});
  const width=520,left=58,right=18,top=13,bottom=124;
  const graphWidth=width-left-right;
  const maxCount=bins?Math.max(1,...bins.counts):1;
  const scale=Math.log1p(maxCount);
  const y=(count:number)=>bottom-(bottom-top)*Math.log1p(count)/scale;
  const hoverBin=hover===null?0:hover;
  const tickLabels=bins?Array.from(new Set([0,...Array.from({length:7},(_,i)=>Math.round(bins.counts.length*(i+1)/8)),bins.counts.length])):[];
  const shownLow=bins?.edges[0];
  const shownHigh=bins?.edges.at(-1);
  return <section className="adu-histogram">
    <div className="row"><strong>ADU histogram</strong>
      <button type="button" className="secondary" disabled={!bins} aria-pressed={zoomed}
        onClick={()=>{setZoomed(!zoomed);setHover(null)}}>{zoomed?'Zoom out':'Zoom in'}</button>
    </div>
    {error?<small>{error}</small>:bins&&histogram?<>
      <svg viewBox="0 0 520 160" role="img" aria-label="Linear image ADU distribution, pixel counts on a logarithmic scale"
        onPointerMove={event=>{
          const rect=event.currentTarget.getBoundingClientRect();
          const x=(event.clientX-rect.left)*width/rect.width;
          setHover(x<left||x>width-right?null:Math.min(bins.counts.length-1,Math.floor((x-left)*bins.counts.length/graphWidth)));
        }} onPointerLeave={()=>setHover(null)}>
        <path d={`M${left} ${top}V${bottom}H${width-right}`} stroke="currentColor" opacity=".55" fill="none"/>
        {bins.counts.map((count,index)=>count>0&&<rect key={index} x={left+graphWidth*index/bins.counts.length} y={y(count)}
          width={graphWidth/bins.counts.length} height={bottom-y(count)} fill="currentColor" opacity={hover===index?1:.65}/>)}
        {zoomed&&bins.edges.map((_,index)=><line key={index} x1={left+graphWidth*index/bins.counts.length}
          x2={left+graphWidth*index/bins.counts.length} y1={bottom} y2={bottom+3} stroke="currentColor" opacity=".55"/>)}
        {(zoomed?tickLabels:[0,.25,.5,.75,1].map(part=>Math.round(part*bins.counts.length)))
          .filter((index,i,list)=>list.indexOf(index)===i).map(index=><text key={index} x={left+graphWidth*index/bins.counts.length} y={143}
            textAnchor={index===0?'start':index===bins.counts.length?'end':'middle'}>{format(bins.edges[index])}</text>)}
        <text x={left-4} y={top+5} textAnchor="end">{format(maxCount)}</text>
        <text x={left-4} y={bottom} textAnchor="end">0</text>
      </svg>
      <small>{hover===null?`${format(zoomed?shownLow!:histogram.minimum)}–${format(zoomed?shownHigh!:histogram.maximum)} ADU · ${format(bins.counts.reduce((sum,count)=>sum+count,0))} displayed pixels · Log pixel count`:
        `${format(bins.edges[hoverBin])}–${format(bins.edges[hoverBin+1])} ADU · ${format(bins.counts[hoverBin])} pixels`}</small>
    </>:<small role="status">Calculating from the linear image…</small>}
  </section>;
}
