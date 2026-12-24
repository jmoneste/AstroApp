import {useCallback,useEffect,useState} from 'react';
import {NumberInput} from './number-input';

type Api=<T>(path:string,init?:RequestInit)=>Promise<T>;
type Settings={resume_after_restart:boolean;safety_enabled:boolean;safety_action:'stop'|'home'|'park';voltage_minimum:number|null;confirm_seconds:number;
  apply_filter_offsets:boolean;alerts_enabled:boolean;alert_local:boolean;alert_server:string;alert_topic:string;alert_completed:boolean;keep_guide_days:number};
type AlertService={running:boolean;host:string;hotspot:string};
type Status={settings:Settings;safety:{sources:string[];reasons:string[];tripped:string};alert_error:string};

function randomTopic() {
  return 'astroapp-'+[...crypto.getRandomValues(new Uint8Array(16))].map(value=>value.toString(16).padStart(2,'0')).join('');
}

export function SafetyBanner({api}:{api:Api}) {
  const [tripped,setTripped]=useState('');
  useEffect(()=>{
    const refresh=()=>void api<Status>('/api/automation').then(status=>setTripped(status.safety.tripped)).catch(()=>{});
    refresh();const timer=setInterval(refresh,10000);
    return()=>clearInterval(timer);
  },[api]);
  return tripped?<div className="error-box" role="alert">Safety stop: {tripped}. New imaging waits until conditions are safe. Paused plans stay paused until you resume them.</div>:null;
}

export function AutomationSettings({api,administrator,visible}:{api:Api;administrator:boolean;visible:boolean}) {
  const [status,setStatus]=useState<Status>();
  const [draft,setDraft]=useState<Settings>();
  const [service,setService]=useState<AlertService>();
  const [message,setMessage]=useState('');
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const refresh=useCallback(()=>api<Status>('/api/automation').then(result=>{setStatus(result);setDraft(current=>current??result.settings)})
    .catch(e=>setError(e.message)),[api]);
  useEffect(()=>{
    if(!visible)return;
    void refresh();const timer=setInterval(()=>void refresh(),10000);
    return()=>clearInterval(timer);
  },[visible,refresh]);
  const local=Boolean(draft?.alerts_enabled&&draft.alert_local);
  useEffect(()=>{
    if(!visible||!local)return;
    const read=()=>void api<AlertService>('/api/automation/alert-service').then(setService).catch(()=>setService(undefined));
    read();const timer=setInterval(read,10000);
    return()=>clearInterval(timer);
  },[visible,local,api]);
  async function perform(work:()=>Promise<string>) {
    setBusy(true);setError('');setMessage('');
    try {setMessage(await work())} catch(e) {setError(e instanceof Error?e.message:String(e))}
    finally {setBusy(false)}
  }
  if(!draft)return <section className="panel"><h2>Automation</h2><p role="status">Reading settings…</p></section>;
  const change=(values:Partial<Settings>)=>setDraft({...draft,...values});
  const check=(key:'resume_after_restart'|'safety_enabled'|'apply_filter_offsets'|'alerts_enabled'|'alert_completed',label:string)=>
    <label className="check"><input type="checkbox" checked={draft[key]} onChange={event=>change({[key]:event.target.checked,
      ...(key==='alerts_enabled'&&event.target.checked&&!draft.alert_topic?{alert_topic:randomTopic()}:{})})}/>{label}</label>;
  const saved=Boolean(status?.settings.alerts_enabled&&status.settings.alert_local&&status.settings.alert_topic===draft.alert_topic);
  return <section className="panel"><h2>Automation</h2>
    <form onSubmit={event=>{event.preventDefault();
      if(draft.safety_enabled&&!status?.settings.safety_enabled&&draft.safety_action!=='stop'&&
        !confirm('The mount will move by itself when conditions become unsafe. Confirm that it can reach its park or home position without hitting anything.'))return;
      void perform(async()=>{const result=await api<Status>('/api/automation',{method:'PUT',body:JSON.stringify(draft)});
        setStatus(result);setDraft(result.settings);return 'Automation settings saved.'})}}>
      <fieldset disabled={!administrator||busy}><legend>Safety stop</legend>
        {check('safety_enabled','Stop imaging when conditions are unsafe')}
        <p className="muted">Uses any connected INDI weather or safety device. Set a minimum voltage to also watch a connected power box.</p>
        {draft.safety_enabled&&<>
          <label>Then<select value={draft.safety_action} onChange={event=>change({safety_action:event.target.value as Settings['safety_action']})}>
            <option value="park">Park the mount</option><option value="home">Send the mount home and stop tracking</option><option value="stop">Leave the mount where it is</option></select></label>
          <label>Wait before stopping (seconds)<NumberInput required min="10" max="900" step="1" value={draft.confirm_seconds} onChange={event=>change({confirm_seconds:Number(event.target.value)})}/></label>
          <label>Minimum voltage (optional)<NumberInput min="1" max="60" step="0.1" value={draft.voltage_minimum??''} onChange={event=>change({voltage_minimum:event.target.value===''?null:Number(event.target.value)})}/></label>
          {status?.settings.safety_enabled&&<p>{status.safety.sources.length?status.safety.sources.join(' · '):'No safety readings yet. Connect a weather device or a power box.'}</p>}
        </>}
      </fieldset>
      <fieldset disabled={!administrator||busy}><legend>Plans</legend>
        {check('resume_after_restart','Continue a plan after a short server restart')}
        <p className="muted">Only when the camera and mount stayed connected and the server was away for less than 20 minutes. After a power cut the plan stays paused, because the mount may not know where it points.</p>

      </fieldset>
      <fieldset disabled={!administrator||busy}><legend>Phone alerts</legend>
        {check('alerts_enabled','Send alerts to my phone')}
        {draft.alerts_enabled&&<>
          <label>Send through<select value={draft.alert_local?'local':'other'} onChange={event=>change({alert_local:event.target.value==='local'})}>
            <option value="local">This server (no internet needed)</option><option value="other">Another ntfy server</option></select></label>
          {draft.alert_local&&service&&(service.running?<p>Alert service: running</p>:
            <p className="notice">The alert service is not running on this server. Install or repair it with <code>sudo bash ./install-alerts.sh</code></p>)}
          <label>Topic<input required minLength={8} maxLength={64} pattern="[A-Za-z0-9_\-]+" autoComplete="off" value={draft.alert_topic} onChange={event=>change({alert_topic:event.target.value})}/></label>
          <button type="button" className="secondary" onClick={()=>change({alert_topic:randomTopic()})}>Create a new private topic</button>
          <p className="muted">Anyone on your network who knows the topic can read your alerts, so keep it hard to guess.</p>
          {!draft.alert_local&&<label>Alert server<input required type="url" value={draft.alert_server} onChange={event=>change({alert_server:event.target.value})}/></label>}
          {draft.alert_local&&service&&saved&&<div>
            <h3>Add this server to your phone</h3>
            <p>Install the free <b>ntfy</b> app first. On Android, open this page on the phone and tap the button.</p>
            <a className="button-link" href={`ntfy://${service.host}/${draft.alert_topic}?secure=false&display=AstroApp`}>Add to the ntfy app</a>
            <p>Or add it by hand. In ntfy, add a subscription, choose <b>Use another server</b> and enter:</p>
            <p>Topic: <code>{draft.alert_topic}</code><br/>Server: <code>http://{service.host}</code></p>
            <p className="muted">This address works on your Wi-Fi and on the server's hotspot. If the phone cannot open it, use the server's IP address on your Wi-Fi, or <code>http://{service.hotspot}</code> on the hotspot.</p>
          </div>}
          {draft.alert_local&&!saved&&<p className="muted">Save to see how to add this server to your phone.</p>}
          {check('alert_completed','Also tell me when a plan finishes')}
          {status?.alert_error&&<p className="notice">{status.alert_error}. AstroApp keeps trying for six hours.</p>}
        </>}
      </fieldset>
      <label>Keep detailed guiding data (days, 0 keeps everything)<NumberInput required disabled={!administrator} min="0" max="3650" step="1" value={draft.keep_guide_days} onChange={event=>change({keep_guide_days:Number(event.target.value)})}/></label>
      {administrator&&<div className="row"><button disabled={busy}>Save automation settings</button>
        {status?.settings.alerts_enabled&&<button type="button" className="secondary" disabled={busy} onClick={()=>void perform(async()=>{await api('/api/automation/test-alert',{method:'POST',body:'{}'});return 'Test alert sent. It should reach your phone within a few seconds.'})}>Send test alert</button>}</div>}
    </form>
    {message&&<p role="status">{message}</p>}
    {error&&<p className="error-box" role="alert">{error}</p>}
  </section>;
}
