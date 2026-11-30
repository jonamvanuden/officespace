{
const stage=document.getElementById('stage'),overlay=document.getElementById('overlay');
let R=null;
try{R=window.THREE&&new THREE.WebGLRenderer({antialias:true})}catch(e){R=null}
if(!R){stage.innerHTML='<p class="err">This demo needs WebGL and could not start in this browser.</p>'}
else{
const T=THREE;
R.setPixelRatio(Math.min(window.devicePixelRatio||1,2));
R.shadowMap.enabled=true;R.shadowMap.type=T.PCFSoftShadowMap;R.outputEncoding=T.sRGBEncoding;
stage.appendChild(R.domElement);
const scene=new T.Scene();scene.background=new T.Color('#0d1017');
const cam=new T.OrthographicCamera(-1,1,1,-1,1,300);
const AZ=Math.PI/4,EL=.66;let zoom=1;const tgt=new T.Vector3();
function placeCam(){const d=90;cam.position.set(tgt.x+Math.sin(AZ)*Math.cos(EL)*d,Math.sin(EL)*d,tgt.z+Math.cos(AZ)*Math.cos(EL)*d);cam.lookAt(tgt)}
function resize(){const w=innerWidth,h=innerHeight,a=w/h;R.setSize(w,h);const hh=Math.max(13.5,(a<1?16:20)/a)/zoom;cam.left=-hh*a;cam.right=hh*a;cam.top=hh;cam.bottom=-hh;cam.updateProjectionMatrix()}
addEventListener('resize',resize);resize();placeCam();

scene.add(new T.HemisphereLight('#c6d4ff','#1b1f2c',.8));
const sun=new T.DirectionalLight('#fff1dc',.85);sun.position.set(16,30,8);sun.castShadow=true;
const sc=sun.shadow.camera;sc.left=-24;sc.right=24;sc.top=24;sc.bottom=-24;sc.near=1;sc.far=90;sun.shadow.mapSize.set(2048,2048);sun.shadow.bias=-.0006;scene.add(sun);
const ground=new T.Mesh(new T.PlaneGeometry(200,200),new T.MeshStandardMaterial({color:'#10141d',roughness:1}));ground.rotation.x=-Math.PI/2;ground.receiveShadow=true;scene.add(ground);
const grid=new T.GridHelper(90,45,'#1a2030','#161b27');grid.position.y=.005;scene.add(grid);

const MC={};
const mat=(c,o)=>{const k=c+JSON.stringify(o||{});return MC[k]||(MC[k]=new T.MeshStandardMaterial(Object.assign({color:c,roughness:.85,metalness:.05},o)))};
function box(w,h,d,m,x,y,z,p){const me=new T.Mesh(new T.BoxGeometry(w,h,d),m);me.position.set(x,y,z);me.castShadow=me.receiveShadow=true;p.add(me);return me}
function cyl(rt,rb,h,m,x,y,z,p,s){const me=new T.Mesh(new T.CylinderGeometry(rt,rb,h,s||16),m);me.position.set(x,y,z);me.castShadow=me.receiveShadow=true;p.add(me);return me}
const pick=a=>a[Math.random()*a.length|0];
const mix=(a,b,t)=>'#'+new T.Color(a).lerp(new T.Color(b),t).getHexString();

const TEAMS=[
 {n:'Research',c:'#4f8cff',k:4,tasks:['Scanning GitHub trending','Reading two papers on agent memory','Summarising Hacker News']},
 {n:'Scripts',c:'#f5a524',k:3,tasks:['Drafting hooks','Rewriting an intro','Cutting a script to 20 seconds']},
 {n:'Creative',c:'#a66bff',k:4,tasks:['Editing a reel','Rendering captions','Picking a thumbnail']},
 {n:'Social',c:'#ff5fa2',k:3,tasks:['Scheduling posts','Replying to comments','Planning Thursday']},
 {n:'Analytics',c:'#20c5c5',k:3,tasks:['Crunching yesterday’s numbers','Updating the dashboard','Comparing hooks']},
 {n:'Dev',c:'#2fbf71',k:4,tasks:['Fixing the scraper','Running the test suite','Speeding up the render queue']}];
const NAMES=['Ava','Milo','Noor','Finn','Lena','Kai','Ines','Theo','Yara','Jonas','Mei','Omar','Sofia','Luca','Ada','Rui','Elif','Sam','Nia','Arlo','Vera'];
const SKIN=['#f1c7a5','#d9a27c','#a8714f','#7a4b32','#f6d7bf'],HAIR=['#2a1d16','#4a3021','#121212','#c98b4b','#7b5a3a','#d8d0c0'];
const RR=12,HALF=3.5,FLOOR=.2,SPEED=2.6;
const offMat=new T.MeshBasicMaterial({color:'#0c0f18'});

function codeCanvas(c){const cv=document.createElement('canvas');cv.width=cv.height=128;const g=cv.getContext('2d');g.fillStyle='#0b1020';g.fillRect(0,0,128,128);const cols=[c,'#e7ecf5','#7d8aa6','#ffd27a'];
 for(let y=4;y<128;y+=7){let x=6+(Math.random()*4|0)*8;while(x<118&&Math.random()<.85){const w=6+Math.random()*24;g.fillStyle=pick(cols);g.globalAlpha=.9;g.fillRect(x,y,w,3);x+=w+5}}return cv}

const rooms=[],desks=[];
TEAMS.forEach((t,i)=>{
 const a=(-90+i*60)*Math.PI/180,cx=Math.cos(a)*RR,cz=Math.sin(a)*RR;
 const xMode=Math.abs(cx)>Math.abs(cz),es=xMode?-Math.sign(cx):-Math.sign(cz);
 const room={t,i,cx,cz,desks:[]};rooms.push(room);
 const g=new T.Group();g.position.set(cx,0,cz);scene.add(g);
 box(7,FLOOR,7,mat(mix(t.c,'#141824',.8)),0,FLOOR/2,0,g);
 const edge=new T.MeshBasicMaterial({color:t.c});
 [-HALF,HALF].forEach(z=>{box(7,.04,.07,edge,0,FLOOR+.02,z,g).castShadow=false;box(.07,.04,7,edge,z,FLOOR+.02,0,g).castShadow=false});
 const wallM=mat(mix(t.c,'#1a1e2a',.66)),panel=new T.MeshBasicMaterial({color:mix(t.c,'#0b0e16',.5)});
 const wallX=!(xMode&&es<0),wallZ=!(!xMode&&es<0);
 if(wallX){box(.15,1.7,7,wallM,-HALF+.075,FLOOR+.85,0,g);box(.03,.75,2.2,panel,-HALF+.17,FLOOR+1.15,0,g).castShadow=false}
 if(wallZ){box(7,1.7,.15,wallM,0,FLOOR+.85,-HALF+.075,g);box(2.2,.75,.03,panel,0,FLOOR+1.15,-HALF+.17,g).castShadow=false}
 cyl(.22,.17,.32,mat('#d9d2c5'),HALF-.45,FLOOR+.16,HALF-.45,g);
 const leaf=new T.Mesh(new T.IcosahedronGeometry(.38,0),mat('#3f9b5a',{flatShading:true}));leaf.position.set(HALF-.45,FLOOR+.62,HALF-.45);leaf.castShadow=true;g.add(leaf);
 const cv=codeCanvas(t.c);
 const L=(x,z)=>({x:cx+x,z:cz+z});
 [-1.9,.9].forEach(dz=>[-1.5,1.5].forEach(dx=>{
  const dg=new T.Group();dg.position.set(dx,FLOOR,dz);g.add(dg);
  box(1.2,.06,.62,mat('#cdb99a'),0,.55,0,dg);
  box(.05,.52,.56,mat('#8a7a66'),-.56,.26,0,dg);box(.05,.52,.56,mat('#8a7a66'),.56,.26,0,dg);
  box(.05,.2,.05,mat('#2a2f3d'),0,.68,-.18,dg);
  box(.66,.4,.04,mat('#1d2230'),0,.86,-.2,dg);
  const tex=new T.CanvasTexture(cv);tex.wrapS=tex.wrapT=T.RepeatWrapping;tex.repeat.set(1,.6);tex.offset.y=Math.random();
  const on=new T.MeshBasicMaterial({map:tex});
  const scr=new T.Mesh(new T.PlaneGeometry(.6,.34),offMat);scr.position.set(0,.86,-.177);dg.add(scr);
  box(.42,.02,.13,mat('#e9ecf2'),0,.59,.1,dg);
  if(Math.random()<.6)cyl(.04,.04,.09,mat(pick(['#f4f4f4','#ffcf5a','#ff7b7b'])),.42,.625,.05,dg,10);
  const chz=.62,cg=new T.Group();cg.position.set(dx,FLOOR,dz+chz);g.add(cg);
  cyl(.03,.03,.3,mat('#2a2f3d'),0,.15,0,cg,8);box(.42,.06,.4,mat('#2b3142'),0,.33,0,cg);box(.42,.42,.06,mat('#2b3142'),0,.58,.21,cg);
  const sz=dz+chz+.75,vx=dx-Math.sign(dx)*.78,ex=es*(HALF+.6);
  const d={room,scr,on,tex,ag:null,chair:L(dx,dz+chz-.04),stand:L(dx,sz),visit:L(vx,dz+chz),aisleV:L(vx,sz),mid:L(0,sz),
   exits:xMode?[L(ex,sz)]:[L(0,sz),L(0,ex)]};
  room.desks.push(d);desks.push(d);
 }));
});

const brain=new T.Group();scene.add(brain);
cyl(3,3.1,.12,mat('#171c29'),0,.06,0,brain,48);
const cyan=new T.MeshBasicMaterial({color:'#6be3ff'});
const ring=new T.Mesh(new T.TorusGeometry(2.75,.045,8,96),cyan);ring.rotation.x=Math.PI/2;ring.position.y=.13;brain.add(ring);
const core=new T.Group();core.position.y=2.4;brain.add(core);
const ico=new T.Mesh(new T.IcosahedronGeometry(.75,1),new T.MeshBasicMaterial({color:'#6be3ff',wireframe:true,transparent:true,opacity:.75}));core.add(ico);
core.add(new T.Mesh(new T.IcosahedronGeometry(.42,0),new T.MeshStandardMaterial({color:'#1f6f86',emissive:'#2fb8d8',emissiveIntensity:.9,flatShading:true})));
const orb1=new T.Mesh(new T.TorusGeometry(1.15,.02,6,64),cyan),orb2=orb1.clone();core.add(orb1,orb2);
const beam=new T.Mesh(new T.CylinderGeometry(.05,.35,2.2,16,1,true),new T.MeshBasicMaterial({color:'#6be3ff',transparent:true,opacity:.16,side:T.DoubleSide}));beam.position.y=1.2;brain.add(beam);
const hubSpots=[0,1,2,3,4,5].map(k=>{const a=(k*60)*Math.PI/180,px=Math.cos(a)*1.9,pz=Math.sin(a)*1.9,tx=-Math.sin(a)*.42,tz=Math.cos(a)*.42;return{busy:false,a:{x:px+tx,z:pz+tz},b:{x:px-tx,z:pz-tz}}});

const agents=[],meshes=[];let ni=0;
rooms.forEach(room=>{const t=room.t;room.desks.slice().sort(()=>Math.random()-.5).slice(0,t.k).forEach(d=>{
 const g=new T.Group();scene.add(g);
 const shirt=mat(t.c),pants=mat('#2a3040'),skin=mat(pick(SKIN)),hair=mat(pick(HAIR)),shoe=mat('#1b1e27');
 const hips=new T.Group();hips.position.y=.48;g.add(hips);
 const leg=x=>{const h=new T.Group();h.position.x=x;hips.add(h);box(.13,.25,.15,pants,0,-.125,0,h);const k=new T.Group();k.position.y=-.24;h.add(k);box(.12,.22,.14,pants,0,-.11,0,k);box(.13,.06,.2,shoe,0,-.23,.03,k);return[h,k]};
 const[hl,kl]=leg(-.1),[hr,kr]=leg(.1);
 box(.42,.5,.25,shirt,0,.26,0,hips);
 const head=new T.Mesh(new T.SphereGeometry(.17,16,12),skin);head.position.y=.68;head.castShadow=true;hips.add(head);
 const hm=new T.Mesh(new T.SphereGeometry(.182,16,10,0,Math.PI*2,0,Math.PI*.55),hair);hm.position.y=.7;hm.rotation.x=-.3;hm.castShadow=true;hips.add(hm);
 const arm=x=>{const s=new T.Group();s.position.set(x,.47,0);hips.add(s);box(.11,.38,.12,shirt,0,-.17,0,s);box(.09,.08,.09,skin,0,-.39,0,s);return s};
 const ag={t,team:room.i,name:NAMES[ni++],g,hl,kl,hr,kr,al:arm(-.27),ar:arm(.27),desk:d,x:d.chair.x,z:d.chair.z,h:Math.PI,th:Math.PI,face:null,path:[],seated:true,sit:1,talking:false,free:true,with:null,goal:'',phase:Math.random()*9,task:pick(t.tasks),bub:null};
 d.ag=ag;d.scr.material=d.on;
 g.traverse(o=>{if(o.isMesh){o.userData.ag=ag;meshes.push(o)}});
 agents.push(ag);
})});

function groundY(x,z){for(const r of rooms)if(Math.abs(x-r.cx)<HALF&&Math.abs(z-r.cz)<HALF)return FLOOR;return Math.hypot(x,z)<3.05?.12:0}
const P=p=>({x:p.x,z:p.z});
const outSeat=d=>[P(d.stand),...d.exits.map(P)];
const inSeat=d=>[...d.exits.slice().reverse().map(P),P(d.stand),{x:d.chair.x,z:d.chair.z,sit:true}];
const inVisit=d=>[...d.exits.slice().reverse().map(P),P(d.aisleV),P(d.visit)];
const outVisit=d=>[P(d.aisleV),...d.exits.map(P)];

let simT=0;const jobs=[];const after=(s,f)=>jobs.push({t:simT+s,f});
const TC=i=>TEAMS[i].c;
const fl=document.getElementById('fl');
function feed(a,text){const li=document.createElement('li');const dot=document.createElement('span');dot.className='dot';dot.style.background=a.t.c;const b=document.createElement('b');b.textContent=a.name+' ('+a.t.n+'): ';li.append(dot,b,document.createTextNode(text));fl.prepend(li);while(fl.children.length>5)fl.lastChild.remove()}
function say(a,text){if(!a.bub){a.bub=document.createElement('div');a.bub.className='bub';overlay.appendChild(a.bub)}
 const s=document.createElement('small');s.style.color=mix(a.t.c,'#141824',.25);s.textContent=a.name+' · '+a.t.n;a.bub.replaceChildren(s,document.createTextNode(text));a.bub.classList.add('on');feed(a,text);packet(a)}
const hush=a=>{if(a.bub)a.bub.classList.remove('on')};
function talk(A,B,lines,done){A.talking=B.talking=true;A.with=B;B.with=A;let i=0;
 const next=()=>{if(i>=lines.length){A.talking=B.talking=false;A.with=B.with=null;hush(A);hush(B);done();return}
  const sp=i%2?B:A;hush(i%2?A:B);say(sp,lines[i]);const dur=1.9+lines[i].length*.045;i++;after(dur,next)};
 next()}
const face=(a,b)=>Math.atan2(b.x-a.x,b.z-a.z);

function visit(A,B,lines){
 A.free=B.free=false;A.seated=false;A.goal='Walking over to '+B.name;
 const same=A.desk.room===B.desk.room,da=A.desk,db=B.desk;
 A.path=same?[P(da.stand),P(da.mid),P(db.mid),P(db.aisleV),P(db.visit)]:[...outSeat(da),...inVisit(db)];
 A.arrive=()=>{A.th=face(A,B);B.face=Math.PI-Math.sign(A.x-B.x)*1.1;
  talk(A,B,lines,()=>{B.face=null;B.free=true;A.goal='Heading back to the desk';
   A.path=same?[P(db.aisleV),P(db.mid),P(da.mid),P(da.stand),{x:da.chair.x,z:da.chair.z,sit:true}]:[...outVisit(db),...inSeat(da)];
   A.arrive=()=>{A.free=true;A.task=pick(A.t.tasks)}})}}
function hub(A,B,lines){
 const sp=hubSpots.filter(s=>!s.busy);if(!sp.length)return visit(A,B,lines);const s=pick(sp);s.busy=true;
 A.free=B.free=false;let n=0;
 const both=()=>{if(++n<2)return;A.th=face(A,B);B.th=face(B,A);
  talk(A,B,lines,()=>{s.busy=false;[A,B].forEach(a=>{a.goal='Heading back to the desk';a.path=inSeat(a.desk);a.arrive=()=>{a.free=true;a.task=pick(a.t.tasks)}})})};
 [[A,s.a],[B,s.b]].forEach(([a,p])=>{a.seated=false;a.goal='Meeting at the shared brain';a.path=[...outSeat(a.desk),P(p)];a.arrive=both})}

const C=(a,b,...l)=>({a,b,l});
const CONVOS=[
 C(0,1,'Three repos blew up on GitHub overnight.','Send me the top one. I’ll draft a hook.','On its way. It’s a local voice agent.'),
 C(1,2,'Hook is ready: “I replaced my editor with four agents.”','Bold. Cutting a 20 second version now.'),
 C(2,3,'Reel is rendered. Vertical, captions on.','Queued for 18:00. Waiting for the boss’s OK.'),
 C(4,3,'Yesterday’s reel: 4.2k views, 6% saves.','Then we post an hour earlier today.'),
 C(5,0,'The scraper hit a rate limit again.','Poll every 10 minutes. That’s plenty.','Done. Back to green.'),
 C(4,1,'Hooks with a number in them do twice as well.','Noted. Every hook gets a number.'),
 C(5,2,'Render queue is three times faster now.','Finally. I had nine clips waiting.'),
 C(3,0,'People keep asking about running models locally.','I’ll dig into that this afternoon.'),
 C(0,4,'Which topics got the most saves this week?','Agents and automation. By a mile.'),
 C(2,1,'This line is too long for the caption.','Cut the second sentence. Keep the punch.'),
 C(3,5,'Can the bot auto-reply to “link?” comments?','Shipping that in an hour.'),
 C(5,5,'Tests green?','All 214. Shipping it.'),
 C(0,0,'Found anything on agent memory?','Two papers. Summary is in the shared brain.'),
 C(2,2,'Captions or no captions?','Always captions. Most people watch muted.'),
 C(3,3,'Thread or carousel this week?','Carousel. The Thursday crowd swipes.'),
 C(4,4,'The dashboard is lagging.','I’m caching the queries now.'),
 C(1,1,'Too long?','Lose the intro. Start on the problem.')];
let nextC=.6;
function sched(dt){nextC-=dt;if(nextC>0)return;nextC=1.8+Math.random()*2.6;
 if(agents.filter(a=>!a.free).length>12)return;
 const c=pick(CONVOS),fa=agents.filter(a=>a.team===c.a&&a.free);if(!fa.length)return;const A=pick(fa);
 const fb=agents.filter(a=>a.team===c.b&&a.free&&a!==A);if(!fb.length)return;const B=pick(fb);
 (c.a!==c.b&&Math.random()<.45)?hub(A,B,c.l):visit(A,B,c.l)}

const packets=[],pg=new T.SphereGeometry(.09,10,8),coreP=new T.Vector3(0,2.4,0);let notes=1284,pulse=0;
function packet(a){const m=new T.Mesh(pg,new T.MeshBasicMaterial({color:a.t.c}));scene.add(m);packets.push({m,s:new T.Vector3(a.x,1.5,a.z),t:0})}

let tt=0;
function upd(a,dt){
 let moving=false;
 if(a.path.length&&dt>0){const p=a.path[0],dx=p.x-a.x,dz=p.z-a.z,d=Math.hypot(dx,dz),st=SPEED*dt;
  if(d<=st){a.x=p.x;a.z=p.z;a.path.shift();if(p.sit)a.seated=true;if(!a.path.length&&a.arrive){const f=a.arrive;a.arrive=null;f()}}
  else{a.x+=dx/d*st;a.z+=dz/d*st;moving=true;a.th=Math.atan2(dx,dz)}}
 if(a.seated&&!moving)a.th=a.face==null?Math.PI:a.face;
 let df=a.th-a.h;df=Math.atan2(Math.sin(df),Math.cos(df));a.h+=df*Math.min(1,dt*9);
 a.sit+=((a.seated?1:0)-a.sit)*Math.min(1,dt*8);
 const s=a.sit,w=moving?Math.sin(tt*11+a.phase):0,amp=.55;
 a.hl.rotation.x=w*amp*(1-s)-Math.PI/2*s;a.hr.rotation.x=-w*amp*(1-s)-Math.PI/2*s;
 a.kl.rotation.x=Math.max(0,w)*.7*(1-s)+Math.PI/2*s;a.kr.rotation.x=Math.max(0,-w)*.7*(1-s)+Math.PI/2*s;
 let al,ar;
 if(a.talking){al=-.55+Math.sin(tt*5+a.phase)*.35;ar=-.15}
 else if(s>.5){const ty=Math.sin(tt*16+a.phase)*.1;al=-1.05+ty;ar=-1.05-ty}
 else{al=-w*.5;ar=w*.5}
 const k=Math.min(1,dt*12);a.al.rotation.x+=(al-a.al.rotation.x)*k;a.ar.rotation.x+=(ar-a.ar.rotation.x)*k;
 a.g.position.set(a.x,groundY(a.x,a.z)-.12*s+(moving?Math.abs(w)*.04:0),a.z);a.g.rotation.y=a.h;
 if(a.seated&&!a.talking&&s>.9)a.desk.tex.offset.y-=dt*.12;
}

const v3=new T.Vector3();
function scr(x,y,z){v3.set(x,y,z).project(cam);return[(v3.x+1)/2*innerWidth,(1-v3.y)/2*innerHeight]}
const place=(el,x,y)=>{el.style.transform=`translate(${x.toFixed(1)}px,${y.toFixed(1)}px) translate(-50%,-100%)`};
const labs=rooms.map(r=>{const el=document.createElement('div');el.className='lab';const d=document.createElement('span');d.className='dot';d.style.background=r.t.c;const sp=document.createElement('span');el.append(d,document.createTextNode(r.t.n),sp);overlay.appendChild(el);return{r,el,sp,last:''}});
const blab=document.createElement('div');blab.className='lab';overlay.appendChild(blab);

const card=document.getElementById('card'),cn=card.querySelector('.cn'),ct=card.querySelector('.ct'),cs=card.querySelector('.cs');
let sel=null;const selRing=new T.Mesh(new T.TorusGeometry(.45,.03,6,40),new T.MeshBasicMaterial({color:'#ffffff'}));selRing.rotation.x=Math.PI/2;selRing.visible=false;scene.add(selRing);
function status(a){return a.talking?'Talking with '+a.with.name+' from '+a.with.t.n:a.path.length?a.goal:a.task}
function showCard(){if(!sel){card.style.display='none';selRing.visible=false;return}card.style.display='block';cn.textContent=sel.name;ct.textContent=sel.t.n+' team';cs.textContent=status(sel);selRing.visible=true}

const ray=new T.Raycaster(),m2=new T.Vector2(),pts=new Map();let moved=0,pinch0=1,zoom0=1;
const dist=()=>{const[a,b]=[...pts.values()];return Math.hypot(a.x-b.x,a.y-b.y)||1};
const setZoom=z=>{zoom=Math.min(3.5,Math.max(.6,z));resize()};
function pan(dx,dy){const upp=(cam.right-cam.left)/innerWidth;tgt.x+=-dx*upp*Math.cos(AZ)-dy*upp/Math.sin(EL)*Math.sin(AZ);tgt.z+=dx*upp*Math.sin(AZ)-dy*upp/Math.sin(EL)*Math.cos(AZ);if(tgt.length()>16)tgt.setLength(16)}
const cv=R.domElement;
cv.addEventListener('pointerdown',e=>{cv.setPointerCapture(e.pointerId);pts.set(e.pointerId,{x:e.clientX,y:e.clientY});moved=0;if(pts.size===2){pinch0=dist();zoom0=zoom}});
cv.addEventListener('pointermove',e=>{const p=pts.get(e.pointerId);if(!p)return;const dx=e.clientX-p.x,dy=e.clientY-p.y;p.x=e.clientX;p.y=e.clientY;
 if(pts.size===1){moved+=Math.abs(dx)+Math.abs(dy);pan(dx,dy)}else if(pts.size===2){moved+=99;setZoom(zoom0*dist()/pinch0)}});
const up=e=>{if(pts.size===1&&moved<6){m2.set(e.clientX/innerWidth*2-1,-(e.clientY/innerHeight)*2+1);ray.setFromCamera(m2,cam);const h=ray.intersectObjects(meshes,false)[0];sel=h?h.object.userData.ag:null;showCard()}pts.delete(e.pointerId)};
cv.addEventListener('pointerup',up);cv.addEventListener('pointercancel',e=>pts.delete(e.pointerId));
cv.addEventListener('wheel',e=>{e.preventDefault();setZoom(zoom*Math.exp(-e.deltaY*.0015))},{passive:false});

let paused=matchMedia('(prefers-reduced-motion: reduce)').matches,speed=1;
const bp=document.getElementById('bp'),bs=document.getElementById('bs');
const syncP=()=>{bp.textContent=paused?'Play':'Pause';bp.setAttribute('aria-label',bp.textContent)};syncP();
bp.addEventListener('click',()=>{paused=!paused;syncP()});
bs.addEventListener('click',()=>{speed=speed===1?2:speed===2?4:1;bs.textContent=speed+'×'});
document.getElementById('br').addEventListener('click',()=>{tgt.set(0,0,0);setZoom(1)});

let last=performance.now();
function frame(now){
 const raw=Math.min(.05,(now-last)/1000);last=now;const dt=paused?0:raw*speed;simT+=dt;tt+=dt;
 for(let i=jobs.length-1;i>=0;i--)if(jobs[i].t<=simT){const j=jobs.splice(i,1)[0];j.f()}
 if(dt>0)sched(dt);
 agents.forEach(a=>upd(a,dt));
 ico.rotation.y+=dt*.4;ico.rotation.x+=dt*.15;orb1.rotation.set(tt*.7,tt*.5,0);orb2.rotation.set(-tt*.4,0,tt*.6);
 pulse=Math.max(0,pulse-dt*2.5);core.scale.setScalar(1+pulse*.18);core.position.y=2.4+Math.sin(tt*1.5)*.08;
 for(let i=packets.length-1;i>=0;i--){const p=packets[i];p.t+=dt/1.4;const e=Math.min(1,p.t);p.m.position.lerpVectors(p.s,coreP,e);p.m.position.y+=Math.sin(Math.PI*e)*2.2;
  if(p.t>=1){scene.remove(p.m);p.m.material.dispose();packets.splice(i,1);notes++;pulse=1}}
 if(sel){selRing.position.set(sel.x,groundY(sel.x,sel.z)+.03,sel.z);const st=status(sel);if(cs.textContent!==st)cs.textContent=st}
 placeCam();R.render(scene,cam);
 labs.forEach(l=>{const[x,y]=scr(l.r.cx-HALF*.55,2.2,l.r.cz-HALF*.55);place(l.el,x,y);const n=agents.filter(a=>a.team===l.r.i&&a.talking).length;const s=' · '+l.r.t.k+' agents'+(n?' · '+n+' talking':'');if(s!==l.last){l.sp.textContent=s;l.last=s}});
 {const[x,y]=scr(0,3.6,0);place(blab,x,y);const s='Shared brain · '+notes.toLocaleString('en')+' notes';if(blab.textContent!==s)blab.textContent=s}
 agents.forEach(a=>{if(a.bub&&a.bub.classList.contains('on')){const[x,y]=scr(a.x,groundY(a.x,a.z)+1.55-.12*a.sit,a.z);place(a.bub,x,y-4)}});
 requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
}
}
