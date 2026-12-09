var L=new Map;function N(y,i,f={}){let v={...f},u=!1,a=1,s=y.ownerDocument,o=s.defaultView,m=s.createElement("div");m.dataset.motionSurface="",m.style.cssText="display:block;position:relative;width:100%;min-width:0;overflow:hidden;isolation:isolate;",y.appendChild(m);let b=m.attachShadow({mode:"open"}),S=s.createElement("style");S.textContent=":host{display:block}[hidden]{display:none!important}*{box-sizing:border-box}.motion-frame{position:relative;transform-origin:top left;overflow:hidden}.motion-body{position:relative;width:100%;min-height:100%;margin:0}.motion-body>.leibox-otp.otp-stage{height:var(--motion-height)}.motion-body>.leibox-share.share-stage{min-height:var(--motion-height)}:host([data-reduced-motion=true]) *{animation-duration:0s!important;animation-iteration-count:1!important;transition-duration:0s!important}"+i.css.replace(/(^|[,\s}>+~])(?:html|body)(?=[\s,{.#:[>])/g,"$1.motion-body").replace(/:root\b/g,".motion-body").replace(/100(?:s|d|l)?vh/g,"var(--motion-height)").replace(/position\s*:\s*fixed/g,"position:absolute");let d=s.createElement("div");d.className="motion-frame";let p=s.createElement("div");p.className="motion-body",p.innerHTML=i.markup,d.appendChild(p),b.append(S,d);let h=new Set,E=new Set,A=!1,g=new Set,O=new Set,I=new Set,M=[];for(let e of i.css.matchAll(/@font-face\s*\{([^}]+)\}/g)){let n=e[1].match(/font-family:\s*["']?([^;"']+)/)?.[1]?.trim(),t=e[1].match(/src:\s*(url\([^)]*\))/)?.[1];if(!n||!t)continue;let r=`${n}:${t}`,c=L.get(r);if(!c){let l=new FontFace(n,t,{weight:"100 900"});s.fonts.add(l),l.load().catch(()=>{}),c={face:l,users:0},L.set(r,c)}c.users++,M.push(()=>{let l=L.get(r);l&&--l.users===0&&(s.fonts.delete(l.face),L.delete(r))})}let F=[],R=[],x=(e,n,t,r)=>{e.addEventListener(n,t,r),R.push({target:e,type:n,listener:t,options:r})},T=e=>{if(u)return 0;if(s.hidden||A&&w())return E.add(e),0;let n=o.requestAnimationFrame(t=>{h.delete(n),A=!0,u||e(t)});return h.add(n),n},q=e=>{o.cancelAnimationFrame(e),h.delete(e)},$=(e,n)=>{let t=o.setTimeout(()=>{g.delete(t),u||e()},n);return g.add(t),t},B=(e,n)=>{let t=o.setInterval(()=>{u||e()},n);return O.add(t),t},H=e=>{o.clearTimeout(e),g.delete(e)},P=e=>{o.clearInterval(e),O.delete(e)},X=e=>e==="body"||e==="html"?p:b.querySelector(e),z=new Proxy(s,{get(e,n){if(n==="body"||n==="documentElement")return p;if(n==="activeElement")return b.activeElement;if(n==="getElementById")return r=>b.getElementById(r);if(n==="querySelector")return X;if(n==="querySelectorAll")return r=>b.querySelectorAll(r);if(n==="addEventListener")return(r,c,l)=>{r==="DOMContentLoaded"?F.push(c):x(s,r,c,l)};if(n==="removeEventListener")return s.removeEventListener.bind(s);let t=Reflect.get(e,n,e);return typeof t=="function"?t.bind(e):t}}),w=()=>v.reducedMotion??o.matchMedia("(prefers-reduced-motion: reduce)").matches,k=()=>{if(!s.hidden&&!w()){let e=[...E];E.clear(),e.forEach(T)}};x(s,"visibilitychange",k);let j=e=>{let n=o.matchMedia(e);return new Proxy(n,{get(t,r){if(r==="matches"&&e.includes("prefers-reduced-motion"))return w();if(r==="addEventListener")return(l,J)=>x(n,l,J);let c=Reflect.get(t,r,t);return typeof c=="function"?c.bind(t):c}})},Y=new Proxy(o,{get(e,n){if(n==="document")return z;if(n==="innerWidth")return d.offsetWidth;if(n==="innerHeight")return i.height;if(n==="requestAnimationFrame")return T;if(n==="cancelAnimationFrame")return q;if(n==="setTimeout")return $;if(n==="clearTimeout")return H;if(n==="setInterval")return B;if(n==="clearInterval")return P;if(n==="matchMedia")return j;if(n==="addEventListener")return(r,c,l)=>x(o,r,c,l);let t=Reflect.get(e,n,e);return typeof t=="function"?t.bind(e):t}}),C=()=>{let e=m.clientWidth||i.width;a=i.responsive?1:Math.min(1,e/i.width);let n=v.height??i.height;m.style.setProperty("--motion-height",`${n}px`),d.style.width=`${i.responsive?e:Math.max(i.width,e)}px`,d.style.height=i.responsive?"auto":`${n}px`,d.style.minHeight=i.responsive?`${n}px`:"0",d.style.transform=`scale(${a})`,p.style.minHeight=`${n}px`,m.style.height=i.responsive?"auto":`${n*a}px`,m.dataset.reducedMotion=String(w())},D=new o.ResizeObserver(C);D.observe(m),C();let V=class extends o.ResizeObserver{constructor(e){super(e),I.add(this)}},G=class extends o.IntersectionObserver{constructor(e,n){super(e,n),I.add(this)}},W={element:m,root:b,update(e){u||(v={...v,...e},C(),k())},destroy(){u||(u=!0,h.forEach(e=>o.cancelAnimationFrame(e)),g.forEach(e=>o.clearTimeout(e)),O.forEach(e=>o.clearInterval(e)),D.disconnect(),I.forEach(e=>e.disconnect()),R.forEach(({target:e,type:n,listener:t,options:r})=>e.removeEventListener(n,t,r)),M.reverse().forEach(e=>e()),b.querySelectorAll("dialog[open]").forEach(e=>e.close()),m.remove(),h.clear(),E.clear(),g.clear(),O.clear())}};return{...W,controller:W,body:p,frame:d,document:z,window:Y,on:x,reduced:w,requestAnimationFrame:T,cancelAnimationFrame:q,setTimeout:$,clearTimeout:H,setInterval:B,clearInterval:P,ResizeObserver:V,IntersectionObserver:G,matchMedia:j,addCleanup(e){M.push(e)},ready(){F.splice(0).forEach(e=>{let n=new Event("DOMContentLoaded");typeof e=="function"?e.call(z,n):e.handleEvent(n)})},point(e){let n=d.getBoundingClientRect();return{x:(e.clientX-n.x)/a,y:(e.clientY-n.y)/a}},rect(e){let n=e.getBoundingClientRect(),t=d.getBoundingClientRect();return{x:(n.x-t.x)/a,y:(n.y-t.y)/a,left:(n.left-t.left)/a,top:(n.top-t.top)/a,right:(n.right-t.left)/a,bottom:(n.bottom-t.top)/a,width:n.width/a,height:n.height/a}}}}function K(y,i={}){let f=N(y,{markup:`
<!-- \u6309\u94AE\u6839\u5143\u7D20\uFF1Atype="button" \u7528\u4E8E\u666E\u901A\u70B9\u51FB\u64CD\u4F5C\uFF1BCSS \u53D8\u91CF\u53EF\u5728\u6B64\u5143\u7D20\u4E0A\u8986\u76D6\u3002 -->
<button type="button" class="tactile-button">
  <!-- \u5916\u5C42\u8D1F\u8D23\u8868\u9762\u6295\u5F71\uFF0C\u60AC\u505C\u65F6\u6536\u8D77\u6295\u5F71\u3002 -->
  <span class="button-outer">
    <!-- \u5185\u5C42\u8D1F\u8D23\u8868\u9762\u6E10\u53D8\u3001\u5185\u9634\u5F71\u548C\u6309\u4E0B\u7F29\u653E\u3002 -->
    <span class="button-inner">
      <!-- \u4FEE\u6539\u4E0B\u65B9\u6587\u5B57\u5373\u53EF\uFF1B\u591A\u884C\u5185\u5BB9\u53EF\u76F4\u63A5\u6362\u884C\uFF0C\u4E5F\u53EF\u63D2\u5165 <br>\u3002 -->
      <span>button</span>
    </span>
  </span>
</button>
`,css:`
/*! Tactile Push Button \xB7 Community submission by \u5C11\u8343 (Douyin: \u5B9D\u9F99\u4F53\u80B2\u4F18\u54C1\u5C0F\u94FA). */
/*
 * body\u5F00\u5934\u7684\u90E8\u5206\u662F\u6F14\u793A\u9875\u5E03\u5C40\uFF1A\u6309\u94AE\u5728\u6D45\u7070\u8272\u9875\u9762\u4E2D\u6C34\u5E73\u3001\u5782\u76F4\u5C45\u4E2D\u3002
 * \u590D\u5236\u5230\u5176\u4ED6\u9875\u9762\u65F6\uFF0C\u7EC4\u4EF6\u6837\u5F0F\u4ECE\u4E0B\u65B9\u7684 .tactile-button \u5F00\u59CB\u3002
 */
body {
  width: 100%;
  height: var(--motion-height, 100vh);
  margin: 0;
  padding: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 3rem;
  background-color: rgba(225, 225, 225, 1);
  font-family: "Inter", sans-serif;
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
  overflow: hidden;
}

/*
 * \u6309\u94AE\u6839\u5143\u7D20\uFF1A\u53EF\u914D\u7F6E\u53D8\u91CF\u3001\u80F6\u56CA\u5F62\u5E95\u5EA7\u4E0E\u5E95\u5EA7\u6295\u5F71\u3002
 * \u53D8\u91CF\u53EF\u901A\u8FC7\u6309\u94AE\u7684 style \u5C5E\u6027\uFF0C\u6216\u5199\u5728\u672C\u6587\u4EF6\u4E4B\u540E\u7684\u4E13\u5C5E\u7C7B\u8986\u76D6\u3002
 * \u5185\u8FB9\u8DDD\u3001\u9634\u5F71\u7B49\u4F7F\u7528 em \u5355\u4F4D\uFF0C\u968F\u6309\u94AE\u5B57\u53F7\u6309\u6BD4\u4F8B\u53D8\u5316\u3002
 */
.tactile-button {
  /* \u5916\u89C2\u53C2\u6570\uFF1A\u5B57\u53F7\u548C\u5185\u8FB9\u8DDD\u4F7F\u7528\u6709\u6548 CSS \u5C3A\u5BF8\uFF0C\u989C\u8272\u4F7F\u7528\u6709\u6548 CSS \u989C\u8272\u503C\u3002 */
  --button-font-size: 48px; /* \u6309\u94AE\u5B57\u53F7\uFF0C\u4E5F\u662F em \u5C3A\u5BF8\u7684\u7F29\u653E\u57FA\u51C6 */
  --button-padding-x: 1.5em; /* \u6587\u5B57\u5DE6\u53F3\u4E24\u4FA7\u7684\u7559\u767D */
  --button-padding-y: 1em; /* \u6587\u5B57\u4E0A\u4E0B\u4E24\u4FA7\u7684\u7559\u767D */
  --button-surface-start: #e6e6e6; /* \u6309\u94AE\u8868\u9762\u6E10\u53D8\u7684\u8D77\u59CB\u8272\uFF0C\u4F4D\u4E8E\u5DE6\u4E0A\u65B9\u5411 */
  --button-surface-end: #b4b4b4; /* \u6309\u94AE\u8868\u9762\u6E10\u53D8\u7684\u7ED3\u675F\u8272\uFF0C\u4F4D\u4E8E\u53F3\u4E0B\u65B9\u5411 */
  --button-text-start: #191919; /* \u6587\u5B57\u6E10\u53D8\u7684\u8D77\u59CB\u8272 */
  --button-text-end: #4b4b4b; /* \u6587\u5B57\u6E10\u53D8\u7684\u7ED3\u675F\u8272 */

  /*
   * \u52A8\u753B\u53C2\u6570\uFF1A\u4E24\u9879\u7F29\u653E\u500D\u7387\u5747\u9650\u5236\u5728 0.8\uFF5E1.05\uFF0C\u901F\u5EA6\u500D\u7387\u9650\u5236\u5728 0.25\uFF5E3\u3002
   * \u4F7F\u7528\u53C2\u6570\u65F6\u7531 clamp() \u5C06\u8D8A\u754C\u6570\u503C\u9650\u5236\u5230\u6700\u8FD1\u7684\u7AEF\u70B9\u3002
   * \u901F\u5EA6\u4E3A 1 \u65F6\uFF0C\u9634\u5F71\u8FC7\u6E21\u4E3A 300ms\uFF0C\u88C1\u526A\u4E0E\u7F29\u653E\u8FC7\u6E21\u4E3A 250ms\u3002
   */
  --button-press-scale: 0.93; /* \u6309\u4E0B\u65F6\u6574\u4E2A\u8868\u9762\u5C42\u7684\u7F29\u653E\u500D\u7387\uFF0C\u5305\u542B\u6587\u5B57 */
  --button-hover-text-scale: 0.975; /* \u60AC\u505C\u65F6\u4EC5\u6587\u5B57\u5C42\u7684\u7F29\u653E\u500D\u7387 */
  --button-motion-speed: 1; /* \u52A8\u753B\u901F\u5EA6\u500D\u7387\uFF1B\u6570\u503C\u8D8A\u5927\uFF0C\u8FC7\u6E21\u65F6\u95F4\u8D8A\u77ED */

  /* \u6E05\u9664\u539F\u751F\u6309\u94AE\u5916\u89C2\uFF0C\u518D\u8BBE\u7F6E\u672C\u7EC4\u4EF6\u7684\u5B57\u4F53\u3001\u5F62\u72B6\u4E0E\u6307\u9488\u6837\u5F0F\u3002 */
  all: unset;
  font-size: var(--button-font-size);
  font-family: "Inter", sans-serif;
  cursor: pointer;
  -webkit-tap-highlight-color: rgba(0, 0, 0, 0);
  position: relative;
  border-radius: 999vw;
  background-color: rgba(0, 0, 0, 0.75);
  box-shadow: -0.15em -0.15em 0.15em -0.075em rgba(5, 5, 5, 0.25),
    0.0375em 0.0375em 0.0675em 0 rgba(5, 5, 5, 0.1);
}

/*
 * \u5E95\u5EA7\u5468\u56F4\u7684\u67D4\u5316\u6697\u8FB9\uFF1A\u5411\u56DB\u5468\u6269\u5C55 0.15em\uFF0C\u5E76\u7528\u6B63\u7247\u53E0\u5E95\u878D\u5165\u9875\u9762\u80CC\u666F\u3002
 * \u6B64\u5C42\u4EC5\u8D1F\u8D23\u88C5\u9970\uFF0C\u9F20\u6807\u4E0E\u89E6\u6478\u4E8B\u4EF6\u4EA4\u7531\u6309\u94AE\u63A5\u6536\u3002
 */
.tactile-button::after {
  pointer-events: none;
  content: "";
  position: absolute;
  z-index: 0;
  width: calc(100% + 0.3em);
  height: calc(100% + 0.3em);
  top: -0.15em;
  left: -0.15em;
  border-radius: inherit;
  background: linear-gradient(
    -135deg,
    rgba(5, 5, 5, 0.5),
    transparent 20%,
    transparent 100%
  );
  filter: blur(0.0125em);
  opacity: 0.25;
  mix-blend-mode: multiply;
}

/* \u5916\u5C42\uFF1A\u7528\u8D34\u8FD1\u5E95\u90E8\u7684\u7EC6\u9634\u5F71\u4E0E\u53F3\u4E0B\u65B9\u6295\u5F71\uFF0C\u8868\u73B0\u6309\u94AE\u8868\u9762\u7684\u62AC\u8D77\u9AD8\u5EA6\u3002 */
.tactile-button .button-outer {
  display: block;
  position: relative;
  z-index: 1;
  border-radius: inherit;
  transition: box-shadow calc(300ms / clamp(0.25, var(--button-motion-speed), 3)) ease;
  will-change: box-shadow;
  box-shadow: 0 0.05em 0.05em -0.01em rgba(5, 5, 5, 1),
    0 0.01em 0.01em -0.01em rgba(5, 5, 5, 0.5),
    0.15em 0.3em 0.1em -0.01em rgba(5, 5, 5, 0.25);
}

/* \u60AC\u505C\u65F6\u5C06\u5916\u5C42\u6295\u5F71\u6536\u81F3\u96F6\uFF0C\u914D\u5408\u5185\u5C42\u6697\u90E8\u5F62\u6210\u4E0B\u6C89\u6548\u679C\u3002 */
.tactile-button:hover .button-outer {
  box-shadow: 0 0 0 0 rgba(5, 5, 5, 1), 0 0 0 0 rgba(5, 5, 5, 0.5),
    0 0 0 0 rgba(5, 5, 5, 0.25);
}

/* \u5185\u5C42\uFF1A\u627F\u8F7D\u8868\u9762\u6E10\u53D8\u3001\u6587\u5B57\u7559\u767D\u3001\u5185\u9634\u5F71\uFF0C\u4EE5\u53CA\u6309\u4E0B\u65F6\u7684\u6574\u4F53\u7F29\u653E\u3002 */
.tactile-button .button-inner {
  display: block;
  position: relative;
  z-index: 1;
  border-radius: inherit;
  padding: var(--button-padding-y) var(--button-padding-x);
  background-image: linear-gradient(
    135deg,
    var(--button-surface-start),
    var(--button-surface-end)
  );
  transition: box-shadow calc(300ms / clamp(0.25, var(--button-motion-speed), 3)) ease, clip-path calc(250ms / clamp(0.25, var(--button-motion-speed), 3)) ease,
    background-image calc(250ms / clamp(0.25, var(--button-motion-speed), 3)) ease, transform calc(250ms / clamp(0.25, var(--button-motion-speed), 3)) ease;
  will-change: box-shadow, clip-path, background-image, transform;
  overflow: clip;
  /* \u521D\u59CB\u88C1\u526A\u6CBF\u80F6\u56CA\u5916\u7F18\u5C55\u5F00\uFF1B\u60AC\u505C\u65F6\u4ECE\u56DB\u8FB9\u5411\u5185\u6536\u7F29\u3002 */
  clip-path: inset(0 0 0 0 round 999vw);
  /*
   * \u4E03\u5C42\u5185\u9634\u5F71\u5171\u540C\u6784\u6210\u8868\u9762\u8D28\u611F\uFF1B\u60AC\u505C\u524D\u540E\u4FDD\u6301\u76F8\u540C\u7684\u5C42\u6570\u3001\u987A\u5E8F\u548C inset \u7C7B\u578B\uFF0C
   * \u8BA9\u6D4F\u89C8\u5668\u9010\u5C42\u8BA1\u7B97\u9634\u5F71\u8FC7\u6E21\u3002\u521D\u59CB\u5C3A\u5BF8\u4E3A\u96F6\u7684\u5C42\u7528\u4E8E\u8854\u63A5\u60AC\u505C\u65F6\u51FA\u73B0\u7684\u6697\u90E8\u3002
   */
  box-shadow:
        /* \u7B2C\u4E00\u5C42\uFF1A\u5DE6\u4E0A\u8FD1\u7F18\u6697\u90E8\u7684\u521D\u59CB\u96F6\u5C3A\u5BF8 */ 0 0 0 0 inset rgba(5, 5, 5, 0.1),
    /* \u7B2C\u4E8C\u5C42\uFF1A\u53F3\u4E0B\u8FB9\u7F18\u7684\u7EC6\u7A84\u6697\u90E8 */ -0.05em -0.05em 0.05em 0 inset rgba(5, 5, 5, 0.25),
    /* \u7B2C\u4E09\u5C42\uFF1A\u5DE6\u4E0A\u5BBD\u6697\u90E8\u7684\u521D\u59CB\u96F6\u5C3A\u5BF8 */ 0 0 0 0 inset rgba(5, 5, 5, 0.1),
    /* \u7B2C\u56DB\u5C42\uFF1A\u6CBF\u5185\u7F18\u6269\u6563\u7684\u67D4\u548C\u4EAE\u8FB9 */ 0 0 0.05em 0.2em inset rgba(255, 255, 255, 0.25),
    /* \u7B2C\u4E94\u5C42\uFF1A\u5DE6\u4E0A\u8FB9\u7F18\u7684\u660E\u4EAE\u9AD8\u5149 */ 0.025em 0.05em 0.1em 0 inset rgba(255, 255, 255, 1),
    /* \u7B2C\u516D\u5C42\uFF1A\u5DE6\u4E0A\u533A\u57DF\u7684\u67D4\u548C\u8865\u5149 */ 0.12em 0.12em 0.12em inset rgba(255, 255, 255, 0.25),
    /* \u7B2C\u4E03\u5C42\uFF1A\u53F3\u4E0B\u533A\u57DF\u7684\u5BBD\u6697\u90E8 */ -0.075em -0.25em 0.25em 0.1em inset rgba(5, 5, 5, 0.25);
}

/* \u60AC\u505C\u65F6\u56DB\u8FB9\u5404\u5411\u5185\u88C1\u526A 1\uFF5E2px\uFF0C\u540C\u65F6\u8C03\u6574\u5185\u9634\u5F71\uFF0C\u9732\u51FA\u6DF1\u8272\u5E95\u5EA7\u3002 */
.tactile-button:hover .button-inner {
  clip-path: inset(
    clamp(1px, 0.0625em, 2px) clamp(1px, 0.0625em, 2px)
    clamp(1px, 0.0625em, 2px) clamp(1px, 0.0625em, 2px) round 999vw
  );

  box-shadow:
    /* \u7B2C\u4E00\u5C42\uFF1A\u589E\u5F3A\u5DE6\u4E0A\u8FD1\u7F18\u6697\u90E8 */ 0.1em 0.15em 0.05em 0 inset rgba(5, 5, 5, 0.75),
    /* \u7B2C\u4E8C\u5C42\uFF1A\u8C03\u6574\u53F3\u4E0B\u7EC6\u6697\u8FB9\u7684\u504F\u79FB\u4E0E\u5BBD\u5EA6 */ -0.025em -0.03em 0.05em 0.025em inset rgba(5, 5, 5, 0.5),
    /* \u7B2C\u4E09\u5C42\uFF1A\u5C55\u5F00\u5DE6\u4E0A\u5BBD\u6697\u90E8\uFF0C\u5F62\u6210\u51F9\u9677\u611F */ 0.25em 0.25em 0.2em 0 inset rgba(5, 5, 5, 0.5),
    /* \u7B2C\u56DB\u5C42\uFF1A\u6269\u5927\u5185\u7F18\u4EAE\u8FB9\u5E76\u964D\u4F4E\u4E0D\u900F\u660E\u5EA6 */ 0 0 0.05em 0.5em inset rgba(255, 255, 255, 0.15),
    /* \u7B2C\u4E94\u5C42\uFF1A\u5C06\u5DE6\u4E0A\u660E\u4EAE\u9AD8\u5149\u6536\u81F3\u96F6 */ 0 0 0 0 inset rgba(255, 255, 255, 1),
    /* \u7B2C\u516D\u5C42\uFF1A\u4FDD\u7559\u5DE6\u4E0A\u67D4\u548C\u8865\u5149 */ 0.12em 0.12em 0.12em inset rgba(255, 255, 255, 0.25),
    /* \u7B2C\u4E03\u5C42\uFF1A\u6536\u7D27\u53F3\u4E0B\u5BBD\u6697\u90E8 */ -0.075em -0.12em 0.2em 0.1em inset rgba(5, 5, 5, 0.25);
}

/* \u6587\u5B57\u5C42\uFF1A\u5C45\u4E2D\u663E\u793A\u591A\u884C\u5185\u5BB9\uFF0C\u5E76\u5C06\u6E10\u53D8\u80CC\u666F\u88C1\u526A\u6210\u6587\u5B57\u5F62\u72B6\u3002 */
.tactile-button .button-inner span {
  /* \u4FDD\u7559\u6587\u672C\u4E2D\u7684\u6362\u884C\u4E0E\u7A7A\u683C\uFF1B\u53EF\u5728\u6700\u5185\u5C42 span \u4E2D\u76F4\u63A5\u6362\u884C\u6216\u63D2\u5165 <br>\u3002 */
  white-space: pre-wrap;
  text-align: center;
  position: relative;
  z-index: 4;
  font-family: "Inter", sans-serif;
  letter-spacing: -0.05em;
  font-weight: 500;
  /* \u5C06\u5B57\u8272\u8BBE\u4E3A\u900F\u660E\uFF0C\u4F7F\u4E0B\u65B9\u7684\u6587\u5B57\u6E10\u53D8\u53EF\u89C1\u3002 */
  color: rgba(0, 0, 0, 0);
  background-image: linear-gradient(
    135deg,
    var(--button-text-start),
    var(--button-text-end)
  );
  -webkit-background-clip: text;
  background-clip: text;
  transition: transform calc(250ms / clamp(0.25, var(--button-motion-speed), 3)) ease;
  display: block;
  will-change: transform;
  text-shadow: rgba(0, 0, 0, 0.1) 0 0 0.1em;
  -webkit-user-select: none;
  -moz-user-select: none;
  -ms-user-select: none;
  user-select: none;
}

/* \u60AC\u505C\u65F6\u7F29\u653E\u6587\u5B57\uFF0C\u8868\u9762\u5C42\u7EE7\u7EED\u7531\u5185\u9634\u5F71\u548C\u88C1\u526A\u8868\u73B0\u4E0B\u6C89\u3002 */
.tactile-button:hover .button-inner span {
  transform: scale(clamp(0.8, var(--button-hover-text-scale), 1.05));
}

/*
 * \u6FC0\u6D3B\u671F\u95F4\u7F29\u653E\u6574\u4E2A\u8868\u9762\u5C42\uFF0C\u9ED8\u8BA4\u500D\u7387\u4E3A 0.93\u3002
 * \u9F20\u6807\u540C\u65F6\u5904\u4E8E\u60AC\u505C\u72B6\u6001\u65F6\uFF0C\u6587\u5B57\u5C42\u8FD8\u4F1A\u53E0\u52A0\u81EA\u8EAB\u7684\u60AC\u505C\u7F29\u653E\u3002
 */
.tactile-button:active .button-inner {
  transform: scale(clamp(0.8, var(--button-press-scale), 1.05));
}

/* \u663E\u793A\u952E\u76D8\u64CD\u4F5C\u6240\u9700\u7684\u7126\u70B9\u8F6E\u5ED3\uFF0C\u4FBF\u4E8E\u5B9A\u4F4D\u5F53\u524D\u6309\u94AE\u3002 */
.tactile-button:focus-visible {
  outline: 3px solid #23785c;
  outline-offset: 0.2em;
}

/* \u7CFB\u7EDF\u542F\u7528\u201C\u51CF\u5C11\u52A8\u6001\u6548\u679C\u201D\u65F6\uFF0C\u72B6\u6001\u6837\u5F0F\u7ACB\u5373\u5207\u6362\uFF0C\u5173\u95ED\u8FC7\u6E21\u52A8\u753B\u3002 */
@media (prefers-reduced-motion: reduce) {
  .tactile-button .button-outer,
  .tactile-button .button-inner,
  .tactile-button .button-inner span {
    transition: none;
  }
}
  `,width:720,height:540,responsive:!1},i),{document:v,window:u,requestAnimationFrame:a,cancelAnimationFrame:s,setTimeout:o,clearTimeout:m,setInterval:b,clearInterval:S,ResizeObserver:d,IntersectionObserver:p,matchMedia:h}=f;return f.ready(),f.controller}export{K as mount};
