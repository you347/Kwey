var G=new Map;function k(H,a,$={}){let x={...$},E=!1,s=1,c=H.ownerDocument,i=c.defaultView,m=c.createElement("div");m.dataset.motionSurface="",m.style.cssText="display:block;position:relative;width:100%;min-width:0;overflow:hidden;isolation:isolate;",H.appendChild(m);let w=m.attachShadow({mode:"open"}),P=c.createElement("style");P.textContent=":host{display:block}[hidden]{display:none!important}*{box-sizing:border-box}.motion-frame{position:relative;transform-origin:top left;overflow:hidden}.motion-body{position:relative;width:100%;min-height:100%;margin:0}.motion-body>.leibox-otp.otp-stage{height:var(--motion-height)}.motion-body>.leibox-share.share-stage{min-height:var(--motion-height)}:host([data-reduced-motion=true]) *{animation-duration:0s!important;animation-iteration-count:1!important;transition-duration:0s!important}"+a.css.replace(/(^|[,\s}>+~])(?:html|body)(?=[\s,{.#:[>])/g,"$1.motion-body").replace(/:root\b/g,".motion-body").replace(/100(?:s|d|l)?vh/g,"var(--motion-height)").replace(/position\s*:\s*fixed/g,"position:absolute");let u=c.createElement("div");u.className="motion-frame";let M=c.createElement("div");M.className="motion-body",M.innerHTML=a.markup,u.appendChild(M),w.append(P,u);let F=new Set,R=new Set,L=!1,O=new Set,S=new Set,T=new Set,I=[];for(let e of a.css.matchAll(/@font-face\s*\{([^}]+)\}/g)){let t=e[1].match(/font-family:\s*["']?([^;"']+)/)?.[1]?.trim(),n=e[1].match(/src:\s*(url\([^)]*\))/)?.[1];if(!t||!n)continue;let r=`${t}:${n}`,d=G.get(r);if(!d){let l=new FontFace(t,n,{weight:"100 900"});c.fonts.add(l),l.load().catch(()=>{}),d={face:l,users:0},G.set(r,d)}d.users++,I.push(()=>{let l=G.get(r);l&&--l.users===0&&(c.fonts.delete(l.face),G.delete(r))})}let j=[],v=[],g=(e,t,n,r)=>{e.addEventListener(t,n,r),v.push({target:e,type:t,listener:n,options:r})},q=e=>{if(E)return 0;if(c.hidden||L&&f())return R.add(e),0;let t=i.requestAnimationFrame(n=>{F.delete(t),L=!0,E||e(n)});return F.add(t),t},z=e=>{i.cancelAnimationFrame(e),F.delete(e)},b=(e,t)=>{let n=i.setTimeout(()=>{O.delete(n),E||e()},t);return O.add(n),n},h=(e,t)=>{let n=i.setInterval(()=>{E||e()},t);return S.add(n),n},D=e=>{i.clearTimeout(e),O.delete(e)},o=e=>{i.clearInterval(e),S.delete(e)},p=e=>e==="body"||e==="html"?M:w.querySelector(e),y=new Proxy(c,{get(e,t){if(t==="body"||t==="documentElement")return M;if(t==="activeElement")return w.activeElement;if(t==="getElementById")return r=>w.getElementById(r);if(t==="querySelector")return p;if(t==="querySelectorAll")return r=>w.querySelectorAll(r);if(t==="addEventListener")return(r,d,l)=>{r==="DOMContentLoaded"?j.push(d):g(c,r,d,l)};if(t==="removeEventListener")return c.removeEventListener.bind(c);let n=Reflect.get(e,t,e);return typeof n=="function"?n.bind(e):n}}),f=()=>x.reducedMotion??i.matchMedia("(prefers-reduced-motion: reduce)").matches,A=()=>{if(!c.hidden&&!f()){let e=[...R];R.clear(),e.forEach(q)}};g(c,"visibilitychange",A);let C=e=>{let t=i.matchMedia(e);return new Proxy(t,{get(n,r){if(r==="matches"&&e.includes("prefers-reduced-motion"))return f();if(r==="addEventListener")return(l,U)=>g(t,l,U);let d=Reflect.get(n,r,n);return typeof d=="function"?d.bind(n):d}})},B=new Proxy(i,{get(e,t){if(t==="document")return y;if(t==="innerWidth")return u.offsetWidth;if(t==="innerHeight")return a.height;if(t==="requestAnimationFrame")return q;if(t==="cancelAnimationFrame")return z;if(t==="setTimeout")return b;if(t==="clearTimeout")return D;if(t==="setInterval")return h;if(t==="clearInterval")return o;if(t==="matchMedia")return C;if(t==="addEventListener")return(r,d,l)=>g(i,r,d,l);let n=Reflect.get(e,t,e);return typeof n=="function"?n.bind(e):n}}),N=()=>{let e=m.clientWidth||a.width;s=a.responsive?1:Math.min(1,e/a.width);let t=x.height??a.height;m.style.setProperty("--motion-height",`${t}px`),u.style.width=`${a.responsive?e:Math.max(a.width,e)}px`,u.style.height=a.responsive?"auto":`${t}px`,u.style.minHeight=a.responsive?`${t}px`:"0",u.style.transform=`scale(${s})`,M.style.minHeight=`${t}px`,m.style.height=a.responsive?"auto":`${t*s}px`,m.dataset.reducedMotion=String(f())},W=new i.ResizeObserver(N);W.observe(m),N();let X=class extends i.ResizeObserver{constructor(e){super(e),T.add(this)}},Y=class extends i.IntersectionObserver{constructor(e,t){super(e,t),T.add(this)}},Z={element:m,root:w,update(e){E||(x={...x,...e},N(),A())},destroy(){E||(E=!0,F.forEach(e=>i.cancelAnimationFrame(e)),O.forEach(e=>i.clearTimeout(e)),S.forEach(e=>i.clearInterval(e)),W.disconnect(),T.forEach(e=>e.disconnect()),v.forEach(({target:e,type:t,listener:n,options:r})=>e.removeEventListener(t,n,r)),I.reverse().forEach(e=>e()),w.querySelectorAll("dialog[open]").forEach(e=>e.close()),m.remove(),F.clear(),R.clear(),O.clear(),S.clear())}};return{...Z,controller:Z,body:M,frame:u,document:y,window:B,on:g,reduced:f,requestAnimationFrame:q,cancelAnimationFrame:z,setTimeout:b,clearTimeout:D,setInterval:h,clearInterval:o,ResizeObserver:X,IntersectionObserver:Y,matchMedia:C,addCleanup(e){I.push(e)},ready(){j.splice(0).forEach(e=>{let t=new Event("DOMContentLoaded");typeof e=="function"?e.call(y,t):e.handleEvent(t)})},point(e){let t=u.getBoundingClientRect();return{x:(e.clientX-t.x)/s,y:(e.clientY-t.y)/s}},rect(e){let t=e.getBoundingClientRect(),n=u.getBoundingClientRect();return{x:(t.x-n.x)/s,y:(t.y-n.y)/s,left:(t.left-n.left)/s,top:(t.top-n.top)/s,right:(t.right-n.left)/s,bottom:(t.bottom-n.top)/s,width:t.width/s,height:t.height/s}}}}function V(H,a={}){let $=k(H,{markup:`
    <div class="container">
        <div class="title">AI is designing the poster</div>
        <div class="card" id="interactive-card">
            <div class="grid" id="dot-grid"></div>
        </div>
    </div>

    
`,css:`
        :root {
            --bg-primary: #ffffff;
            --text-secondary: #a1a1aa;
            --surface-01: #f4f4f5;
            
            --dot-base: #e4e4e7; 
            --dot-active-rgb: 152, 152, 152; 
            --dot-base-rgb: 228, 228, 231;
        }

        body {
            margin: 0;
            padding: 0;
            min-height: 100vh;
            display: flex;
            align-items: center;
            justify-content: center;
            background-color: var(--bg-primary);
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            -webkit-font-smoothing: antialiased;
            -moz-osx-font-smoothing: grayscale;
        }

        .container {
            display: flex;
            flex-direction: column;
            gap: 20px;
        }

        .title {
            color: var(--text-secondary);
            font-size: 15px;
            font-weight: 400;
            padding-left: 4px;
            letter-spacing: 0.3px;
            display: flex;
            align-items: center;
            gap: 8px;
        }

        .title::after {
            content: '';
            display: inline-block;
            width: 4px;
            height: 4px;
            background-color: var(--text-secondary);
            border-radius: 50%;
            animation: pulse 1.5s infinite opacity;
        }

        @keyframes pulse {
            0%, 100% { opacity: 0.3; }
            50% { opacity: 1; }
        }

        .card {
            width: 420px;
            height: 420px;
            background-color: var(--surface-01);
            border-radius: 24px;
            position: relative;
            display: flex;
            align-items: center;
            justify-content: center;
            overflow: hidden;
            box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.01), 0 2px 4px -1px rgba(0, 0, 0, 0.01);
        }

        .grid {
            display: grid;
            grid-template-columns: repeat(20, 18px);
            grid-template-rows: repeat(20, 18px);
            place-items: center; 
        }

        .dot {
            width: 12px;
            height: 12px;
            background-color: var(--dot-base);
            border-radius: 50%;
            will-change: transform, background-color;
            backface-visibility: hidden;
            transform: translateZ(0) scale(0.333);
        }
    `,width:520,height:560,responsive:!1},a),{document:x,window:E,requestAnimationFrame:s,cancelAnimationFrame:c,setTimeout:i,clearTimeout:m,setInterval:w,clearInterval:P,ResizeObserver:u,IntersectionObserver:M,matchMedia:F}=$;return x.addEventListener("DOMContentLoaded",()=>{let R=x.getElementById("dot-grid"),L=20,O=20,S=[],T=110,I=.333,j=.65,v=[228,228,231],g=[152,152,152];for(let b=0;b<O*L;b++){let h=x.createElement("div");h.className="dot",R.appendChild(h),S.push({el:h,x:(b%L-L/2)*18,y:(Math.floor(b/L)-O/2)*18})}let q=[{rx:90,ry:70,sx:.7,sy:1.1,px:0,py:0,pulseSpeed:0},{rx:70,ry:95,sx:-1.2,sy:.8,px:2,py:1.5,pulseSpeed:.35}],z=b=>{let h=b*.0012,D=q.map(o=>{let p=o.pulseSpeed>0?(Math.sin(h*o.pulseSpeed)+1)/2:1;return{x:Math.sin(h*o.sx+o.px)*o.rx,y:Math.cos(h*o.sy+o.py)*o.ry,weight:p}});S.forEach(o=>{let p=0;if(D.forEach(y=>{let f=y.x-o.x,A=y.y-o.y,C=Math.sqrt(f*f+A*A);if(C<T){let B=1-C/T;B=Math.pow(B,1.4)*y.weight,p+=B}}),p=Math.min(1,p),p>.01){let y=I+(j-I)*p,f=Math.round(v[0]+(g[0]-v[0])*p),A=Math.round(v[1]+(g[1]-v[1])*p),C=Math.round(v[2]+(g[2]-v[2])*p);o.el.style.transform=`translateZ(0) scale(${y})`,o.el.style.backgroundColor=`rgb(${f}, ${A}, ${C})`}else o.el.style.transform=`translateZ(0) scale(${I})`,o.el.style.backgroundColor="var(--dot-base)"}),s(z)};s(z)}),$.ready(),$.controller}export{V as mount};
