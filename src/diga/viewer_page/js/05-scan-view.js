function apply(){stage.style.transform=`translate(${S.tx}px,${S.ty}px) scale(${S.zoom})`;view.classList.toggle("near",S.zoom>=1.9);   /* near enough to read the print itself: no enlarged cut-out is needed beside it */
  stage.style.setProperty("--z",S.zoom);requestAnimationFrame(crossPreview);requestAnimationFrame(focusDraw);
  hud();clearTimeout(apply.t);apply.t=setTimeout(setImage,150)}
function fitPage(){if(!S.pv)return;const vw=view.clientWidth,vh=view.clientHeight,asp=S.pv.height_pt/S.pv.width_pt;
  S.fitW=Math.max(200,Math.min(vw-16,(vh-16)/asp*1));const bw=S.fitW;S.zoom=1;S.tx=(vw-bw)/2;S.ty=8;stage.style.width=S.fitW+"px";stage.style.height=S.fitW*asp+"px";apply();setImage()}
function zoomAt(f,cx,cy){const z=Math.max(.25,Math.min(12,S.zoom*f));f=z/S.zoom;S.tx=cx-(cx-S.tx)*f;S.ty=cy-(cy-S.ty)*f;S.zoom=z;apply()}
/* glide the view: zoom on a log scale and the point of interest along a straight line, eased; instant when motion is reduced */
let FLY=null;
function flyTo(z,cx,cy,fx=.5,fy=.5,ms=420){const vw=view.clientWidth,vh=view.clientHeight;if(FLY)cancelAnimationFrame(FLY.raf);
  if(matchMedia("(prefers-reduced-motion: reduce)").matches)ms=0;
  const z0=S.zoom,cx0=(vw*fx-S.tx)/z0,cy0=(vh*fy-S.ty)/z0,t0=performance.now(),ease=t=>t<.5?4*t*t*t:1-Math.pow(-2*t+2,3)/2;
  const step=now=>{const t=ms?Math.min(1,(now-t0)/ms):1,e=ease(t),zz=z0*Math.pow(z/z0,e),x=cx0+(cx-cx0)*e,y=cy0+(cy-cy0)*e;
    S.zoom=zz;S.tx=vw*fx-x*zz;S.ty=vh*fy-y*zz;apply();if(t<1)FLY={raf:requestAnimationFrame(step)};else{FLY=null;crossPreview()}};
  FLY={raf:requestAnimationFrame(step)}}
/* close on a figure: its digits about 44px tall, a little right of centre and above the middle (the card goes left and below) */
function focusFigure(b){if(!S.pv||!b)return;const W=S.fitW,H=S.fitW*S.pv.height_pt/S.pv.width_pt,h=(b[3]-b[1])/1000*H;
  const z=Math.max(.25,Math.min(8,44/Math.max(h,1)));flyTo(z,(b[0]+b[2])/2000*W,(b[1]+b[3])/2000*H,.55,.32)}   /* above the docked card */
function showBox(b,pad=.08){ /* pan and zoom to a permille box */
  if(!S.pv||!b)return;const W=S.fitW,H=S.fitW*S.pv.height_pt/S.pv.width_pt;
  const x=b[0]/1000*W,y=b[1]/1000*H,w=(b[2]-b[0])/1000*W,h=(b[3]-b[1])/1000*H;
  const vw=view.clientWidth,vh=view.clientHeight;const z=Math.max(.25,Math.min(8,Math.min(vw/(w*(1+pad*2)),vh/(h*(1+pad*2)))));
  flyTo(z,x+w/2,y+h/2)}   /* glides there (flyTo); instant when motion is reduced */
$("#zi").onclick=()=>zoomAt(1.3,view.clientWidth/2,view.clientHeight/2);
$("#zo").onclick=()=>zoomAt(1/1.3,view.clientWidth/2,view.clientHeight/2);
$("#fit").onclick=fitPage;
view.addEventListener("wheel",e=>{e.preventDefault();const r=view.getBoundingClientRect();zoomAt(Math.exp(-e.deltaY*0.0015),e.clientX-r.left,e.clientY-r.top)},{passive:false});
function rectOf(d){const st=d.style;return[parseFloat(st.left)*10,parseFloat(st.top)*10,(parseFloat(st.left)+parseFloat(st.width))*10,(parseFloat(st.top)+parseFloat(st.height))*10].map(v=>Math.round(v*10)/10)}
function toPermille(e){const r=stage.getBoundingClientRect();return[(e.clientX-r.left)/r.width*1000,(e.clientY-r.top)/r.height*1000]}
/* a pan (or a crop / comment drag) lives exactly as long as the button is held: it ends on pointerup or pointercancel
   anywhere (the pointer is captured, and window listens too), when capture is lost, and on any move with no button down.
   Before, a pointercancel (the browser starting a native drag) left it running, so the page followed the mouse after release. */
let drag=null;
function endDrag(e,commit){if(!drag)return;view.classList.remove("drag");const d=drag;drag=null;$("#rubber").style.display="none";
  try{if(view.hasPointerCapture(d.id))view.releasePointerCapture(d.id)}catch(_){}
  if(!commit)return;
  if(d.crop&&d.moved&&d.box){const b=d.box.map(v=>Math.max(0,Math.min(1000,v)));if(b[2]-b[0]>3&&b[3]-b[1]>3){const bx=b.map(v=>Math.round(v*10)/10);if(d.note)openNote({box:bx});else openCrop(bx,"region")}}
  else if(!d.moved&&d.mod&&!S.cropMode&&!S.noteMode)multiFromScan(d.target,d.start);
  else if(!d.moved&&d.target.closest&&d.target.closest(".ub")&&S.cells&&S.cells.unclaimed){const ub=d.target.closest(".ub"),u=S.cells.unclaimed[+ub.dataset.u];if(u)focusSet(lineFocus(u))}
  else if(!d.moved){focusClear();const cb=d.target.closest&&d.target.closest(".cb");const b=d.target.closest&&d.target.closest(".box");const nb=d.target.closest&&d.target.closest(".nbox");const hb=d.target.closest&&d.target.closest(".hb");
    const md=d.target.closest&&d.target.closest("#maplay [data-dbt]"),mf=d.target.closest&&d.target.closest("#maplay [data-f]");
    if(md)mapDoubt(+md.dataset.dbt,false);else if(mf&&!b&&!cb)mapSelect(mf.dataset.f,false);else if(nb)showNote(nb.dataset.id);else if(cb)selectCell(cb.dataset.cell,{table:false,scan:"smart"});else if(b&&!hb&&(()=>{const c=cellAt(d.start);if(c&&b.dataset.refs&&b.dataset.refs.split(" ").includes(S.ref)){selectCell(cellKey(c),{table:true,scan:"smart"});return true}return false})());else if(hb)selectHead(hb.dataset.hk,{scan:false});
    else if(b&&b.dataset.node&&(b.dataset.opens||b.dataset.row||!(b.dataset.refs||"").split(" ").includes(S.ref)||!treeAt(S.ref)))goNode(b.dataset.node,{from:"scan"});   /* a part of the page: go to it */
    else if(b&&b.dataset.item){const it=(S.pv.items||[]).find(i=>i.id===b.dataset.item);   /* an item: open it, its parts appear */
      if(S.itemSel===b.dataset.item&&it&&it.parts.length){selectEl(it.parts[0].ref,{user:true})}else itemOpen(b.dataset.item)}
    else if(b){const ref=b.dataset.refs?b.dataset.refs.split(" ")[0]:b.dataset.ref,pt=d.start;
      if(ref===S.ref){if(treeToRef(ref)){renderBoxes();renderCells();renderPageTab()}else if(!rowFromScan(pt))rowFromPage(pt)}else selectEl(ref,{pan:false,user:true}).then(async()=>{try{await S.rowsP}catch(e){}renderBoxes();renderCells();rowFromScan(pt)})}
    else if(S.treeOpen.length&&(()=>{const o=treeNode(S.treeOpen[S.treeOpen.length-1]),p=d.start;return!(o&&o.box&&p[0]>=o.box[0]-6&&p[0]<=o.box[2]+6&&p[1]>=o.box[1]-6&&p[1]<=o.box[3]+6)})())treeUp();   /* outside the open part: up one level */
    else if(!rowFromScan(d.start)&&!S.treeOpen.length)rowFromPage(d.start)}}   /* bare page: a line of the open part; at the top level, of any part of the page */
/* on a phone the header's layer buttons are hidden: the scan toolbar's layers button opens the same toggles */
const LAYERS=[["boxes","Boxes"],["cellsBtn","Cells"],["slotsBtn","Empty cells"],["fillBtn","Fill"],["layBtn","Layout"]];
function layersDraw(){const p=$("#layersPop");p.innerHTML=LAYERS.filter(([id])=>{const b=document.getElementById(id);return b&&b.style.display!=="none"}).map(([id,lab])=>{const on=document.getElementById(id).classList.contains("on");
  return`<button data-l="${id}" class="${on?"on":""}" aria-pressed="${on}"><span>${lab}</span><span class="st">${on?"on":"off"}</span></button>`}).join("")}
$("#layersM").onclick=e=>{e.stopPropagation();const p=$("#layersPop"),open=p.hidden;p.hidden=!open;$("#layersM").setAttribute("aria-expanded",open);if(open)layersDraw()};
$("#layersPop").onclick=e=>{e.stopPropagation();const b=e.target.closest("[data-l]");if(!b)return;document.getElementById(b.dataset.l).click();requestAnimationFrame(layersDraw)};
addEventListener("resize",()=>{const p=$("#layersPop");if(p&&!p.hidden&&innerWidth>720){p.hidden=true;$("#layersM").setAttribute("aria-expanded","false")}});
addEventListener("pointerdown",e=>{if(!e.target.closest("#layersPop,#layersM")){const p=$("#layersPop");if(p&&!p.hidden){p.hidden=true;$("#layersM").setAttribute("aria-expanded","false")}}},true);
/* two fingers on a phone or tablet: pinch to zoom about their midpoint, move them to pan (the page never zooms: touch-action none) */
const PT=new Map();let pinch=null;
view.addEventListener("pointerdown",e=>{if(e.pointerType!=="touch")return;PT.set(e.pointerId,{x:e.clientX,y:e.clientY});
  if(PT.size===2){if(drag)endDrag(e,false);const[a,b]=[...PT.values()];pinch={d:Math.hypot(a.x-b.x,a.y-b.y)||1,mx:(a.x+b.x)/2,my:(a.y+b.y)/2}}},true);
view.addEventListener("pointermove",e=>{if(!PT.has(e.pointerId))return;PT.set(e.pointerId,{x:e.clientX,y:e.clientY});
  if(PT.size!==2||!pinch)return;const[a,b]=[...PT.values()],d=Math.hypot(a.x-b.x,a.y-b.y)||1,mx=(a.x+b.x)/2,my=(a.y+b.y)/2,r=view.getBoundingClientRect();
  S.tx+=mx-pinch.mx;S.ty+=my-pinch.my;zoomAt(d/pinch.d,mx-r.left,my-r.top);pinch={d,mx,my};e.preventDefault()},true);
const ptEnd=e=>{if(!PT.delete(e.pointerId))return;if(PT.size<2)pinch=null};
addEventListener("pointerup",ptEnd,true);addEventListener("pointercancel",ptEnd,true);
view.addEventListener("pointerdown",e=>{if(e.target.closest("#cropwin")||e.button!==0||PT.size>1)return;if(drag)endDrag(e,false);
  try{view.setPointerCapture(e.pointerId)}catch(_){}
  drag={id:e.pointerId,x:e.clientX,y:e.clientY,tx:S.tx,ty:S.ty,moved:false,start:toPermille(e),crop:S.cropMode||S.noteMode||e.shiftKey,note:S.noteMode&&!e.shiftKey,target:e.target,mod:e.ctrlKey||e.metaKey||e.shiftKey};if(!drag.crop)view.classList.add("drag")});
view.addEventListener("dragstart",e=>e.preventDefault());
view.addEventListener("lostpointercapture",e=>{if(drag&&e.pointerId===drag.id)endDrag(e,true)});
addEventListener("pointerup",e=>{if(drag&&e.pointerId===drag.id)endDrag(e,true)},true);
addEventListener("pointercancel",e=>{if(drag&&e.pointerId===drag.id)endDrag(e,false)},true);
addEventListener("blur",()=>endDrag(null,false));
view.addEventListener("pointermove",e=>{if(!drag||PT.size>1)return;if(e.buttons===0){endDrag(e,true);return}const dx=e.clientX-drag.x,dy=e.clientY-drag.y;if(Math.abs(dx)+Math.abs(dy)>(e.pointerType==="touch"?14:3))drag.moved=true;   /* a finger never rests still: a tap that slid a little is still a tap */
  if(drag.crop){const a=drag.start,b=toPermille(e);const r=$("#rubber"),W=stage.clientWidth,H=stage.clientHeight;
    const x0=Math.min(a[0],b[0]),x1=Math.max(a[0],b[0]),y0=Math.min(a[1],b[1]),y1=Math.max(a[1],b[1]);
    Object.assign(r.style,{display:"block",left:x0/10+"%",top:y0/10+"%",width:(x1-x0)/10+"%",height:(y1-y0)/10+"%"});drag.box=[x0,y0,x1,y1]}
  else if(drag.moved){S.tx=drag.tx+dx;S.ty=drag.ty+dy;apply()}});
const PAL=["#2563eb","#059669","#d97706","#7c3aed","#db2777","#0891b2","#a16207","#4d7c0f","#4f46e5","#0d9488"];
const GREY="#78716c";
function colorOf(e){if(e.scratch)return GREY;const i=S.pv.elements.filter(x=>!x.scratch).indexOf(e);return PAL[i%PAL.length]}
const kindText=e=>`${e.role==="table"||e.role==="text"?e.role:e.role}${e.kind==="table"||e.rows?` ${e.rows}\u00d7${e.cols}`:""}`;
function boxNote(e){return e.box_kind==="pinned"?"hull of its pinned cells (dig-a pin): where the table is printed. "+e.box_how:e.box_kind==="own"?"own box":e.box_kind==="approx"?`approximate box (rows found in the rough layer), inside the region of ${e.parent}`:e.box_kind==="column"?`no box: read from ${e.parent}`:"no box recorded"}
/* the page's tree (pv.tree): find a node, the chain of ids down to one, go in and out */
const BLAB={paragraph:"Paragraph",heading:"Heading","running-head":"Running head","page-number":"Page number",footnote:"Footnote",table:"Table","list-item":"List item",caption:"Caption",display:"Formula",example:"Example",answer:"Answer",signature:"Signature",other:"Other",aside:"Aside"};
