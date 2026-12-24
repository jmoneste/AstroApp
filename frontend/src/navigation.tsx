export const names:Record<string,string>={'Video Capture':'Planetary','Devices':'Profile management','Imaging':'Preview','AutoRun':'Quick Run','Offset':'Offset Calculator','Guidescope':'Guidescope Suitability','Exposure':'Exposure Calculator','System Diagnostics':'Diagnostics'};
export const deviceMenus={main:'Main camera',mount:'Mount',eaf:'EAF',caa:'CAA',efw:'EFW',guide:'Guide Camera',power:'Powerbox'} as const;
export type DeviceMenu=keyof typeof deviceMenus;
for(const [key,name] of Object.entries(deviceMenus))names['device-'+key]=name;
const deviceTabs=Object.keys(deviceMenus).map(key=>'device-'+key);
const imaging=['Imaging','Focus','Target Visibility','Framing and Mosaic','Session Planner','Comet Imaging','AutoRun','Guiding','Calibration Frames'];
const tools=['Polar Alignment','EAF Backlash Calculator','Filter Focus Calculator','Offset','Plate Solving','Sampling','Guidescope','Exposure','Clear Outside'];
const sections=['Dashboard','Devices','Equipment Database','Settings','System Diagnostics','Help'];
export function Navigation({tab,select}:{tab:string;select:(name:string)=>void}) {
  const button=(name:string,quick=false,label=names[name]||name)=><button key={name} className={(tab===name?'active ':'')+(quick?'quick-tab':'')}
    aria-current={tab===name?'page':undefined} onClick={()=>select(name)}>{label}</button>;
  return <>
    <label className="workspace-picker">Workspace<select value={tab} onChange={e=>select(e.target.value)}>
      {sections.slice(0,2).map(name=><option key={name} value={name}>{names[name]||name}</option>)}
      <optgroup label="Devices">{deviceTabs.map(name=><option key={name} value={name}>{names[name]}</option>)}</optgroup>
      <optgroup label="Imaging">{imaging.map(name=><option key={name} value={name}>{names[name]||name}</option>)}</optgroup>
      <option value="Video Capture">Planetary</option>
      <option value="Image Gallery">Image Gallery</option>
      <optgroup label="Tools">{tools.map(name=><option key={name} value={name}>{names[name]||name}</option>)}</optgroup>
      {sections.slice(2).map(name=><option key={name} value={name}>{names[name]||name}</option>)}
    </select></label>
    <nav aria-label="Workspaces">{button('Dashboard',true)}
      <details className="menu-group" open={tab==='Devices'||deviceTabs.includes(tab)}><summary>Profile management</summary>{button('Devices',false,'Profiles')}{deviceTabs.map(name=>button(name))}</details>
      <details className="menu-group" open={imaging.includes(tab)}><summary>Imaging</summary>{imaging.map(name=>button(name))}</details>
      {button('Video Capture')}{button('Image Gallery')}
      <details className="menu-group" open={tools.includes(tab)}><summary>Tools</summary>{tools.map(name=>button(name))}</details>
      {sections.slice(2).map(name=>button(name))}
      <div className="tablet-shortcuts">{['Imaging','AutoRun','Image Gallery'].map(name=>button(name,true))}</div>
    </nav>
  </>;
}
