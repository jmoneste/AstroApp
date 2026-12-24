import {PasswordInput} from './password-input';
import {useEffect, useState} from 'react';

type Api = <T>(path:string, init?:RequestInit)=>Promise<T>;
type Account = {id:number; username:string; role:string};
const post = (body:unknown):RequestInit => ({method:'POST',body:JSON.stringify(body)});

export function Accounts({api, administrator, onSignedOut}: {api:Api; administrator:boolean; onSignedOut:()=>void}) {
  const [accounts,setAccounts] = useState<Account[]>([]);
  const [username,setUsername] = useState('');
  const [password,setPassword] = useState('');
  const [role,setRole] = useState('viewer');
  const [current,setCurrent] = useState('');
  const [replacement,setReplacement] = useState('');
  const [message,setMessage] = useState('');
  const [error,setError] = useState('');
  const [bypass,setBypass] = useState<boolean>();
  const [busy,setBusy] = useState(false);
  useEffect(()=>{
    if(!administrator)return;
    void api<Account[]>('/api/accounts').then(setAccounts).catch(e=>setError(e.message));
    void api<{login_bypass:boolean}>('/api/status').then(status=>setBypass(status.login_bypass)).catch(e=>setError(e.message));
  },[api,administrator]);
  async function perform(operation:()=>Promise<void>) {
    setBusy(true); setError(''); setMessage('');
    try {await operation()} catch(e) {setError(e instanceof Error ? e.message : String(e))}
    finally {setBusy(false)}
  }
  return <section className="panel">
    <h2>Account security</h2>
    {message&&<p role="status">{message}</p>}{error&&<p className="error-box" role="alert">{error}</p>}
    <form onSubmit={e=>{e.preventDefault();void perform(async()=>{
      await api('/api/account/password',post({current_password:current,new_password:replacement}));
      setCurrent('');setReplacement('');setMessage('Password changed. Other sessions were signed out.');
    })}}>
      <label>Current password<PasswordInput autoComplete="current-password"  required value={current} onChange={e=>setCurrent(e.target.value)}/></label>
      <label>New password<PasswordInput autoComplete="new-password"  minLength={12} required value={replacement} onChange={e=>setReplacement(e.target.value)}/></label>
      <button disabled={busy}>Change password</button>
    </form>
    {administrator&&<>
      <label className="check"><input type="checkbox" checked={bypass??false} disabled={busy||bypass===undefined}
        onChange={e=>{
          const enabled=e.target.checked;
          if(enabled&&!confirm('Allow anyone who can reach AstroApp to enter as administrator without a password?'))return;
          void perform(async()=>{
            const result=await api<{enabled:boolean;signed_out:boolean}>('/api/settings/login-bypass',
              {method:'PUT',body:JSON.stringify({enabled})});
            setBypass(result.enabled);
            if(result.signed_out)onSignedOut();
            else setMessage(result.enabled?'Login bypass enabled.':'Login bypass disabled.');
          });
        }}/>Skip login on this server</label>
      <p className="muted">Anyone who can reach this server can enter as administrator when login bypass is enabled.</p>
      <h2>Viewer and operator accounts</h2>
      <form onSubmit={e=>{e.preventDefault();void perform(async()=>{
        await api('/api/accounts',post({username,password,role}));
        setUsername('');setPassword('');setAccounts(await api<Account[]>('/api/accounts'));
      })}}>
        <label>New account username<input autoComplete="off" required pattern="[a-zA-Z0-9_.\-]{2,40}" value={username} onChange={e=>setUsername(e.target.value)}/></label>
        <label>Initial password<PasswordInput  autoComplete="new-password" minLength={12} required value={password} onChange={e=>setPassword(e.target.value)}/></label>
        <label>Role<select value={role} onChange={e=>setRole(e.target.value)}><option value="viewer">Viewer</option><option value="operator">Operator</option></select></label>
        <button disabled={busy}>Create account</button>
      </form>
      {accounts.map(account=><div className="list-row" key={account.id}><span>{account.username} · {account.role}</span><button className="danger" disabled={busy}
        onClick={()=>{if(confirm(`Remove account ${account.username}?`))void perform(async()=>{
          await api('/api/accounts/'+account.id,{method:'DELETE'});
          setAccounts(await api<Account[]>('/api/accounts'));
        })}}>Remove account</button></div>)}
    </>}
  </section>;
}
