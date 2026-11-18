function ring(share){if(share==null)return`<span class="ring none" data-tip="Not pinned to the scan yet (dig-a pin)"><svg viewBox="0 0 36 36"><circle cx="18" cy="18" r="14" fill="none" stroke="var(--line)" stroke-width="3.5" stroke-dasharray="3 3"/></svg><b>&ndash;</b></span>`;
  const p=Math.round(share*100),L=2*Math.PI*14;
  return`<span class="ring" data-tip="${p}% of its figures have a box on the scan (dig-a pin)"><svg viewBox="0 0 36 36"><circle cx="18" cy="18" r="14" fill="none" stroke="var(--line)" stroke-width="3.5"/><circle cx="18" cy="18" r="14" fill="none" stroke="${p>=95?"var(--key)":p>=70?"var(--amber)":"var(--doubt)"}" stroke-width="3.5" stroke-linecap="round" stroke-dasharray="${L*share} ${L}"/></svg><b>${p}</b></span>`}
const bdI=(k,n,icn)=>n?`<span class="bd ${k}" data-tip="${esc(BADGE[k](n))}">${ic(icn)}${n}</span>`:"";
function ecard(e,nc){const c=colorOf(e);
  return`<button class="ec${e.ref===S.ref?" sel":""}${e.scratch?" scr":""}" data-ref="${esc(e.ref)}" style="--c:${c}" data-tip="${esc(esc(elName(e)))}">
    <span class="ki">${ic(ROLE_ICON[e.role]||"text")}</span><span class="nm"><span>${esc(elName(e).split(" · ")[0])}</span></span>${ring(e.pinned?e.pin_share:null)}
    <span class="sz">${e.kind==="table"||e.cols>1?`${e.rows} rows, ${e.cols} columns`:`${e.rows} line${e.rows===1?"":"s"}`}${!e.box?` <span class="warn">not placed on the scan</span>`:""}</span>
    <span class="bds">${bdI("open",e.open,"flag")}${bdI("held",e.held,"hold")}${bdI("mis",e.misprints,"dagger")}${e.repairs?`<span class="bd big" data-tip="${esc(`${e.repairs} repairs since the first reading: cells that differ, plus lines added or dropped`)}">${ic("pencil")}${e.repairs}</span>`:""}${bdI("cmt",nc,"bubble")}</span></button>`}
/* R61: the page's items (entries, articles, tables) as cards; the open item with its parts, one row each */
/* R72: the parts list is the page's tree, the same one the scan shows: top-level parts, each opened to see what is inside it */
function treeHtml(pv){const T=pv.tree||[];if(!T.length)return"";const open=new Set(S.treeOpen||[]);
  const BI={heading:"bookmark","running-head":"panel-top","page-number":"file","running-foot":"panel-top",footnote:"asterisk",display:"sigma",example:"pen-tool",answer:"circle-check",caption:"image",aside:"panel-left",table:"table-2"};
  const eIcon=e=>{const r=String(e&&e.role||"").toLowerCase(),k=e?e.kind:"";return/foot|note/.test(r)?"asterisk":/head|running|page/.test(r)?"panel-top":k==="figure"?"image":k==="table"?"table-2":"text"};
  const size=e=>!e?"":e.kind==="table"||e.cols>1?`${e.rows} rows, ${e.cols} columns`:"";
  const row=n=>{const e=n.ref&&pv.elements.find(x=>x.ref===n.ref),kids=n.children||[],isOpen=open.has(n.id);
    const bb=n.box?` data-bbox="${n.box.join(",")}"`:"";
    if(kids.length)return`<li><div class="tn tgrp${isOpen?" open":""}${e&&e.ref===S.ref?" sel":""}" data-go="${esc(n.id)}"${bb}>${licon(isOpen?"chevron-down":"chevron-right")}${licon(n.kind==="group"?"rows-3":eIcon(e))}<span class="tt">${esc(n.kind==="group"?n.label:elName(e).split(" · ")[0])}</span><span class="ts">${kids.length}</span></div>${isOpen?`<ul>${kids.map(row).join("")}</ul>`:""}</li>`;
    if(n.kind==="part"&&e)return`<li><div class="ec itpart tn${e.ref===S.ref?" sel":""}" data-ref="${esc(e.ref)}"${bb}>${licon(eIcon(e))}<span class="tt">${esc(elName(e).split(" · ")[0])}</span><span class="ts">${esc(size(e))}${e.open?` · ${e.open} open`:""}</span></div></li>`;
    return`<li><div class="tn blk r-${esc(n.role)}${n.box?"":" nobox"}" data-bref="${esc(n.ref||"")}" data-brow="${esc(n.row||"")}" data-bbox="${n.box?n.box.join(","):""}">${licon(BI[n.role]||"text")}<span class="tt">${esc(n.label)}</span></div></li>`};
  const its=(pv.items||[]).filter(i=>!i.furniture&&!i.within);
  return`<div class="items tree">${its.length?`<div class="tcap">${licon("bookmark")}<span>${its.map(i=>esc(i.title)).join(" · ")}</span></div>`:""}<ul>${T.map(row).join("")}</ul></div>`}
/* The parts of the page as a picture: the page in small with each part where it is printed, coloured by what it is; a group is an
   outline round what it holds. The same tree as the scan and the document; a click here goes to the same place in both. */
function treeMapHtml(pv){const T=pv.tree||[];if(!T.length)return"";const W=1000,H=Math.round(1000*(pv.height_pt||1414)/(pv.width_pt||1000));
  const open=new Set(S.treeOpen||[]),kc=n=>n.kind==="group"?"g":n.kind==="part"?(/foot|note/.test(n.role||"")?"n":/head/.test(n.role||"")?"h":n.role==="figure"?"f":"t"):(/foot/.test(n.role||"")?"n":/head|page-number/.test(n.role||"")?"h":n.role==="heading"?"hd":"p");
  const cnt={};const y=v=>v*H/1000;
  const draw=(n,d)=>{if(!n.box)return"";const [x0,y0,x1,y1]=n.box,k=kc(n),kids=n.children||[];cnt[k]=(cnt[k]||0)+1;
    const sel=n.kind==="part"&&n.ref===S.ref,on=open.has(n.id);
    const at=`data-node="${esc(n.id)}" x="${x0.toFixed(0)}" y="${y(y0).toFixed(0)}" width="${Math.max(6,x1-x0).toFixed(0)}" height="${Math.max(5,y(y1-y0)).toFixed(0)}"`;
    if(n.kind==="group"||kids.length)return`<rect class="mg${on?" on":""}" ${at} rx="10"/>${kids.map(c=>draw(c,d+1)).join("")}`;
    if(k==="t"){const rows=Math.max(2,Math.min(9,Math.round(y(y1-y0)/26)));let ln="";for(let i=1;i<rows;i++){const yy=y(y0)+i*y(y1-y0)/rows;ln+=`<line x1="${x0+8}" x2="${x1-8}" y1="${yy.toFixed(0)}" y2="${yy.toFixed(0)}"/>`}
      return`<g class="mt${sel?" sel":""}${on?" on":""}"><rect ${at} rx="6"/>${ln}</g>`}
    return`<rect class="mb k-${k}${sel?" sel":""}${on?" on":""}" ${at} rx="4"/>`};
  const body=T.map(n=>draw(n,0)).join("");
  const chip=(k,ic,one,many)=>cnt[k]?`<span class="mc k-${k}">${licon(ic)}<b>${cnt[k]}</b>${cnt[k]===1?one:many}</span>`:"";
  const its=(pv.items||[]).filter(i=>!i.furniture&&!i.within);
  return`<div class="pmap"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="the parts of the page">
      ${($("#img")&&$("#img").getAttribute("src"))?`<image href="${esc($("#img").getAttribute("src"))}" x="0" y="0" width="${W}" height="${H}" preserveAspectRatio="none"/>`:""}${body}</svg>
    <div class="pleg">${its.length?`<div class="pt">${licon("bookmark")}<span>${its.map(i=>esc(i.title)).join(" · ")}</span></div>`:""}
      <div class="pcs">${chip("g","rows-3","group","groups")}${chip("t","table-2","table","tables")}${chip("f","image","figure","figures")}${chip("hd","bookmark","heading","headings")}${chip("p","text","paragraph","paragraphs")}${chip("n","asterisk","note","notes")}${chip("h","panel-top","page head","page heads")}</div>
      <div class="phint"><span>Click a part: the scan and the page below go to it.</span></div></div></div>`}
/* a floating tray opens on a click as well as under the pointer, and shuts on a click elsewhere */
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest("#att .anav [data-an]");if(!b)return;e.preventDefault();e.stopPropagation();
  attStep(+b.dataset.an)},true);
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest("#att .atabs [data-av]");if(!b)return;e.preventDefault();e.stopPropagation();attSwitch(b.dataset.av)},true);
document.addEventListener("click",e=>{if(e.target.closest&&e.target.closest("#att .anav,#att .atabs"))return;const h=e.target.closest&&e.target.closest("#right.ondoc #tabPg .pgv>.sec .shd"),sec=h&&h.closest(".sec");if(!sec)return;
  if(sec.classList.contains("s-att")){S.attTrayShut=!S.attTrayShut;sec.classList.toggle("shut",S.attTrayShut);try{localStorage.setItem("diga.attShut",S.attTrayShut?"1":"")}catch(_){}}else sec.classList.toggle("open")});
try{S.attTrayShut=!!localStorage.getItem("diga.attShut")}catch(_){}
/* where the scan ends and the document begins (the splitter moves): the floating parts over the scan are placed from it */
function scanEdge(){const r=$("#right");if(!r)return;document.documentElement.style.setProperty("--scanR",Math.round(r.getBoundingClientRect().left)+"px")}
addEventListener("resize",scanEdge);try{new ResizeObserver(scanEdge).observe($("#right"))}catch(_){}
function mapNodeGo(id){return goNode(id,{from:"map"})}
document.addEventListener("click",e=>{const r=e.target.closest&&e.target.closest(".pmap [data-node]");if(r){e.stopPropagation();mapNodeGo(r.dataset.node)}},true);
document.addEventListener("mouseover",e=>{const r=e.target.closest&&e.target.closest(".pmap [data-node]");if(!r){if(S._mapHov){S._mapHov=null;$("#hv").style.display="none"}return}
  if(S._mapHov===r.dataset.node)return;S._mapHov=r.dataset.node;const n=treeNode(r.dataset.node);if(n&&n.box)band("#hv",n.box)});
function itemsHtml(pv){if((pv.tree||[]).length)return treeMapHtml(pv);const all=pv.items||[],its=all.filter(i=>!i.furniture&&!i.within),fur=all.filter(i=>i.furniture&&!i.within);if(!its.length&&!fur.length)return"";
  const where=it=>(it.from?`<span class="itf">from pdf ${it.from}</span>`:"")+(it.on?`<span class="itf">goes on at pdf ${it.on}</span>`:"");
  const path=it=>(it.parents||[]).slice().reverse().map(p=>`<span class="itp">${esc(p.title)}</span>`).join(" › ");
  const open=all.find(i=>i.id===S.itemSel),size=e=>!e?"":e.kind==="table"||e.cols>1?`${e.rows} rows, ${e.cols} columns`:`${e.rows} line${e.rows===1?"":"s"}`;   /* an implicit item: one element, in no item */
  /* the page's parts as a tree: an icon for what each thing is, its parts and what is inside them under it */
  const eIcon=(e,role)=>{const r=String(role||e&&e.role||"").toLowerCase(),k=e?e.kind:"";
    return/foot|note/.test(r)?"asterisk":/head|running|page/.test(r)?"panel-top":/form|figure|picture|diagram|image/.test(r)||k==="figure"?"image":k==="table"?"table-2":k==="map"?"map":"text"};
  const iIcon=it=>it.furniture?"panel-top":it.parts.length===1?eIcon(pv.elements.find(x=>x.ref===it.parts[0].ref),it.parts[0].role):"bookmark";
  const chain=itemChain(),openBtn=(ref,e)=>`<button type="button" class="topen" data-open="${esc(ref)}" data-tip="Open the ${e&&e.kind==="table"?"table":"text"}">${licon("chevron-right")}</button>`;
  const kidRow=k=>`<li><div class="itc tn kid${chain.includes(k.id)?" sel":""}" data-item="${k.id}">${licon("rows-3")}<span class="tt">${esc(k.title)}</span><span class="ts">${k.parts[0]&&k.parts[0].rows?k.parts[0].rows.length+" rows":""}</span></div></li>`;
  /* R72: a text's blocks (paragraphs, headings, the running head …) under it: an icon for what each is and its first words */
  const BI={heading:"bookmark","running-head":"panel-top","page-number":"file","running-foot":"panel-top",footnote:"asterisk",display:"sigma",example:"pen-tool",answer:"circle-check",caption:"image",aside:"panel-left"};
  const blkTally=e=>{const B=(e&&e.blocks||[]).filter(b=>b.role!=="line"&&b.role!=="table");if(B.length<2&&!(B[0]&&B[0].role!=="paragraph"))return"";const n={};for(const b of B)n[b.role]=(n[b.role]||0)+1;
    return Object.entries(n).map(([r,k])=>`${k} ${r.replace("-"," ")}${k>1&&!/s$/.test(r)?"s":""}`).join(", ")};
  const heldRow=x=>`<li><div class="ec itpart tn held${x.ref===S.ref?" sel":""}" data-ref="${esc(x.ref)}">${licon(eIcon(x))}<span class="tt">${esc(elName(x).split(" · ")[0])}</span><span class="ts">${esc(size(x))}${x.open?` · ${x.open} open`:""}</span>${openBtn(x.ref,x)}</div></li>`;
  const blkRows=e=>{const all0=(e&&e.blocks||[]).filter(b=>b.role!=="line");
    if(e&&e.structure_from==="reading"){   /* as read: the order, the column of each block, each table where it stands */
      const one=b=>{const x=b.role==="table"&&b.part&&pv.elements.find(y=>y.ref===b.part);
        return x?heldRow(x):`<li><div class="tn blk r-${esc(b.role)}${b.box?"":" nobox"}" data-bref="${esc(e.ref)}" data-brow="${esc(b.row)}" data-bbox="${b.box?b.box.join(","):""}">${licon(BI[b.role]||(b.role==="table"?"table-2":"text"))}<span class="tt">${esc(b.role==="table"?"a table no part holds yet":b.text)}</span></div></li>`};
      /* the nesting as read: each block under the groups the reading put it in, whatever they are and however deep */
      const root={kids:[]};for(const b of all0){let n=root;for(const g of b.path||[]){let k=n.kids[n.kids.length-1];
          if(!k||!k.group||k.label!==g.label){k={group:true,label:g.label,box:g.box,kids:[]};n.kids.push(k)}n=k}n.kids.push({b})}
      const draw=n=>n.kids.map(k=>k.group?`<li><div class="tn colh"${k.box?` data-bbox="${k.box.join(",")}"`:""}>${licon("rows-3")}<span class="tt">${esc(k.label)}</span><span class="ts">${k.kids.length}</span></div><ul class="blks">${draw(k)}</ul></li>`:one(k.b)).join("");
      const out=[draw(root)];
      return`<ul class="blks">${out.join("")}</ul>`}
    const B=all0.filter(b=>b.role!=="table"),H=(e&&e.holds||[]).map(r=>pv.elements.find(x=>x.ref===r)).filter(Boolean);
    if(H.length){const kids=B.map(b=>({y:b.box?b.box[1]:1e6,b})).concat(H.map(x=>({y:x.box?x.box[1]:1e6,x}))).sort((a,c)=>a.y-c.y);
      return`<ul class="blks">${kids.map(k=>k.x?heldRow(k.x):`<li><div class="tn blk r-${esc(k.b.role)}${k.b.box?"":" nobox"}" data-bref="${esc(e.ref)}" data-brow="${esc(k.b.row)}" data-bbox="${k.b.box?k.b.box.join(","):""}">${licon(BI[k.b.role]||"text")}<span class="tt">${esc(k.b.text)}</span></div></li>`).join("")}</ul>`}
    if(B.length<2&&!(B[0]&&B[0].role!=="paragraph"))return"";
    return`<ul class="blks">${B.map(b=>`<li><div class="tn blk r-${esc(b.role)}${b.box?"":" nobox"}" data-bref="${esc(e.ref)}" data-brow="${esc(b.row)}" data-bbox="${b.box?b.box.join(","):""}" data-tip="${esc(`${b.role.replace("-"," ")}, ${b.lines} printed line${b.lines===1?"":"s"}${b.box?"":": not placed on the scan yet"}`)}">${licon(BI[b.role]||"text")}<span class="tt">${esc(b.text)}</span></div></li>`).join("")}</ul>`};
  const leaf=(it,p)=>{const e=pv.elements.find(x=>x.ref===p.ref),inside=all.filter(i=>i.within===it.id&&i.parts.some(q=>q.ref===p.ref)),o=e&&e.open||0,shown=chain.includes(it.id);
    return`<li><div class="ec itpart tn${p.ref===S.ref&&shown?" sel":""}" data-ref="${esc(p.ref)}">${licon(eIcon(e,p.role))}<span class="tt">${esc(e&&e.kind==="table"&&e.role==="table"&&e.name?elName(e).split(" · ")[0]:String(p.role||"").trim()||(e?(e.role||e.kind):"part"))}</span><span class="ts">${esc(blkTally(e)||size(e))}${o?` · ${o} open`:""}${inside.length&&!shown?` · ${inside.length} ${esc(inside[0].kind||"block")}s inside`:""}</span>${openBtn(p.ref,e)}</div>
      ${inside.length&&shown?`<ul>${inside.map(kidRow).join("")}</ul>`:""}${shown||(e&&e.holds&&e.holds.length)?blkRows(e):""}</li>`};
  const node=it=>{const kidsAll=all.filter(i=>i.within===it.id),multi=it.parts.length>1,one=it.parts.length===1?pv.elements.find(x=>x.ref===it.parts[0].ref):null,shown=chain.includes(it.id);
    return`<li><div class="itc tn top${shown?" sel":""}" data-item="${it.id}">${licon(iIcon(it))}<span class="tt">${esc(it.title)}</span><span class="ts">${[one?esc(blkTally(one)||size(one)):"",one&&kidsAll.length&&!shown?`${kidsAll.length} ${esc(kidsAll[0].kind||"block")}s inside`:"",it.from?`from pdf ${it.from}`:"",it.on?`goes on at pdf ${it.on}`:""].filter(Boolean).join(" · ")}</span>${one?openBtn(one.ref,one):""}</div>
      ${multi?`<ul>${it.parts.filter(p=>{const x=pv.elements.find(y=>y.ref===p.ref);return!(x&&x.inside&&it.parts.some(q=>q.ref===x.inside))}).map(p=>leaf(it,p)).join("")}</ul>`:one&&kidsAll.length&&shown?`<ul>${kidsAll.map(kidRow).join("")}</ul>`:""}${!multi&&one&&shown?blkRows(one):""}</li>`};
  return`<div class="items tree"><ul>${its.map(node).join("")}${fur.map(node).join("")}</ul></div>`}
function itemChain(){const its=(S.pv&&S.pv.items)||[],out=[];let id=S.itemSel;while(id&&!out.includes(id)){out.push(id);const it=its.find(i=>i.id===id);id=it&&it.within}return out}
function itemRows(ref){const it=S.itemSel&&((S.pv&&S.pv.items)||[]).find(i=>i.id===S.itemSel),ps=it?it.parts.filter(p=>p.rows&&p.ref===ref):[];return ps.length?new Set(ps.flatMap(p=>p.rows)):null}
function itemToRow(row){const go=()=>{const x=$("#tw")&&$("#tw").querySelector(`[data-row="${CSS.escape(row)}"]`);if(!x)return;const tw=$("#tw"),hd=tw.querySelector("thead");x.scrollIntoView({block:"start",inline:"nearest"});tw.scrollTop-=(hd?hd.offsetHeight:0)+6};go();setTimeout(go,300);setTimeout(go,800)}
function itemOpen(id,o={}){S.itemSel=id;const it=(S.pv.items||[]).find(i=>i.id===id);renderBoxes();renderPageTab();renderChips();if(S.tab!=="pg")setTab("pg");
  const rp=it&&it.parts.length===1&&it.parts[0].rows?it.parts[0]:null;
  if(rp){(S.ref!==rp.ref?selectEl(rp.ref,{pan:false}):Promise.resolve()).then(()=>{S._itemDrawn=null;renderBoxes();itemToRow(rp.rows[0])})}   /* a block of rows: its table, at its first row */
  else if(it&&it.parts.length===1&&S.ref!==it.parts[0].ref)selectEl(it.parts[0].ref,{user:true,pan:false});   /* one part: open on it, its cells or lines */
  if(it&&it.box&&o.pan!==false)showSpot(it.box);status(it?`${it.title}: ${it.parts.length} part${it.parts.length===1?"":"s"} on this page (Esc: back to the page's items)`:"")}
function itemClose(){if(!S.itemSel)return false;const up=((S.pv&&S.pv.items)||[]).find(i=>i.id===S.itemSel);if(up&&up.within){itemOpen(up.within);return true}S.itemSel=null;renderBoxes();renderPageTab();renderChips();setTab("pg");return true}
/* a hover uses the ONE FOCUS (focusSet: the page dimmed round it, the ring on its halo, pulsing on arrival) while the pointer stays;
   what was in focus before comes back after */
let HOV=null;
function hoverFocus(id,boxes){boxes=(boxes||[]).filter(b=>b&&b.length===4);if(!boxes.length){hoverEnd();return}
  if(S.focus&&S.focus.id===id)return;if(!HOV)HOV={prev:S.focus&&!S.focus.hover?S.focus:null,view:[S.zoom,S.tx,S.ty]};
  focusSet({id,page:S.page,boxes,tag:false,hover:true},{scroll:false});
  clearTimeout(HOV.t);HOV.t=setTimeout(()=>{if(!HOV||!S.focus||S.focus.id!==id)return;const u=uniBox(boxes);   /* the pointer stayed: glide to it */
    const w=u[2]-u[0],h=u[3]-u[1];
    if(w*h>60000)showBox(u,.05);                       /* a big part (a table, a column): fit it */
    else if(h<=30&&w<=160)hoverClose(u);               /* a figure, a word, a short line: close enough to read it */
    else showBox([u[0]-w*.15,u[1]-h*.6,u[2]+w*.15,u[3]+h*.6].map((v,i)=>i<2?Math.max(0,v):Math.min(1000,v)),.04)},220)}   /* a line or a small block: itself with a little round it */
/* close on a small place: its print about 46px tall on screen (never further than 3x the page fit), centred */
function hoverClose(b){if(!S.pv||!b)return;const W=S.fitW,H=S.fitW*S.pv.height_pt/S.pv.width_pt,h=Math.max(1,(b[3]-b[1])/1000*H);
  flyTo(Math.max(3,Math.min(10,46/h)),(b[0]+b[2])/2000*W,(b[1]+b[3])/2000*H)}
function hoverEnd(o={}){if(!HOV)return;const p=HOV.prev,v=HOV.view;clearTimeout(HOV.t);HOV=null;
  if(S.focus&&S.focus.hover){if(p)focusSet(p,{scroll:false});else focusClear()}
  if(o.back!==false&&v&&S.pv){const W=S.fitW,vw=view.clientWidth,vh=view.clientHeight;flyTo(v[0],(vw/2-v[1])/v[0],(vh/2-v[2])/v[0])}}   /* back to where the view was */
function partHover(ref){if(!ref||!S.pv){return}const e=S.pv.elements.find(x=>x.ref===ref),b=e&&e.box;if(b&&b.length===4)hoverFocus("hov:"+ref,[b])}
function itemHover(id,on){document.querySelectorAll(`#ov .box[data-item="${id}"]`).forEach(b=>b.classList.toggle("hi",on));
  document.querySelectorAll(`#tabPg .itc[data-item="${id}"]`).forEach(c=>c.classList.toggle("hi",on))}
function pgMainPart(){const pv=S.pv;if(!pv||S.ref||S.tab!=="pg")return;const main=pv.elements.filter(e=>!e.scratch);if(!main.length)return;
  const big=main.filter(e=>e.kind==="table"&&!/head|foot/i.test(e.element)).sort((a,b)=>(b.rows*b.cols)-(a.rows*a.cols))[0]||main.find(e=>!/head|foot/i.test(e.element))||main[0],n=pv.page;
  setTimeout(()=>{if(!S.ref&&S.page===n&&S.tab==="pg")selectEl(big.ref,{pan:false})},0)}
async function renderPageTab(){
  const pv=S.pv;if(!pv)return;const box=$("#tabPg"),els=pv.elements,main=els.filter(e=>!e.scratch),scr=els.filter(e=>e.scratch);
  const nc=r=>S.notes.filter(n=>n.open&&n.ref===r).length;
  /* one screen: with no part in view yet, the page's main part (its largest table, else its first text) shows under the page view;
     nothing is picked on the scan by this */
  pgMainPart();
  const nTop=(pv.items||[]).filter(i=>!i.within).length,tree=itemsHtml(pv);
  box.innerHTML=`<div class="pgv"><section id="att" class="sec s-att"></section>`+
    (tree?`<section class="sec s-parts"><div class="shd"><h3>Parts</h3><span class="sn">${nTop}</span></div>${tree}</section>`:"")+
    `<section id="cov" class="sec s-cov" hidden></section><section id="lout" class="sec s-lout"></section></div>`;attRender();
  const n=S.page;let c;const A=S.attP&&await S.attP.catch(()=>null);   /* the attention list brings the page's coverage along */
  if(A&&A.page===n&&A.coverage)c=A.coverage;else{try{c=await api("/api/coverage",{slug:S.slug,page:n})}catch(e){c={error:e.message,left_out:[]}}}
  if(S.page!==n)return;S.cov=c;{const u=c.available?(c.unheld||[]).length:0;c.page=n;pv._unheld=u;if(!u&&S.tab==="pg"&&!(pv.items||[]).length)setTab("el");renderChips()}const t=$("#cov");if(!t)return;
  let r="",right="";
  if(c.error)r=`<p class="warn">${esc(c.error)}</p>`;
  else if(!c.available)r=`<p class="q">${esc(c.why)}</p>`;
  else{const p=c.percent;right=p!=null?`${p}%`:"";
    r=(p!=null?`<div class="bar"><i style="width:${p}%"></i></div>`:"")+
      `<p class="q">${c.found!=null?`${c.found} of ${c.words} printed words are in a table or text`:esc(c.summary)}${c.unheld.length?`; ${c.unheld.length} line${c.unheld.length===1?" is":"s are"} not:`:"; every printed line is held."}</p>`+
      c.unheld.map(u=>`<div class="ul row" data-y="${u.y}" data-tip="${esc(esc(u.text))}">${amark("line")}<span class="t">${esc(u.text)}</span><span class="y">${Math.round(u.y/10)}% down</span></div>`).join("")+
      (c.note?`<p class="q">${esc(c.note)}</p>`:"")}
  /* how much of the print is held is one fact beside the parts (the lines not held are already among what is to check); the book's
     notes on what it leaves out on purpose are folded: they are about ranges of pages, read when wanted */
  t.innerHTML="";t.hidden=true;
  const sn=document.querySelector("#tabPg .s-parts .shd .sn");
  if(sn&&c.available&&c.percent!=null){sn.innerHTML=`${esc(sn.textContent.trim())} · <span data-tip="${esc(esc(`${c.found} of ${c.words} printed words are in a table or text`+(c.unheld.length?`; ${c.unheld.length} line${c.unheld.length===1?"":"s"} not (listed under To check)`:"")))}">${c.percent}% of the print held</span>`}
  const lo=c.left_out||[];
  $("#lout").innerHTML=lo.length?`<details class="lod"><summary>${lo.length} note${lo.length===1?"":"s"} of the book on what it leaves out on purpose</summary>`+lo.map(x=>{const m=String(x).match(/^(.{3,80}?)(?::|\s[-–—]\s|;)\s*(.*)$/);
    return`<p class="q lo2">${m?`<b>${esc(m[1])}</b>: ${esc(m[2])}`:esc(x)}</p>`}).join("")+`</details>`:"";
  const go=(y,tx)=>{focusSet({id:"pgline:"+S.page+"/"+y,page:S.page,boxes:[[30,Math.max(0,y-8),970,Math.min(1000,y+8)]],tag:false,label:`printed, not held: ${tx||""}`});showBox([0,Math.max(0,y-60),1000,Math.min(1000,y+60)],.02)};
  t.querySelectorAll("[data-y]").forEach(h=>h.onclick=()=>go(+h.dataset.y,(h.querySelector(".t")||h).textContent));
}
