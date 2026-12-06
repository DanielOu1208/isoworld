// Orthographic globe, redrawn only when its orientation or viewport changes.
import { feature, geoOrthographic, geoPath } from "./geo.js";
const atlas = document.querySelector(".atlas");
const sphere = atlas.querySelector(".sphere");
const canvas = sphere.querySelector("canvas");
const ctx = canvas.getContext("2d");
const cities = [...document.querySelectorAll(".city")];
const radians = Math.PI / 180;

function vector(lat, lon) {
  const c = Math.cos(lat * radians);
  return [c * Math.cos(lon * radians), Math.sin(lat * radians), c * Math.sin(lon * radians)];
}

async function mount() {
  if (!ctx) return;
  const response = await fetch("/atlas/earth-50m.json");
  if (!response.ok) return;
  const topology = await response.json();
  const geometry = name => feature(topology, topology.objects[name]);
  const land = geometry("land"), lakes = geometry("lakes"), borders = geometry("borders");
  const projection = geoOrthographic().precision(0.35);
  const path = geoPath(projection, ctx);
  const pins = cities.map(city => {
    const link = document.createElement("a");
    link.className = "pin"; link.href = city.href;
    link.textContent = city.querySelector("strong").textContent;
    sphere.querySelector(".pins").append(link);
    return { link, point: vector(+city.dataset.lat, +city.dataset.lon) };
  });
  pins.sort((a,b) => b.point[1] - a.point[1]);
  const graticules = [];
  for (let lat=-60; lat<=60; lat+=30) {
    graticules.push(Array.from({length:181}, (_,i) => vector(lat,i*2-180)));
  }
  for (let lon=-180; lon<180; lon+=30) {
    graticules.push(Array.from({length:91}, (_,i) => vector(i*2-90,lon)));
  }
  let lon=-54, lat=36, pending=false;
  function render() {
    pending=false;
    const size=sphere.clientWidth;
    if (!size) return;
    const device=Math.min(devicePixelRatio,2), r=size*.435, m=size/2;
    const pixels=Math.round(size*device);
    if (canvas.width!==pixels || canvas.height!==pixels) canvas.width=canvas.height=pixels;
    ctx.setTransform(pixels/size,0,0,pixels/size,0,0);
    ctx.clearRect(0,0,size,size);
    const sl=Math.sin(lon*radians), cl=Math.cos(lon*radians), sp=Math.sin(lat*radians), cp=Math.cos(lat*radians);
    function project([x,y,z]) {
      const depth=x*cl+z*sl;
      return [m+r*(z*cl-x*sl),m-r*(y*cp-depth*sp),depth*cp+y*sp];
    }
    const sea=ctx.createRadialGradient(m-r*.42,m-r*.46,r*.03,m,m,r);
    sea.addColorStop(0,"#344d5b"); sea.addColorStop(.76,"#203441"); sea.addColorStop(1,"#162734");
    ctx.fillStyle=sea; ctx.strokeStyle="#526572"; ctx.lineWidth=1;
    ctx.beginPath();ctx.arc(m,m,r,0,2*Math.PI);ctx.fill();ctx.stroke();
    projection.translate([m,m]).scale(r).rotate([-lon,-lat]);
    const terrain = ctx.createLinearGradient(m-r*.6,m-r,m+r*.75,m+r);
    terrain.addColorStop(0,"#cbdbc2");
    terrain.addColorStop(.5,"#94b4a1");
    terrain.addColorStop(1,"#557d78");
    ctx.beginPath();
    path(land);
    ctx.fillStyle=terrain;
    ctx.fill();
    ctx.strokeStyle="rgba(214,233,211,.55)";
    ctx.lineWidth=.65;
    ctx.stroke();
    ctx.beginPath();
    path(borders);
    ctx.strokeStyle="rgba(38,70,63,.46)";
    ctx.lineWidth=.62;
    ctx.stroke();
    ctx.beginPath();
    path(lakes);
    ctx.fillStyle=sea;
    ctx.fill();
    ctx.strokeStyle="rgba(162,187,191,.25)";
    ctx.lineWidth=.58;
    for (const line of graticules) {
      ctx.beginPath(); let visible=false;
      for (const point of line) {
        const [x,y,z]=project(point);
        if(z>0){ if(visible)ctx.lineTo(x,y);else ctx.moveTo(x,y); }
        visible=z>0;
      }
      ctx.stroke();
    }
    const limb=ctx.createRadialGradient(m,m,r*.72,m,m,r);
    limb.addColorStop(0,"rgba(10,27,38,0)");
    limb.addColorStop(1,"rgba(10,27,38,.31)");
    ctx.fillStyle=limb;
    ctx.beginPath();ctx.arc(m,m,r,0,2*Math.PI);ctx.fill();
    const placed=[];
    for(const {link,point} of pins){
      const [x,y,z]=project(point);
      link.hidden=z<.025;
      if(link.hidden)continue;
      const w=link.offsetWidth/2,h=link.offsetHeight/2;
      const lx=Math.min(size-w-2,Math.max(w+2,x));
      let ly=Math.max(h+2,y-h-10);
      while(placed.some(box => Math.abs(box.x-lx)<box.w+w+3 && Math.abs(box.y-ly)<box.h+h+3)) ly+=2*h+5;
      placed.push({x:lx,y:ly,w,h});
      link.style.left=lx+"px";link.style.top=ly+"px";
      ctx.strokeStyle="#ffb547";ctx.lineWidth=1;
      ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(lx,ly);ctx.stroke();
      ctx.fillStyle="#ffb547";ctx.beginPath();ctx.arc(x,y,3,0,2*Math.PI);ctx.fill();
    }
  }
  function draw() { if(!pending){pending=true;requestAnimationFrame(render);} }
  function face(city) {lon=+city.dataset.lon;lat=+city.dataset.lat;draw();}
  cities.forEach(c => {
    c.addEventListener("focus",()=>face(c));
    c.addEventListener("pointerenter",e=>{if(e.pointerType==="mouse")face(c);});
  });
  let drag;
  sphere.addEventListener("pointerdown",e=>{
    if(e.target.closest("a") || !e.isPrimary || e.button!==0)return;
    drag={x:e.clientX,y:e.clientY,lon,lat};sphere.setPointerCapture(e.pointerId);
  });
  sphere.addEventListener("pointermove",e=>{
    if(!drag || !e.isPrimary)return;
    const scale=150/sphere.clientWidth;
    lon=drag.lon-(e.clientX-drag.x)*scale;
    lat=Math.max(-85,Math.min(85,drag.lat+(e.clientY-drag.y)*scale));draw();
  });
  sphere.addEventListener("lostpointercapture",()=>{drag=null;});
  const [west,east,reset]=atlas.querySelectorAll("button");
  west.onclick=()=>{lon-=30;draw();};east.onclick=()=>{lon+=30;draw();};
  reset.onclick=()=>{lon=-54;lat=36;draw();};
  atlas.hidden=false;render();new ResizeObserver(draw).observe(sphere);
}
mount().catch(()=>{atlas.hidden=true;});
