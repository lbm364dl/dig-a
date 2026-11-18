function renderBoxes(){
  const ov=$("#ov");ov.innerHTML="";if(!S.pv)return;$("#right").classList.toggle("inpart",!!(S.treeOpen&&S.treeOpen.length));
  const draw=[],cols=new Map();
  /* R61: a page opens on its items (the entries, articles, tables a reader names); an item's parts are shown when it is picked */
  const T0=S.pv.tree||[];
  const its=S.pv.items||[],open=S.itemSel||null,chain=itemChain();   /* open only when picked: the element the viewer shows by itself on load opens nothing */
  for(const it of its){if(!it.box)continue;
    if(it.within&&!chain.includes(it.within))continue;   /* an item inside another (a block of a table's rows): shown when that one is open */
    const bs=it.boxes&&it.boxes.length?it.boxes:[it.box],els0=it.parts.map(p=>S.pv.elements.find(x=>x.ref===p.ref)).filter(Boolean);
    const lab0=(it.title.length>30?it.title.slice(0,29)+"…":it.title)+(it.from?` (from pdf ${it.from})`:"")+(it.on?` (goes on at pdf ${it.on})`:"");
    /* an entry of the book (an article, a numbered table) is named once on the page, where it begins; where its parts are is the
       page's tree, drawn below, not a second set of outlines */
    if(T0.length){if(!it.furniture&&!it.within){const f=bs.slice().sort((x,y)=>x[1]-y[1]||x[0]-y[0])[0];draw.push({box:[f[0],f[1],f[2],f[1]+.5],kind:"item name",els:els0,item:it.id,label:lab0})}}
    else bs.forEach((b,i)=>draw.push({box:b,kind:"item"+(it.id===open?" open":"")+(it.within?" sub":"")+(it.furniture?" furn":""),els:els0,item:it.id,
      label:lab0+(bs.length>1?` (${i+1}/${bs.length})`:"")}))}
  /* R72: the page is one tree (pv.tree, as read): on opening, its top-level parts only; a part that holds others opens on a click
     and shows what is inside it, with its own outline kept round them. Nothing here is worked out from positions. */
  const T=S.pv.tree||[],byRef=new Map(S.pv.elements.map(e=>[e.ref,e]));
  S.treeOpen=S.treeOpen.filter(id=>treeNode(id));
  const openNs=S.treeOpen.map(treeNode),level=openNs.length?openNs[openNs.length-1].children||[]:T;
  const short=(t,n=26)=>{t=String(t||"");return t.length>n?t.slice(0,n-1)+"…":t};
  for(const n of openNs)if(n.box)draw.push({box:[n.box[0]-4,n.box[1]-4,n.box[2]+4,n.box[3]+4],kind:"grp open",els:n.ref&&byRef.get(n.ref)?[byRef.get(n.ref)]:[],label:short(n.label),node:n.id,k:n.kind==="group"?"group":n.role});
  for(const n of level){const e=n.ref?byRef.get(n.ref):null,kids=(n.children||[]).length;
    if(n.kind==="part"&&!n.rows&&e&&e.parts&&e.parts.length>1&&!kids){e.parts.forEach((p,i)=>draw.push({box:p,kind:e.box_kind||"own",els:[e],label:short(elName(e).split(" · ")[0])+` (${i+1}/${e.parts.length})`,node:n.id}));continue}
    if(!n.box)continue;
    if(n.kind==="group"||kids)draw.push({box:[n.box[0]-3,n.box[1]-3,n.box[2]+3,n.box[3]+3],kind:"grp",els:e?[e]:[],label:short(n.kind==="group"?n.label:elName(e).split(" · ")[0]),node:n.id,opens:true,k:n.kind==="group"?"group":n.role,n:kids});
    else if(n.kind==="part")draw.push({box:n.box,kind:(e&&e.box_kind)||"own",els:e?[e]:[],label:short(e?elName(e).split(" · ")[0]:n.label)+(e&&e.box_kind==="approx"?" ~":""),node:n.id});
    else draw.push({box:n.box,kind:"blk",els:e?[e]:[],label:BLAB[n.role]||n.role,node:n.id,k:n.role,row:n.row,tip:n.label})}
  /* what is beside the open part stays on the scan, faint: one click goes to it (no need to go back up first) */
  openNs.forEach((o,k)=>{const sibs=k?openNs[k-1].children||[]:T;for(const n of sibs){if(n===o||!n.box)continue;const e=n.ref?byRef.get(n.ref):null,kids=(n.children||[]).length;
    draw.push({box:n.box,kind:"dimn"+(n.kind==="group"||kids?" grp":""),els:e?[e]:[],label:short(n.kind==="group"?n.label:n.kind==="part"&&e?elName(e).split(" · ")[0]:BLAB[n.role]||n.role),node:n.id,opens:n.kind==="group"||kids>0,k:n.kind==="group"?"group":n.role,n:kids,row:n.row})}});
  crumbDraw(openNs);
  draw.sort((a,b)=>area(b.box)-area(a.box));
  for(const x of draw){const d=document.createElement("div");const sel=x.els.some(e=>e.ref===S.ref)&&!x.k;
    {const e0=x.els[0],r0=x.item?"item":String(x.k||e0&&(e0.kind==="figure"?"figure":e0.role)||"text");d.dataset.k=/foot|note/.test(r0)?"notes":/head|page-number/.test(r0)?"head":r0}
    if(x.node)d.dataset.node=x.node;if(x.opens)d.dataset.opens="1";if(x.row)d.dataset.row=x.row;
    d.className=`box ${x.kind}${sel&&!x.item?" sel":""}${x.cont?" cont":""}`;d.dataset.refs=x.els.map(e=>e.ref).join(" ");if(x.item)d.dataset.item=x.item;if(!sel)d.style.setProperty("--c",x.kind==="column"||!x.els[0]?GREY:colorOf(x.els[0]));
    Object.assign(d.style,{left:x.box[0]/10+"%",top:x.box[1]/10+"%",width:(x.box[2]-x.box[0])/10+"%",height:(x.box[3]-x.box[1])/10+"%"});
    const tipH=x.els.map(e=>tcard({v:esc(elName(e)),mono:false,sub:esc(e.kind==="table"?`table, ${e.rows} rows × ${e.cols} columns`:e.role==="footnote"?"footnotes":e.role==="head"?"page heading":"text"),st:e.box_kind==="approx"?["region","#facc15","Approximate box"]:e.box_kind==="column"?["region","#9aa4b2","No box of its own"]:null})).join("");d.innerHTML=`<span class="lb" data-tip="${esc(x.tip?tcard({v:esc(short(x.tip,160)),mono:false,sub:esc(x.label)}):x.opens&&!x.els.length?tcard({v:esc(x.label),mono:false,sub:esc(`${x.n} part${x.n===1?"":"s"} inside: click to open`)}):tipH)}">${licon({item:"bookmark",table:"table-2",head:"panel-top",notes:"asterisk",figure:"image",contents:"rows-3",group:"rows-3",heading:"bookmark",paragraph:"text","page-number":"file",footnote:"asterisk"}[d.dataset.k]||"text")}<span>${esc(x.label)}</span>${x.opens?`<i class="nk">${x.n}</i>`:""}</span>`;ov.appendChild(d)}
  ov.style.display=S.showBoxes?"block":"none";
  if(S._itemDrawn!==S.itemSel){S._itemDrawn=S.itemSel;requestAnimationFrame(renderCells)}   /* the cells follow the open item */
}
function hoverRef(refs){ /* refs: list of element refs hovered in the list or on the scan */
  document.querySelectorAll("#ov .box.hi").forEach(b=>b.classList.remove("hi"));$("#hv").style.display="none";
  document.querySelectorAll("#elist .er.hi,#elist .pi.hi,#elist .pmini rect.hi").forEach(b=>b.classList.remove("hi"));
  if(!refs||!refs.length)return;
  let any=false;
  document.querySelectorAll("#ov .box").forEach(b=>{if(refs.some(r=>b.dataset.refs.split(" ").includes(r))){b.classList.add("hi");any=true}});
  document.querySelectorAll("#elist .er,#elist .pi,#elist .pmini rect[data-ref]").forEach(r=>{if(refs.includes(r.dataset.ref))r.classList.add("hi")});
  if(!any){const e=S.pv.elements.find(x=>x.ref===refs[0]);if(e&&e.box)band("#hv",e.box)}
}
$("#ov").addEventListener("mouseover",e=>{const b=e.target.closest(".box");document.querySelectorAll("#tabPg .itc.hi,#ov .box.hi[data-item]").forEach(x=>x.classList.remove("hi"));
  if(b&&b.dataset.item){itemHover(b.dataset.item,true);return}hoverRef(b?b.dataset.refs.split(" "):null)});
$("#tabPg").addEventListener("mouseover",e=>{document.querySelectorAll("#tabPg .itc.hi,#ov .box.hi[data-item]").forEach(x=>x.classList.remove("hi"));const c=e.target.closest(".itc[data-item]");if(c)itemHover(c.dataset.item,true)});
$("#tabPg").addEventListener("mouseleave",()=>document.querySelectorAll("#tabPg .itc.hi,#ov .box.hi[data-item]").forEach(x=>x.classList.remove("hi")));
$("#tabPg").addEventListener("mouseover",e=>{const p=e.target.closest(".items.tree .itpart[data-ref]"),it=!p&&e.target.closest(".items.tree .itc[data-item]");
  if(p){partHover(p.dataset.ref);return}
  if(it){const x=((S.pv&&S.pv.items)||[]).find(i=>i.id===it.dataset.item);if(x){hoverFocus("hov:"+x.id,x.boxes&&x.boxes.length?x.boxes:[x.box]);return}}
  if(!e.target.closest("#att .ent"))hoverEnd()});
$("#tabPg").addEventListener("mouseleave",hoverEnd);
$("#tabPg").addEventListener("mouseover",e=>{const b=e.target.closest(".blk[data-bbox]");if(b&&b.dataset.bbox){hoverFocus("blk:"+b.dataset.bref+b.dataset.brow,[b.dataset.bbox.split(",").map(Number)])}},true);
$("#tabPg").addEventListener("click",e=>{const b=e.target.closest(".blk[data-bref]");if(!b)return;e.stopPropagation();
  selectEl(b.dataset.bref,{pan:false,user:true}).then(async()=>{try{await S.rowsP}catch(_){}const x=$("#tw")&&$("#tw").querySelector(`[data-row="${CSS.escape(b.dataset.brow)}"]`);
    if(x){(x.closest(".pb")||x).scrollIntoView({block:"center"});(x.closest(".pb")||x).classList.add("flash")}})},true);
$("#ov").addEventListener("mouseleave",()=>{hoverRef(null);hovName(null)});
/* the name of the part under the pointer, at the foot of the scan: an icon for what it is, its name, its size */
function hovName(b){const n=$("#hovn");if(!n)return;if(!b||!S.pv){n.classList.remove("on");return}
  const it=b.dataset.item&&(S.pv.items||[]).find(x=>x.id===b.dataset.item),e=S.pv.elements.find(x=>x.ref===(b.dataset.refs||"").split(" ")[0]);
  const r=String(e&&e.role||"").toLowerCase(),k=e?e.kind:"";
  const icon=it?(it.furniture?"panel-top":"bookmark"):/foot|note/.test(r)?"asterisk":/head|running|page/.test(r)?"panel-top":k==="figure"?"image":k==="table"?"table-2":"text";
  const name=it?it.title:e?elName(e).split(" · ")[0]:"",sub=it?`${it.parts.length} part${it.parts.length===1?"":"s"}`:e&&e.kind==="table"?`${e.rows} × ${e.cols}`:e&&e.rows?`${e.rows} line${e.rows===1?"":"s"}`:"";
  if(!name){n.classList.remove("on");return}
  n.innerHTML=`${licon(icon)}<span>${esc(name)}</span>${sub?`<i>${esc(sub)}</i>`:""}`;n.classList.add("on")}
$("#ov").addEventListener("mouseover",e=>hovName(e.target.closest(".box")));
const area=b=>(b[2]-b[0])*(b[3]-b[1]);
$("#boxes").onclick=e=>{S.showBoxes=!S.showBoxes;e.target.classList.toggle("on",S.showBoxes);$("#ov").style.display=S.showBoxes?"block":"none"};
function setMode(m){ /* crop and comment modes: a drag on the scan draws a region instead of panning; one at a time */
  S.cropMode=m==="crop"&&!S.cropMode;S.noteMode=m==="note"&&!S.noteMode;
  $("#cropMode").classList.toggle("on",S.cropMode);$("#noteMode").classList.toggle("on",S.noteMode);
  view.classList.toggle("crop",S.cropMode);view.classList.toggle("note",S.noteMode);
  if(S.noteMode)status("Drag a region on the scan to comment on it. Esc to stop.");else if(/^Drag a region/.test($("#status").textContent))status("")}
$("#cropMode").onclick=()=>setMode(S.cropMode?null:"crop");
$("#noteMode").onclick=()=>setMode(S.noteMode?null:"note");
/* right-click on the scan: comment on the cell box under the pointer, or on a small region around that spot */
view.addEventListener("contextmenu",e=>{if(e.target.closest("#cropwin"))return;e.preventDefault();
  if(S.multi.length){multiNote();return}   /* a selection: one comment on all of it (R32) */
  const cb=e.target.closest(".cb");if(cb&&S.ref){const [row,col]=cb.dataset.cell.split("|");const c=S.cells&&S.cells.cells.find(x=>x.row===row&&x.col===col);openNote({ref:S.ref,row,col,...(c&&(c.box||c.slot)?{box:c.box||c.slot}:{})});return}
  if(!e.target.closest(".hb,.lr,.ub,.nbox")){const c=cellAt(toPermille(e));if(c){selectCell(cellKey(c),{table:true,scan:false});openNote({ref:S.ref,row:c.row,col:c.col,box:c.box||c.slot});return}}
  // any other box comments on the thing it stands for: a table or text box, a column header, a layout region, a pink line
  const eb=e.target.closest(".box[data-refs]");if(eb&&eb.dataset.refs){openNote({ref:eb.dataset.refs.split(" ")[0]});return}
  const hb=e.target.closest(".hb");if(hb&&S.ref){const tx=tipPlain(hb.dataset.tip).split("\n")[0];openNote({ref:S.ref,box:rectOf(hb),label:tx||"a column header"});return}
  const lr=e.target.closest(".lr,.ub");if(lr){const tx=tipPlain(lr.dataset.tip).split("\n")[0];openNote({box:rectOf(lr),label:tx});return}
  const p=toPermille(e);if(p[0]<0||p[0]>1000||p[1]<0||p[1]>1000)return;
  openNote({box:[Math.max(0,p[0]-25),Math.max(0,p[1]-12),Math.min(1000,p[0]+25),Math.min(1000,p[1]+12)].map(v=>Math.round(v*10)/10)})});
function hideBands(){$("#band").style.display="none";$("#cband").style.display="none"}
function band(id,b,poly){const e=$(id);if(!b){e.style.display="none";return}Object.assign(e.style,{display:"block",left:b[0]/10+"%",top:b[1]/10+"%",width:(b[2]-b[0])/10+"%",height:(b[3]-b[1])/10+"%"});
  /* a tilted scan: the band is a parallelogram that follows the printed line (poly: 4 corners in permille of the page) */
  e.style.clipPath=poly?"polygon("+poly.map(q=>((q[0]-b[0])/(b[2]-b[0])*100)+"% "+((q[1]-b[1])/(b[3]-b[1])*100)+"%").join(",")+")":""}
function openCrop(b,what){
  $("#cropwin").style.display="flex";$("#cropT").textContent=`${what} ${b.map(v=>Math.round(v)).join(" ")}`;S.crop=b;loadCrop();
}
function loadCrop(){if(!S.crop)return;const dpi=$("#cropDpi").value;const u=`/img?slug=${encodeURIComponent(S.slug)}&page=${S.page}&box=${S.crop.join(",")}&dpi=${dpi}`;
  $("#cropImg").src=u;$("#cropOpen").href=u}
$("#cropDpi").onchange=loadCrop;$("#cropX").onclick=()=>{$("#cropwin").style.display="none"};
$("#cropEl").onclick=()=>{const e=S.el;if(e&&e.box)openCrop(e.box,e.element);else status("this element has no box to crop")};

