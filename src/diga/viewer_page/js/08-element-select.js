/* ---------------- right side: chips, element, page, history ---------------- */
const elName=e=>e.name||({head:"Page heading",footnotes:"Footnotes",notes:"Notes"}[e.element])||e.title||e.element;
function elRow(e){const nm=elName(e),i=nm.indexOf(" · "),a=i>0?nm.slice(0,i):nm,b=i>0?nm.slice(i+3):"";
  const nOpen=(e.open||0),nC=S.notes.filter(n=>n.open&&n.ref===e.ref).length;
  return `<button class="er${e.ref===S.ref?" sel":""}${e.scratch?" scr":""}" data-ref="${esc(e.ref)}" style="--c:${colorOf(e)}" data-tip="${esc(`${nm}${e.name_src==="ours"?" (our words; the page prints no title)":""}\n${e.kind==="table"?`${e.rows} rows, ${e.cols} columns`:`${e.rows} line${e.rows===1?"":"s"}`}${e.retired?"\nset aside":""}`)}">
   <span class="k"></span><span class="nm">${esc(a)}</span>${b?`<span class="ti">${esc(b)}</span>`:""}${nOpen?`<span class="n d" data-tip="${nOpen} open doubt${nOpen===1?"":"s"}">${nOpen}</span>`:""}${nC?`<span class="n c" data-tip="${nC} open comment${nC===1?"":"s"}">${nC}</span>`:""}</button>`}
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest("#elist [data-scr]");if(!b)return;const scr=(S.pv?S.pv.elements:[]).filter(x=>x.group==="scratch");b.outerHTML=scr.map(elRow).join("")},true);
function renderChips(){
  const els=S.pv?S.pv.elements:[];if(!els.length){$("#elist").innerHTML='<div class="dim" style="padding:4px">this page has not been read yet</div>';return}
  const g=k=>els.filter(e=>e.group===k);
  const main=els.filter(e=>e.group!=="scratch"&&(!S.itemSel||(e.item&&itemChain().includes(e.item.id)))&&!(S.pv&&(S.pv.items||[]).length&&!S.itemSel&&e.item)).sort((a,b)=>((a.box||[0,0])[1]-(b.box||[0,0])[1])||((a.box||[0])[0]-(b.box||[0])[0])),scr=g("scratch");
  const un=S.pv&&S.pv._unheld;
  /* the page in small: each part a block where it is printed, in its colour; click one to open it. The open part named beside it */
  const pv=S.pv,asp=pv.height_pt/pv.width_pt,MH=Math.min(96,24+Math.ceil(Math.min(main.length+(scr.length?1:0)+(un?1:0),4))*22),MW=Math.round(MH/asp);
  const placed=main.filter(e=>e.box),loose=main.filter(e=>!e.box);
  const nc=r=>S.notes.filter(n=>n.open&&n.ref===r).length;
  const rect=e=>{const b=e.box,sel=e.ref===S.ref,c=colorOf(e);return`<rect data-ref="${esc(e.ref)}" class="${sel?"sel":""}" x="${b[0]}" y="${b[1]}" width="${Math.max(8,b[2]-b[0])}" height="${Math.max(8,b[3]-b[1])}" style="--c:${c}" data-tip="${esc(esc(elName(e)))}"/>`};
  const uh=(S.cov&&S.cov.page===S.page&&S.cov.unheld||[]).map(u=>`<rect class="uh" data-t="pg" x="40" y="${u.y-4}" width="920" height="8" data-tip="A printed line no table or text holds"/>`).join("");
  const se=els.find(e=>e.ref===S.ref),nm=se?elName(se):"",i=nm.indexOf(" · "),a=i>0?nm.slice(0,i):nm,ttl=i>0?nm.slice(i+3):"";
  const idx=main.findIndex(e=>e.ref===S.ref),nOpen=se?(se.open||0):0,nC=se?nc(se.ref):0;
  /* the parts of the page as pieces of the print: each part a small crop of the scan where it is printed, its name under it;
     the open one underlined. A part with no place on the page shows its first words instead */
  const pg=S.pv,pAsp=pg.height_pt/pg.width_pt,TH=44;
  const thumb=e=>{const b=e.box;if(!b)return`<span class="pt txt">${esc(String(((e.first||e.title||elName(e))||"")).slice(0,60))}</span>`;
    const bw=Math.max(8,b[2]-b[0]),bh=Math.max(8,b[3]-b[1]),ar=(bh*pAsp)/bw,w=Math.round(Math.max(28,Math.min(120,TH/ar))),h=Math.round(Math.min(TH,w*ar)),W=w*1000/bw;
    return`<span class="pt" style="width:${w}px;height:${h}px"><img alt="" data-src="/img?slug=${encodeURIComponent(S.slug)}&page=${S.page}&w=${W*(devicePixelRatio||1)>1400?2200:900}" style="width:${Math.round(W)}px;left:${Math.round(-b[0]/1000*W)}px;top:${Math.round(-b[1]/1000*W*pAsp)}px"></span>`};
  const nameOf=e=>{const n=elName(e),k=n.indexOf(" · ");return k>0?n.slice(0,k):n};
  /* a part of the open thing as a tab: an icon for what it is and its role (table, footnotes…), not a thumbnail of unpredictable size */
  const pIcon=e=>{const r=String(e.item&&e.item.role||e.role||"").toLowerCase(),k=e.kind;return/foot|note/.test(r)?"asterisk":/head|running|page/.test(r)?"panel-top":/form|figure|picture|diagram|image/.test(r)||k==="figure"?"image":k==="table"?"table-2":k==="map"?"map":"text"};
  const pName=e=>{const r=e.item&&e.item.role;return r&&main.filter(x=>x.item&&x.item.role===r).length===1?r:nameOf(e)};
  const tile=(e,extra="")=>{const o=e.open||0,c=nc(e.ref);return`<button class="pi tabp${e.ref===S.ref?" on":""}${extra}" data-ref="${esc(e.ref)}" data-tip="${esc(esc(elName(e)+(e.box?"":"\n(not placed on the scan)")))}">${licon(pIcon(e))}<span class="nm">${esc(pName(e))}${o?`<i class="d">${o}</i>`:""}${c?`<i class="c">${c}</i>`:""}</span></button>`};
  const back=S.tab!=="pg"&&S.att&&S.att.page===S.page?(()=>{const t=attList().filter(attOpen).length;
      return`<button class="pi tabp backp" data-t="pg" data-tip="Back to the whole page: what to check and its parts">${licon("chevron-left")}<span class="nm">Page${t?`<i class="d">${t}</i>`:""}</span></button><span class="psep"></span>`})():"";
  let h=`<div class="plist">${back}${main.map(e=>tile(e)).join("")}
      ${scr.length?(scr.some(e=>e.ref===S.ref)?scr.map(e=>tile(e," scr")).join(""):`<button class="pi xtra" data-scr="1" data-tip="Readings set aside on this page"><span class="nm">+${scr.length} set aside</span></button>`):""}
      ${S.att&&S.att.page===S.page?(()=>{const t=attList().filter(attOpen).length;
        return"";return`<button class="pi xtra att${t?"":" zero"}" data-t="pg" data-tip="${esc(esc(t?"What on this page waits for a person: open doubts, figures to check, unclear digits, lines not captured, open comments":"Nothing on this page waits for a person"))}"><span class="pt atp">${t?`${amark("doubt")}<b>${t}</b>`:licon("circle-check")}</span><span class="nm">Whole page${t?`<i class="d">${t}</i>`:""}</span></button>`})()
      :un?`<button class="pi xtra uh${S.tab==="pg"?" on":""}" data-t="pg" data-tip="Printed lines on this page that no table or text holds"><span class="nm">${un} line${un===1?"":"s"} not captured</span></button>`:""}</div>`;
  const L=$("#elist");L.innerHTML=h;L.querySelectorAll(".pt img[data-src]").forEach(im=>{im.src=im.dataset.src});
  const kd=se?(se.kind==="table"?["table-2","Table"]:se.kind==="map"?["map","Map"]:["text","Text"]):["table-2","Table"];
  {const pg=(S.pv&&(S.pv.tree||[]).length>0);$("#elTabL").textContent=pg?"Page":kd[1];const eb=$('[data-t="el"]');eb.querySelector(".li")?.remove();eb.insertAdjacentHTML("afterbegin",licon(pg?"chevron-left":kd[0]))}
  document.querySelectorAll("#tabPg .ec").forEach(c=>c.classList.toggle("sel",c.dataset.ref===S.ref));
}
$("#elist").onclick=e=>{if(PHONE.matches){const pi=e.target.closest(".pi");if(pi&&pi.classList.contains("on")&&!$("#elist").classList.contains("open")){$("#elist").dataset.cur=(pi.querySelector("b")||pi).textContent+" ▴";$("#elist").classList.add("open");return}$("#elist").classList.remove("open")}const st=e.target.closest("[data-step]");if(st){const m=(S.pv?S.pv.elements:[]).filter(x=>x.group!=="scratch").sort((a,b)=>((a.box||[0,0])[1]-(b.box||[0,0])[1])||((a.box||[0])[0]-(b.box||[0])[0])),i=m.findIndex(x=>x.ref===S.ref),n=m[i+ +st.dataset.step];if(n){if(S.tab==="pg")setTab("el");selectEl(n.ref,{pan:true})}return}
  const c=e.target.closest("[data-ref],[data-t]");if(!c)return;if(c.dataset.t==="pg"){setTab("pg");return}if(c.dataset.ref){if(S.tab==="pg")setTab("el");selectEl(c.dataset.ref,{pan:true,user:true})}};
$("#elist").addEventListener("mouseover",e=>{const c=e.target.closest("[data-ref]");hoverRef(c?[c.dataset.ref]:null)});
$("#elist").addEventListener("mouseleave",()=>hoverRef(null));
/* the address names where the reader is: the page, and a part only once it is entered (not the part shown by default) */
function hashNow(){const inPart=S.ref&&(!(S.pv&&(S.pv.tree||[]).length)||treeChainOf(n=>n.ref===S.ref&&S.treeOpen.includes(n.id)));return inPart?S.ref:`${S.slug}/p${S.page}`}
function setHash(){if(!S.ref&&!S.page)return;const h="#"+hashNow();if(location.hash!==h)history.replaceState(null,"",h)}
async function selectEl(ref,o={}){
  if(o.user&&S.pv){const e=S.pv.elements.find(x=>x.ref===ref);S.itemSel=e&&e.item?e.item.id:null;   /* a pick opens its item */
    treeToRef(ref)}   /* and the tree down to it: a part picked is a level entered (its rows and cells are what is inside it) */
  if(S.focus&&S.focus.ref&&S.focus.ref!==ref)focusClear();if(S.ref!==ref)S.pick=null;S.ref=ref;S.readingSel=null;S.rows=null;S.selHead=null;hideBands();renderChips();renderBoxes();setHash();
  $("#tabEl").innerHTML='<div class="pad dim">loading ...</div>';
  try{S.el=await api("/api/element",{slug:S.slug,ref})}catch(e){S.el=null;$("#tabEl").innerHTML=`<div class="pad warn">${esc(e.message)}</div>`;return}
  if(o.pan){if(S.el.box)showBox(S.el.box);else fitPage()}
  renderEl();renderHist();
  S.rowsP=api("/api/rows",{slug:S.slug,ref}).then(r=>{if(S.ref===ref){S.rows=r;renderRowNote()}}).catch(()=>{});
  S.cells=null;S.selCell=null;requestAnimationFrame(crossPreview);renderCells();
  S.cellsP=api("/api/cells",{slug:S.slug,ref}).then(c=>{if(S.ref===ref){c.ref=ref;S.cells=c;renderCells();renderEl()}}).catch(()=>{});
}
/* pinned cells on the scan (dig-a pin): coloured by status; click a box to select the cell, click a cell to pan to its box */
const cellKey=c=>c.row+"|"+c.col;
const STATUS_TXT={
  traced:["found on the page","the OCR read exactly this figure here"],
  near:["found, OCR differs by a digit","the OCR read almost this figure here; usually the OCR misread worn print, so look at the scan"],
  wider:["found, with extra marks","the OCR read this figure here with something attached (a footnote mark or a stray stroke)"],
  differs:["something else printed here","the OCR read a different figure in this spot: worth a look"],
  no_token:["not found by the OCR","no OCR word sits where this figure should be; the box is where the row and column cross"],
  ocr_noise:["the OCR could not read it","what the OCR found here cannot be this figure (too many or too few digits, letters, a box over several rows): it is ignored, not a doubt"],
  ink:["printed, not read","a short figure is printed here (the box is on its ink) but no OCR could read it, even close up: most likely the settled value; look at the scan"],
  dash:["dash","a dash or dots, which the OCR does not read; the box is where the row and column cross"],
  blank:["empty cell","nothing is recorded here; the box is where the row and column cross"],
  text:["label","a row label or other text; the box is the printed words when found"]};
/* a hover card: the value big, where it is in words, one coloured status line, and a few icon rows. No coordinates, no dumps. */
/* a hover card: the print itself, magnified (the loupe), then the row and column in words, then a small ledger of readings */
function loupe(box,pad){if(!box||!S.pv)return"";const [x0,y0,x1,y1]=box,w=x1-x0,h=y1-y0,px=Math.max(w*.5,14),py=Math.max(h*1.1,8);
  const b=[Math.max(0,x0-px),Math.max(0,y0-py),Math.min(1000,x1+px),Math.min(1000,y1+py)].map(v=>Math.round(v*10)/10);
  const bw=b[2]-b[0],bh=b[3]-b[1],asp=(bh*S.pv.height_pt)/(bw*S.pv.width_pt);
  const u=`/img?slug=${encodeURIComponent(S.slug)}&page=${S.page}&box=${b.join(",")}&dpi=300`;
  return`<div class="lp" style="aspect-ratio:${(1/asp).toFixed(3)}"><img src="${u}" alt=""><i style="left:${(x0-b[0])/bw*100}%;top:${(y0-b[1])/bh*100}%;width:${w/bw*100}%;height:${h/bh*100}%"></i></div>`}
function tcard(o){
  const ledger=o.reads&&o.reads.length?`<div class="lg">${o.reads.map(r=>`<span class="n ${r.cls||""}">${esc(r.v)}</span><span class="d">${esc(r.who)}</span>`).join("")}</div>`:"";
  const lines=(o.rows||[]).map(r=>`<p class="ln">${esc(r[1])}: ${r[2]}</p>`).join("");
  return(`<div class="tc">${o.loupe||""}<div class="tb">`+
    `${o.row?`<p class="trow">${o.row}</p>`:o.v!=null?`<p class="trow${o.mono===false?"":" num"}">${o.v}</p>`:""}${o.col?`<p class="tcol">${o.col}</p>`:o.sub?`<p class="tcol">${o.sub}</p>`:""}`+
    `${ledger}${o.st&&!ledger?`<p class="ln">${esc(o.st[2])}</p>`:""}${lines}${(o.warn||[]).map(w=>`<p class="dw">${w}</p>`).join("")}${o.foot?`<p class="ft">${o.foot}</p>`:""}</div></div>`).replace(/\n/g," ")}
const TG="#4ade80",TO="#fb923c",TY="#facc15",TN="#9aa4b2";
const ST_LOOK={traced:["check",TG,"The OCR reads the same."],near:["compare",TO,"The OCR differs by a digit."],wider:["compare",TO,"The OCR reads it with extra marks."],
  differs:["compare",TO,"The OCR reads something else here."],no_token:["eye",TN,"No OCR reading here."],ocr_noise:["eye",TN,"The OCR could not read this figure; what it found is ignored."],ink:["eye",TY,"Printed, but no OCR could read it."],
  dash:["minus",TN,"Dash"],blank:["minus",TN,"Empty"],text:["text",TN,"Label"]};
const pct=c=>c!=null?` <span class="cf"><i style="width:${Math.round(c*100)}%"></i></span>`:"";
function cellTip(c){
  const el=S.el&&S.el.ref===S.ref?S.el:null,k=cellKey(c);
  const r0=el&&rowOf(el,c.row),rl=r0&&el.columns[0]?String(r0.cells[el.columns[0].id]||"").replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim():null;
  const hs=(S.cells&&S.cells.header||[]).filter(h=>h.cols.includes(c.col)&&h.box).sort((a,b)=>a.box[1]-b.box[1]).map(h=>{let t=String(h.text).replace(/[.\s]+$/,"").replace(/\s*\/\s*/g," ").replace(/\s+/g," ");if(t.length>3&&t===t.toUpperCase())t=t.charAt(0)+t.slice(1).toLowerCase();return t});
  const cn=hs.length?hs.join(" › "):el?colName(el,c.col):c.col;
  const st=c.checked?["check",TG,"Checked against the print"]:ST_LOOK[c.status]||["note","var(--dim)",c.status];
  const rows=[];
  const reads=[];
  if(c.story){const o=c.story,g=new Map(),add=(v,who)=>{v=String(v);if(!g.has(v))g.set(v,[]);g.get(v).push(who)};
    for(const[e,w]of Object.entries(o.ocr||{}))add(w.text,(ENGINE[e]||e).replace("OCR",""));
    for(const[e,v]of cropReads(o))add(v,(ENGINE[e]||e).replace("OCR","")+" close-up");
    const tot=[...g.values()].reduce((a,x)=>a+x.length,0),agree=g.get(String(c.value))||[];
    reads.push({v:String(c.value??""),cls:"tab",who:`in the table, ${settledShort(o)}`+(agree.length===tot&&tot?", and every OCR reading agrees":"")});
    if(agree.length!==tot)for(const[v,who]of g)reads.push({v,cls:v===String(c.value)?"ok":"no",who:`${who.length} of ${tot} OCR readings${who.every(x=>x.includes("close-up"))?", close-up":""}`})}
  else if(c.token&&c.token!==c.value){reads.push({v:String(c.value??""),cls:"tab",who:"in the table"});reads.push({v:c.token,cls:"no",who:c.how==="token"?"the OCR word here":"the nearest OCR word"})}
  if(c.checked&&c.checked.seen)rows.push(["check","Checked against the print",esc(c.checked.seen)]);
  const warn=[];const d=S.cells&&S.cells.doubts[k];if(d)for(const i of d)warn.push(esc(String(i.reason||"").slice(0,140)));
  if(c.blank_doubt)warn.push("a doubt sits on this empty cell: probably filed on the wrong row");
  const fn=el&&el.footnotes&&el.footnotes[k]?el.footnotes[k].filter(f=>!f.missing).map(f=>`(${esc(f.mark)}) ${esc(String(fnBody(f)).slice(0,90))}`):[];
  const foot=[c.how==="agent"?"Box drawn by hand.":c.how==="grid"?`Box estimated from the row and column${c.approx?`, not fitted to the print: ${esc(c.approx)}`:""}.`:"",c.split?`The OCR read it joined to ${c.split-1} neighbour${c.split>2?"s":""}.`:""].filter(Boolean).join(" ");
  return tcard({loupe:loupe(c.box),v:esc(c.value??"")||"<i>empty</i>",row:rl?esc(rl.slice(0,48)):esc(lineWord(c.row)),col:esc(String(cn).slice(0,70)),st,reads,rows:rows.concat(fn.map(t=>["sup","footnote",t])),warn,foot})}
