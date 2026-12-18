import {useEffect,useState} from 'react';
import {imagingSlots,loadRig,type Rig} from './rig';
import {mountDefaults} from './mount-plan';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
export type RigDevice={DeviceName:string;DeviceType:string;DeviceNumber:number;Connected:boolean;DSLR?:boolean;CanSetTemperature?:boolean;CanSwitchCooler?:boolean};
export function cameraName(rig:Rig, device:RigDevice) {
  const role=imagingSlots(rig).find(slot=>rig.slots[slot]===String(device.DeviceNumber));
  const label=role&&rig.side?rig.labels?.[role]:undefined;
  return label?label+' · '+device.DeviceName:device.DeviceName;
}
export function rotatorFor(rig:Rig,camera:string|number) {
  return rig.side&&String(camera)===rig.slots.second?rig.slots.caaSecond:
    rig.side&&String(camera)===rig.slots.third?rig.slots.caaThird:String(camera)===rig.slots.main?rig.slots.caa:'';
}

export function useRigDevices(api:Api,server?:number,active=true) {
  const [rig,setRig]=useState(loadRig);
  const [mount,setMount]=useState(mountDefaults);
  const [devices,setDevices]=useState<RigDevice[]>([]);
  useEffect(()=>{
    if(!active||!server)return;
    let alive=true;
    const refresh=()=>{
      setRig(loadRig());
      setMount({...mountDefaults(),server:String(server)});
      void api<{devices:RigDevice[]}>('/api/servers/'+server+'/devices')
        .then(result=>{if(alive)setDevices(result.devices)}).catch(()=>{if(alive)setDevices([])});
    };
    refresh();
    const timer=setInterval(refresh,4000);
    window.addEventListener('astro-rig',refresh);
    return ()=>{alive=false;clearInterval(timer);window.removeEventListener('astro-rig',refresh)};
  },[api,server,active]);
  const ready=devices.some(d=>d.Connected&&d.DeviceType==='telescope'&&String(d.DeviceNumber)===rig.slots.mount);
  const cameras=devices.filter(d=>d.DeviceType==='camera'&&d.Connected&&(!d.DSLR||!rig.side&&String(d.DeviceNumber)===rig.slots.main)&&
    String(d.DeviceNumber)!==rig.slots.guide&&(imagingSlots(rig).some(slot=>rig.slots[slot]===String(d.DeviceNumber))));
  return {rig,mount,ready,cameras,devices};
}
