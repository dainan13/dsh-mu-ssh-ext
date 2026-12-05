window.__ModuleLoader__.load({ id: "@dsh-mu/dsh-ssh", factory: (require) => { var module = { exports: {} }; var exports = module.exports;
var O=Object.defineProperty;var V=Object.getOwnPropertyDescriptor;var J=Object.getOwnPropertyNames;var Q=Object.prototype.hasOwnProperty;var Z=(s,n)=>{for(var d in n)O(s,d,{get:n[d],enumerable:!0})},ee=(s,n,d,p)=>{if(n&&typeof n=="object"||typeof n=="function")for(let r of J(n))!Q.call(s,r)&&r!==d&&O(s,r,{get:()=>n[r],enumerable:!(p=V(n,r))||p.enumerable});return s};var se=s=>ee(O({},"__esModule",{value:!0}),s);var pe={};Z(pe,{apply:()=>re,inject:()=>ne});module.exports=se(pe);var o=require("react"),z=require("react-dom"),l=require("@deepseek-ai/dsh-client-ui-primitives");var $="/dsh-mu-ssh/v1";var P="ssh:exec",U="ssh:terminal",B="ssh:transfer",X=[P,U,B],T={[P]:"\u6267\u884C\u547D\u4EE4",[U]:"\u4EA4\u4E92\u7EC8\u7AEF",[B]:"\u6587\u4EF6\u4F20\u8F93"};var D=`/* \u300C\u8FDC\u7AEF\uFF08SSH\uFF09\u300Dpanel \u2014 theme-agnostic, built on the shell's design tokens. */

/* Session-header entry: mounted resources as chips + (+).  The header action
   list sits next to the session title, above the \u5BF9\u8BDD/\u8F68\u8FF9 tabs. */
.mus-hd {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  max-width: min(44vw, 520px);
}
.mus-hd-chips {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  overflow: hidden;
  flex: 0 1 auto;
}
.mus-hd-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex: none;
  height: 24px;
  max-width: 168px;
  padding: 0 7px;
  border: 1px solid var(--dsw-alias-border-l2, rgba(127, 127, 127, 0.24));
  border-radius: var(--dsw-radius-sm, 6px);
  background: transparent;
  color: var(--dsw-alias-label-secondary, inherit);
  font: inherit;
  font-size: 12px;
  line-height: 22px;
  white-space: nowrap;
  cursor: pointer;
}
.mus-hd-chip:hover {
  background: var(--dsw-alias-interactive-bg-hover, rgba(127, 127, 127, 0.12));
  color: var(--dsw-alias-label-primary, inherit);
}
.mus-hd-chip.is-inherited {
  border-style: dashed;
}
.mus-hd-glyph {
  display: inline-flex;
  flex: none;
}
.mus-hd-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
.mus-hd-add,
.mus-hd-more {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  flex: none;
  height: 24px;
  min-width: 24px;
  padding: 0 6px;
  border: 1px solid var(--dsw-alias-border-l2, rgba(127, 127, 127, 0.24));
  border-radius: var(--dsw-radius-sm, 6px);
  background: transparent;
  color: var(--dsw-alias-label-secondary, inherit);
  font: inherit;
  font-size: 12px;
  line-height: 22px;
  cursor: pointer;
}
.mus-hd-add:hover,
.mus-hd-more:hover {
  background: var(--dsw-alias-interactive-bg-hover, rgba(127, 127, 127, 0.12));
  color: var(--dsw-alias-label-primary, inherit);
}
.mus-hd-add.is-empty {
  padding: 0 6px;
}
.mus-hd-plus {
  color: var(--dsw-alias-label-tertiary, inherit);
}

.mus-layer {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  justify-content: flex-end;
  padding: 12px;
}
.mus-scrim {
  position: absolute;
  inset: 0;
  border: 0;
  padding: 0;
  background: var(--dsw-alias-bg-mask-1, rgba(0, 0, 0, 0.42));
  cursor: default;
}
.mus-drawer {
  position: relative;
  display: flex;
  flex-direction: column;
  width: min(420px, calc(100vw - 24px));
  max-height: 100%;
  border: 1px solid var(--dsw-alias-border-l3, rgba(127, 127, 127, 0.28));
  border-radius: var(--dsw-radius-panel, 16px);
  background: var(--dsw-alias-bg-layer-2, #171a21);
  color: var(--dsw-alias-label-primary, inherit);
  box-shadow: var(--dsw-elevation-prominent, 0 18px 48px rgba(0, 0, 0, 0.4));
  overflow: hidden;
}

.mus-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 16px 10px;
  border-bottom: 1px solid var(--dsw-alias-border-l4, rgba(127, 127, 127, 0.18));
}
.mus-head-copy h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}
.mus-head-copy p {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--dsw-alias-label-tertiary, rgba(140, 146, 158, 0.95));
}
.mus-icon-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: 0;
  border-radius: var(--dsw-radius-sm, 8px);
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.mus-icon-button:hover {
  background: var(--dsw-alias-interactive-bg-hover, rgba(127, 127, 127, 0.14));
}

.mus-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 12px 16px 16px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.mus-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.mus-section-head {
  display: flex;
  align-items: center;
  gap: 8px;
}
.mus-section-head h3 {
  margin: 0;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.02em;
  text-transform: uppercase;
  color: var(--dsw-alias-label-tertiary, rgba(140, 146, 158, 0.95));
}
.mus-count {
  min-width: 18px;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--dsw-alias-bg-layer-3, rgba(127, 127, 127, 0.16));
  font-size: 11px;
  text-align: center;
  color: var(--dsw-alias-label-secondary, inherit);
}
.mus-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.mus-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--dsw-alias-border-l4, rgba(127, 127, 127, 0.18));
  border-radius: var(--dsw-radius-md, 10px);
  background: var(--dsw-alias-bg-layer-3, rgba(127, 127, 127, 0.06));
}
.mus-card-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.mus-card-copy strong {
  font-size: 13px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mus-card-copy small {
  font-size: 11px;
  color: var(--dsw-alias-label-tertiary, rgba(140, 146, 158, 0.95));
}
.mus-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 4px;
}

.mus-alert {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px;
  border: 1px solid var(--dsw-alias-border-l4, rgba(127, 127, 127, 0.2));
  border-left: 3px solid var(--dsw-alias-state-warn-primary, #c99a2e);
  border-radius: var(--dsw-radius-md, 10px);
  background: var(--dsw-alias-bg-layer-3, rgba(127, 127, 127, 0.07));
}
.mus-alert.is-error {
  border-left-color: var(--dsw-alias-state-error-primary, #d05b5b);
}
.mus-alert strong {
  font-size: 13px;
}
.mus-alert p {
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
  color: var(--dsw-alias-label-secondary, inherit);
}
.mus-alert code {
  padding: 1px 4px;
  border-radius: 4px;
  background: var(--dsw-alias-bg-layer-3, rgba(127, 127, 127, 0.16));
  font-size: 11px;
}
.mus-code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 22px;
  letter-spacing: 0.28em;
  color: var(--dsw-alias-label-primary, inherit);
}
.mus-row-actions {
  display: flex;
  gap: 8px;
  margin-top: 2px;
}
.mus-muted {
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
  color: var(--dsw-alias-label-tertiary, rgba(140, 146, 158, 0.95));
}

.mus-foot {
  padding: 10px 16px 12px;
  border-top: 1px solid var(--dsw-alias-border-l4, rgba(127, 127, 127, 0.18));
  font-size: 11px;
  color: var(--dsw-alias-label-tertiary, rgba(140, 146, 158, 0.95));
}

.mus-dialog-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 320px;
}
.mus-dialog-target {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}
.mus-fieldset {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 10px 12px;
  border: 1px solid var(--dsw-alias-border-l4, rgba(127, 127, 127, 0.2));
  border-radius: var(--dsw-radius-md, 10px);
}
.mus-fieldset legend {
  padding: 0 4px;
  font-size: 11px;
  color: var(--dsw-alias-label-tertiary, rgba(140, 146, 158, 0.95));
}
.mus-switch-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}
.mus-dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

@media (max-width: 560px) {
  .mus-layer {
    padding: 0;
  }
  .mus-drawer {
    width: 100vw;
    max-height: 100vh;
    border-radius: 0;
  }
}

.mus-card-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: none;
  flex-wrap: wrap;
  justify-content: flex-end;
}
`;var e=require("react/jsx-runtime"),G="@dsh-mu/dsh-ssh",j=`${G}/client`,ae=$.replace(/^\//,""),ne=["slots"];function re(s){s.effect(()=>oe(),`${G}: styles`),s.slots.inject("conversation.session.header.actions",()=>s.slots.register({name:"conversation.session.header.actions",id:"dsh-mu-ssh",order:1e3},n=>(0,e.jsx)(le,{...n})))}function oe(){if(document.getElementById(j))return()=>{};let s=document.createElement("style");return s.id=j,s.textContent=D,document.head.appendChild(s),()=>s.remove()}function ie(s){let n=s?.byId??{};for(let[d,p]of Object.entries(n))if((p?.retainedBy?.mainView??0)>0)return String(d);return s?.current?String(s.current):void 0}async function _(s,n){let d=await fetch(`${ae}${s}`,{...n,headers:{"Content-Type":"application/json",...n?.headers??{}}}),p=await d.json().catch(()=>({}));if(!d.ok){let r=p?.error??{},h=new Error(r.message??`\u8BF7\u6C42\u5931\u8D25\uFF08${d.status}\uFF09`);throw h.code=r.code,h.hint=r.hint,h}return p}function F(s){return s?s.hint?`${s.message}\u3002${s.hint}`:String(s.message??s):""}function H(){return(0,e.jsxs)("svg",{width:"16",height:"16",viewBox:"0 0 16 16","aria-hidden":"true",focusable:"false",children:[(0,e.jsx)("rect",{x:"2.2",y:"2.6",width:"11.6",height:"4.4",rx:"1.2",fill:"none",stroke:"currentColor",strokeWidth:"1.1"}),(0,e.jsx)("rect",{x:"2.2",y:"9",width:"11.6",height:"4.4",rx:"1.2",fill:"none",stroke:"currentColor",strokeWidth:"1.1"}),(0,e.jsx)("circle",{cx:"4.7",cy:"4.8",r:"0.75",fill:"currentColor"}),(0,e.jsx)("circle",{cx:"4.7",cy:"11.2",r:"0.75",fill:"currentColor"})]})}function le(s){return typeof s?.useSessions!="function"?null:(0,e.jsx)(de,{...s})}function de(s){let n=s.useSessions(a=>ie(a)),[d,p]=(0,o.useState)(null),[r,h]=(0,o.useState)(!1),[y,g]=(0,o.useState)(!1),[c,m]=(0,o.useState)(!1),b=(0,o.useRef)(null),v=(0,o.useRef)(!0),f=(0,o.useCallback)(async()=>{if(!n){p(null);return}try{let a=await _(`/state?session=${encodeURIComponent(n)}`);v.current&&p(a)}catch{}},[n]);(0,o.useEffect)(()=>{v.current=!0,f();let a=setInterval(()=>{f()},5e3);return()=>{v.current=!1,clearInterval(a)}},[f]);let x=Array.isArray(d?.mounts)?d.mounts:[],k=x.map(a=>`${a.mount}:${a.label??a.resource}`).join("|"),u=(0,o.useCallback)(()=>{let a=b.current;a&&m(a.scrollWidth>a.clientWidth+1)},[]);(0,o.useEffect)(()=>{u();let a=b.current;if(!a)return;let S=typeof ResizeObserver=="function"?new ResizeObserver(u):null;S?.observe(a),window.addEventListener("resize",u);let I=setTimeout(u,50);return()=>{S?.disconnect(),window.removeEventListener("resize",u),clearTimeout(I)}},[u,k]);let w=a=>{g(a),h(!0)};return(0,e.jsxs)(e.Fragment,{children:[(0,e.jsxs)("div",{className:`mus-hd${x.length===0?" is-empty":""}`,children:[x.length>0&&(0,e.jsx)("div",{className:"mus-hd-chips",ref:b,children:x.map(a=>(0,e.jsxs)("button",{type:"button",className:`mus-hd-chip${a.own===!1?" is-inherited":""}`,title:`${a.label??a.resource} \xB7 ${a.resource}${a.own===!1?"\uFF08\u7EE7\u627F\u81EA\u7236\u4F1A\u8BDD\uFF09":""}`,onClick:()=>w(!1),children:[(0,e.jsx)("span",{className:"mus-hd-glyph",children:(0,e.jsx)(H,{})}),(0,e.jsx)("span",{className:"mus-hd-name",children:a.label??a.resource})]},a.mount))}),x.length>0&&c&&(0,e.jsx)("button",{type:"button",className:"mus-hd-more",title:"\u8FD8\u6709\u66F4\u591A\u5DF2\u6302\u8F7D\u8D44\u6E90\uFF0C\u6253\u5F00\u9762\u677F\u67E5\u770B","aria-label":"\u8FD8\u6709\u66F4\u591A\u5DF2\u6302\u8F7D\u8D44\u6E90",onClick:()=>w(!1),children:"\u2026"}),x.length===0?(0,e.jsxs)("button",{type:"button",className:"mus-hd-add is-empty",title:"\u8FDC\u7AEF\uFF08dsh-mu\uFF09\uFF1A\u6302\u8F7D\u8D44\u6E90","aria-label":"\u8FDC\u7AEF\uFF08dsh-mu\uFF09\uFF1A\u6302\u8F7D\u8D44\u6E90",onClick:()=>w(!0),children:[(0,e.jsx)(H,{}),(0,e.jsx)("span",{children:"\u8FDC\u7AEF\uFF08mu\uFF09"}),(0,e.jsx)("span",{className:"mus-hd-plus",children:"+"})]}):(0,e.jsx)("button",{type:"button",className:"mus-hd-add",title:"\u6302\u8F7D SSH \u8D44\u6E90","aria-label":"\u6302\u8F7D SSH \u8D44\u6E90",onClick:()=>w(!0),children:"+"})]}),r&&(0,z.createPortal)((0,e.jsx)(ce,{sessionId:n,focusMount:y,onClose:()=>h(!1),onChanged:()=>{f()}}),document.body)]})}function ce({sessionId:s,onClose:n,focusMount:d=!1,onChanged:p}){let[r,h]=(0,o.useState)(null),[y,g]=(0,o.useState)(null),[c,m]=(0,o.useState)(""),[b,v]=(0,o.useState)(null),[f,x]=(0,o.useState)(null),k=(0,o.useRef)(null),u=(0,o.useRef)(!0),w=(0,o.useRef)(!1);w.current=b!==null||f!==null;let a=(0,o.useCallback)(async()=>{try{let t=s?`?session=${encodeURIComponent(s)}`:"",i=await _(`/state${t}`);u.current&&(h(i),g(null))}catch(t){u.current&&g(t)}},[s]);(0,o.useEffect)(()=>{u.current=!0,a();let t=setInterval(()=>{a()},3e3),i=E=>{E.key==="Escape"&&!w.current&&n()};return document.addEventListener("keydown",i),()=>{u.current=!1,clearInterval(t),document.removeEventListener("keydown",i)}},[a,n]);let S=async()=>{m("recheck");try{let t=await _("/pair",{method:"POST",body:"{}"});u.current&&(h(t),g(null))}catch(t){u.current&&g(t)}finally{u.current&&m("")}},I=async({resource:t,caps:i})=>{m("mount");try{await _("/mounts",{method:"POST",body:JSON.stringify({session:s,resource:t,caps:i})}),v(null),await a(),p?.()}catch(E){g(E)}finally{u.current&&m("")}},W=async()=>{if(f){m("unmount");try{await _(`/mounts/${encodeURIComponent(f.mount)}?session=${encodeURIComponent(s??"")}`,{method:"DELETE"}),x(null),await a(),p?.()}catch(t){g(t)}finally{u.current&&m("")}}},K=async(t,i)=>{if(!(t.own===!1||!M)){m(`approval:${t.mount}`);try{await _(`/mounts/${encodeURIComponent(t.mount)}/approval?session=${encodeURIComponent(s??"")}`,{method:"POST",body:JSON.stringify({approval:i})}),await a(),p?.()}catch(E){g(E)}finally{u.current&&m("")}}};(0,o.useEffect)(()=>{if(!d||r===null)return;let t=setTimeout(()=>{let i=k.current;i&&typeof i.scrollIntoView=="function"&&i.scrollIntoView({block:"start",behavior:"smooth"})},60);return()=>clearTimeout(t)},[d,r]);let N=r?.broker,M=r?.approvalAvailable!==!1,A=N?.pairing,C=Array.isArray(r?.mounts)?r.mounts:[],L=Array.isArray(r?.resources)?r.resources:[],Y=new Set(C.map(t=>t.resource)),R=L.filter(t=>!Y.has(t.resource)),q=(0,e.jsxs)("header",{className:"mus-head",children:[(0,e.jsxs)("div",{className:"mus-head-copy",children:[(0,e.jsx)("h2",{children:"\u8FDC\u7AEF\uFF08dsh-mu\uFF09"}),(0,e.jsxs)("p",{children:["\u5B9E\u4F8B ",r?.instance??"\u2026",s?" \xB7 \u5F53\u524D\u4F1A\u8BDD":" \xB7 \u8FD8\u6CA1\u6253\u5F00\u4F1A\u8BDD"]})]}),(0,e.jsx)("button",{type:"button",className:"mus-icon-button","aria-label":"\u5173\u95ED",title:"\u5173\u95ED",onClick:n,children:(0,e.jsx)("svg",{width:"14",height:"14",viewBox:"0 0 14 14","aria-hidden":"true",children:(0,e.jsx)("path",{d:"M3 3l8 8M11 3l-8 8",stroke:"currentColor",strokeWidth:"1.4",fill:"none",strokeLinecap:"round"})})})]});return(0,z.createPortal)((0,e.jsxs)("div",{className:"mus-layer",children:[(0,e.jsx)("button",{type:"button",className:"mus-scrim","aria-label":"\u5173\u95ED\u9762\u677F",onClick:n}),(0,e.jsxs)("aside",{className:"mus-drawer",role:"dialog","aria-modal":"true","aria-label":"\u8FDC\u7AEF\uFF08dsh-mu\uFF09",children:[q,(0,e.jsxs)("div",{className:"mus-body",children:[y&&(0,e.jsxs)("div",{className:"mus-alert is-error",role:"alert",children:[(0,e.jsx)("strong",{children:"\u8FD9\u6B21\u64CD\u4F5C\u6CA1\u6709\u5B8C\u6210"}),(0,e.jsx)("p",{children:F(y)})]}),r===null&&!y&&(0,e.jsx)("p",{className:"mus-muted",children:"\u6B63\u5728\u8BFB\u53D6\u6269\u5C55\u72B6\u6001\u2026"}),N&&N.connected===!1&&(0,e.jsxs)("div",{className:"mus-alert",role:"status",children:[(0,e.jsx)("strong",{children:A?"\u7B49\u5F85\u7BA1\u7406\u5458\u6279\u51C6":"\u6269\u5C55\u670D\u52A1\u6682\u4E0D\u53EF\u7528"}),A&&(0,e.jsxs)(e.Fragment,{children:[(0,e.jsx)("p",{className:"mus-code","aria-label":"\u914D\u5BF9\u7801",children:A.user_code??"\u2026\u2026"}),(0,e.jsxs)("p",{children:["\u628A\u914D\u5BF9\u7801\u544A\u8BC9\u7BA1\u7406\u5458\uFF0C\u5728\u6269\u5C55\u914D\u7F6E\u9875\u70B9\u300C\u6279\u51C6\u300D\u3002 \u5B9E\u4F8B ",(0,e.jsx)("code",{children:r?.instance})," \u53EA\u7533\u8BF7\u4E00\u6B21\u63A5\u5165\uFF0C\u6279\u51C6\u540E\u672C\u5B9E\u4F8B\u7684\u4F1A\u8BDD\u5C31\u80FD\u6302\u8F7D\u8D44\u6E90\u3002"]})]}),!A&&(0,e.jsx)("p",{children:F(N)}),(0,e.jsx)("div",{className:"mus-row-actions",children:(0,e.jsx)(l.Button,{variant:"outline",size:"sm",disabled:c!=="",onClick:()=>{S()},children:"\u91CD\u65B0\u68C0\u6D4B"})})]}),N&&N.connected===!0&&(0,e.jsxs)(e.Fragment,{children:[(0,e.jsxs)("section",{className:"mus-section","aria-label":"\u5F53\u524D\u4F1A\u8BDD\u5DF2\u6302\u8F7D",children:[(0,e.jsxs)("div",{className:"mus-section-head",children:[(0,e.jsx)("h3",{children:"\u5F53\u524D\u4F1A\u8BDD\u5DF2\u6302\u8F7D"}),(0,e.jsx)("span",{className:"mus-count",children:C.length})]}),!s&&(0,e.jsx)("p",{className:"mus-muted",children:"\u5148\u6253\u5F00\u4E00\u4E2A\u4F1A\u8BDD\uFF0C\u518D\u6765\u6302\u8F7D\u8D44\u6E90\u3002"}),s&&C.length===0&&(0,e.jsx)("p",{className:"mus-muted",children:"\u8FD8\u6CA1\u6709\u6302\u8F7D\u8D44\u6E90\u3002\u4ECE\u4E0B\u9762\u7684\u300C\u53EF\u6302\u8F7D\u300D\u91CC\u6311\u4E00\u4E2A\u3002"}),(0,e.jsx)("ul",{className:"mus-list",children:C.map(t=>(0,e.jsxs)("li",{className:"mus-card",children:[(0,e.jsxs)("div",{className:"mus-card-copy",children:[(0,e.jsx)("strong",{children:t.label??t.resource}),(0,e.jsx)("small",{children:t.resource}),(0,e.jsxs)("div",{className:"mus-tags",children:[t.caps.map(i=>(0,e.jsx)(l.Tag,{tone:"neutral",children:T[i]??i},i)),t.approval===!0&&M&&(0,e.jsx)(l.Tag,{tone:"warning",children:"\u6BCF\u6761\u547D\u4EE4\u9700\u786E\u8BA4"}),t.own===!1&&(0,e.jsx)(l.Tag,{tone:"info",children:"\u7EE7\u627F\u81EA\u7236\u4F1A\u8BDD"})]})]}),t.own!==!1&&(0,e.jsxs)("div",{className:"mus-card-actions",children:[M?(0,e.jsx)(l.Switch,{checked:t.approval===!0,onChange:i=>{K(t,i)},label:"\u6BCF\u6761\u547D\u4EE4\u9700\u786E\u8BA4",disabled:c!==""}):(0,e.jsx)(l.Switch,{checked:!1,onChange:()=>{},label:"\u6BCF\u6761\u547D\u4EE4\u9700\u786E\u8BA4",disabled:!0,title:"DSH_PERMISSION_MODE=danger-full-access"}),(0,e.jsx)(l.Button,{variant:"ghost",size:"sm",disabled:c!=="",onClick:()=>x(t),children:"\u5378\u8F7D"})]})]},t.mount))})]}),(0,e.jsxs)("section",{className:"mus-section","aria-label":"\u53EF\u6302\u8F7D",ref:k,children:[(0,e.jsxs)("div",{className:"mus-section-head",children:[(0,e.jsx)("h3",{children:"\u53EF\u6302\u8F7D"}),(0,e.jsx)("span",{className:"mus-count",children:R.length})]}),R.length===0&&(0,e.jsx)("p",{className:"mus-muted",children:L.length===0?"\u8FD8\u6CA1\u6709\u5206\u914D\u7ED9\u4F60\u7684\u8D44\u6E90\uFF0C\u8BF7\u8054\u7CFB\u7BA1\u7406\u5458\u5728\u6269\u5C55\u914D\u7F6E\u9875\u6DFB\u52A0\u3002":"\u53EF\u6302\u8F7D\u7684\u8D44\u6E90\u90FD\u5DF2\u7ECF\u6302\u8F7D\u5230\u672C\u4F1A\u8BDD\u4E86\u3002"}),(0,e.jsx)("ul",{className:"mus-list",children:R.map(t=>(0,e.jsxs)("li",{className:"mus-card",children:[(0,e.jsxs)("div",{className:"mus-card-copy",children:[(0,e.jsx)("strong",{children:t.label??t.resource}),(0,e.jsx)("small",{children:t.resource}),(0,e.jsx)("div",{className:"mus-tags",children:t.caps.map(i=>(0,e.jsx)(l.Tag,{tone:"neutral",children:T[i]??i},i))})]}),(0,e.jsx)(l.Button,{variant:"outline",size:"sm",disabled:!s||c!=="",onClick:()=>v(t),children:"\u6302\u8F7D"})]},t.resource))})]})]})]}),(0,e.jsx)("footer",{className:"mus-foot",children:"\u4E3B\u673A\u7531\u5E73\u53F0\u5206\u914D\uFF1B\u672C\u9762\u677F\u4E0D\u663E\u793A\u5730\u5740\u4E0E\u51ED\u636E\u3002"}),(0,e.jsx)(ue,{draft:b,busy:c==="mount",onCancel:()=>v(null),onConfirm:I}),(0,e.jsx)(l.Modal,{open:f!==null,onClose:()=>x(null),title:"\u5378\u8F7D\u8D44\u6E90",closeLabel:"\u5173\u95ED",description:f?`\u5378\u8F7D\u300C${f.label??f.resource}\u300D\u540E\uFF0C\u672C\u4F1A\u8BDD\uFF08\u542B\u5B50\u4F1A\u8BDD\uFF09\u7ACB\u5373\u4E0D\u80FD\u518D\u4F7F\u7528\u5B83\u3002`:"",footer:(0,e.jsxs)("div",{className:"mus-dialog-actions",children:[(0,e.jsx)(l.Button,{variant:"ghost",size:"md",onClick:()=>x(null),children:"\u53D6\u6D88"}),(0,e.jsx)(l.Button,{variant:"primary",size:"md",disabled:c!=="",onClick:()=>{W()},children:"\u5378\u8F7D"})]}),children:(0,e.jsx)("p",{className:"mus-muted",children:"\u9700\u8981\u91CD\u65B0\u4F7F\u7528\u65F6\uFF0C\u518D\u6302\u8F7D\u4E00\u6B21\u5373\u53EF\u3002"})})]})]}),document.body)}function ue({draft:s,busy:n,onCancel:d,onConfirm:p}){let r=Array.isArray(s?.caps)?s.caps.filter(c=>X.includes(c)):[],[h,y]=(0,o.useState)([]);if((0,o.useEffect)(()=>{s&&y(r)},[s]),!s)return null;let g=(c,m)=>{y(b=>m?[...new Set([...b,c])]:b.filter(v=>v!==c))};return(0,e.jsx)(l.Modal,{open:!0,onClose:d,title:"\u6302\u8F7D\u8D44\u6E90",closeLabel:"\u5173\u95ED",description:"\u672C\u6B21\u4F1A\u8BDD\u53EF\u4EE5\u5728\u8FD9\u4E2A\u8D44\u6E90\u4E0A\u505A\u4EC0\u4E48\u3002\u968F\u65F6\u53EF\u4EE5\u5728\u9762\u677F\u5378\u8F7D\u3002",footer:(0,e.jsxs)("div",{className:"mus-dialog-actions",children:[(0,e.jsx)(l.Button,{variant:"ghost",size:"md",onClick:d,children:"\u53D6\u6D88"}),(0,e.jsx)(l.Button,{variant:"primary",size:"md",disabled:n||h.length===0,onClick:()=>p({resource:s.resource,caps:h}),children:"\u6302\u8F7D"})]}),children:(0,e.jsxs)("div",{className:"mus-dialog-body",children:[(0,e.jsx)("p",{className:"mus-dialog-target",children:s.label??s.resource}),(0,e.jsxs)("fieldset",{className:"mus-fieldset",children:[(0,e.jsx)("legend",{children:"\u80FD\u529B"}),r.length===0&&(0,e.jsx)("p",{className:"mus-muted",children:"\u8FD9\u4E2A\u8D44\u6E90\u6CA1\u6709\u53EF\u7528\u7684\u80FD\u529B\uFF0C\u8BF7\u8054\u7CFB\u7BA1\u7406\u5458\u3002"}),r.map(c=>(0,e.jsx)(l.Checkbox,{checked:h.includes(c),onChange:m=>g(c,m),label:T[c]??c},c))]}),(0,e.jsx)("p",{className:"mus-muted",children:"\u6302\u8F7D\u540E\u53EF\u5728\u8D44\u6E90\u5361\u7247\u4E0A\u968F\u65F6\u5F00\u5173\u300C\u6BCF\u6761\u547D\u4EE4\u9700\u786E\u8BA4\u300D\uFF0C\u4E0D\u9700\u8981\u91CD\u65B0\u6302\u8F7D\u3002 \u6587\u4EF6\u4F20\u8F93\u5355\u6B21\u4E0A\u9650 8 MiB\u3002"})]})})}
return module.exports; } });
