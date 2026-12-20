import {NumberInput} from './number-input';
import {useProfileRig} from './rig';
import {useEffect, useState} from 'react';

export type Equipment = {id:number; category:string; manufacturer:string; model:string; properties:Record<string,unknown>};
type Api = <T>(path:string, init?:RequestInit)=>Promise<T>;
export const cameraCategories = ['Main camera','Guide camera'];
export const opticsCategories = ['Telescope','Camera lens','Guide scope'];
export const opticalLabels = {
  aperture_mm:'Aperture (mm)', focal_length_mm:'Focal length (mm)', pixel_um:'Pixel size (µm)',
  sensor_width_mm:'Sensor width (mm)', sensor_height_mm:'Sensor height (mm)', driver_model:'Camera name reported by its driver',
  gain:'Default gain (HCG when available)',offset:'Default offset',multiplier:'Optical multiplier'
};
export type OpticalKey = keyof typeof opticalLabels;
export function opticalKeys(category:string): OpticalKey[] {
  if (cameraCategories.includes(category)) return ['pixel_um','sensor_width_mm','sensor_height_mm','driver_model','gain','offset'];
  if (['Barlow','Reducer','Extender','HyperStar'].includes(category)) return ['multiplier'];
  if (category==='Telescope') return ['aperture_mm','focal_length_mm'];
  return opticsCategories.includes(category) ? ['focal_length_mm'] : [];
}
export function profileCamera(items:Equipment[],driverName:unknown){
  const key=(value:unknown)=>String(value??'').toLowerCase().replace(/[^a-z0-9]/g,'')
     .replace(/^(zwocamera|zwoccd|zwo|playeroneastronomy|playeroneccd|playerone)/,'').replace(/(camera|pro)$/,'').replace(/^xenam$/,'xena');
  return driverName?items.find(item=>cameraCategories.includes(item.category)&&
    [item.model,item.properties.driver_model,item.manufacturer+' '+item.model].some(value=>key(value)===key(driverName))):undefined;
}

export function EquipmentSelect({label, items, categories, select, profileId}:{
  label:string; items:Equipment[]; categories:string[]; select:(item:Equipment)=>void;profileId?:number|null
}) {
  const choices=items.filter(item=>categories.includes(item.category));
  const initial=choices.find(item=>item.id===profileId);
  const [value,setValue]=useState(()=>initial?String(initial.id):'');
  useEffect(()=>{
    if(initial){setValue(String(initial.id));select(initial)}
    else if(profileId===null)setValue('');
  },[initial,profileId]);
  return <label>{label}<select value={value} onChange={e=>{
    setValue(e.target.value);
    const selected=choices.find(item=>item.id===Number(e.target.value));
    if(selected) select(selected);
  }}><option value="">Choose from equipment database</option>
    {choices.map(item=><option key={item.id} value={item.id}>{item.manufacturer} {item.model}</option>)}
  </select></label>;
}

export function AccessorySelect({label,items,onChange,factor,accessoryId}:{label:string;items:Equipment[];factor?:number;accessoryId?:number|null;onChange:(factor:number,id?:number)=>void}) {
  const choices=items.filter(item=>['Barlow','Reducer','Extender','HyperStar','Accessory'].includes(item.category)&&Number(item.properties.multiplier)>0);
  return <label>{label}<select value={factor===undefined?undefined:String(accessoryId??(factor===1?"":choices.find(item=>Number(item.properties.multiplier)===factor)?.id??""))} defaultValue={factor===undefined?"":undefined} onChange={e=>{
    const item=choices.find(entry=>String(entry.id)===e.target.value);
    onChange(item?Number(item.properties.multiplier):1,item?.id);
  }}><option value="">None · 1×</option>{choices.map(item=><option key={item.id} value={item.id}>
    {item.manufacturer} {item.model} · {Number(item.properties.multiplier).toLocaleString(undefined,{maximumFractionDigits:4})}×</option>)}</select></label>;
}

type Mode = 'Sampling'|'Guidescope'|'Field of View';
type Values = Record<string,string>;
type Results = Record<string,number|string>;
const modes = {
  'Sampling': [['pixel_um','Pixel size (µm)',''],['focal_mm','Native focal length (mm)',''],['binning','Binning','1'],
    ['multiplier','Optical multiplier','1'],['fwhm_arcsec','Effective FWHM (arcsec)','2.5']],
  'Guidescope': [['pixel_um','Main pixel size (µm)',''],['focal_mm','Main focal length (mm)',''],['binning','Main binning','1'],
    ['multiplier','Main optical multiplier','1'],['guide_pixel_um','Guide pixel size (µm)',''],['guide_focal_mm','Guide focal length (mm)',''],
    ['guide_binning','Guide binning','1'],['guide_multiplier','Guide optical multiplier','1'],['maximum_ratio','Preferred maximum guide-to-main ratio','5']],
  'Field of View': [['sensor_width_mm','Sensor width (mm)',''],['sensor_height_mm','Sensor height (mm)',''],
    ['focal_mm','Native focal length (mm)',''],['multiplier','Optical multiplier','1']]
} as const;
const labels:Record<string,string>={
  image_scale_arcsec_px:'Image scale (arcsec/pixel)',pixels_per_fwhm:'Pixels per stellar FWHM',
  main_scale:'Main image scale (arcsec/pixel)',guide_scale_arcsec_px:'Guide image scale (arcsec/pixel)',
  guide_to_main_ratio:'Guide-to-main scale ratio',minimum_guide_focal_mm:'Suggested minimum effective guide focal length (mm)',
  width_deg:'Horizontal field (°)',height_deg:'Vertical field (°)',diagonal_deg:'Diagonal field (°)',classification:'Sampling assessment'
};
function SamplingOptions({values, result, items}:{values:Values;result:Results;items:Equipment[]}) {
  const current=Number(result.image_scale_arcsec_px);
  const fwhm=Number(values.fwhm_arcsec);
  const multiplier=Number(values.multiplier);
  const binning=Number(values.binning);
  const pixel=Number(values.pixel_um);
  const options=[
    ...items.filter(item=>['Barlow','Reducer','Extender','HyperStar'].includes(item.category)&&Number(item.properties.multiplier)>0)
      .map(item=>({label:`${item.manufacturer} ${item.model}`,scale:current*multiplier/Number(item.properties.multiplier)})),
    ...(multiplier!==1?[{label:'Remove optical accessory',scale:current*multiplier}]:[]),
    ...[1,2,3,4].filter(bin=>bin!==binning).map(bin=>({label:`Bin ${bin} if supported`,scale:current*bin/binning})),
    ...items.filter(item=>cameraCategories.includes(item.category)&&Number(item.properties.pixel_um)>0)
      .map(item=>({label:`${item.manufacturer} ${item.model}`,scale:current*Number(item.properties.pixel_um)/pixel})),
  ];
  const distance=(ratio:number)=>Math.max(2-ratio,ratio-3,0);
  const seen=new Set<string>();
  const better=options.filter(item=>{
    const key=`${item.label}/${item.scale}`;
    if(seen.has(key))return false;
    seen.add(key);
    return distance(fwhm/item.scale)<distance(fwhm/current);
  }).sort((a,b)=>distance(fwhm/a.scale)-distance(fwhm/b.scale)).slice(0,6);
  return <>
    <p>At this effective FWHM, the 2–3 pixel range corresponds to {(fwhm/3).toFixed(2)}–{(fwhm/2).toFixed(2)} arcsec/pixel.</p>
    {better.length>0&&<><h3>Equipment changes to compare</h3>
      {better.map(item=><div className="result" key={item.label+item.scale}><span>{item.label}</span>
        <b>{item.scale.toFixed(2)}″/px · {(fwhm/item.scale).toFixed(2)} pixels per FWHM</b></div>)}
      <p className="muted">A reducer widens the field. A Barlow narrows it and increases focal ratio. Binning changes the sampling and data volume. Verify backfocus, image circle and supported binning before choosing.</p></>}
  </>;
}

export function OpticsCalculator({mode,items,api}:{mode:Mode;items:Equipment[];api:Api}) {
  const fields=modes[mode];
  const rig=useProfileRig();
  const imagingCamera=profileCamera(items,rig.deviceSettings?.[rig.slots.main]?.device_name);
  const guideCamera=profileCamera(items,rig.deviceSettings?.[rig.slots.guide]?.device_name);
  const [values,setValues]=useState<Values>(()=>Object.fromEntries(fields.map(([key,,value])=>[key,value])));
  useEffect(()=>setValues(v=>({...v,multiplier:String(rig.opticalMultiplier??1)})),[rig.opticalMultiplier]);
  const [result,setResult]=useState<Results|null>(null);
  const [error,setError]=useState('');
  const [missing,setMissing]=useState('');
  const [notes,setNotes]=useState<Record<string,string>>({});
  useEffect(()=>{
    setResult(null);
    setError('');
    if(fields.some(([key])=>!Number.isFinite(+values[key])||+values[key]<=0|| (key.includes('binning')&&(!Number.isInteger(+values[key])||+values[key]>16)))) return;
    const abort=new AbortController();
    const calculate=async()=>{
      const send=(name:string,body:Record<string,number>)=>api<Results>('/api/calculations/'+name,{method:'POST',body:JSON.stringify(body),signal:abort.signal});
      const n=Object.fromEntries(Object.entries(values).map(([key,value])=>[key,Number(value)]));
      try {
        let answer;
        if(mode==='Field of View') answer=await send('fov',{sensor_width_mm:n.sensor_width_mm,sensor_height_mm:n.sensor_height_mm,focal_mm:n.focal_mm*n.multiplier});
        else if(mode==='Sampling') answer=await send('sampling',n);
        else {
          const main=await send('sampling',{pixel_um:n.pixel_um,focal_mm:n.focal_mm,binning:n.binning,multiplier:n.multiplier,fwhm_arcsec:1});
          const scale=Number(main.image_scale_arcsec_px);
          answer={main_scale:scale,...await send('guiding',{main_scale:scale,guide_pixel_um:n.guide_pixel_um,
            guide_focal_mm:n.guide_focal_mm*n.guide_multiplier,binning:n.guide_binning,maximum_ratio:n.maximum_ratio})};
        }
        if(!abort.signal.aborted)setResult(answer);
      } catch(e) {if(!abort.signal.aborted)setError(e instanceof Error?e.message:String(e))}
    };
    const timer=setTimeout(()=>void calculate(),200);
    return ()=>{clearTimeout(timer);abort.abort()};
  },[mode,fields,values,api]);
  function fill(item:Equipment, mapping:Record<string,OpticalKey>) {
    const entries=Object.entries(mapping).map(([field,property])=>{
      const value=Number(item.properties[property]);
      return [field,Number.isFinite(value)&&value>0?String(value):''];
    });
    setValues(current=>({...current,...Object.fromEntries(entries)}));
    const key=Object.keys(mapping)[0];
    setNotes(current=>({...current,[key]:typeof item.properties.pixel_mode==='string'?item.properties.pixel_mode:''}));
    setMissing(entries.some(([,v])=>!v)?`Add the missing specifications for ${item.model} in Equipment Database, then select it again.`:'');
  }
  return <div className="two"><section className="panel">
    <h2>Equipment and settings</h2>
    <EquipmentSelect profileId={rig.telescope} label="Imaging telescope or lens" items={items} categories={['Telescope','Camera lens']} select={item=>fill(item,{focal_mm:'focal_length_mm'})}/>
    <EquipmentSelect profileId={imagingCamera?.id} label="Imaging camera" items={items} categories={cameraCategories} select={item=>fill(item,mode==='Field of View'
      ?{sensor_width_mm:'sensor_width_mm',sensor_height_mm:'sensor_height_mm'}:{pixel_um:'pixel_um'})}/>
    {mode==='Guidescope'&&<>
      <EquipmentSelect label="Guide optics" items={items} categories={opticsCategories} select={item=>fill(item,{guide_focal_mm:'focal_length_mm'})}/>
      <EquipmentSelect profileId={guideCamera?.id} label="Guide camera" items={items} categories={cameraCategories} select={item=>fill(item,{guide_pixel_um:'pixel_um'})}/>
    </>}
    <AccessorySelect label="Imaging reducer or Barlow" items={items} factor={Number(values.multiplier)} onChange={factor=>setValues(v=>({...v,multiplier:String(factor)}))}/>
    {mode==='Guidescope'&&<AccessorySelect label="Guide reducer or Barlow" items={items} onChange={factor=>setValues(v=>({...v,guide_multiplier:String(factor)}))}/>}
    {missing&&<p role="status">{missing}</p>}
    {Object.entries(notes).filter(([,note])=>note).map(([key,note])=><p key={key} className="muted">{note}</p>)}
    {mode==='Sampling'&&<div className="row">{[['Good seeing',1],['Average seeing',2],['Poor seeing',3.5]].map(([label,fwhm])=>
      <button key={label} className="secondary" onClick={()=>setValues(v=>({...v,fwhm_arcsec:String(fwhm)}))}>{label} · {fwhm}″</button>)}</div>}
    <div className="form-fields">{fields.map(([key,label])=><label key={key}>{label}<NumberInput min={key.includes('binning')?1:0.000001}
      max={key.includes('binning')?16:undefined} step={key.includes('binning')?1:'any'} value={values[key]}
      readOnly={key.includes('focal_mm')||key.includes('pixel_um')||key.includes('multiplier')}
      onChange={e=>setValues({...values,[key]:e.target.value})}/></label>)}</div>
    {error&&<p className="error-box" role="alert">{error}</p>}
  </section><section className="panel"><h2>Results</h2>
    {result?<>
      {Object.entries(result).map(([key,value])=><div className="result" key={key}><span>{labels[key]}</span><b>{typeof value==='number'?value.toFixed(3):value}</b></div>)}
      {mode==='Sampling'&&<p>{result.classification==='undersampled'?'The assumed star width spans fewer than two pixels. Smaller pixels or a longer focal length can sample more detail.':result.classification==='oversampled'?'The assumed star width spans more than three pixels. A shorter focal length or binning can reduce sampling and data volume.':'The assumed star width spans two to three pixels, a practical starting range for deep-sky imaging.'} Measured star width also reflects focus and guiding.</p>}
      {mode==='Sampling'&&<SamplingOptions values={values} result={result} items={items}/>}
      {mode==='Guidescope'&&<p>One guide pixel spans {Number(result.guide_to_main_ratio).toFixed(2)} imaging pixels. {Number(result.guide_to_main_ratio)>Number(values.maximum_ratio)?'This exceeds your preferred maximum. A longer guide focal length or smaller guide pixels would lower the ratio.':'This is within your preferred maximum.'} Compare with measured guiding RMS and check for flexure.</p>}
      {mode==='Field of View'&&<p>A target larger than the horizontal or vertical field may require a different camera angle or a mosaic. A reducer widens the field by shortening the effective focal length.</p>}
    </>:<p>Choose saved equipment. Results update when all required specifications are available.</p>}
  </section></div>;
}
