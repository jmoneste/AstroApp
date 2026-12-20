import {writePreference} from './profile-preferences';
import {NumberInput} from './number-input';
import {useEffect,useState} from 'react';

type TriggerSettings={start:boolean;filter:boolean;flip:boolean;hours:string;temperature:string};
type Settings={sequence:TriggerSettings;preview:TriggerSettings};
const defaultTriggers:TriggerSettings={start:false,filter:false,flip:false,hours:'',temperature:''};
const storageKey='astroapp.refocus.settings';

function readSettings():Settings{
  try{
    const saved=JSON.parse(localStorage.getItem(storageKey)||'{}');
    return {sequence:{...defaultTriggers,...saved.sequence},preview:{...defaultTriggers,...saved.preview}};
  }catch{return {sequence:defaultTriggers,preview:defaultTriggers}}
}

export function acquisitionRefocus(preview:boolean,camera:number,focuser:string|undefined){
  const policy=readSettings()[preview?'preview':'sequence'];
  if(!policy.start&&!policy.filter&&!policy.flip&&!policy.hours&&!policy.temperature)return null;
  if(!focuser)throw new Error('Assign the EAF in Profile management before using automatic refocus.');
  if(policy.hours&&!(+policy.hours>=.01&&+policy.hours<=48))throw new Error('Refocus interval must be between 0.01 and 48 hours.');
  if(policy.temperature&&!(+policy.temperature>=.1&&+policy.temperature<=50))throw new Error('Refocus temperature change must be between 0.1 and 50 °C.');
  const settings=JSON.parse(localStorage.getItem('astroapp.focus.settings')||'{}');
  let preview_session:string|null=null;
  if(preview){
    preview_session=sessionStorage.getItem('astroapp.focus.preview-session');
    if(!preview_session){
      preview_session=Date.now().toString(36)+'-'+Math.random().toString(36).slice(2);
      sessionStorage.setItem('astroapp.focus.preview-session',preview_session);
    }
  }
  return {camera,focuser:+focuser,exposure:settings.exposure??2,step:settings.step??50,initial_steps:settings.initial_steps??4,
    backlash:settings.backlash??0,limit:settings.limit?+settings.limit:null,reverse:!!settings.reverse,
    at_start:policy.start,after_filter:policy.filter,after_flip:policy.flip,
    every_hours:policy.hours?+policy.hours:null,temperature_change:policy.temperature?+policy.temperature:null,preview_session};
}

export function RefocusSettings({canOperate}:{canOperate:boolean}){
  const [settings,setSettings]=useState(readSettings);
  useEffect(()=>writePreference(storageKey,JSON.stringify(settings)),[settings]);
  return <fieldset disabled={!canOperate}><legend>Automatic refocus</legend>
    <p className="muted">Refocus runs between exposures using the autofocus settings above. A failed run stops the acquisition.</p>
    {(['sequence','preview'] as const).map(mode=>{
      const value=settings[mode];
      const change=(update:Partial<TriggerSettings>)=>setSettings({...settings,[mode]:{...value,...update}});
      return <fieldset key={mode}><legend>{mode==='sequence'?'Quick Run and Session Planner':'Live preview'}</legend>
        <label className="check"><input type="checkbox" checked={value.start} onChange={e=>change({start:e.target.checked})}/>
          {mode==='sequence'?'Before each target starts':'Before first preview in this browser tab'}</label>
        {mode==='sequence'&&<>
          <label className="check"><input type="checkbox" checked={value.filter} onChange={e=>change({filter:e.target.checked})}/>After switching filters</label>
          <label className="check"><input type="checkbox" checked={value.flip} onChange={e=>change({flip:e.target.checked})}/>After an automated meridian flip</label>
        </>}
        <div className="guide-settings">
          <label>Refocus every (hours)<NumberInput min=".01" max="48" step="any" value={value.hours}
            placeholder="Off" onChange={e=>change({hours:e.target.value})}/></label>
          <label>Focuser temperature change (°C)<NumberInput min=".1" max="50" step="any" value={value.temperature}
            placeholder="Off" onChange={e=>change({temperature:e.target.value})}/></label>
        </div>
      </fieldset>;
    })}
  </fieldset>;
}
