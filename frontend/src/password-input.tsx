import {useState,type InputHTMLAttributes} from 'react';

export function PasswordInput(props:Omit<InputHTMLAttributes<HTMLInputElement>,'type'>) {
  const [revealed,setRevealed]=useState(false);
  return <span className="password-input"><input {...props} type={revealed?'text':'password'}/>
    <button type="button" className="secondary" aria-label={revealed?'Hide password':'Show password'} aria-pressed={revealed}
      onClick={()=>setRevealed(value=>!value)}>{revealed?'Hide':'Show'}</button></span>;
}
