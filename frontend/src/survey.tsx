import {writePreference} from './profile-preferences';
import {useState} from 'react';

export type SurveySource='offline'|'dss';
export function useSurveySource() {
  const [source,setSource]=useState<SurveySource>(()=>localStorage.getItem('astroapp.survey-source')==='dss'?'dss':'offline');
  return [source,(value:SurveySource)=>{setSource(value);writePreference('astroapp.survey-source',value)}] as const;
}
export function SurveySourceSelect({source,change}:{source:SurveySource;change:(value:SurveySource)=>void}) {
  return <label>Image source<select value={source} onChange={e=>change(e.target.value as SurveySource)}>
    <option value="offline">Offline cache</option><option value="dss">DSS survey</option>
  </select></label>;
}
export function surveyURL(ra:number,dec:number,fov:number,source:SurveySource) {
  return '/api/astronomy/survey?'+new URLSearchParams({ra:String(ra),dec:String(dec),fov:String(fov),source});
}
export function surveyError(source:SurveySource) {
  return source==='offline'?'No offline image covers these coordinates and field of view.':'DSS image unavailable. Check the internet connection or choose Offline cache.';
}
