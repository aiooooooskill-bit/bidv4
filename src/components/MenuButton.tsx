import {useEffect,useRef,useState,type ReactNode} from 'react';
import {createPortal} from 'react-dom';
import {autoUpdate,computePosition,flip,hide,offset,shift,size} from '@floating-ui/dom';
import {useWorkbenchVisible} from '../lib/workbenchVisibility';

const focusables=(root:HTMLElement)=>Array.from(root.querySelectorAll<HTMLElement>('button:not(:disabled),a[href]'));

// 下拉菜单：按钮 + 浮层；点击菜单内的按钮或链接后关闭。
export function MenuButton({label,title,disabled,active,children}:{label:ReactNode;title?:string;disabled?:boolean;active?:boolean;children:ReactNode}){
 const visible=useWorkbenchVisible();
 const [open,setOpen]=useState(false);
 const anchor=useRef<HTMLButtonElement>(null),popup=useRef<HTMLDivElement>(null);
 const close=(focus=true)=>{setOpen(false);if(focus)anchor.current?.focus()};
 useEffect(()=>{if(!visible||disabled)setOpen(false)},[visible,disabled]);
 useEffect(()=>{
  if(!open)return;
  const outside=(e:Event)=>{if(!anchor.current?.contains(e.target as Node)&&!popup.current?.contains(e.target as Node))setOpen(false)};
  document.addEventListener('pointerdown',outside);
  return()=>document.removeEventListener('pointerdown',outside);
 },[open]);
 useEffect(()=>{
  const reference=anchor.current,floating=popup.current;if(!open||!reference||!floating)return;
  let active=true,positioned=false;
  const cleanup=autoUpdate(reference,floating,()=>{
   void computePosition(reference,floating,{placement:'bottom-end',strategy:'fixed',middleware:[offset(6),flip({padding:8}),shift({padding:8}),size({padding:8,apply({availableWidth,availableHeight,elements}){Object.assign(elements.floating.style,{maxWidth:Math.max(0,availableWidth)+'px',maxHeight:Math.max(0,availableHeight)+'px'})}}),hide({strategy:'referenceHidden'})]}).then(({x,y,middlewareData})=>{
    if(!active)return;if(middlewareData.hide?.referenceHidden){setOpen(false);return}
    Object.assign(floating.style,{left:x+'px',top:y+'px',visibility:'visible'});
    if(!positioned){positioned=true;focusables(floating)[0]?.focus()}
   });
  });
  return()=>{active=false;cleanup()};
 },[open]);
 const keys=(e:React.KeyboardEvent)=>{
  const floating=popup.current;if(!floating)return;
  if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close()}
  const items=focusables(floating),index=items.indexOf(document.activeElement as HTMLElement);
  if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();items[(index+(e.key==='ArrowDown'?1:items.length-1))%items.length]?.focus()}
  if(e.key==='Tab'){e.preventDefault();close()}
 };
 return <>
  <button ref={anchor} className="bp-btn bp-menu-button" type="button" title={title} disabled={disabled} data-active={open||active} aria-haspopup="menu" aria-expanded={open} onClick={()=>setOpen(v=>!v)} onKeyDown={e=>{if(e.key==='ArrowDown'&&!open){e.preventDefault();setOpen(true)}}}>{label} ▾</button>
  {open&&visible?createPortal(<div className="bid-ui bp-menu-layer"><div ref={popup} className="bp-menu" role="menu" style={{visibility:'hidden'}} onKeyDown={keys} onClick={e=>{if((e.target as HTMLElement).closest('button,a'))close(false)}}>{children}</div></div>,document.body):null}
 </>;
}
