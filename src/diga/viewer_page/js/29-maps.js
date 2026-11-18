/* ---------------- maps (R38): the polygons a map trial traced, drawn on the scan in its own pixels; read only.
   The scan leaf is the image the pdf page is made of, so a scan pixel is x/W, y/H of the page. ---------------- */
const ST_WORD={sovereign:"possession or independent state",protectorate:"protectorate",sphere:"sphere of influence",lease:"lease",disputed:"disputed or claimed",water:"water",boundary:"boundary ribbon",label:"label only, no extent printed"};
const EV_WORD={line:"a printed line",tint:"a colour step",frame:"the map's frame",fade:"where the wash fades",label:"under lettering"};
const EV_COL={line:"#3b4252",tint:"#7a8394",frame:"#b3b9c2",fade:"#d08a2b",label:"#d9dde3"};
/* R40: the kinds of doubt (mapview.doubt_kind sorts them), what each means for the data, and what to do about it */
const DK={
  merged:{n:"Neighbours of one colour merged",x:"Territories printed in one colour touch. The thin lines between them were not traced, so one outline holds several.",m:"The data has one shape where the map has several: their names and areas are lumped together.",d:"An agent can split it along the printed lines. Comment, or send it to an agent."},
  damage:{n:"Scan damage",x:"The scan is dark, cut or torn here, so the printed edge cannot be seen.",m:"The edge is drawn across the damage: a guess between the parts that can be seen.",d:"Look for a better copy of this map; an agent can retrace the edge from it. Comment, or send it to an agent."},
  label:{n:"Label outside its area",x:"The printed name stands outside the coloured area, or names a place with no colour around it.",m:"Which area the name belongs to is inferred, not printed.",d:"Check on the scan that the name goes with this area. Comment if it does not."},
  colour:{n:"Colour only, no printed line",x:"No border line is printed here. The edge follows where one colour meets another, or runs under lettering.",m:"The edge may be off where the two colours are close, or where a name covers it.",d:"An agent can trace this border more closely. Comment, or send it to an agent."},
  fade:{n:"Colour fades out",x:"The colour wash thins away. The edge marks where the wash ends, not a printed border.",m:"The territory may go on past the drawn edge, so its area may be too small.",d:"Compare with the treaty or another map. Comment if you know where it ends."},
  offsheet:{n:"Runs off the sheet",x:"The territory goes on past the edge of the map.",m:"Only the part on this sheet is drawn, so its area is too small.",d:"Nothing to fix on this map: another sheet may hold the rest. Comment if you know which."},
  treaty:{n:"Treaty disagrees",x:"The treaty describes something the map draws differently, or not at all.",m:"The data follows the map, and the map disagrees with the treaty here.",d:"Read the treaty and say which is right. Comment, or send it to an agent."},
  other:{n:"Something else",x:"Something else the tracer was unsure of.",m:"Read the note above.",d:"Comment, or send it to an agent."}};
const DK_ORDER=["merged","damage","label","colour","fade","offsheet","treaty","other"];
/* doubts are numbered in the order the Doubts list shows them (by kind), on the scan and in the panel alike */
const dN=i=>M.order?M.order.indexOf(i)+1:i+1;
const MAPL={poly:true,edges:true,doubts:true,points:true,grat:false,probes:true,split:false,snap:false,sam:false,ff:false,vlm:false,modern:false};
const M={data:null,on:true,L:{...MAPL},op:.3,ov:"",sel:null,dsel:null,hov:null,modern:null,probe:null,seg:"dbt",draw:"fill",pop:false};
try{Object.assign(M.L,JSON.parse(localStorage.getItem("fv-map-layers")||"{}"));const o=+localStorage.getItem("fv-map-op");if(o>=0&&o<=1&&localStorage.getItem("fv-map-op")!==null)M.op=o;
  const sg=localStorage.getItem("fv-map-seg");if(/^(terr|dbt|lgd|q)$/.test(sg||""))M.seg=sg;const dr=localStorage.getItem("fv-map-draw");if(/^(fill|line|off)$/.test(dr||""))M.draw=dr}catch(e){}
const mSave=()=>{try{localStorage.setItem("fv-map-layers",JSON.stringify(M.L));localStorage.setItem("fv-map-op",String(M.op));localStorage.setItem("fv-map-seg",M.seg);localStorage.setItem("fv-map-draw",M.draw)}catch(e){}};
const stc=k=>`var(--st-${k||"label"})`;
const km2=v=>v==null?"":Math.round(v).toLocaleString("en").replace(/,/g," ");
const fmt1=v=>v==null?"–":(Math.round(v*10)/10).toFixed(1);
function dms(v,pos,neg){const a=Math.abs(v),d=Math.floor(a),m=Math.round((a-d)*60);return`${m===60?d+1:d}°${String(m===60?0:m).padStart(2,"0")}′${v>=0?pos:neg}`}
function mapLL(x,y){const g=M.data&&M.data.georef;if(!g)return null;const u=x/g.scale[0],v=y/g.scale[1];let lo=0,la=0,k=0;
  for(let d=0;d<=g.deg;d++)for(let i=0;i<=d;i++){const t=Math.pow(u,d-i)*Math.pow(v,i);lo+=g.lon[k]*t;la+=g.lat[k]*t;k++}return[lo,la]}
const llText=px=>{const ll=px&&mapLL(px[0],px[1]);return ll?`${dms(ll[1],"N","S")} ${dms(ll[0],"E","W")}`:""};
const pathOf=(pts,close)=>pts.length?"M"+pts.map(p=>p[0]+" "+p[1]).join("L")+(close?"Z":""):"";
function bboxPx(list){let x0=1e9,y0=1e9,x1=-1e9,y1=-1e9;for(const p of list){x0=Math.min(x0,p[0]);y0=Math.min(y0,p[1]);x1=Math.max(x1,p[0]);y1=Math.max(y1,p[1])}return[x0,y0,x1,y1]}
function showPx(b,pad){const [W,H]=M.data.size;const m=Math.max(b[2]-b[0],b[3]-b[1])*.08+12;showBox([Math.max(0,(b[0]-m)/W*1000),Math.max(0,(b[1]-m)/H*1000),Math.min(1000,(b[2]+m)/W*1000),Math.min(1000,(b[3]+m)/H*1000)],pad??.04)}
const mFeat=id=>M.data&&(M.data.features.find(x=>x.id===id)||M.data.points.find(x=>x.id===id));
/* a territory's name for people: as normalised, else as printed; never an internal id */
const fName=f=>f?(f.name_normalised||f.name_printed||"an unnamed territory"):"an unnamed territory";
/* edges: runs of one kind of evidence (ev[k] is the edge from vertex k to k+1) */
function edgeRuns(r,ev){const n=r.length,out=[];if(!n)return out;if(!ev||ev.length!==n)return[{e:"line",pts:[...r,r[0]]}];
  let s=0;for(let k=1;k<n;k++)if(ev[k]!==ev[k-1]){s=k;break}
  let cur={e:ev[s],pts:[r[s]]};for(let j=0;j<n;j++){const k=(s+j)%n,k2=(k+1)%n;if(ev[k]!==cur.e){out.push(cur);cur={e:ev[k],pts:[r[k]]}}cur.pts.push(r[k2])}out.push(cur);return out}
function polyTip(f){const nd=M.data.doubts.filter(d=>d.feature===f.id).length;
  return[`<b>${esc(f.name_printed||"(no name printed)")}</b>`,f.name_normalised&&f.name_normalised!==f.name_printed?esc(f.name_normalised):"",esc(f.status||ST_WORD[f.status_class]||""),
    f.area_km2!=null?`${km2(f.area_km2)} km²`:"",nd?`<b>${nd} doubt${nd>1?"s":""}</b>`:"",`<span class="why">click for its details</span>`].filter(Boolean).join("\n")}
function patDefs(W){const s=Math.max(6,W/210),o=[];
  for(const k of ["sphere","lease","disputed"]){const c=getComputedStyle(document.documentElement).getPropertyValue("--st-"+k).trim();
    const rot=k==="lease"?0:45;const lines=k==="disputed"?`<path d="M0 0V${s}M0 0H${s}" stroke="${c}" stroke-width="${s*.3}"/>`:`<path d="M0 0V${s}" stroke="${c}" stroke-width="${s*.38}"/>`;
    o.push(`<pattern id="mh-${k}" patternUnits="userSpaceOnUse" width="${s}" height="${s}" patternTransform="rotate(${rot})"><rect width="${s}" height="${s}" fill="${c}" fill-opacity=".3"/>${lines}</pattern>`)}
  return`<defs>${o.join("")}</defs>`}
const fillOf=k=>/^(sphere|lease|disputed)$/.test(k)?`url(#mh-${k})`:stc(k);
function mkr(cls,x,y,tip,attrs="",sty=""){const [W,H]=M.data.size;return`<div class="mk ${cls}" style="left:${x/W*100}%;top:${y/H*100}%;${sty}"${tip?` data-tip="${esc(tip)}"`:""} ${attrs}></div>`}
function dTip(d,i){const f=mFeat(d.feature),k=DK[d.kind]||DK.other;
  return`<b>Doubt ${dN(i)}: ${esc(k.n.toLowerCase())}</b>\non ${esc(fName(f))}\n${esc(d.what||"")}\n<span class="why">${d.placed?"at this spot of the edge":"about the whole territory (dashed circle)"}; click for what to do</span>`}
function renderMapLayer(){
  const lay=$("#maplay"),ovi=$("#mapov"),D=M.data;$("#mapBtn").style.display=D?"":"none";$("#mapBtn").classList.toggle("on",M.on);
  renderMapDraw();
  if(!D||!M.on){lay.innerHTML="";ovi.style.display="none";return}
  const [W,H]=D.size,L=M.L,dr=M.draw;lay.style.setProperty("--mop",M.op);lay.classList.toggle("hit",dr!=="off"&&(L.poly||L.edges));lay.classList.toggle("outl",dr==="line");
  if(M.ov){const u=`/mapimg?slug=${encodeURIComponent(S.slug)}&page=${S.page}&name=${encodeURIComponent(M.ov)}`;if(ovi.dataset.u!==u){ovi.src=u;ovi.dataset.u=u}ovi.style.display="block"}else ovi.style.display="none";
  let s=`<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">${patDefs(W)}`;
  if(L.modern&&M.modern&&M.modern.available)for(const k of ["rivers","lakes","coast"])s+=(M.modern.layers[k]||[]).map(l=>`<path class="mx ${k}" d="${pathOf(l)}"/>`).join("");
  if(L.grat&&D.georef)for(const t of D.georef.tracks){const lab=t.kind==="lat"?dms(t.value,"N","S").replace("00′",""):dms(t.value,"E","W").replace("00′","");
    s+=`<path class="mx grat hit" d="${pathOf(t.px)}" data-tip="${esc(`<b>${t.kind==="lat"?"parallel":"meridian"} ${lab}</b>\nfollowed over ${t.n} points on the scan${t.dropped?`, ${t.dropped} dropped`:""}\n<span class="why">value read from: ${esc(t.label||"")}</span>`)}"/>`}
  if(dr!=="off"&&(L.poly||L.edges)){for(const f of D.features){const sc=stc(f.status_class),cls=`mp${M.sel===f.id?" sel":""}${M.hov===f.id?" hov":""}`;
    s+=`<g class="${cls}" data-f="${esc(f.id)}" style="--sc:${sc}" data-tip="${esc(polyTip(f))}">`;
    s+=`<path class="mf" fill="${L.poly?fillOf(f.status_class):"transparent"}" fill-rule="evenodd" d="${f.rings.map(r=>pathOf(r,true)).join("")}"/>`;
    if(L.edges||dr==="line"){const runs=f.rings.flatMap((r,i)=>edgeRuns(r,f.evidence[i]));s+=runs.map(u=>`<path class="mh ${u.e}" d="${pathOf(u.pts)}"/>`).join("")+runs.map(u=>`<path class="me ${u.e}" d="${pathOf(u.pts)}"/>`).join("")}
    s+=`</g>`}}
  if(L.snap&&D.ai.snap)s+=D.ai.snap.polygons.map(p=>`<path class="mx snap" d="${p.rings.map(r=>pathOf(r,true)).join("")}"/>`).join("");
  if(L.split&&D.ai.split)for(const t of D.ai.split)if(t.px&&t.px.length>1)s+=`<path class="mh" d="${pathOf(t.px)}"/><path class="mx split hit${t.gap_share>.2?" gap":""}" d="${pathOf(t.px)}" data-tip="${esc(`<b>split line</b> ${esc(t.a)} | ${esc(t.b)}\ntraced along the printed line (TEED edges), ${t.length_px} px\n${Math.round((t.gap_share||0)*100)}% of it over a gap in the line`)}"/>`;
  if(L.probes)for(const p of D.probes||[])if(p.line_px&&p.line_px.length>1)s+=`<path class="mh" d="${pathOf(p.line_px)}"/><path class="mx probe hit${M.probe===p.name?" hov":""}" data-probe="${esc(p.name)}" d="${pathOf(p.line_px)}" data-tip="${esc(probeTip(p))}"/>`;
  const sd=M.dsel!=null&&D.doubts[M.dsel];if(sd&&sd.segment&&L.doubts)s+=`<path class="mh dsg" d="${pathOf(sd.segment)}"/><path class="mx dsg" d="${pathOf(sd.segment)}"/>`;
  s+=`</svg>`;
  let h="";
  if(L.probes)for(const p of D.probes||[])if(M.probe===p.name||!M.probe)for(const v of p.vertices_px||[])h+=mkr("pv",v[0],v[1]);
  if(L.points)for(const p of D.points)if(p.px)h+=mkr("pt"+(M.sel===p.id?" sel":""),p.px[0],p.px[1],`<b>${esc(p.name_printed)}</b>\n${esc(p.name_normalised||"")}\n${esc(ST_WORD.label)}\n<span class="why">click for its details</span>`,`data-f="${esc(p.id)}"`,`--sc:${stc(p.status_class)}`);
  if(L.split&&D.ai.split_seeds)for(const sd2 of D.ai.split_seeds)for(const q of sd2.px)h+=mkr("seed",q[0],q[1],`seed of the split: <b>${esc(sd2.name)}</b> (a printed label)`);
  if(L.sam&&D.ai.sam)for(const p of D.ai.sam){for(const q of p.pos||[])h+=mkr("sam"+(p.ok===false?" bad":""),q[0],q[1],`<b>SAM prompt</b> ${esc(p.name)}\n${p.ok?"mask kept":"mask rejected"}${p.iou!=null?`, predicted IoU ${p.iou}`:""}`);for(const q of p.neg||[])h+=mkr("sam neg",q[0],q[1],`SAM negative prompt for ${esc(p.name)}`)}
  if(L.ff&&D.ai.french_flat)for(const c of D.ai.french_flat)if(c.px)h+=mkr("ff"+(c.french?"":" no"),c.px[0],c.px[1],`<b>${c.french?"French area":"rejected blob"}</b> (paper flat-field)\n${km2(c.area_km2)} km²${c.words&&c.words.length?"\nwords inside: "+esc(c.words.slice(0,8).join(" ")):""}`);
  if(L.vlm&&D.ai.vlm_labels)for(const v of D.ai.vlm_labels)h+=mkr("vlm",v.px[0],v.px[1],`<b>VLM label</b> ‘${esc(v.text)}’\nwash: ${esc(v.wash||"?")}, legend: ${esc(v.legend||"?")}\n(the VLM modernises and invents some names: not evidence)`);
  /* circles at one spot (doubts about the whole territory share its centre) sit side by side, 22 screen px apart */
  const at={};D.doubts.forEach((d,i)=>{const k=d.px.join();(at[k]=at[k]||[]).push(i)});
  if(L.doubts)D.doubts.forEach((d,i)=>{const g=at[d.px.join()],off=(g.indexOf(i)-(g.length-1)/2)*22;
    h+=mkr("dbt"+(d.placed?"":" loose")+(M.dsel===i?" sel":""),d.px[0],d.px[1],dTip(d,i),`data-dbt="${i}" role="button" aria-label="doubt ${dN(i)}"`,off?`margin-left:${off}px`:"").replace("></div>",`>${dN(i)}</div>`)});
  lay.innerHTML=s+h;
}
/* on the scan: how the agent's polygons are drawn (filled, outlines only, hidden) so the print under them can be judged; and the first-time hint */
const DRAW=[["fill","Filled","Polygons filled by status, edges drawn"],["line","Outlines","Only thin outlines, no fill: the printed line shows through, to judge whether the tracing sits on it"],["off","Hidden","The scan alone, as printed (doubt circles stay)"]];
function renderMapDraw(){const D=M.data,box=$("#mDraw"),hint=$("#mHint");if(!box)return;
  const show=!!(D&&M.on);box.style.display=show?"flex":"none";
  if(show)box.innerHTML=`<span class="lb">Agent's polygons</span>${DRAW.map(([k,l,t])=>`<button data-draw="${k}" class="${M.draw===k?"on":""}" aria-pressed="${M.draw===k}" data-tip="${esc(t)}  <kbd>h</kbd> cycles">${l}</button>`).join("")}`;
  let seen=false;try{seen=localStorage.getItem("fv-map-hint")==="1"}catch(e){}
  hint.style.display=show&&!seen&&D.doubts.length+D.features.length?"flex":"none"}
function mapDraw(k){M.draw=k||DRAW[(DRAW.findIndex(x=>x[0]===M.draw)+1)%3][0];mSave();renderMapLayer();if(M.pop)renderMapPanel(true);status(`Agent's polygons: ${DRAW.find(x=>x[0]===M.draw)[1].toLowerCase()}`)}
$("#mDraw").addEventListener("click",e=>{const b=e.target.closest("[data-draw]");if(b)mapDraw(b.dataset.draw)});
$("#mDraw").addEventListener("pointerdown",e=>e.stopPropagation());
$("#mHint").addEventListener("pointerdown",e=>e.stopPropagation());
$("#mHintX").onclick=()=>{try{localStorage.setItem("fv-map-hint","1")}catch(e){}$("#mHint").style.display="none"};
function probeTip(p){const e=p.expect||"";return`<b>${esc(p.name)}</b>\n“${esc(p.text||"")}”\nexpected: ${esc(e)}\n`+(p.mean_km!=null?`measured: mean ${fmt1(p.mean_km)} km, rms ${fmt1(p.rms_km)} km, max ${fmt1(p.max_abs_km)} km over ${p.vertices} vertices`:p.mean_width_km!=null?`measured: mean width ${fmt1(p.mean_width_km)} km over ${p.length_km} km`:p.km!=null?`${fmt1(p.km)} km off`:"")}
function mapHover(id){if(M.hov===id)return;M.hov=id;
  document.querySelectorAll("#maplay .mp.hov").forEach(g=>g.classList.remove("hov"));document.querySelectorAll("#tabMap .mrow.hov").forEach(r=>r.classList.remove("hov"));
  if(!id)return;const g=[...document.querySelectorAll("#maplay .mp")].find(x=>x.dataset.f===id);if(g){g.classList.add("hov");g.parentNode.appendChild(g)}
  const r=[...document.querySelectorAll("#tabMap .mrow")].find(x=>x.dataset.f===id);if(r)r.classList.add("hov")}
/* one selection shared by the scan and the panel: a territory (M.sel) or a doubt (M.dsel, with its territory in M.sel). Esc clears it. */
function mapReveal(sel){const list=$("#mList");const r=list&&list.querySelector(sel);if(!r)return;
  const lr=list.getBoundingClientRect(),rr=r.getBoundingClientRect();if(rr.top<lr.top+4||rr.bottom>lr.bottom-4)list.scrollTop+=rr.top-lr.top-(list.clientHeight-r.offsetHeight)/2;
  r.classList.remove("flash");void r.offsetWidth;r.classList.add("flash")}
function panFeat(f){if(!f)return;if(f.rings)showPx(bboxPx(f.rings[0]));else if(f.px)showPx([f.px[0]-150,f.px[1]-150,f.px[0]+150,f.px[1]+150])}
function panDoubt(d){const s=d.segment,r=Math.max(...M.data.size)/12;
  if(s)showPx(bboxPx([...s,[s[0][0]-r,s[0][1]-r],[s[1][0]+r,s[1][1]+r]]),.02);
  else if(d.placed)showPx([d.px[0]-r,d.px[1]-r,d.px[0]+r,d.px[1]+r],.02);else panFeat(mFeat(d.feature))}
function mapShow(){if(S.tab!=="map")setTab("map");if(!M.on){M.on=true}}
/* a map selection is the focus too: its territory (or the doubt's place) ringed on the scan, its row in the list */
const pxPermille=b=>{const [W,H]=M.data.size;return[b[0]/W*1000,b[1]/H*1000,b[2]/W*1000,b[3]/H*1000]};
function featBoxPx(f){return f&&(f.rings?bboxPx(f.rings[0]):f.px?[f.px[0]-40,f.px[1]-40,f.px[0]+40,f.px[1]+40]:null)}
function mapFocus(id,b,sel){if(!b)return;focusSet({id:"map:"+id,page:S.page,boxes:[pxPermille(b)],tag:false,els:()=>[document.querySelector(sel)]},{scroll:false})}
function mapSelect(id,pan){if(!mFeat(id))return;M.sel=id;M.dsel=null;M.seg="terr";M.pop=false;mSave();mapShow();renderMapLayer();renderMapPanel(true);mapReveal(`.mrow[data-f="${CSS.escape(id)}"]`);if(pan)panFeat(mFeat(id));
  mapFocus(id,featBoxPx(mFeat(id)),`.mrow[data-f="${CSS.escape(id)}"]`)}
function mapDoubt(i,pan){const d=M.data&&M.data.doubts[i];if(!d)return;M.dsel=i;M.sel=d.feature;M.seg="dbt";M.pop=false;mSave();mapShow();renderMapLayer();renderMapPanel(true);mapReveal(`.dbl[data-dbt="${i}"]`);if(pan)panDoubt(d);
  const r=Math.max(...M.data.size)/40,sg=d.segment;mapFocus("d"+i,sg?bboxPx([[sg[0][0]-r,sg[0][1]-r],[sg[1][0]+r,sg[1][1]+r],...sg]):d.placed&&d.px?[d.px[0]-r,d.px[1]-r,d.px[0]+r,d.px[1]+r]:featBoxPx(mFeat(d.feature)),`.dbl[data-dbt="${i}"]`)}
function mapClear(){if(M.sel==null&&M.dsel==null)return false;M.sel=null;M.dsel=null;focusClear();renderMapLayer();renderMapPanel(true);return true}
function mapProbe(name){const p=(M.data.probes||[]).find(x=>x.name===name);M.probe=M.probe===name?null:name;renderMapLayer();renderMapPanel(true);
  if(p&&M.probe){const pts=[...(p.vertices_px||[]),...(p.line_px||[])];if(pts.length)showPx(bboxPx(pts));else{const f=M.data.features.find(x=>x.id===p.region);if(f)showPx(bboxPx(f.rings[0]))}}}
$("#maplay").addEventListener("mouseover",e=>{const g=e.target.closest&&e.target.closest(".mp[data-f]");mapHover(g?g.dataset.f:null)});
$("#maplay").addEventListener("mouseleave",()=>mapHover(null));
$("#mapBtn").onclick=()=>{M.on=!M.on;renderMapLayer();hud()};
/* the pointer's lon/lat from the georeference model */
let hudLL="";function hud(){$("#hud").textContent=Math.round(S.zoom*100)+"%"+(hudLL&&M.on&&M.data?"  ·  "+hudLL:"")}
view.addEventListener("mousemove",e=>{if(!M.data||!M.data.georef||drag){if(hudLL){hudLL="";hud()}return}const pm=toPermille(e),[W,H]=M.data.size,x=pm[0]/1000*W,y=pm[1]/1000*H;
  if(pm[0]<0||pm[0]>1000||pm[1]<0||pm[1]>1000){hudLL="";hud();return}const ll=mapLL(x,y),fr=M.data.georef.frame;
  const out=fr&&(x<fr[0]||x>fr[2]||y<fr[1]||y>fr[3]);hudLL=`${dms(ll[1],"N","S")} ${dms(ll[0],"E","W")}${out?" (outside the frame: extrapolated)":""}`;hud()});
view.addEventListener("mouseleave",()=>{hudLL="";hud()});
async function loadMap(n){
  M.data=null;M.sel=null;M.dsel=null;M.hov=null;M.probe=null;M.modern=null;M.ov="";M.pop=false;hudLL="";
  const row=S.book&&!window.FOLIO_STATIC&&S.book.pages[n-1];
  if(!row||!row.map){$("#mapTabBtn").style.display="none";if(!S.rwUser&&document.querySelector("main").style.getPropertyValue("--rw")){document.querySelector("main").style.removeProperty("--rw");fitPage()}renderMapLayer();if(S.tab==="map")setTab("el");$("#elist").style.display="";return false}
  let d;try{d=await api("/api/map",{slug:S.slug,page:n})}catch(e){status(e.message,"new");return false}
  if(S.page!==n||!d.map)return false;
  M.data=d;M.order=DK_ORDER.flatMap(k=>d.doubts.map((x,i)=>[x,i]).filter(([x])=>(DK[x.kind]?x.kind:"other")===k).map(([,i])=>i));
  $("#mapTabBtn").style.display="";if(!S.rwUser){document.querySelector("main").style.setProperty("--rw","44%");fitPage()}$("#elist").style.display=S.pv&&S.pv.elements.length?"":"none";
  if(M.L.modern)loadModern();
  if(M.seg==="dbt"&&!d.doubts.length)M.seg="terr";
  renderMapLayer();renderMapPanel();setTab("map");return true}
async function loadModern(){if(!M.data||M.modern)return;const n=S.page;try{const m=await api("/api/map/modern",{slug:S.slug,page:n});if(S.page!==n)return;M.modern=m;
  if(!m.available)status(m.why);renderMapLayer();renderMapPanel(true)}catch(e){status(e.message,"new")}}
function swatch(k,w=22,h=14){return`<svg width="${w}" height="${h}" class="sw2" aria-hidden="true">${patDefs(70).replace(/id="mh-/g,'id="sw-'+k+'-')}<rect width="${w}" height="${h}" rx="2" fill="${/^(sphere|lease|disputed)$/.test(k)?`url(#sw-${k}-${k})`:stc(k)}" fill-opacity="${/^(sphere|lease|disputed)$/.test(k)?1:.55}" stroke="${stc(k)}"/></svg>`}
function edgeKey(k){const da={line:"",tint:"7 4",frame:"1 3.6",label:""}[k];return`<svg width="26" height="8" aria-hidden="true"><path d="M1 4H25" stroke="currentColor" stroke-width="${k==="frame"?1.8:1.5}" stroke-linecap="round" ${da?`stroke-dasharray="${da}"`:""} ${k==="label"?'opacity=".32"':""}/></svg>`}
const dRing=(n,cls="")=>`<span class="dring${cls?" "+cls:""}">${n}</span>`;
const evBar=(f,big)=>{const sh=f.evidence_share||{};return`<span class="evbar${big?" big":""}" data-tip="${esc("what placed the edges: "+Object.entries(sh).sort((a,b)=>b[1]-a[1]).map(([k,v])=>`${Math.round(v*100)}% ${EV_WORD[k]||k}`).join(", "))}">${["line","tint","frame","fade","label"].map(k=>sh[k]?`<i style="width:${sh[k]*100}%;background:${EV_COL[k]}"></i>`:"").join("")}</span>`};
/* ---- the panel: a head (title, segments, Layers), the selection's card, and one short list ---- */
function renderMapPanel(keep){
  const D=M.data,box=$("#tabMap");if(!D){box.innerHTML="";return}
  const ol=$("#mList"),top=ol?ol.scrollTop:0;
  const nP=D.features.length+D.points.length;
  const segs=[["terr","Territories",nP],["dbt","Doubts",D.doubts.length],["lgd","Legend",""],["q","Quality",""]];
  let h=`<div class="mhd"><div class="mttl"><h2 data-tip="${esc(esc(D.title||""))}">${esc(D.title||"Map")}</h2>${D.map_date?`<span class="dt" data-tip="${esc(esc(D.map_date_basis||""))}">${esc(D.map_date)}</span>`:""}</div>
    <div class="mbar2"><div class="seg" role="tablist" aria-label="map panel">${segs.map(([k,l,n])=>`<button role="tab" data-seg="${k}" class="${M.seg===k?"on":""}" aria-selected="${M.seg===k}">${l}${n!==""?`<span class="c${k==="dbt"&&n?" red":""}">${n}</span>`:""}</button>`).join("")}</div>
    <span class="sp"></span><button id="mLayBtn" class="${M.pop?"on":""}" aria-expanded="${M.pop}" data-tip="What is drawn on the scan: layers, the picture under the drawing, the fill">${ic("layers")}Layers</button></div>
    ${M.pop?mapLayersPop():""}</div>`;
  h+=mapCard();
  h+=`<div id="mList" class="mlist">${M.seg==="terr"?mapTerrList():M.seg==="dbt"?mapDoubtList():M.seg==="lgd"?mapLegend():mapQuality()}<div style="height:14px"></div></div>`;
  box.innerHTML=h;if(keep)$("#mList").scrollTop=top;
  if(S.focus)focusRight(false);
}
function mapLayersPop(){const D=M.data,L=M.L,g=D.georef,ai=D.ai||{};
  const tog=(k,label,tipTxt,dis)=>dis?"":`<button data-ml="${k}" class="${L[k]?"on":""}" aria-pressed="${!!L[k]}" data-tip="${esc(tipTxt)}">${label}</button>`;
  const aiT=[tog("split","Split lines","Same-tint neighbours split along the printed line",!ai.split),tog("snap","Snapped outline","Outlines snapped to the strongest printed line (not adopted)",!ai.snap),tog("sam","SAM prompts","Where the segmenter was prompted",!ai.sam),tog("ff","French flat-field","French areas found by the paper flat-field",!ai.french_flat),tog("vlm","Vision-model labels","Labels the vision model listed (not evidence)",!ai.vlm_labels)].join("");
  return`<div class="mpop" id="mPop" role="dialog" aria-label="layers">
    <div class="pr"><span class="lb2">Polygons</span><span class="seg sm">${DRAW.map(([k,l,t])=>`<button data-draw="${k}" class="${M.draw===k?"on":""}" data-tip="${esc(t)}">${l}</button>`).join("")}</span></div>
    <div class="pr"><span class="lb2">Fill</span><span><input type="range" id="mOp" min="0" max="0.8" step="0.02" value="${M.op}" aria-label="fill opacity"${M.draw!=="fill"?" disabled":""}> <span class="dim" id="mOpV">${Math.round(M.op*100)}%</span></span></div>
    <div class="pr"><span class="lb2">On the scan</span><span class="tg2">${tog("poly","Fill","Fill each polygon by its status")}${tog("edges","Edges","Each edge styled by what placed it")}${tog("doubts","Doubt circles","The red circles")}${tog("points","Labels",`Names with no area printed (${D.points.length})`,!D.points.length)}${tog("grat","Graticule","The parallels and meridians followed for the georeference",!g)}${tog("probes","Treaty lines","Treaty lines (dashed blue) and the points measured against them",!(D.probes||[]).some(p=>p.line_px||p.vertices_px))}${tog("modern","Modern coast",D.modern?"Today's coastline, lakes and rivers, warped onto the scan":"Not on this computer",!D.modern)}</span></div>
    ${aiT?`<div class="pr"><span class="lb2">AI trial</span><span class="tg2">${aiT}</span></div>`:""}
    <div class="pr"><span class="lb2">Picture</span><span><select id="mOv" aria-label="picture under the drawing"><option value="">the scan</option>${D.overlays.map(o=>`<option value="${esc(o.file)}"${M.ov===o.file?" selected":""}>${esc(o.title)}</option>`).join("")}</select></span></div></div>`}
/* the card for what is selected */
function mapCard(){const D=M.data;
  if(M.dsel!=null){const i=M.dsel,d=D.doubts[i];if(!d)return"";const f=mFeat(d.feature),k=DK[d.kind]||DK.other,n=D.doubts.length;
    const where=d.placed?`${llText(d.px)||"a spot of the edge"}${d.length_px&&D.km_per_px?`, about ${Math.round(d.length_px*D.km_per_px)} km of edge`:""}`:`the whole territory${llText(d.px)?` (marked near ${llText(d.px)})`:""}`;
    return`<section class="mcard dcard" aria-label="doubt ${dN(i)}"><div class="ch">${dRing(dN(i),d.placed?"":"loose")}<div class="hd"><div class="kn">${esc(k.n)}</div><div class="on">on <span class="lnk" role="link" tabindex="0" data-f="${esc(d.feature)}" data-tip="Open this territory">${esc(fName(f))}</span></div></div>
      <span class="nav"><button class="ic" data-dstep="-1" aria-label="previous doubt" data-tip="Previous doubt"${n<2?" disabled":""}>‹</button><span class="dim">${dN(i)} of ${n}</span><button class="ic" data-dstep="1" aria-label="next doubt" data-tip="Next doubt"${n<2?" disabled":""}>›</button><button class="ic" data-mx aria-label="close" data-tip="Clear the selection  <kbd>Esc</kbd>">&times;</button></span></div>
      <p class="what">${esc(d.what||"")}</p>
      <dl class="mdl"><dt>Where</dt><dd>${esc(where)}</dd><dt>For the data</dt><dd>${esc(k.m)}</dd><dt>What to do</dt><dd>${esc(k.d)}</dd></dl>
      <div class="acts"><button data-act="show">${ic("target")}Show on the scan</button><span class="sp"></span><button data-act="comment">${ic("bubble")}Comment</button><button class="primary" data-act="send">${ic("send")}Send to agents</button></div></section>`}
  if(M.sel){const f=mFeat(M.sel);if(!f)return"";const ds=D.doubts.map((d,i)=>({d,i})).filter(x=>x.d.feature===f.id);
    const sh=f.evidence_share||{},evs=Object.entries(sh).sort((a,b)=>b[1]-a[1]);
    return`<section class="mcard fcard" aria-label="${esc(fName(f))}"><div class="ch">${f.rings?swatch(f.status_class,26,18).replace('class="sw2"','class="sw5"'):`<svg class="sw5" width="26" height="18"><rect x="9" y="5" width="8" height="8" transform="rotate(45 13 9)" fill="${stc("label")}"/></svg>`}<div class="hd">
      <div class="np${f.name_printed?"":" none"}">${esc(f.name_printed||"no name printed")}</div>${f.name_normalised&&f.name_normalised!==f.name_printed?`<div class="on">${esc(f.name_normalised)}</div>`:""}</div>
      <span class="nav"><button class="ic" data-mx aria-label="close" data-tip="Clear the selection  <kbd>Esc</kbd>">&times;</button></span></div>
      <div class="facts"><span class="stp" style="--cc:${stc(f.status_class)}">${esc(f.status||ST_WORD[f.status_class])}</span>${f.area_km2!=null?`<span><b>${km2(f.area_km2)}</b> km²</span>`:""}${f.treaty_refs?`<span data-tip="treaty numbers printed on the map: the documents are in the body of the work">treaties <b>${esc(f.treaty_refs)}</b></span>`:""}${f.confidence&&f.confidence!=="high"?`<span class="dim">confidence ${esc(f.confidence)}</span>`:""}</div>
      ${f.rings?`<div class="evr"><span class="lb2">Edges</span>${evBar(f,true)}<span class="evk">${evs.slice(0,3).map(([k,v])=>`<span><i style="background:${EV_COL[k]}"></i>${v<.005?"under 1":Math.round(v*100)}% ${esc(EV_WORD[k]||k)}</span>`).join("")}</span></div>`:""}
      ${f.name_from?`<div class="nf">Name from: ${esc(f.name_from)}</div>`:""}
      <div class="chips">${ds.length?ds.map(x=>`<button class="dchip" data-dbt="${x.i}" data-tip="${esc(esc(x.d.what||""))}">${dRing(dN(x.i),x.d.placed?"":"loose")}${esc((DK[x.d.kind]||DK.other).n)}</button>`).join(""):`<span class="dim">No doubts on this territory.</span>`}</div>
      <div class="acts"><button data-act="show">${ic("target")}Show on the scan</button><span class="sp"></span><button data-act="comment">${ic("bubble")}Comment</button><button class="primary" data-act="send">${ic("send")}Send to agents</button></div></section>`}
  return""}
function mapTerrList(){const D=M.data,nD=id=>D.doubts.filter(d=>d.feature===id).length;
  const row=(f,pt)=>`<div class="mrow${M.sel===f.id?" sel":""}" data-f="${esc(f.id)}" tabindex="0" data-tip="${esc(polyTip(f))}">${pt?`<svg class="sw3" width="18" height="12"><rect x="5" y="2" width="8" height="8" transform="rotate(45 9 6)" fill="${stc("label")}"/></svg>`:swatch(f.status_class,18,12).replace('class="sw2"','class="sw3"')}
     <span class="np${f.name_printed?"":" none"}">${esc(f.name_printed||fName(f))}</span><span class="mst">${esc(pt?"name only":f.status||ST_WORD[f.status_class])}</span><span class="nd">${nD(f.id)?dRing(nD(f.id),"sm"):""}</span></div>`;
  const land=D.features.filter(f=>!/water|boundary/.test(f.status_class)).reduce((a,f)=>a+(f.area_km2||0),0);
  return`<div class="lhd">${D.features.length} traced, ${km2(land)} km² of land. Click a row to see it on the scan.</div>`+D.features.map(f=>row(f)).join("")+(D.points.length?`<div class="lhd">Names with no area printed</div>`+D.points.map(p=>row(p,true)).join(""):"")}
function mapDoubtList(){const D=M.data;if(!D.doubts.length)return`<div class="empty2">No doubts on this map.</div>`;
  const by={};for(const i of M.order){const k=DK[D.doubts[i].kind]?D.doubts[i].kind:"other";(by[k]=by[k]||[]).push(i)}
  return`<div class="lhd">Grouped by what is unsure. Click one to see it on the scan and what to do.</div>`+DK_ORDER.filter(k=>by[k]).map(k=>`<section class="dg"><div class="dgh"><b>${esc(DK[k].n)}</b><span class="c">${by[k].length}</span></div><div class="dgx">${esc(DK[k].x)}</div>
    ${by[k].map(i=>{const d=D.doubts[i];return`<div class="dbl${M.dsel===i?" sel":""}" data-dbt="${i}" tabindex="0">${dRing(dN(i),d.placed?"":"loose")}<div class="dtx"><div class="dtn">${esc(fName(mFeat(d.feature)))}</div><div class="dtw">${esc(d.what||"")}</div></div></div>`}).join("")}</section>`).join("")}
function mapLegend(){const D=M.data;let h="";
  if(D.legend.length){h+=`<div class="lhd">The map's own legend, with the colour taken from the scan</div><div class="lgd">`+D.legend.map(l=>`<span class="sw4" style="background:${l.rgb?`rgb(${l.rgb.join(",")})`:"transparent"}"></span><span class="tx3">${l.printed?esc(l.printed):`<span class="dim">${esc(l.colour||"unnamed colour")}</span>`}</span><span class="n3">${l.features.length?`${l.features.length} territor${l.features.length===1?"y":"ies"}`:"none traced"}</span>`).join("")+`</div>`;
    if(D.legend_printed)h+=`<div class="asp">As printed: <i>${esc(D.legend_printed)}</i></div>`}
  const cls=["sovereign","protectorate","sphere","lease","disputed","water","boundary"].filter(k=>D.features.some(f=>f.status_class===k));
  const evs=["line","tint","frame","fade","label"].filter(k=>D.features.some(f=>(f.evidence_share||{})[k]));
  h+=`<div class="lhd">How the drawing reads</div><div class="key">
    <div class="kh">Fill: the status</div>${cls.map(k=>`<div class="kr">${swatch(k)}<span>${esc(ST_WORD[k])}</span></div>`).join("")}
    <div class="kh">Edge: what placed it</div>${evs.filter(k=>k!=="fade").map(k=>`<div class="kr">${edgeKey(k)}<span>${k==="frame"?"the map's frame, or where the wash fades":esc(EV_WORD[k])}</span></div>`).join("")}
    <div class="kh">Circles: doubts</div><div class="kr">${dRing(1)}<span>at a spot of the edge</span></div><div class="kr">${dRing(2,"loose")}<span>about the whole territory</span></div><div class="kr">${dRing(3,"selsw")}<span>the doubt you picked</span></div>
    ${D.points.length?`<div class="kh">Other marks</div><div class="kr"><svg width="22" height="14"><rect x="7" y="3" width="8" height="8" transform="rotate(45 11 7)" fill="${stc("label")}"/></svg><span>a name with no area printed</span></div>`:""}${(D.probes||[]).some(p=>p.line_px)?`<div class="kr"><svg width="26" height="8"><path d="M1 4H25" stroke="#0050e6" stroke-width="2" stroke-dasharray="6 3"/></svg><span>a line the treaty describes</span></div>`:""}</div>`;
  return h}
function mapQuality(){const D=M.data,g=D.georef,ai=D.ai||{},C=D.checks||{},cl=C.closure||[],ov=(C.overlaps||[]).filter(o=>o.km2>0).sort((a,b)=>b.km2-a.km2);
  let h=`<div class="lhd">How far the drawing can be trusted</div><div class="qt">`;
  if(g){const m=g.models[g.model],mx=Math.max(m.rms_km||0,m.loo_rms_km||0,1)*1.15;
    h+=`<div class="qc wide" data-tip="${esc(`a position read off the map is typically this far from where the graticule puts it; with a whole printed line left out of the fit, ${fmt1(m.loo_rms_km)} km`)}"><b>${fmt1(m.rms_km)} km</b><span>typical error of a position (from the printed graticule)</span>
      <span class="gauge"><i style="width:${(m.rms_km||0)/mx*100}%"></i><i class="l" style="width:${(m.loo_rms_km||0)/mx*100}%"></i></span><span class="gk"><span>${fmt1(m.rms_km)} fitted</span><span>${fmt1(m.loo_rms_km)} with a line left out</span></span></div>`}
  const okN=cl.filter(c=>c.closed).length;
  if(cl.length)h+=`<div class="qc${okN<cl.length?" warn":""}"><b>${okN}/${cl.length}</b><span>outlines close</span><span class="pips">${cl.map(c=>`<i class="${c.closed?"ok":"no"}" data-tip="${esc(esc(nameOf(c.region)))}${c.closed?"":": open"}"></i>`).join("")}</span></div>`;
  h+=`<div class="qc${ov.length?" warn":""}"><b>${ov.length}</b><span>overlaps between neighbours${ov.length?`, at most ${fmt1(ov[0].km2)} km²`:""}</span></div>`;
  if(C.gaps)h+=`<div class="qc"><b>${C.gaps.count_under_200km2}</b><span>slivers between them, ${fmt1(C.gaps.total_km2)} km² in all</span></div>`;
  if(C.coast)h+=`<div class="qc"><b>${fmt1(C.coast.median_km)} km</b><span>coast against today's (median)</span></div>`;
  h+=`</div>`;
  const P=D.probes||[];
  if(P.length){const r0=g?g.models[g.model].rms_km:2;h+=`<div class="lhd">Treaty lines: the drawing against the treaty's words. Click to see one.</div>`;
    h+=P.map(p=>{let bar="";if(p.mean_km!=null){const R=Math.max(30,Math.abs(p.mean_km)+(p.rms_km||0)+5),X=v=>50+v/R*50;
        bar=`<span class="scale" data-tip="${esc(`0 is the treaty line; the green band is within twice the typical error (${fmt1(2*r0)} km); the dot is the average distance`)}"><span class="ax"></span><span class="ok" style="left:${X(-2*r0)}%;width:${X(2*r0)-X(-2*r0)}%"></span><span class="z0" style="left:50%"></span><span class="rg" style="left:${X(p.mean_km-(p.rms_km||0))}%;width:${X(p.mean_km+(p.rms_km||0))-X(p.mean_km-(p.rms_km||0))}%"></span><span class="mv" style="left:${X(p.mean_km)}%"></span></span>`}
      const res=p.mean_km!=null?`<b>${p.mean_km>0?"+":""}${fmt1(p.mean_km)} km</b>`:p.mean_width_km!=null?`width <b>${fmt1(p.mean_width_km)} km</b>, treaty ${esc(String(p.expect||"").replace("width ",""))}`:"";
      return`<div class="prb${M.probe===p.name?" on":""}" data-probe="${esc(p.name)}" data-tip="${esc(probeTip(p))}"><div class="pm"><span class="pn">${esc(p.name)}</span>${res}${bar}</div></div>`}).join("")}
  /* details on demand */
  let det="";
  if(g){const m=g.models[g.model],mx=Math.max(...Object.values(g.models).map(x=>Math.max(x.rms_km||0,x.loo_rms_km||0)),1);
    det+=`<div class="dsub">Georeference${D.projection?`: ${esc(D.projection.split(";")[0])}`:""}, ${g.tracks.length} printed lines, ${m.n} points${D.km_per_px?`; ${D.km_per_px} km per scan pixel at the centre`:""}</div>
    <div class="gm">${Object.entries(g.models).map(([k,x])=>`<span class="mn${k===g.model?" on":""}">${esc(k)}</span><span class="b2" data-tip="${esc(`${k}: ${fmt1(x.rms_km)} km fitted; ${fmt1(x.loo_rms_km)} km with a whole line left out`)}"><i style="width:${Math.min(100,(x.rms_km||0)/mx*100)}%"></i><i class="l" style="width:${Math.min(100,(x.loo_rms_km||0)/mx*100)}%"></i></span><span class="v"><b>${fmt1(x.rms_km)}</b> / ${fmt1(x.loo_rms_km)}</span>`).join("")}</div>`;
    const loo=m.loo||[],lm=Math.max(...loo.map(x=>x.rms_km),1);
    if(loo.length)det+=`<div class="dsub">Each printed line left out: how far the others put it</div>`+loo.map(x=>{const [k,v]=x.line.split(" ");
      return`<div class="lrow hl${x.rms_km>2*(m.rms_km||1)?" warn2":""}" data-trk="${esc(x.line)}" data-tip="click to show it"><span>${k==="lat"?"parallel":"meridian"} ${k==="lat"?dms(+v,"N","S").replace("00′",""):dms(+v,"E","W").replace("00′","")}</span><span class="bb"><i style="width:${x.rms_km/lm*100}%"></i></span><span class="v">${fmt1(x.rms_km)} km</span></div>`}).join("");
    if(ai.georef_auto){const a=ai.georef_auto[g.model]||{};det+=`<div class="dsub">Found without a person (margin labels read by OCR): ${fmt1(a.rms_km)} km on ${ai.georef_auto_lines} lines, against ${fmt1(m.rms_km)} km by hand</div>`}}
  const rep=cl.filter(c=>!c.valid_as_drawn);if(rep.length)det+=`<div class="dsub">Repaired after tracing (the outline touched itself): ${rep.map(c=>esc(nameOf(c.region))).join(", ")}</div>`;
  if(ov.length){const om=Math.max(1,...ov.map(o=>o.km2));det+=`<div class="dsub">Overlaps between neighbours (a shared edge traced twice); click to see</div>`+ov.slice(0,12).map(o=>`<div class="lrow hl" data-ov="${esc(o.a)}|${esc(o.b)}" style="grid-template-columns:minmax(0,1.6fr) minmax(40px,1fr) 66px"><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap" data-tip="${esc(esc(nameOf(o.a)+" and "+nameOf(o.b)))}">${esc(nameOf(o.a,1))} and ${esc(nameOf(o.b,1))}</span><span class="bb"><i style="width:${Math.max(2,Math.sqrt(o.km2/om)*100)}%"></i></span><span class="v">${fmt1(o.km2)} km²</span></div>`).join("")}
  if((C.lakes||[]).length)det+=`<div class="dsub">Lakes against today's map (the survey of the day, not an error by itself)</div>`+C.lakes.map(l=>`<div class="lrow" style="grid-template-columns:minmax(0,1fr) 120px 90px"><span style="font-family:var(--serif);font-style:italic;font-size:13px">${esc(l.lake)}</span><span class="v">median ${fmt1(l.median_km)} km</span><span class="v">overlap ${l.iou}</span></div>`).join("");
  if(det)h+=`<details class="raw mq"><summary>Details of the checks</summary>${det}</details>`;
  const meth=D.method||{},aiK=Object.keys(meth).find(k=>/_ai/.test(k)),mainK=Object.keys(meth).find(k=>!/_ai/.test(k));
  if(aiK){const t=meth[aiK];h+=`<details class="raw mq"><summary>AI tools tried on this map</summary>`+Object.entries(t).map(([k,v])=>`<div class="aic"><b>${esc(k.replace(/_/g," "))}</b><div class="vd">${esc(String(v))}</div></div>`).join("");
    if(ai.snap&&ai.snap.treaty)h+=`<div class="aic"><b>Snapped outline, treaty lines</b><div class="vd">${ai.snap.treaty.map(p=>`${esc(p.name.split(":")[0])}: ${p.mean_km!=null?`mean ${fmt1(p.mean_km)} km, rms ${fmt1(p.rms_km)}`:p.mean_width_km!=null?`width ${fmt1(p.mean_width_km)} km`:""}`).join("; ")}</div></div>`;h+=`</details>`}
  if(mainK)h+=`<details class="raw mq"><summary>How this map was read</summary><div class="kv" style="margin-top:6px;grid-template-columns:90px minmax(0,1fr)">${Object.entries(meth[mainK]).map(([k,v])=>`<span>${esc(k.replace(/_/g," "))}</span><span>${esc(String(v))}</span>`).join("")}</div></details>`;
  return h}
function nameOf(id,short){const f=mFeat(id);if(!f)return"an unnamed territory";const n=fName(f);return short?n.replace(/\s*\(.*$/,"").replace(/,.*$/,""):n}
/* a comment (or a send to an agent) on the selected doubt or territory: a region of the scan, named, pre-filled */
function mapComment(send){const D=M.data,[W,H]=D.size;let t;
  const pm=b=>{const r=[b[0]/W*1000,b[1]/H*1000,b[2]/W*1000,b[3]/H*1000].map(v=>Math.round(Math.max(0,Math.min(1000,v))*10)/10);if(r[2]<=r[0])r[2]=Math.min(1000,r[0]+1);if(r[3]<=r[1])r[3]=Math.min(1000,r[1]+1);return r};
  if(M.dsel!=null){const d=D.doubts[M.dsel],f=mFeat(d.feature),k=DK[d.kind]||DK.other,r=Math.max(W,H)/40;
    const b=d.segment?bboxPx(d.segment):d.placed||!f||!f.rings?[d.px[0]-r,d.px[1]-r,d.px[0]+r,d.px[1]+r]:bboxPx(f.rings[0]);
    t={box:pm([b[0]-4,b[1]-4,b[2]+4,b[3]+4]),label:`map doubt ${dN(M.dsel)} on ${fName(f)}: ${k.n.toLowerCase()}`,map:{feature:d.feature,doubt:d.id,kind:d.kind,name:fName(f),lonlat:llText(d.px)||undefined},
      text:`The doubt says: “${d.what||""}”\n\n`}}
  else if(M.sel){const f=mFeat(M.sel);if(!f)return;const r=Math.max(W,H)/40,b=f.rings?bboxPx(f.rings[0]):[f.px[0]-r,f.px[1]-r,f.px[0]+r,f.px[1]+r];
    t={box:pm(b),label:`map territory ${fName(f)}`,map:{feature:f.id,name:fName(f)},text:""}}
  else return;
  openNote(t);if(send)setTimeout(()=>{const ta=$("#noteText");ta.focus();ta.setSelectionRange(ta.value.length,ta.value.length);$("#noteSend").classList.add("pulse");setTimeout(()=>$("#noteSend").classList.remove("pulse"),1600)},40)}
$("#tabMap").addEventListener("click",e=>{const t=e.target;
  const sg=t.closest("[data-seg]");if(sg){M.seg=sg.dataset.seg;mSave();renderMapPanel();$("#mList").scrollTop=0;
    if(M.seg==="dbt"&&M.dsel!=null)mapReveal(`.dbl[data-dbt="${M.dsel}"]`);else if(M.seg==="terr"&&M.sel)mapReveal(`.mrow[data-f="${CSS.escape(M.sel)}"]`);return}
  if(t.closest("#mLayBtn")){M.pop=!M.pop;renderMapPanel(true);return}
  const dw=t.closest("[data-draw]");if(dw){mapDraw(dw.dataset.draw);return}
  const b=t.closest("button[data-ml]");if(b){const k=b.dataset.ml;M.L[k]=!M.L[k];mSave();if(k==="modern"&&M.L.modern)loadModern();renderMapLayer();renderMapPanel(true);return}
  if(t.closest("[data-mx]")){mapClear();return}
  const st=t.closest("[data-dstep]");if(st){const o=M.order,n=o.length,j=M.dsel==null?-1:o.indexOf(M.dsel);mapDoubt(o[(j+ +st.dataset.dstep+n)%n],true);return}
  const a=t.closest("[data-act]");if(a){const k=a.dataset.act;if(k==="show"){if(M.dsel!=null)panDoubt(M.data.doubts[M.dsel]);else panFeat(mFeat(M.sel))}else mapComment(k==="send");return}
  const ch=t.closest(".dchip,.dbl");if(ch){mapDoubt(+ch.dataset.dbt,true);return}
  const r=t.closest(".mrow,.lnk[data-f]");if(r){mapSelect(r.dataset.f,true);return}
  const p=t.closest(".prb");if(p){if(!M.L.probes){M.L.probes=true;mSave()}mapProbe(p.dataset.probe);return}
  const o=t.closest("[data-ov]");if(o){const [a2,bb]=o.dataset.ov.split("|"),fa=M.data.features.find(x=>x.id===a2),fb=M.data.features.find(x=>x.id===bb);
    if(fa&&fb){const A=bboxPx(fa.rings[0]),B=bboxPx(fb.rings[0]),x0=Math.max(A[0],B[0]),y0=Math.max(A[1],B[1]),x1=Math.min(A[2],B[2]),y1=Math.min(A[3],B[3]);
      showPx(x1>x0&&y1>y0?[x0-40,y0-40,x1+40,y1+40]:[Math.min(A[0],B[0]),Math.min(A[1],B[1]),Math.max(A[2],B[2]),Math.max(A[3],B[3])]);M.sel=a2;M.dsel=null;M.hov=null;renderMapLayer();renderMapPanel(true);mapHover(bb)}return}
  const k=t.closest("[data-trk]");if(k){const [kind,v]=k.dataset.trk.split(" "),tr=M.data.georef.tracks.find(x=>x.kind===kind&&String(x.value)===v);if(tr){if(!M.L.grat){M.L.grat=true;mSave();renderMapLayer()}showPx(bboxPx(tr.px),.02)}return}
  const vd=t.closest(".aic .vd");if(vd)vd.classList.toggle("full")});
$("#tabMap").addEventListener("keydown",e=>{if(e.key!=="Enter"&&e.key!==" ")return;const r=e.target.closest(".mrow,.dbl,.lnk");if(!r)return;e.preventDefault();r.click()});
$("#tabMap").addEventListener("input",e=>{if(e.target.id==="mOp"){M.op=+e.target.value;$("#maplay").style.setProperty("--mop",M.op);$("#mOpV").textContent=Math.round(M.op*100)+"%";mSave()}});
$("#tabMap").addEventListener("change",e=>{if(e.target.id==="mOv"){M.ov=e.target.value;renderMapLayer()}});
$("#tabMap").addEventListener("mouseover",e=>{const r=e.target.closest(".mrow");mapHover(r?r.dataset.f:null);
  const p=e.target.closest(".prb");document.querySelectorAll("#maplay .probe").forEach(x=>x.classList.toggle("hov",!!p&&x.dataset.probe===p.dataset.probe))});
$("#tabMap").addEventListener("mouseleave",()=>mapHover(null));
document.addEventListener("pointerdown",e=>{if(M.pop&&!e.target.closest("#mPop,#mLayBtn")){M.pop=false;renderMapPanel(true)}},true);

