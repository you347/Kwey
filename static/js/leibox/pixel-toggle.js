var ce=new Map;function ge(t,n,p={}){let b={...p},w=!1,l=1,s=t.ownerDocument,h=s.defaultView,m=s.createElement("div");m.dataset.motionSurface="",m.style.cssText="display:block;position:relative;width:100%;min-width:0;overflow:hidden;isolation:isolate;",t.appendChild(m);let e=m.attachShadow({mode:"open"}),u=s.createElement("style");u.textContent=":host{display:block}[hidden]{display:none!important}*{box-sizing:border-box}.motion-frame{position:relative;transform-origin:top left;overflow:hidden}.motion-body{position:relative;width:100%;min-height:100%;margin:0}.motion-body>.leibox-otp.otp-stage{height:var(--motion-height)}.motion-body>.leibox-share.share-stage{min-height:var(--motion-height)}:host([data-reduced-motion=true]) *{animation-duration:0s!important;animation-iteration-count:1!important;transition-duration:0s!important}"+n.css.replace(/(^|[,\s}>+~])(?:html|body)(?=[\s,{.#:[>])/g,"$1.motion-body").replace(/:root\b/g,".motion-body").replace(/100(?:s|d|l)?vh/g,"var(--motion-height)").replace(/position\s*:\s*fixed/g,"position:absolute");let a=s.createElement("div");a.className="motion-frame";let r=s.createElement("div");r.className="motion-body",r.innerHTML=n.markup,a.appendChild(r),e.append(u,a);let c=new Set,f=new Set,k=!1,y=new Set,S=new Set,v=new Set,E=[];for(let o of n.css.matchAll(/@font-face\s*\{([^}]+)\}/g)){let i=o[1].match(/font-family:\s*["']?([^;"']+)/)?.[1]?.trim(),x=o[1].match(/src:\s*(url\([^)]*\))/)?.[1];if(!i||!x)continue;let I=`${i}:${x}`,N=ce.get(I);if(!N){let d=new FontFace(i,x,{weight:"100 900"});s.fonts.add(d),d.load().catch(()=>{}),N={face:d,users:0},ce.set(I,N)}N.users++,E.push(()=>{let d=ce.get(I);d&&--d.users===0&&(s.fonts.delete(d.face),ce.delete(I))})}let L=[],D=[],R=(o,i,x,I)=>{o.addEventListener(i,x,I),D.push({target:o,type:i,listener:x,options:I})},A=o=>{if(w)return 0;if(s.hidden||k&&q())return f.add(o),0;let i=h.requestAnimationFrame(x=>{c.delete(i),k=!0,w||o(x)});return c.add(i),i},T=o=>{h.cancelAnimationFrame(o),c.delete(o)},C=(o,i)=>{let x=h.setTimeout(()=>{y.delete(x),w||o()},i);return y.add(x),x},O=(o,i)=>{let x=h.setInterval(()=>{w||o()},i);return S.add(x),x},z=o=>{h.clearTimeout(o),y.delete(o)},H=o=>{h.clearInterval(o),S.delete(o)},g=o=>o==="body"||o==="html"?r:e.querySelector(o),U=new Proxy(s,{get(o,i){if(i==="body"||i==="documentElement")return r;if(i==="activeElement")return e.activeElement;if(i==="getElementById")return I=>e.getElementById(I);if(i==="querySelector")return g;if(i==="querySelectorAll")return I=>e.querySelectorAll(I);if(i==="addEventListener")return(I,N,d)=>{I==="DOMContentLoaded"?L.push(N):R(s,I,N,d)};if(i==="removeEventListener")return s.removeEventListener.bind(s);let x=Reflect.get(o,i,o);return typeof x=="function"?x.bind(o):x}}),q=()=>b.reducedMotion??h.matchMedia("(prefers-reduced-motion: reduce)").matches,V=()=>{if(!s.hidden&&!q()){let o=[...f];f.clear(),o.forEach(A)}};R(s,"visibilitychange",V);let F=o=>{let i=h.matchMedia(o);return new Proxy(i,{get(x,I){if(I==="matches"&&o.includes("prefers-reduced-motion"))return q();if(I==="addEventListener")return(d,M)=>R(i,d,M);let N=Reflect.get(x,I,x);return typeof N=="function"?N.bind(x):N}})},W=new Proxy(h,{get(o,i){if(i==="document")return U;if(i==="innerWidth")return a.offsetWidth;if(i==="innerHeight")return n.height;if(i==="requestAnimationFrame")return A;if(i==="cancelAnimationFrame")return T;if(i==="setTimeout")return C;if(i==="clearTimeout")return z;if(i==="setInterval")return O;if(i==="clearInterval")return H;if(i==="matchMedia")return F;if(i==="addEventListener")return(I,N,d)=>R(h,I,N,d);let x=Reflect.get(o,i,o);return typeof x=="function"?x.bind(o):x}}),j=()=>{let o=m.clientWidth||n.width;l=n.responsive?1:Math.min(1,o/n.width);let i=b.height??n.height;m.style.setProperty("--motion-height",`${i}px`),a.style.width=`${n.responsive?o:Math.max(n.width,o)}px`,a.style.height=n.responsive?"auto":`${i}px`,a.style.minHeight=n.responsive?`${i}px`:"0",a.style.transform=`scale(${l})`,r.style.minHeight=`${i}px`,m.style.height=n.responsive?"auto":`${i*l}px`,m.dataset.reducedMotion=String(q())},te=new h.ResizeObserver(j);te.observe(m),j();let se=class extends h.ResizeObserver{constructor(o){super(o),v.add(this)}},Q=class extends h.IntersectionObserver{constructor(o,i){super(o,i),v.add(this)}},Z={element:m,root:e,update(o){w||(b={...b,...o},j(),V())},destroy(){w||(w=!0,c.forEach(o=>h.cancelAnimationFrame(o)),y.forEach(o=>h.clearTimeout(o)),S.forEach(o=>h.clearInterval(o)),te.disconnect(),v.forEach(o=>o.disconnect()),D.forEach(({target:o,type:i,listener:x,options:I})=>o.removeEventListener(i,x,I)),E.reverse().forEach(o=>o()),e.querySelectorAll("dialog[open]").forEach(o=>o.close()),m.remove(),c.clear(),f.clear(),y.clear(),S.clear())}};return{...Z,controller:Z,body:r,frame:a,document:U,window:W,on:R,reduced:q,requestAnimationFrame:A,cancelAnimationFrame:T,setTimeout:C,clearTimeout:z,setInterval:O,clearInterval:H,ResizeObserver:se,IntersectionObserver:Q,matchMedia:F,addCleanup(o){E.push(o)},ready(){L.splice(0).forEach(o=>{let i=new Event("DOMContentLoaded");typeof o=="function"?o.call(U,i):o.handleEvent(i)})},point(o){let i=a.getBoundingClientRect();return{x:(o.clientX-i.x)/l,y:(o.clientY-i.y)/l}},rect(o){let i=o.getBoundingClientRect(),x=a.getBoundingClientRect();return{x:(i.x-x.x)/l,y:(i.y-x.y)/l,left:(i.left-x.left)/l,top:(i.top-x.top)/l,right:(i.right-x.left)/l,bottom:(i.bottom-x.top)/l,width:i.width/l,height:i.height/l}}}}var Ce=`#version 300 es
void main() {
  vec2 corner = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0);
}`,Ae=`#version 300 es
precision highp float;
out vec4 color;
uniform vec2 resolution, sceneSize, trackHalf, knobCenter, knobHalf;
uniform float switchScale, theme, angle, impulse, gallery;
uniform sampler2D glyph;

float roundedDistance(vec2 p, vec2 halfSize, float radius) {
  vec2 q = abs(p) - halfSize + radius;
  return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - radius;
}

vec2 roundedNormal(vec2 p, vec2 halfSize, float radius) {
  vec2 q = abs(p) - halfSize + radius;
  vec2 n = max(q, 0.0);
  if (n.x + n.y < 0.001) n = q.x > q.y ? vec2(1.0, 0.0) : vec2(0.0, 1.0);
  return normalize(n) * sign(p);
}

float ledDistance(vec2 p, float radius) {
  vec2 q = p - knobCenter;
  float offset = atan(q.y, q.x) - angle;
  float around = abs(atan(sin(offset), cos(offset)));
  float beyondTip = max(0.0, around - 0.92) * 122.0;
  float across = roundedDistance(q, knobHalf, radius) - 7.8;
  return length(vec2(beyondTip, across)) - 1.8;
}

vec3 illuminate(vec3 base, vec3 hue, float light) {
  vec3 add = base + hue * light;
  vec3 tint = mix(base, hue + 0.035, 1.0 - exp(-light * 1.18));
  return mix(add, tint, theme);
}

float mask(vec2 relative) {
  return texture(glyph, relative / 256.0 + 0.5).a;
}

float frostedMask(vec2 p, float haze) {
  float soft = (mask(p + vec2(4.0, 0.0)) + mask(p - vec2(4.0, 0.0))
              + mask(p + vec2(0.0, 4.0)) + mask(p - vec2(0.0, 4.0))) * 0.25;
  return mix(mask(p), soft, haze);
}

void main() {
  vec2 uv = vec2(gl_FragCoord.x, resolution.y - gl_FragCoord.y) / resolution;
  vec2 p = (uv - 0.5) * sceneSize / switchScale + trackHalf;
  vec2 onTrack = p - trackHalf;
  vec2 onKnob = p - knobCenter;
  float radius = min(69.0, min(knobHalf.x, knobHalf.y) - 1.0);
  vec3 hue = mix(vec3(0.435, 0.525, 1.0), vec3(1.0, 0.659, 0.180), theme);
  float strength = 1.0 + 0.38 * impulse;
  float led = ledDistance(p, radius);
  float distanceToLight = max(led, 0.0);
  float spill = (0.43 * exp(-distanceToLight / 21.0) + 0.33 * exp(-distanceToLight / 85.0)) * strength;
  float track = roundedDistance(onTrack, trackHalf, 86.0);
  float shadow = 1.0 - smoothstep(-10.0, 42.0, roundedDistance(onTrack - vec2(0.0, 17.0), trackHalf, 86.0));
  shadow *= mix(0.48, 0.17, theme);
  vec2 fromSky = (uv - vec2(0.92, -0.08)) / vec2(1.40, 1.55);
  float gradient = smoothstep(0.0, 0.84, length(fromSky));
  vec3 sky = mix(vec3(0.129, 0.129, 0.137), vec3(0.925, 0.925, 0.918), theme);
  vec3 base = mix(vec3(0.051, 0.051, 0.055), vec3(0.804, 0.804, 0.800), theme);
  vec3 background = mix(mix(sky, base, gradient), vec3(0.957), gallery);
  float sceneLight = max(0.0, spill - 0.016) * mix(0.94, 0.66, max(theme, gallery));
  background *= 1.0 - shadow;
  vec3 outside = gallery > 0.5
    ? mix(background, hue, 1.0 - exp(-sceneLight))
    : illuminate(background, hue, sceneLight);

  vec3 surface = outside;
  if (track < 0.65) {
    float floorY = onTrack.y / trackHalf.y;
    float trackWall = smoothstep(-19.0, 0.0, roundedDistance(onTrack - vec2(0.0, 8.0), trackHalf, 86.0));
    vec3 floorColor = vec3(mix(0.035, 0.903, theme) + floorY * mix(0.009, 0.005, theme) - trackWall * mix(0.025, 0.11, theme));
    floorColor = illuminate(floorColor, hue, spill * 0.56);
    float knobShadow = 1.0 - smoothstep(-8.0, 25.0, roundedDistance(onKnob - vec2(0.0, 11.0), knobHalf, radius));
    floorColor *= 1.0 - knobShadow * mix(0.52, 0.14, theme);
    float rim = 1.0 - smoothstep(0.0, 1.5, abs(track + 0.8));
    floorColor += rim * mix(0.047 + floorY * 0.022, floorY * 0.06, theme);
    surface = mix(outside, floorColor, 1.0 - smoothstep(-0.65, 0.65, track));
  }

  float knob = roundedDistance(onKnob, knobHalf, radius);
  if (knob < 1.0) {
    float depth = max(-knob, 0.0);
    vec2 normal = roundedNormal(onKnob, knobHalf, radius);
    float bevel = pow(1.0 - clamp(depth / 31.0, 0.0, 1.0), 2.6);
    vec2 throughGlass = onKnob * 0.945 - normal * bevel * 47.0;
    vec2 fringe = normal * bevel * 3.8 + onKnob * 0.004;
    float haze = 0.06 + 0.74 * bevel;
    vec3 pixels = vec3(frostedMask(throughGlass - fringe, haze),
                       frostedMask(throughGlass, haze),
                       frostedMask(throughGlass + fringe, haze));

    float height = onKnob.y / knobHalf.y * 0.5 + 0.5;
    vec3 glass = mix(vec3(0.17 - height * 0.065), vec3(0.956 - height * 0.014), theme);
    vec3 ink = mix(vec3(1.0, 0.956, 0.906), vec3(0.145, 0.134, 0.123), theme);
    glass = mix(glass, ink, pixels);
    glass += vec3(1.0, 0.80, 0.58) * frostedMask(throughGlass, 1.0) * 0.13 * (1.0 - theme);
    float internal = (exp(-distanceToLight / 28.0) * 0.79 + exp(-distanceToLight / 73.0) * 0.22) * strength;
    float bevelLight = exp(-depth / 2.8) * exp(-distanceToLight / 47.0);
    glass = illuminate(glass, hue, internal * mix(1.25, 1.08, theme) + bevelLight * mix(0.94, 0.62, theme));
    float topReflection = max(0.0, dot(normal, normalize(vec2(-0.35, -1.0))));
    glass += topReflection * topReflection * exp(-depth / 1.55) * mix(0.48, 0.66, theme);
    glass += topReflection * bevel * mix(0.06, 0.12, theme);
    glass -= max(0.0, -normal.y) * bevel * mix(0.035, 0.016, theme);
    surface = mix(surface, glass, 1.0 - smoothstep(-0.7, 0.7, knob));
  }

  float nearLed = exp(-distanceToLight / 5.5) * 0.36;
  surface = illuminate(surface, hue, nearLed * strength);
  surface = mix(surface, mix(hue, vec3(1.0), mix(0.68, 0.4, theme)), 1.0 - smoothstep(-0.6, 0.6, led));
  float grain = fract(sin(dot(floor(gl_FragCoord.xy), vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
  surface += grain * 0.021 * mix(1.0, 0.0, gallery * smoothstep(130.0, 240.0, max(track, distanceToLight)));
  color = vec4(clamp(surface, 0.0, 1.0), 1.0);
}`;function be(t,n,p){let b=t.createShader(n);return b?(t.shaderSource(b,p),t.compileShader(b),t.getShaderParameter(b,t.COMPILE_STATUS)?b:(t.deleteShader(b),null)):null}function Le(t,{width:n,height:p,scale:b,dpr:w,gallery:l}){let h=t.ownerDocument.createElement("canvas");h.width=h.height=256;let m=h.getContext("2d"),e=m&&t.getContext("webgl2",{alpha:!1,antialias:!1,depth:!1,stencil:!1});if(!e)return null;let u=be(e,e.VERTEX_SHADER,Ce),a=be(e,e.FRAGMENT_SHADER,Ae),r=e.createProgram();if(r&&u&&a&&(e.attachShader(r,u),e.attachShader(r,a),e.linkProgram(r)),u&&e.deleteShader(u),a&&e.deleteShader(a),!r||!e.getProgramParameter(r,e.LINK_STATUS))return r&&e.deleteProgram(r),null;let c=e.createTexture();if(!c)return e.deleteProgram(r),null;let k=Object.fromEntries(["resolution","sceneSize","trackHalf","knobCenter","knobHalf","switchScale","theme","angle","impulse","gallery","glyph"].map(y=>[y,e.getUniformLocation(r,y)]));return e.useProgram(r),e.uniform2f(k.trackHalf,n/2,p/2),e.uniform1f(k.switchScale,b),e.uniform1f(k.gallery,Number(l)),e.uniform1i(k.glyph,0),e.bindTexture(e.TEXTURE_2D,c),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_MIN_FILTER,e.LINEAR),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_MAG_FILTER,e.LINEAR),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_WRAP_S,e.CLAMP_TO_EDGE),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_WRAP_T,e.CLAMP_TO_EDGE),e.texImage2D(e.TEXTURE_2D,0,e.RGBA,256,256,0,e.RGBA,e.UNSIGNED_BYTE,null),{resize(y,S){let v=Math.min(w,Math.sqrt(12e5/(y*S)));t.width=Math.max(1,Math.round(y*v)),t.height=Math.max(1,Math.round(S*v)),e.viewport(0,0,t.width,t.height),e.uniform2f(k.resolution,t.width,t.height),e.uniform2f(k.sceneSize,y,S)},draw(y,S,v,E,L,D){m.clearRect(0,0,256,256),L.draw(m,{x:128,y:128},S,D,!0),e.texSubImage2D(e.TEXTURE_2D,0,0,0,e.RGBA,e.UNSIGNED_BYTE,h),e.uniform2f(k.knobCenter,y.x+y.width/2,y.y+y.height/2),e.uniform2f(k.knobHalf,y.width/2,y.height/2),e.uniform1f(k.theme,S),e.uniform1f(k.angle,Math.PI/2-v%1*Math.PI*2),e.uniform1f(k.impulse,E),e.drawArrays(e.TRIANGLES,0,3)},destroy(){e.deleteTexture(c),e.deleteProgram(r),e.isContextLost()||e.getExtension("WEBGL_lose_context")?.loseContext()}}}var oe=520,le=272,ie=240,ae=16,Ee=248,J=140,xe=.83,fe=69,de=Math.PI*2,Y=(t,n=0,p=1)=>Math.min(p,Math.max(n,t)),_=(t,n,p)=>t+(n-t)*p,me=(t,n)=>(t%n+n)%n,ye=t=>t.match(/../g).map(n=>parseInt(n,16)),re=(t,n,p)=>t.map((b,w)=>Math.round(_(b,n[w],p))),ee=(t,n=1)=>`rgba(${t.join(",")},${n})`,Ie={background:["0d0d0e","cdcdcc"],halo:["212123","ececea"],focus:["d6d6ff","5d3609"],"track-top":["09090a","dededd"],"track-bottom":["0d0d0e","ebebea"],"track-inset":["000000","bdbdba"],"track-light":["1a1a1d","ffffff"],"track-edge":["242426","f3f3f2"],"track-shadow":["000000","9d9b96"],"knob-top":["53535b","ffffff"],"knob-bottom":["282831","eeede9"],"knob-rim":["ffffff","ffffff"],"knob-shadow":["000000","7c7b77"]},Pe={"knob-top":[.5,.94],"knob-bottom":[.42,.88],"knob-rim":[.27,.62],"knob-shadow":[.44,.35]},De=Object.entries(Ie).map(([t,n])=>({name:t,night:ye(n[0]),day:ye(n[1])})),Oe=[111,134,255],_e=[255,168,46];function ze(){let t=[];for(let n=-8;n<=8;n++)for(let p=-8;p<=8;p++){if(Math.hypot(p,n)>6.6)continue;Math.hypot(p-3.3,n+2.4)>5.4?t.push([p,n,1]):(p+n)%2===0&&t.push([p,n,.15])}return t.concat([[7,-7,1],[6,-7,.45],[8,-7,.45],[7,-8,.45],[7,-6,.45]])}function qe(){let t=[];for(let n=-3;n<=3;n++)for(let p=-3;p<=3;p++)Math.hypot(p,n)<=3.7&&t.push([p,n,1]);for(let n=0;n<8;n++){let p=n*Math.PI/4;(n%2?[5.9,7.2]:[5.6,6.6,7.6]).forEach(w=>{t.push([Math.round(Math.cos(p)*w),Math.round(Math.sin(p)*w),1])})}return t}var ve=[{pixels:ze(),size:6.85},{pixels:qe(),size:6.85}],Ne=Math.max(...ve.map(t=>t.pixels.length))+20;function He(){let t=0,n=Array.from({length:Ne},()=>{let s=Math.random()*de,h=Math.sqrt(Math.random())*74;return{scatterX:Math.cos(s)*h,scatterY:Math.sin(s)*h*.85,x:0,y:0,vx:0,vy:0,tx:0,ty:0,opacity:0,targetOpacity:0,phase:Math.random()*de}});function p(s,h){t=s;let{pixels:m,size:e}=ve[s],u=[...m];for(let a=u.length-1;a>0;a--){let r=Math.floor(Math.random()*(a+1));[u[a],u[r]]=[u[r],u[a]]}n.forEach((a,r)=>{let c=u[r];a.tx=c?c[0]*e:a.scatterX,a.ty=c?c[1]*e:a.scatterY,a.targetOpacity=c?.[2]??0,h&&(a.x=a.tx,a.y=a.ty,a.opacity=a.targetOpacity,a.vx=a.vy=0)})}function b(s){for(let h of n){let m=Math.random()*de,e=(60+Math.random()*200)*s;h.vx+=Math.cos(m)*e,h.vy+=Math.sin(m)*e}}function w(s,h,m,e,u){let a=s>.5?1:0;a!==t&&p(a,!1);let r=Math.max(h,Y(1-Math.abs(2*s-1)*1.6)),c=!1;for(let f of n){f.phase+=u*2;let k=_(f.tx,f.scatterX,r)+Math.sin(f.phase)*r*6,y=_(f.ty,f.scatterY,r)+Math.cos(f.phase*.82)*r*6;if(f.vx+=((k-f.x)*340-f.vx*27)*u,f.vy+=((y-f.y)*340-f.vy*27)*u,m){let v=f.x-(m.x-e.x),E=f.y-(m.y-e.y),L=Math.hypot(v,E);if(L>0&&L<49){let D=(1-(L/49)**2)*2800*u/L;f.vx+=v*D,f.vy+=E*D}}f.x+=f.vx*u,f.y+=f.vy*u;let S=Math.max(f.targetOpacity*(1-r*.25),r*.55);f.opacity=_(f.opacity,S,Math.min(1,u*(S>f.opacity?9:12))),c||(c=Math.abs(k-f.x)+Math.abs(y-f.y)>.15||Math.abs(f.vx)+Math.abs(f.vy)>.8||Math.abs(S-f.opacity)>.005)}return{scatter:r,moving:c}}function l(s,h,m,e,u=!1){let{size:a}=ve[t],r=u?[255,255,255]:re([255,245,233],[37,34,31],m);u||(s.shadowColor="#fff0d9");for(let c of n){if(c.opacity<.02)continue;let f=Y(Math.hypot(c.vx,c.vy)/420),k=a*.82*(1-f*.35)*(1-e*.35);u||(s.shadowBlur=c.targetOpacity>.9?Math.max(0,(1-2*m)*4):0),s.fillStyle=ee(r,c.opacity*(1-f*.2)),s.fillRect(h.x+c.x-k/2,h.y+c.y-k/2,k,k)}}return{assign:p,advance:w,draw:l,burst:b}}function Me({x:t,y:n,width:p,height:b},w){let l=t+p,s=n+b,h=t+p/2,m=n+b/2,e=Math.min(w,p/2,b/2),u=Math.PI*e/2,a=p-2*e,r=b-2*e,c=2*(a+r)+4*u,f=a/2+u+r/2,k=a+2*u+r,y=[],S=0,v=(R,A,T,C)=>{let O=Math.hypot(T-R,C-A);O&&(S+=O,y.push({end:S,length:O,point:z=>[_(R,T,z),_(A,C,z)]}))},E=(R,A,T)=>{S+=u,y.push({end:S,length:u,point:C=>{let O=T+C*Math.PI/2;return[R+Math.cos(O)*e,A+Math.sin(O)*e]}})};return v(h,n,l-e,n),E(l-e,n+e,-Math.PI/2),v(l,n+e,l,s-e),E(l-e,s-e,0),v(l-e,s,t+e,s),E(t+e,s-e,Math.PI/2),v(t,s-e,t,n+e),E(t+e,n+e,Math.PI),v(t+e,n,h,n),{point:R=>{let A=me(R,c),T=y.find(C=>A<=C.end)??y.at(-1);return T.point(1-(T.end-A)/T.length)},phaseDistance:R=>{let A=me(R,1)*4,T=Math.floor(A),C=[k,f,0,f+k,k];return _(T===2?c:C[T],C[T+1],A-T)},perimeter:c,center:{x:h,y:m}}}function we(t,n,p){return Array.from({length:49},(b,w)=>{let l=w/48,s=n+(l-.5)*p,[h,m]=t.point(s),[e,u]=t.point(s-1),[a,r]=t.point(s+1),c=Math.hypot(a-e,r-u)||1;return{x:h,y:m,nx:(r-u)/c,ny:(e-a)/c,taper:Math.sin(Math.PI*l)}})}function ne(t,n,{width:p,exponent:b,offset:w=0,color:l,opacity:s=1,blur:h=0}){let m=new Path2D,e=(u,a)=>{let r=w+a*p/2*u.taper**b;return[u.x+u.nx*r,u.y+u.ny*r]};m.moveTo(...e(n[0],1));for(let u of n)m.lineTo(...e(u,1));for(let u=n.length-1;u>=0;u--)m.lineTo(...e(n[u],-1));m.closePath(),t.save(),t.globalAlpha=s,t.fillStyle=ee(l),h&&"filter"in t?t.filter=`blur(${h}px)`:h&&(t.shadowBlur=h*2,t.shadowColor=t.fillStyle),t.fill(m),t.restore()}function Fe(t,n,p,b,w){let l=p.getContext("2d");p.width=Math.round((oe+2*J)*b),p.height=Math.round((le+2*J)*b);let s,h=t.ownerDocument.createElement("canvas");t.style.setProperty("--pixel-switch-scale",xe);let m=Le(h,{width:oe,height:le,scale:xe,dpr:b,gallery:t.hasAttribute("data-preview")}),e=!!m,u;if(m){h.className="pixel-glass",h.setAttribute("aria-hidden","true"),t.prepend(h),p.hidden=!0,t.dataset.glassRenderer="",m.resize(t.clientWidth||720,t.clientHeight||540);let r=new w.ResizeObserver(([c])=>{let{width:f,height:k}=c.contentRect;!e||!f||!k||(m.resize(f,k),u&&a(...u))});r.observe(t),w.on(h,"webglcontextlost",()=>{e=!1,r.disconnect(),delete t.dataset.glassRenderer,h.hidden=!0,p.hidden=!1,u&&a(...u),u=void 0}),w.addCleanup(()=>m.destroy())}function a(r,c,f,k,y,S){if(c!==s){for(let{name:V,night:F,day:W}of De){let j=Pe[V];t.style.setProperty(`--${V}`,ee(re(F,W,c),j?_(...j,c):1))}s=c}if(Object.assign(n.style,{left:`${r.x}px`,top:`${r.y}px`,width:`${r.width}px`,height:`${r.height}px`}),e){u=[r,c,f,k,y,S],m.draw(r,c,f,k,y,S);return}if(!l)return;l.setTransform(b,0,0,b,b*J,b*J),l.clearRect(-J,-J,oe+2*J,le+2*J);let v=8,E=Me({x:r.x-v,y:r.y-v,width:r.width+2*v,height:r.height+2*v},fe+v),L=Me(r,fe),D=_(.31,.33,c)*(1-.12*Math.sin(de*me(f,.5))),R=we(E,E.phaseDistance(f),E.perimeter*D),A=we(L,L.phaseDistance(f),L.perimeter*D*1.25),T=re(Oe,_e,c),C=re(T,[255,255,255],.72),O=re(T,C,.48),z=c<.55;l.globalCompositeOperation=z?"lighter":"source-over",ne(l,R,{width:64,exponent:.5,offset:16,color:T,blur:25,opacity:_(.86,.54,c)}),ne(l,R,{width:18,exponent:.6,offset:4,color:T,blur:8,opacity:.74}),ne(l,R,{width:9,exponent:.75,color:O,blur:2,opacity:.94}),ne(l,R,{width:3.5,exponent:.6,color:C,blur:.35}),l.globalCompositeOperation="source-over";let H=new Path2D;H.roundRect(r.x,r.y,r.width,r.height,fe),l.save(),l.clip(H);let g=A[24],U=ie*_(.57,.7,c)*(1+k*.3);l.save(),l.translate(g.x,g.y),l.rotate(Math.atan2(g.nx,-g.ny)),l.scale(ie*.84,U*.62);let q=l.createRadialGradient(0,0,0,0,0,1);q.addColorStop(0,ee(C,_(.91,.84,c))),q.addColorStop(.23,ee(T,_(.9,.52,c))),q.addColorStop(.56,ee(T,_(.46,.23,c))),q.addColorStop(1,ee(T,0)),l.fillStyle=q,l.fillRect(-1,-1,2,2),l.restore(),ne(l,A,{width:22,exponent:.5,color:z?C:O,blur:8,opacity:.76-k*.35}),ne(l,A,{width:8,exponent:.6,color:C,blur:2,opacity:.92}),y.draw(l,L.center,c,S),l.restore()}return a}function ke(t,n,p){let b=Math.max(-t,t-1,0),w=Math.min(.16,b*1.12),l=1-p*.055,s=ie*Y((1+n-w)*l,.82,1.19),h=ie*Y((1-n*.45+w*.42)*l,.85,1.08),m=ae+ie/2+Y(t)*Ee;return{x:t>1?oe-ae-s:t<0?ae:Y(m-s/2,ae,oe-ae-s),y:(le-h)/2,width:s,height:h}}var he=.5,Ge=224,Xe=15.5,Be=420,Ue=24,pe=t=>t?he:0,$e=t=>t*t*(3-2*t),Ye=t=>1-(1-t)**3;function Ke(t,n,p,b=!1){let w=ge(t,{width:720,height:540,css:p,markup:'<div class="pixel-scene"><button class="pixel-switch" type="button" role="switch" aria-label="Day mode"><span class="pixel-knob" aria-hidden="true"></span><canvas class="pixel-effects" aria-hidden="true"></canvas></button></div>'},n),{root:l,on:s,requestAnimationFrame:h,cancelAnimationFrame:m,reduced:e}=w,u=l.querySelector(".pixel-scene"),a=l.querySelector(".pixel-switch"),r=t.ownerDocument,c=r.defaultView;b&&(u.dataset.preview="");let f=Math.min(b?1:1.5,c.devicePixelRatio||1),k=Fe(u,l.querySelector(".pixel-knob"),l.querySelector("canvas"),f,w),y=He(),S={sound:!0,...n},v=!!S.checked,E=Number(v),L=E,D=pe(v),R=0,A=0,T=0,C=0,O=0,z,H,g,U,q=0,V=0,F,W=!1,j=!1;function te(d=ke(E,A,C),M=0,P=0){k(d,Y(L),D,P,y,M)}function se(){q&&m(q),q=0,V=0}function Q(){se(),E=L=Number(v),D=pe(v),R=A=T=C=O=0,z=H=void 0,y.assign(E,!0),te()}function Z(){!q&&!r.hidden&&!e()&&(q=h(o))}function o(d){q=0;let M=V?Y((d-V)/1e3,.001,.033):1/60;V=d;let P=M/4,$=0;if(g?.active){let B=1/(1+Math.exp(-(E-.5)/.07));L=_(L,B,1-Math.exp(-M*14)),D=_(D,g.base+Y(E)*he,1-Math.exp(-M*18)),R*=Math.exp(-M*16),$=.5}else{if(z){let B=Y((d-z.start)/z.duration);L=_(z.from,Number(v),$e(B)),B===1&&(z=void 0)}if(H){let B=Y((d-H.start)/H.duration);D=_(H.from,H.to,Ye(B)),$=Math.min(1,B*8)*(1-B)**2.2,B===1&&(H=void 0)}for(let B=0;B<4;B++)R+=((Number(v)-E)*Ge-R*Xe)*P,E+=R*P;Math.abs(E-Number(v))<1e-4&&Math.abs(R)<.001&&(E=Number(v),R=0)}let K=Math.min(.18,Math.abs(R)*.024);for(let B=0;B<4;B++)T+=((K-A)*Be-T*Ue)*P,A+=T*P;!K&&Math.abs(A)<1e-4&&Math.abs(T)<.001&&(A=T=0);let G=+!!g;C=_(C,G,1-Math.exp(-M*(g?30:21))),Math.abs(C-G)<.001&&(C=G),O=Math.max(g&&!g.active?.3:0,O-M*7);let X=ke(E,A,C),ue={x:X.x+X.width/2,y:X.y+X.height/2},Te=U&&d-U.at<160?U:void 0,{scatter:Se,moving:Re}=y.advance(Y(L),O,Te,ue,M);te(X,Se,$),Re||O||E!==Number(v)||A||C!==G||z||H||g?.active?Z():V=0}function i(){if(!(!S.sound||!c.AudioContext))try{F??(F=new c.AudioContext),F.state==="suspended"&&F.resume().catch(()=>{});let d=F.createOscillator(),M=F.createGain(),P=F.currentTime;d.type="triangle",d.frequency.setValueAtTime(v?1500:900,P),d.frequency.exponentialRampToValueAtTime(v?2300:480,P+.06),M.gain.setValueAtTime(1e-4,P),M.gain.exponentialRampToValueAtTime(.1,P+.005),M.gain.exponentialRampToValueAtTime(1e-4,P+.09),d.connect(M).connect(F.destination),d.onended=()=>{d.disconnect(),M.disconnect()},d.start(P),d.stop(P+.1)}catch{}}function x(d,M,P=!1){let $=d!==v;if(v=d,a.setAttribute("aria-checked",String(v)),e()||r.hidden)Q();else{let K=c.performance.now(),G=M==="click",X=pe(v),ue=G?Math.ceil(D+.1-X)+X:Math.round(D-X)+X;z={from:L,start:K,duration:G?v?100:70:140},H={from:D,to:ue,start:K+(G?10:0),duration:G?900:700},G&&(C=Math.max(C,.65),O=.8,y.burst(1.1)),Z()}$&&M!=="update"&&M!=="cancel"&&(P&&i(),S.onCheckedChange?.(v))}function I(d){let M=a.getBoundingClientRect(),P=M.width/oe;return{x:(d.clientX-M.left)/P,y:(d.clientY-M.top)/P}}s(a,"pointerdown",d=>{if(!d.isPrimary||d.button!==0||g)return;let M=I(d);g={id:d.pointerId,startX:M.x,startPosition:E,x:M.x,at:c.performance.now(),velocity:0,active:!1,base:0},W=!1,a.setPointerCapture(d.pointerId),e()||(O=.3,y.burst(.35),Z())}),s(a,"pointermove",d=>{if(g&&d.pointerId!==g.id)return;let M=I(d);if(U=d.pointerType==="touch"&&!g?void 0:{...M,at:c.performance.now()},g){let P=M.x-g.startX;if(!g.active&&Math.abs(P)>3&&(g.active=!0,g.base=Math.round(D-E*he),a.dataset.dragging="",z=H=void 0),g.active){let $=g.startPosition+P/Ee,K=$<0?-((-$)**.6)*.05:$>1?1+($-1)**.6*.05:$,G=c.performance.now(),X=Math.max(1,G-g.at);g.velocity=_(g.velocity,(M.x-g.x)/X,.5),R=_(R,(K-E)*1e3/X,.5),g.x=M.x,g.at=G,E=K,O=Math.max(O,Y(Math.abs(g.velocity)*1.6)*.9),e()&&(L=+(K>=.5),D=g.base+Y(K)*he,y.assign(L,!0),te())}}Z()}),s(a,"pointerleave",()=>{U=void 0,Z()});function N(d){if(!g||d.pointerId!==g.id)return;let M=d.type==="pointerup",{active:P,velocity:$,at:K}=g;if(g=void 0,(d.pointerType==="touch"||!M)&&(U=void 0),delete a.dataset.dragging,!P)return;W=!0;let G=c.performance.now()-K<=120&&Math.abs($)>.6,X=M?G?$>0:E>=.5:v;x(X,M?"drag":"cancel",d.isTrusted)}return s(a,"pointerup",N),s(a,"pointercancel",N),s(a,"lostpointercapture",N),s(a,"click",d=>{d.detail&&W||x(!v,"click",d.isTrusted)}),s(r,"visibilitychange",()=>{r.hidden&&(g=U=void 0,delete a.dataset.dragging,Q())}),s(c.matchMedia("(prefers-reduced-motion: reduce)"),"change",()=>{e()&&Q()}),w.addCleanup(()=>{F&&F.close().catch(()=>{})}),a.setAttribute("aria-checked",String(v)),Q(),{...w.controller,update(d){j||(S={...S,...d},w.controller.update(d),typeof d.checked=="boolean"&&d.checked!==v?(g&&a.hasPointerCapture(g.id)&&(W=!0,a.releasePointerCapture(g.id)),g=U=void 0,delete a.dataset.dragging,x(d.checked,"update")):e()&&!g&&Q())},destroy(){j||(j=!0,se(),w.controller.destroy())}}}var Ve=`.pixel-scene {
  position: relative;
  display: grid;
  min-height: var(--motion-height, 540px);
  place-items: center;
  isolation: isolate;
  overflow: hidden;
  background: radial-gradient(ellipse 140% 155% at 92% -8%, var(--halo), var(--background) 84%);
}

.pixel-scene[data-preview] { background: #f4f4f4; }

.pixel-switch {
  position: relative;
  width: 520px;
  height: 272px;
  padding: 0;
  border: 0;
  border-radius: 86px;
  background: linear-gradient(180deg, var(--track-top), var(--track-bottom));
  box-shadow: inset 0 12px 24px var(--track-inset), inset 0 -2px 4px var(--track-light),
    0 1.5px 0 var(--track-edge), 0 26px 46px -20px var(--track-shadow);
  transform: scale(var(--pixel-switch-scale, .83));
  outline-offset: 8px;
  cursor: grab;
  touch-action: pan-y;
  user-select: none;
  -webkit-tap-highlight-color: transparent;
}

.pixel-switch[data-dragging] { cursor: grabbing; }
.pixel-switch:focus-visible { outline: 2px solid var(--focus); }
.pixel-switch > * { pointer-events: none; }

.pixel-knob {
  position: absolute;
  display: block;
  border-radius: 69px;
  background: linear-gradient(180deg, var(--knob-top), var(--knob-bottom));
  box-shadow: inset 0 0 0 1px var(--knob-rim), inset 0 0 5px #ffffff2e,
    0 16px 22px -9px var(--knob-shadow), 0 4px 9px var(--knob-shadow);
}

.pixel-effects {
  position: absolute;
  display: block;
  width: 800px;
  height: 552px;
  left: -140px;
  top: -140px;
}

.pixel-glass {
  position: absolute;
  inset: 0;
  display: block;
  width: 100%;
  height: 100%;
  pointer-events: none;
}

.pixel-scene[data-glass-renderer] .pixel-switch {
  background: transparent;
  box-shadow: none;
}

.pixel-scene[data-glass-renderer] .pixel-knob { visibility: hidden; }
`;function je(t,n={}){return Ke(t,n,Ve)}export{je as mount};
