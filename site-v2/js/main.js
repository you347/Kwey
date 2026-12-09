/* ══════════ Kwey v2 · 信息流引擎 ══════════ */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const clamp = (v, a, b) => (v < a ? a : v > b ? b : v);
const lerp = (a, b, t) => a + (b - a) * t;
const rnd = (a, b) => a + Math.random() * (b - a);
const easeOut = t => 1 - Math.pow(1 - t, 3);
const easeInOut = t => t < .5 ? 4*t*t*t : 1 - Math.pow(-2*t+2,3)/2;

const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
const mobile = matchMedia('(max-width: 700px)').matches;
let vw = innerWidth, vh = innerHeight;

/* ══════════ 信息碎片 sprite ══════════ */
const TEXTS = [
  'Q4 预算.xlsx','回复: 项目进度','会议纪要 10:30','image_042.png','12 条未读',
  '方案_v3.docx','https://...','待办 · 周五','录音 03:24','2026 Q4',
  '设计稿 final.pdf','新的评论','共享: 季度目标','notes / idea','附件 2.4MB',
];

function rr(g,x,y,w,h,r){
  g.beginPath();g.moveTo(x+r,y);g.lineTo(x+w-r,y);g.quadraticCurveTo(x+w,y,x+w,y+r);
  g.lineTo(x+w,y+h-r);g.quadraticCurveTo(x+w,y+h,x+w-r,y+h);g.lineTo(x+r,y+h);
  g.quadraticCurveTo(x,y+h,x,y+h-r);g.lineTo(x,y+r);g.quadraticCurveTo(x,y,x+r,y);g.closePath();
}

function makeSprites(){
  const out=[];
  for(let v=0;v<16;v++){
    const type=v%4, text=TEXTS[v%TEXTS.length];
    const w=type===0?148:type===1?128:type===2?112:64;
    const h=type===0?82:type===1?54:type===2?76:64;
    const pad=18, c=document.createElement('canvas');
    c.width=w+pad*2;c.height=h+pad*2;
    const g=c.getContext('2d');g.translate(pad,pad);
    g.shadowColor='rgba(0,0,0,.7)';g.shadowBlur=16;g.shadowOffsetY=8;

    if(type===0){ // 文件
      g.fillStyle='rgba(18,24,35,.94)';rr(g,0,0,w,h,7);g.fill();
      g.shadowColor='transparent';g.strokeStyle='rgba(124,156,255,.28)';g.lineWidth=1;rr(g,.5,.5,w-1,h-1,7);g.stroke();
      g.fillStyle='rgba(124,156,255,.65)';g.fillRect(13,14,22,3);
      g.fillStyle='rgba(233,238,247,.72)';g.font='11px "Microsoft YaHei",sans-serif';g.fillText(text,13,40);
      g.fillStyle='rgba(147,160,180,.4)';g.fillRect(13,56,w*.42,2);g.fillRect(13,64,w*.62,2);
    } else if(type===1){ // 聊天
      g.fillStyle='rgba(169,184,214,.10)';rr(g,0,0,w,h,10);g.fill();
      g.shadowColor='transparent';g.strokeStyle='rgba(169,184,214,.30)';g.lineWidth=1;rr(g,.5,.5,w-1,h-1,10);g.stroke();
      g.fillStyle='rgba(169,184,214,.8)';g.beginPath();g.arc(15,17,4,0,7);g.fill();
      g.fillStyle='rgba(233,238,247,.65)';g.font='10px "Microsoft YaHei",sans-serif';g.fillText(text,26,21);
      g.fillStyle='rgba(147,160,180,.35)';g.fillRect(13,34,w*.55,2);g.fillRect(13,42,w*.34,2);
    } else if(type===2){ // 图片
      const grad=g.createLinearGradient(0,0,w,h);grad.addColorStop(0,'rgba(124,156,255,.12)');grad.addColorStop(1,'rgba(169,184,214,.05)');
      g.fillStyle=grad;rr(g,0,0,w,h,7);g.fill();
      g.shadowColor='transparent';g.strokeStyle='rgba(255,255,255,.14)';g.lineWidth=1;rr(g,.5,.5,w-1,h-1,7);g.stroke();
      g.strokeStyle='rgba(124,156,255,.45)';g.lineWidth=1.2;g.beginPath();g.moveTo(12,h-18);g.lineTo(w*.34,h*.52);g.lineTo(w*.52,h*.7);g.lineTo(w-12,h-18);g.stroke();
      g.fillStyle='rgba(233,238,247,.45)';g.font='9px sans-serif';g.fillText(text,12,16);
    } else { // 数字
      g.fillStyle='rgba(124,156,255,.07)';g.beginPath();g.arc(w/2,h/2,w/2,0,7);g.fill();
      g.shadowColor='transparent';g.strokeStyle='rgba(124,156,255,.35)';g.lineWidth=1;g.beginPath();g.arc(w/2,h/2,w/2-.5,0,7);g.stroke();
      g.fillStyle='rgba(124,156,255,.9)';g.font='500 15px sans-serif';g.textAlign='center';g.textBaseline='middle';g.fillText(text.replace(' 条未读',''),w/2,h/2);
    }
    out.push({canvas:c,w:w+pad*2,h:h+pad*2,type});
  }
  return out;
}
const SPR=makeSprites();

/* ══════════ 粒子 ══════════ */
const cv=$('#field'), ctx=cv.getContext('2d');
let DPR=1;
const N=mobile?100:190;
const P=[];
const mouse={x:-9999,y:-9999,tx:-9999,ty:-9999};
const S={collapse:0,collapseT:0,grid:0,gridT:0,fade:0,fadeT:0};
let started=false, loaded=false;

function fit(){
  DPR=Math.min(devicePixelRatio||1,mobile?1.5:2);
  vw=innerWidth;vh=innerHeight;
  cv.width=Math.round(vw*DPR);cv.height=Math.round(vh*DPR);
  ctx.setTransform(DPR,0,0,DPR,0,0);
}

function seed(){
  P.length=0;
  const cx=vw/2,cy=vh/2;
  for(let i=0;i<N;i++){
    const sx=rnd(-.08,1.08)*vw,sy=rnd(-.08,1.08)*vh;
    const ang=rnd(0,Math.PI*2),rad=rnd(.15,1)*Math.max(vw,vh)*.58;
    P.push({
      sx,sy,x:cx+rnd(-40,40),y:cy+rnd(-40,40),
      vx:rnd(-3,3),vy:rnd(-3,3),
      a:rnd(-28,28),va:0,
      s:rnd(.34,1.18),sp:rnd(.8,1.25),
      v:i%16,ang,rad,ph:rnd(0,6.28),
      depth:rnd(.3,1),
      gx:0,gy:0,
    });
  }
  P.sort((a,b)=>a.s-b.s);
}

function cacheLayout(){
  S.collapseT=0;S.gridT=0;S.fadeT=0;
}
function measure(){
  const y=scrollY;
  const co=$('#collapse'), rv=$('#reveal'), ft=$('#features');
  const cTop=co.offsetTop, cTotal=co.offsetHeight-vh;
  S.collapseT=clamp((y-cTop)/cTotal,0,1);
  const rTop=rv.offsetTop;
  S.gridT=clamp((y+vh*.5-rTop)/(vh*.9),0,1);
  S.fadeT=clamp((y-ft.offsetTop+vh*.4)/(vh*.8),0,1);
}

function draw(t){
  ctx.clearRect(0,0,vw,vh);
  // 深色渐变底
  const bg=ctx.createRadialGradient(vw*.5,vh*.45,0,vw*.5,vh*.45,Math.max(vw,vh)*.75);
  bg.addColorStop(0,'#141B26');bg.addColorStop(.5,'#0E131B');bg.addColorStop(1,'#090C12');
  ctx.fillStyle=bg;ctx.fillRect(0,0,vw,vh);

  // 细网格
  ctx.save();ctx.globalAlpha=.35;ctx.strokeStyle='rgba(124,156,255,.055)';ctx.lineWidth=1;
  const grid=80;
  for(let x=0;x<vw;x+=grid){ctx.beginPath();ctx.moveTo(x,0);ctx.lineTo(x,vh);ctx.stroke();}
  for(let y=0;y<vh;y+=grid){ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(vw,y);ctx.stroke();}
  ctx.restore();

  if(!started) return;
  const p=easeInOut(S.collapse), g=easeInOut(S.grid), f=easeInOut(S.fade);
  const cx=vw/2,cy=vh/2;
  const fade=1-f;
  if(fade<.01) return;

  // 中心辉光
  if(p>.05){
    const glow=ctx.createRadialGradient(cx,cy,0,cx,cy,340);
    glow.addColorStop(0,`rgba(124,156,255,${(p*.12*(1-g)).toFixed(3)})`);
    glow.addColorStop(.5,`rgba(169,184,214,${(p*.05*(1-g)).toFixed(3)})`);
    glow.addColorStop(1,'rgba(124,156,255,0)');
    ctx.fillStyle=glow;ctx.fillRect(cx-340,cy-340,680,680);
  }

  // 网格目标（内容段背后）
  const cols=mobile?4:8;
  const cellW=vw/(cols+2), cellH=vh/(Math.ceil(N/cols)+2);
  P.forEach((o,i)=>{
    o.gx=(i%cols+1.5)*cellW + rnd(-1,1)*12;
    o.gy=(Math.floor(i/cols)+1.5)*cellH + rnd(-1,1)*12;
  });

  for(let i=0;i<N;i++){
    const o=P[i];
    // SEA
    let tx=o.sx+Math.sin(t*.4+o.ph)*16*(1-p);
    let ty=o.sy+Math.cos(t*.33+o.ph*1.2)*20*(1-p);
    // VORTEX
    const ang=o.ang+p*4.5;
    const rad=o.rad*(1-p)+24;
    const vx=cx+Math.cos(ang)*rad, vy=cy+Math.sin(ang)*rad*.78;
    tx=lerp(tx,vx,p);ty=lerp(ty,vy,p);
    // GRID
    tx=lerp(tx,o.gx,g);ty=lerp(ty,o.gy,g);

    const k=.012*o.sp;
    o.vx+=(tx-o.x)*k;o.vy+=(ty-o.y)*k;

    // 鼠标：SEA 斥力 / VORTEX 轻微吸引
    const mdx=o.x-mouse.x,mdy=o.y-mouse.y,md=Math.hypot(mdx,mdy);
    if(md<180&&md>.01){
      const ff=(1-md/180);
      if(p<.6){const force=ff*ff*6*(1-p);o.vx+=mdx/md*force;o.vy+=mdy/md*force;o.va+=mdx/md*force*.2;}
      else{const force=ff*ff*1.2;o.vx-=mdx/md*force;o.vy-=mdy/md*force;}
    }
    o.vx*=.9;o.vy*=.9;o.x+=o.vx;o.y+=o.vy;

    const ta=lerp(o.a,Math.sin(ang)*14,p);
    o.va+=(ta-o.a)*.06;o.va*=.88;o.a+=o.va;

    const sc=o.s*lerp(1,.68,p)*lerp(1,.46,g);
    const a=lerp(1,.12,g)*fade*(.5+o.depth*.5);
    if(a<.01) continue;

    const spr=SPR[o.v];
    ctx.globalAlpha=a;
    ctx.save();ctx.translate(o.x,o.y);ctx.rotate(o.a*Math.PI/180);ctx.scale(sc,sc);
    ctx.drawImage(spr.canvas,-spr.w/2,-spr.h/2);
    ctx.restore();
  }
  ctx.globalAlpha=1;

  // 中心读数
  if(p>.15&&g<.7){
    const num=String(Math.round(p*190)).padStart(3,'0');
    $('#collapseNum').textContent=num;
  }
}

/* ══════════ 光标 + 磁吸 + 倾斜 ══════════ */
const cur=$('#cursor');
let ccx=vw/2,ccy=vh/2;
function initPointer(){
  if(mobile) return;
  addEventListener('mousemove',e=>{
    mouse.x=e.clientX;mouse.y=e.clientY;
    ccx=e.clientX;ccy=e.clientY;cur.classList.add('on');
  },{passive:true});
  document.addEventListener('mouseleave',()=>cur.classList.remove('on'));
  const hot='a,button,.tilt,.res,.graph';
  document.addEventListener('mouseover',e=>{if(e.target.closest(hot))cur.classList.add('hot')});
  document.addEventListener('mouseout',e=>{if(e.target.closest(hot))cur.classList.remove('hot')});

  $$('[data-magnetic]').forEach(el=>{
    el.addEventListener('mousemove',e=>{
      const r=el.getBoundingClientRect();
      const x=e.clientX-(r.left+r.width/2), y=e.clientY-(r.top+r.height/2);
      el.style.transform=`translate(${x*.16}px,${y*.2}px)`;
    });
    el.addEventListener('mouseleave',()=>{el.style.transform='translate(0,0)'});
  });

  $$('[data-tilt]').forEach(el=>{
    el.addEventListener('mousemove',e=>{
      const r=el.getBoundingClientRect();
      const x=(e.clientX-r.left)/r.width-.5, y=(e.clientY-r.top)/r.height-.5;
      el.style.transition='transform .12s ease-out,border-color .4s,box-shadow .4s';
      el.style.transform=`perspective(1100px) rotateX(${(-y*7).toFixed(2)}deg) rotateY(${(x*9).toFixed(2)}deg) translateZ(0)`;
    });
    el.addEventListener('mouseleave',()=>{
      el.style.transition='transform .6s cubic-bezier(.2,.8,.2,1),border-color .4s,box-shadow .4s';
      el.style.transform='perspective(1100px) rotateX(0deg) rotateY(0deg)';
    });
  });
}
function renderCursor(){
  if(mobile) return;
  cur.style.transform=`translate3d(${ccx.toFixed(1)}px,${ccy.toFixed(1)}px,0) translate(-50%,-50%)`;
}

/* ══════════ 图谱 ══════════ */
function buildGraph(svg,o){
  const {cx,cy,r,n,nodeR,labels,cross}=o;
  const E=svg.querySelector('#edges'),G=svg.querySelector('#nodes');
  if(!E||!G) return;
  const NS='http://www.w3.org/2000/svg',pts=[];
  for(let i=0;i<n;i++){const a=(i/n)*Math.PI*2-Math.PI/2;pts.push([cx+Math.cos(a)*r,cy+Math.sin(a)*r])}
  const line=(x1,y1,x2,y2,delay,op)=>{
    const l=document.createElementNS(NS,'line');l.setAttribute('x1',x1);l.setAttribute('y1',y1);l.setAttribute('x2',x2);l.setAttribute('y2',y2);l.setAttribute('class','edge');if(op)l.setAttribute('opacity',op);
    const len=Math.hypot(x2-x1,y2-y1);l.style.strokeDasharray=len;l.style.strokeDashoffset=len;l.style.transition=`stroke-dashoffset .95s cubic-bezier(.2,.8,.2,1) ${delay}s`;E.appendChild(l);
  };
  const nodeEls=[];
  pts.forEach(([x,y],i)=>{
    line(cx,cy,x,y,.25+i*.045);
    const c=document.createElementNS(NS,'circle');c.setAttribute('cx',x);c.setAttribute('cy',y);c.setAttribute('r',nodeR);c.setAttribute('class','node');
    c.style.transformOrigin=`${x}px ${y}px`;c.style.transform='scale(0)';c.style.transition=`transform .55s cubic-bezier(.2,.8,.2,1) ${.2+i*.045}s`;G.appendChild(c);
    nodeEls.push({el:c,x,y,baseR:nodeR});
    c.addEventListener('click',()=>{
      c.setAttribute('r',nodeR+7);
      c.style.filter='drop-shadow(0 0 26px rgba(124,156,255,.95))';
      setTimeout(()=>{c.setAttribute('r',nodeR);c.style.filter=''},420);
    });
    if(labels&&labels[i]){const t=document.createElementNS(NS,'text');t.setAttribute('x',x);t.setAttribute('y',y+nodeR+15);t.setAttribute('text-anchor','middle');t.textContent=labels[i];t.style.opacity=0;t.style.transition=`opacity .6s ease ${.6+i*.04}s`;G.appendChild(t)}
  });
  (cross||[]).forEach(([a,b],k)=>line(pts[a][0],pts[a][1],pts[b][0],pts[b][1],.6+k*.07,.3));
  const core=document.createElementNS(NS,'circle');core.setAttribute('cx',cx);core.setAttribute('cy',cy);core.setAttribute('r',nodeR+5);core.setAttribute('class','node-core');G.appendChild(core);
  requestAnimationFrame(()=>setTimeout(()=>{
    E.querySelectorAll('.edge').forEach(l=>l.style.strokeDashoffset=0);
    G.querySelectorAll('circle').forEach(c=>c.style.transform='scale(1)');
    G.querySelectorAll('text').forEach(t=>t.style.opacity=1);
  },120));

  // 鼠标吸引节点
  if(!mobile) svg.addEventListener('mousemove',e=>{
    const r=svg.getBoundingClientRect();
    const mx=(e.clientX-r.left)/r.width*600,my=(e.clientY-r.top)/r.height*600;
    nodeEls.forEach(o=>{
      const dx=mx-o.x,dy=my-o.y,d=Math.hypot(dx,dy);
      const force=d<130?(1-d/130)*12:0;
      o.el.setAttribute('transform',`translate(${dx/(d||1)*force},${dy/(d||1)*force})`);
    });
  });
  svg.addEventListener('mouseleave',()=>nodeEls.forEach(o=>o.el.removeAttribute('transform')));
}
function initResultClicks(){
  $$('.res').forEach(el=>{
    el.setAttribute('tabindex','0');
    el.setAttribute('role','button');
    el.addEventListener('click',()=>{
      el.classList.add('opened');
      setTimeout(()=>el.classList.remove('opened'),700);
    });
    el.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();el.click()}});
  });
}

function initGraphs(){
  const big=$('#bigGraph');
  if(big)buildGraph(big,{cx:300,cy:300,r:198,n:12,nodeR:17,
    labels:{0:'09 大语言模型',3:'06 卷积神经网络',6:'04 反向传播',9:'12 前沿全景'},
    cross:[[1,4],[4,8],[2,10],[7,11],[0,5]]});
  const mini=$('#miniGraph');
  if(mini){mini.innerHTML='<svg viewBox="0 0 160 210" style="width:100%;height:100%"><g id="edges"></g><g id="nodes"></g></svg>';buildGraph(mini.querySelector('svg'),{cx:80,cy:104,r:66,n:8,nodeR:7})}
}

/* ══════════ 入场 / 打字 / 观察 ══════════ */
function initReveals(){
  const io=new IntersectionObserver(entries=>{
    entries.forEach(en=>{if(en.isIntersecting){en.target.classList.add('in');startType(en.target)}else if(en.target.classList.contains('feature'))en.target.classList.remove('in')});
  },{threshold:.28});
  $$('.reveal,.feature,.tline').forEach(n=>io.observe(n));
}
let typed=false;
function startType(scope){
  if(scope.id!=='featSearch'||typed)return;typed=true;
  const el=$('#sbText'),text='上次讲山的那篇';let i=0;
  const step=()=>{if(i>text.length)return;el.textContent=text.slice(0,i++);setTimeout(step,95)};
  setTimeout(step,600);
}

function runLoader(){
  const bar=$('#loaderBar'),num=$('#loaderNum'),box=$('#loader'),t0=performance.now(),T=reduced?0:1100;
  (function step(){
    const k=clamp((performance.now()-t0)/T,0,1);
    bar.style.width=(easeOut(k)*100)+'%';num.textContent=String(Math.round(easeOut(k)*100)).padStart(3,'0');
    if(k<1)return requestAnimationFrame(step);
    box.classList.add('done');started=true;loaded=true;seed();document.body.classList.add('loaded');
  })();
}

/* ══════════ 主循环 ══════════ */
function loop(ms){
  const t=ms/1000;
  S.collapse=lerp(S.collapse,S.collapseT,reduced?1:.09);
  S.grid=lerp(S.grid,S.gridT,reduced?1:.08);
  S.fade=lerp(S.fade,S.fadeT,reduced?1:.1);
  mouse.x=lerp(mouse.x,mouse.tx,.12);mouse.y=lerp(mouse.y,mouse.ty,.12);
  draw(t);renderCursor();
  requestAnimationFrame(loop);
}

/* ══════════ 启动 ══════════ */
function init(){
  fit();seed();measure();initPointer();initReveals();initGraphs();initResultClicks();
  addEventListener('scroll',()=>{
    measure();
    $('#nav').classList.toggle('scrolled',scrollY>40);
  },{passive:true});
  addEventListener('resize',()=>{fit();measure();P.forEach(o=>{o.sx=clamp(o.sx,-60,vw+60);o.sy=clamp(o.sy,-60,vh+60)})});
  requestAnimationFrame(loop);
  setTimeout(runLoader,80);
  setTimeout(()=>document.body.classList.add('loaded'),2200);
}
if(document.readyState==='loading')addEventListener('DOMContentLoaded',init);else init();
