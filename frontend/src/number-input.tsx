import {useState,type ComponentPropsWithoutRef} from 'react';

export function NumberInput({value, onChange, onBlur, readOnly, ...props}: Omit<ComponentPropsWithoutRef<'input'>,'type'>) {
  const [draft,setDraft]=useState<string>();
  const displayed=readOnly ? value : draft??value;
  return <input {...props} type="number" readOnly={readOnly} value={displayed}
    onChange={event=>{
      const text=event.currentTarget.value;
      setDraft(text);
      onChange?.(event);
    }}
    onBlur={event=>{
      if(event.currentTarget.value!=='')setDraft(undefined);
      onBlur?.(event);
    }}/>;
}
