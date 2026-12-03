import { useLayoutEffect, useRef } from "react";
import { createRoot, type Root } from "react-dom/client";
import { setWorkbenchVisible } from "./lib/workbenchVisibility";
import App from "./App";
import {AGENT_OPEN_EVENT} from './lib/agentConversation';
import baseCss from "./styles.css";
import readerCss from "./reader.css";
import workspaceCss from "./workspace.css";
import {startRenderService} from './lib/renderService';
import {startBusinessLinks} from './lib/businessLinks';
import {startProjectUpdates,PROJECTS_CHANGED_EVENT} from './lib/projectUpdates';
import tokensCss from '../docs/ui/tokens.css';
import libraryCss from './library.css';
const cssText=tokensCss+baseCss+readerCss+workspaceCss+libraryCss;

/**
 * dsh client 插件。契约见 docs/dsh-contracts.md（实测自运行中的 dsh）。
 * 落点：
 *  - `sidebar.panellist` + `main` —— 宿主原生全局导航入口
 * 不占用 root/sidebar/conversation/details 这四个 single slot（占用即替换官方组件）。
 */

const STYLE_ID = "ooo-bidpliot-style";
function mountStyle() {
  if (document.getElementById(STYLE_ID)) return;
  const el = document.createElement("style");
  el.id = STYLE_ID;
  el.textContent = cssText;
  el.dataset.plugin = "ooo-bidpliot";
  document.head.appendChild(el);
}
function unmountStyle() { document.getElementById(STYLE_ID)?.remove(); }

const SURFACE_ID = "ooo-bidpliot";
function SidebarIcon({ size }: { size: number }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
    <path d="M2 7.8C2 5.2 3.9 3 6.5 3c2.4 0 4.2 1.7 5.5 4.5C13.3 4.7 15.1 3 17.5 3 20.1 3 22 5.2 22 7.8v9.1c0 2.5-1.8 4.1-4.1 4.1-2.8 0-4.5-1.8-5.9-4.4C10.6 19.2 8.9 21 6.1 21 3.8 21 2 19.4 2 16.9z" fill="#263e64"/>
    <path d="M5.4 8c0-1 .5-1.7 1.3-1.7 1.3 0 2.6 1.9 3.5 4.3v4.2c-1 1.8-2.3 2.9-3.5 2.9-.8 0-1.3-.5-1.3-1.4z" fill="#81a8d8"/>
    <path d="M18.6 8c0-1-.5-1.7-1.3-1.7-1.3 0-2.6 1.9-3.5 4.3v4.2c1 1.8 2.3 2.9 3.5 2.9.8 0 1.3-.5 1.3-1.4z" fill="#b2cbe8"/>
  </svg>;
}

interface Slots {
  register(options: Record<string, unknown>, component: unknown): () => void;
  inject(name: string, cb: () => void | (() => void)): () => void;
}
interface ClientContext {
  get(name: string): unknown;
  effect(fn: () => void | (() => void), label?: string): void;
}

export function apply(ctx: ClientContext): void {
  const slots = ctx.get("slots") as Slots | undefined;
  if (slots === undefined) return;
  const layout = ctx.get('layout') as { selectPanel: (id: string | null) => void; panelInfo: { getSnapshot: () => { activePanelId: string | null } } };
  const container = document.createElement('div');
  container.className = 'bp-panel-host';
  let root: Root | undefined;
  const closeWorkbench = () => {
    layout.selectPanel(null);
    // An explicit close has passed the navigation guard: discard the old tree.
    const closed = root;
    queueMicrotask(() => { if (root === closed && !container.isConnected) { root?.unmount(); root = undefined; } });
  };
  function MainWorkbench() {
    const host = useRef<HTMLDivElement>(null);
    useLayoutEffect(() => {
      host.current!.appendChild(container);
      if (!root) { root = createRoot(container); root.render(<App onClose={closeWorkbench} />); }
      setWorkbenchVisible(true);
      return () => { setWorkbenchVisible(false); container.remove(); };
    }, []);
    return <div ref={host} className="bp-panel-seat" />;
  }
  ctx.effect(() => () => { setWorkbenchVisible(false); root?.unmount(); container.remove(); }, 'ooo-bidpliot: panel lifetime');

  ctx.effect(() => { mountStyle(); return unmountStyle; }, "ooo-bidpliot: style");
  ctx.effect(startRenderService, 'ooo-bidpliot: document rendering');
  ctx.effect(startBusinessLinks, 'ooo-bidpliot: authenticated document links');
  ctx.effect(() => startProjectUpdates((ctx.get('sessions') as {list:Parameters<typeof startProjectUpdates>[0]}).list,change=>window.dispatchEvent(new CustomEvent(PROJECTS_CHANGED_EVENT,{detail:change}))), 'ooo-bidpliot: shared project updates');
  ctx.effect(() => {
    const openExecution=(event:Event)=>{
      const {sessionId}=(event as CustomEvent<{sessionId:string}>).detail;
      const afterClose=()=>{
        (ctx.get('uiWorkspace') as {openSession:(id:string)=>void}).openSession(sessionId);
      };
      window.dispatchEvent(new CustomEvent('ooo-bidpliot:request-close',{detail:{afterClose}}));
    };
    window.addEventListener(AGENT_OPEN_EVENT,openExecution);
    return()=>window.removeEventListener(AGENT_OPEN_EVENT,openExecution);
  }, 'ooo-bidpliot: open execution from workbench');


  ctx.effect(
    () => slots.inject("main", () =>
      slots.register({ name: "main", key: SURFACE_ID }, MainWorkbench)),
    "ooo-bidpliot: main panel",
  );
  ctx.effect(
    () => slots.inject("sidebar.panellist", () =>
      slots.register({ name: "sidebar.panellist", id: SURFACE_ID, label: "ooo-bidpliot", order: 200 }, SidebarIcon)),
    "ooo-bidpliot: sidebar entry",
  );


}

export const inject = ["slots", "sessions", "uiWorkspace", "layout"];
