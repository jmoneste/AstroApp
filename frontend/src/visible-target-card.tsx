import {useState} from 'react';
import {surveyURL,type SurveySource} from './survey';

export type CatalogObject={name:string;aliases:string;ra:number;dec:number;object_type:string;constellation:string|null};
export type Visible=CatalogObject&{altitude:number;moon_separation:number;hours_above:number;altitudes:number[];
  common_name:string|null;major_arcmin:number|null;minor_arcmin:number|null;magnitude:number|null;field_fill:number|null};
export type VisibilityList={targets:Visible[];total:number;moon_illumination:number;minimum_altitude:number;
  start:string;darkness:boolean[];solar_altitudes:number[]};

const objectTypes:Record<string,string>={
  G:'Galaxy',GPair:'Galaxy pair',GTrpl:'Galaxy triplet',GGroup:'Galaxy group',
  Neb:'Nebula',EmN:'Emission nebula',RfN:'Reflection nebula',DrkN:'Dark nebula',
  PN:'Planetary nebula',HII:'H II region',SNR:'Supernova remnant',
  OCl:'Open cluster',GCl:'Globular cluster','Cl+N':'Cluster with nebula','As*':'Stellar association',
  '*':'Star','**':'Double star','*Ass':'Stellar association',
};
const hhmm=(stamp:number)=>new Date(stamp).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',hour12:false});
const hour=3_600_000;
const axis={left:31,right:316,top:16,bottom:111};
const x=(time:number)=>axis.left+(axis.right-axis.left)*time;
const y=(altitude:number)=>axis.top+(90-Math.max(-15,altitude))*(axis.bottom-axis.top)/105;

export function VisibleTargetCard({target,result,now,source,useCoordinates,favorite,toggleFavorite}:{
  target:Visible;result:VisibilityList;now:number;source:SurveySource;useCoordinates:()=>void;favorite?:boolean;toggleFavorite?:()=>void;
}){
  const [failed,setFailed]=useState('');
  const title=target.common_name||target.name;
  const messier=/^M(\d+)\b/.exec(target.aliases);
  const identifier=messier?'M '+messier[1]:target.name.replace(/^(NGC|IC)0*(\d+)/,'$1 $2');
  const start=Date.parse(result.start);
  const fraction=(now-start)/(24*hour);
  const count=target.altitudes.length-1;
  const sample=fraction*count;
  const index=Math.floor(sample);
  const altitudeNow=fraction>=0&&fraction<=1
    ?target.altitudes[index]+(target.altitudes[Math.min(index+1,count)]-target.altitudes[index])*(sample-index):null;
  const peak=Math.max(...target.altitudes);
  const peakTime=start+24*hour*target.altitudes.indexOf(peak)/count;
  const fov=Math.max(.2,Math.min(12,(target.major_arcmin??60)/60*1.65));
  const image=surveyURL(target.ra,target.dec,fov,source)+'&thumbnail=true';
  const altitudePath=target.altitudes.map((altitude,i)=>`${x(i/count)},${y(altitude)}`).join(' ');
  return <article className="visible-target-card">
    <div className="visible-target-photo">
      {failed!==image&&<img src={image} alt="" loading="lazy" onError={()=>setFailed(image)}/>}
      <div className="visible-target-copy">
        <h3>{title}</h3>
        <p>{identifier!==title&&<><strong>{identifier}</strong> · </>}{objectTypes[target.object_type]||target.object_type}
          {target.constellation&&' · '+target.constellation}</p>
        <div className="visible-target-meta">
          {target.major_arcmin!==null&&<span>{target.major_arcmin.toFixed(1)}′{target.minor_arcmin!==null&&' × '+target.minor_arcmin.toFixed(1)+'′'}</span>}
          {target.magnitude!==null&&<span>Mag {target.magnitude.toFixed(1)}</span>}
          {target.field_fill!==null&&<span>{Math.round(target.field_fill*100)}% of frame</span>}
          {failed===image&&<span>Survey image unavailable</span>}
        </div>
      </div>
      <div className="visible-target-footer">
        <span>{target.hours_above.toFixed(1)} h above {result.minimum_altitude}°</span>
        <button className="secondary" onClick={useCoordinates}>Use coordinates</button>
        {toggleFavorite&&<button className="secondary" aria-pressed={favorite} onClick={toggleFavorite}>{favorite?'Remove favorite':'Save favorite'}</button>}
      </div>
    </div>
    <div className="visible-target-chart">
      <svg viewBox="0 0 330 134" role="img" aria-label={`${title} altitude from ${new Date(start).toLocaleString()}`}>
        {result.darkness.slice(0,-1).map((dark,i)=>{
          const solar=result.solar_altitudes?.[i];
          if(!dark&&(solar===undefined||solar>=0))return null;
          return <rect key={i} x={x(i/count)} y={axis.top} width={(axis.right-axis.left)/count+.15}
            height={axis.bottom-axis.top} className={dark?'target-darkness':'target-twilight'}/>;
        })}
        {[0,30,60,90].map(level=><g key={level}>
          <line x1={axis.left} x2={axis.right} y1={y(level)} y2={y(level)} className="target-gridline"/>
          <text x={axis.left-4} y={y(level)+3} textAnchor="end">{level}°</text>
        </g>)}
        <line x1={axis.left} x2={axis.right} y1={y(result.minimum_altitude)} y2={y(result.minimum_altitude)} className="target-threshold"/>
        <polyline points={altitudePath} className="target-curve"/>
        {[0,.25,.5,.75,1].map(time=><text key={time} x={x(time)} y="127"
          textAnchor={time===0?'start':time===1?'end':'middle'}>{hhmm(start+24*hour*time)}</text>)}
        {altitudeNow!==null&&<>
          <line x1={x(fraction)} x2={x(fraction)} y1={axis.top} y2={axis.bottom} className="target-now-line"/>
          <circle cx={x(fraction)} cy={y(altitudeNow)} r="3.7" className="target-now-dot"/>
          <text x={Math.max(axis.left+10,Math.min(axis.right-10,x(fraction)))} y="12" textAnchor="middle" className="target-now-label">Now</text>
        </>}
      </svg>
      <div className="visible-target-chart-footer">
        {altitudeNow!==null&&<span>Now {altitudeNow.toFixed(1)}°</span>}
        <span>Peak {peak.toFixed(1)}° at {hhmm(peakTime)}</span>
      </div>
    </div>
  </article>;
}
