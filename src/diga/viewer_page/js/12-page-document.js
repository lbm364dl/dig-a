/* what the book's legend says of the marks this table carries, said once under it (not only on hover) */
function meanList(d){const seen=new Map();for(const ms of Object.values(d.meanings||{}))for(const m of ms)if(!seen.has(m.entry||m.mark))seen.set(m.entry||m.mark,m);
  return seen.size?`<div class="mlist" aria-label="what the marks in this table mean">${[...seen.values()].map(meanChip).join("")}</div>`:""}
function docOn(){return S.tab==="pg"&&S.pv&&(S.pv.tree||[]).length>0}   /* one layout for every page that has parts, one part or twenty */
const DOC_IC={table:"table-2",head:"panel-top",notes:"asterisk",figure:"image",text:"text",heading:"bookmark","running-head":"panel-top","page-number":"file",footnote:"asterisk",display:"sigma"};
const docKind=e=>e.kind==="figure"?"figure":/foot|note/.test(e.role||"")?"notes":/head/.test(e.role||"")?"head":e.kind==="table"?"table":"text";
/* The document is the page's tree (pv.tree) written out: the same parts, in the order they are read, nested as they are nested.
   No order is worked out here. A group is a band holding what is inside it; a table stands where it stands between the paragraphs. */
async function docBuild(){const box=$("#doc");if(!box)return;const pv=S.pv;if(!pv){box.hidden=true;return}
  const key=S.slug+"|"+pv.page+"|"+pv.elements.map(e=>e.ref+"@"+e.version).join(",")+"|"+JSON.stringify((pv.tree||[]).map(n=>n.id+n.kind+(n.children||[]).length)),my=++DOC.n;
  if(DOC.key===key){docSync();return}
  DOC.key=key;DOC.page=pv.page;DOC.items=[];docHoldLive();
  const refs=new Set();(function walk(ns){for(const n of ns){if(n.ref)refs.add(n.ref);walk(n.children||[])}})(pv.tree||[]);
  const els=pv.elements.filter(e=>refs.has(e.ref));
  box.innerHTML=`<div class="dload">${els.length} parts …</div>`;
  const datas=await Promise.all(els.map(e=>api("/api/element",{slug:S.slug,ref:e.ref}).catch(()=>null)));
  if(my!==DOC.n||!S.pv||S.pv.page!==pv.page)return;
  const D=new Map(),PB=new Map();
  els.forEach((e,i)=>{const d=datas[i];if(!d)return;DOC.data.set(e.ref,d);D.set(e.ref,d);
    if(d.kind==="text"||(d.columns||[]).length===1){let html="";try{html=linesHtml(d,"settled")}catch(_){}
      const tmp=document.createElement("div");tmp.innerHTML=html;const m=new Map();
      for(const pb of tmp.querySelectorAll(".pb[data-blk]")){const b=(d.paras||[]).find(x=>x.id===pb.dataset.blk);if(b)m.set(b.rows[0],pb.outerHTML)}
      /* a text read as blocks is drawn a row a block: the block as the text view draws it (its marks, links, formulae), not its bare letters */
      if(!m.size)for(const ln of tmp.querySelectorAll(".ln[data-row]")){if(m.has(ln.dataset.row))continue;const tx=ln.querySelector(".tx");   /* only a text drawn a row a line: one drawn as paragraphs already holds every row in one of them */
        if(tx)m.set(ln.dataset.row,`<div class="pb ${[...ln.classList].filter(c=>c.startsWith("r-")).join(" ")}">${tx.innerHTML}</div>`)}
      PB.set(e.ref,{rows:m,whole:html})}});
  const items=[];
  /* lines of one part that the page's build places one after another (a heading's lines, a footnote a line) are that part once, with
     those lines: not the part drawn again for each line */
  const fold=ns=>{const out=[];for(const n of ns){const p=out[out.length-1];
    if(p&&p.kind==="part"&&n.kind==="part"&&p.ref===n.ref&&p.rows&&n.rows&&!(p.children||[]).length&&!(n.children||[]).length){
      const bs=[p.box,n.box].filter(Boolean);out[out.length-1]={...p,rows:[...new Set(p.rows.concat(n.rows))],box:bs.length?[Math.min(...bs.map(b=>b[0])),Math.min(...bs.map(b=>b[1])),Math.max(...bs.map(b=>b[2])),Math.max(...bs.map(b=>b[3]))]:null}}
    else out.push(n)}return out};
  const one=(n,depth)=>{const e=n.ref?pv.elements.find(x=>x.ref===n.ref):null,d=n.ref?D.get(n.ref):null,kids=n.children||[];
    if(n.kind==="group"||(n.kind==="part"&&kids.length)){items.push({group:true,node:n.id,name:n.kind==="group"?n.label:elName(e).split(" · ")[0],box:n.box,n:kids.length,ref:e?e.ref:"",inner:fold(kids).map(c=>one(c,depth+1)).join("")});
      const it=items[items.length-1];return`<section class="dg" data-i="${items.indexOf(it)}" data-node="${esc(n.id)}"><div class="dgh">${licon("rows-3")}<span>${esc(it.name)}</span><i>${it.n}</i></div><div class="dgb">${it.inner}</div></section>`}
    if(n.kind==="block"){const pb=PB.get(n.ref),html=pb&&pb.rows.get(n.row);const full=((e&&e.blocks||[]).find(b=>b.row===n.row)||{}).full||n.label;
      const it={ref:n.ref,row:n.row,blk:n.row,node:n.id,kind:DOC_IC[n.role]?n.role:"text",part:"text",name:BLAB[n.role]||n.role,box:n.box||null,text:true,role:n.role};items.push(it);
      return`<section class="ds tx r-${esc(n.role)}" data-i="${items.length-1}" data-ref="${esc(n.ref)}" data-row="${esc(n.row)}" data-node="${esc(n.id)}"><div class="dsb"><div class="dsp"><div class="lines paras">${html||`<div class="pb r-${esc(n.role)}">${esc(full)}</div>`}</div></div></div></section>`}
    if(!e||!d)return"";
    const k=docKind(e),name=elName(e).split(" · ")[0];
    if(d.kind==="text"||((d.columns||[]).length===1&&!(d.text&&d.text.figure))){const it={ref:e.ref,node:n.id,kind:k,part:k,name,box:e.box||null,text:true};items.push(it);
      const pbx=PB.get(e.ref)||{},body=n.rows?`<div class="lines paras">${(d.paras&&d.paras.length?d.paras.filter(b=>b.rows.some(r=>n.rows.includes(r))).map(b=>pbx.rows&&pbx.rows.get(b.rows[0])||""):n.rows.map(r=>pbx.rows&&pbx.rows.get(r)||"")).join("")}</div>`:pbx.whole||"";   /* some lines of a part printed here: those lines */
      return`<section class="ds tx k-${k}" data-i="${items.length-1}" data-ref="${esc(e.ref)}" data-node="${esc(n.id)}"${n.rows?` data-rows="${esc(n.rows.join(" "))}"`:""}><div class="dst k-${k}">${licon(DOC_IC[k]||"text")}<span>${esc(name)}</span></div><div class="dsb"><div class="dsp">${body}</div></div></section>`}
    /* a heading or a block of notes is stored as lines in columns: here it is written as it stands on the page (its lines, a note with
       its key, the columns side by side), not as a table of its storage. Chosen by the part's role alone. Each piece is its cell (its
       doubts, its marks, its card); the part picked, its table is put back live so a line can be corrected */
    if((k==="head"||k==="notes")&&d.kind==="table"&&d.columns.length>=2&&!(d.text&&d.text.figure)&&(d.placed_cols||[]).some(c=>c!=="key"&&d.rows.some(r=>String(r.cells[c]??"").trim()))){const it={ref:e.ref,node:n.id,kind:k,part:k,name,box:(n.rows&&n.box)||e.box||null,rows:d.rows.length,cols:d.columns.length,table:true,asp:true};items.push(it);
      /* what is drawn is what the page prints: the columns whose cells were placed on the scan. A column dig-a keeps for itself (the
         part a line is, a table's name) is said in the line's tooltip. A block of notes leads with its key column */
      const rs=d.rows.filter(r=>!n.rows||n.rows.includes(r.id)),ids=d.columns.map(c=>c.id),pc=new Set(d.placed_cols||[]);
      const lead=k==="notes"&&ids.includes("key")&&pc.has("key")?"key":null;
      const cols=ids.filter(c=>c!==lead&&pc.has(c)&&rs.some(r=>String(r.cells[c]??"").trim())),own=ids.filter(c=>c!==lead&&!pc.has(c));
      const piece=(r,c)=>{const v=r.cells[c],dz=d.doubts&&d.doubts[r.id+"|"+c];
        return`<span class="apt${dz?" dz":""}" data-cell="${esc(r.id+"|"+c)}"${dz?` data-tip="${esc(esc("a doubt is open on this: pick the part to see it"))}"`:""}>${v==null||v===""?"":cellHtml(d,r.id,c,v)}</span>`};
      const line=r=>`<div class="apl" data-row="${esc(r.id)}"${(t=>t?` data-tip="${esc(esc(t))}"`:"")(own.map(c=>String(r.cells[c]??"").trim()).filter(Boolean).join(" · "))}>${lead?`<span class="apk" data-cell="${esc(r.id+"|"+lead)}">${esc(String(r.cells[lead]??""))}</span>`:""}${cols.map(c=>piece(r,c)).join("")}</div>`;
      const open=e.open?`<span class="apo" data-tip="${esc(esc(`${e.open} doubt${e.open===1?"":"s"} open on this part: pick it to see them`))}">${e.open}</span>`:"";
      return`<section class="ds tb asp k-${k}" data-i="${items.length-1}" data-ref="${esc(e.ref)}" data-node="${esc(n.id)}"><div class="dsb"><div class="dsp asprint ${k==="notes"?"notes":"head"}" style="--apc:${cols.length}${lead?";--apk:1":""}">${open}${rs.map(line).join("")}</div></div></section>`}
    const dd=n.rows&&n.rows.length<d.rows.length?{...d,rows:d.rows.filter(r=>n.rows.includes(r.id))}:d;   /* some lines of a table part placed here: those lines */
    let html="";try{html=d.text&&d.text.figure?figureHtml(d):d.contents&&d.contents.structured?contentsHtml(d):tableHtml(dd,"settled")}catch(_){}
    const it={ref:e.ref,node:n.id,kind:k,part:k,name,box:(n.rows&&n.box)||e.box||null,rows:dd.rows.length,cols:d.columns.length,table:true};items.push(it);const big=it.rows>DOC_BIG;
    return`<section class="ds tb${big?" big":""} k-${k}" data-i="${items.length-1}" data-ref="${esc(e.ref)}" data-node="${esc(n.id)}"><div class="dst k-${k}">${licon(DOC_IC[k]||"table-2")}<span>${esc(name)}</span><i>${it.rows} × ${it.cols}</i></div>
      <div class="dsb"><div class="dsp">${html}</div>${meanList(d)}${big?`<button class="dsmore" type="button">${licon("chevron-down")}<span>all ${it.rows} lines</span></button>`:""}</div></section>`};
  /* the furniture at the head of the page (running heads, page number) on one line, as it is on the page */
  const T=pv.tree||[],isF=n=>n.kind==="block"&&/running-head|page-number|running-foot/.test(n.role||"");let h="",f=0;while(f<T.length&&isF(T[f]))f++;
  if(f)h+=`<div class="dfur">${T.slice(0,f).map(n=>{items.push({ref:n.ref,row:n.row,blk:n.row,node:n.id,kind:n.role,part:"head",name:BLAB[n.role],box:n.box,text:true,role:n.role});
    return`<span class="ds fur" data-i="${items.length-1}" data-ref="${esc(n.ref)}" data-row="${esc(n.row)}" data-node="${esc(n.id)}">${licon(DOC_IC[n.role]||"panel-top")}${esc(n.label)}</span>`}).join("")}</div>`;
  h+=fold(T.slice(f)).map(n=>one(n,0)).join("");
  /* said plainly when nobody has read how this page is built: what follows is its parts, not its reading order */
  if(T.length>1&&!pv.elements.some(e=>e.structure_from==="reading"))h=`<div class="dnote">The reading order of this page has not been read yet. What follows is its parts as they were extracted, in no particular order.</div>`+h;
  DOC.items=items;
  box.innerHTML=h?`<div class="sheet">${h}</div>`:`<div class="dload">nothing on this page yet</div>`;   /* a sheet of readable width, like the page it is */
  box.querySelectorAll(".dsp table.t").forEach(t=>t.classList.remove("dal"));
  docSync();
  if(!S.treeOpen.length){const top=()=>{if(DOC.key===key&&!S.treeOpen.length&&!S.selCell)box.scrollTop=0};top();requestAnimationFrame(top);setTimeout(top,350)}}   /* a page opens at its top */
function docHoldLive(){const el=$("#tabEl"),h=$("#docHold");if(el&&h&&el.parentNode!==h){h.appendChild(el)}document.querySelectorAll("#doc .ds.live").forEach(x=>x.classList.remove("live"))}
function docHome(){const el=$("#tabEl"),pg=$("#tabPg");if(el&&pg&&el.parentNode!==pg.parentNode)pg.parentNode.insertBefore(el,pg)}
/* the open part: a table is live in its own place in the document; a text is marked where its blocks are */
function docSync(o={}){const box=$("#doc");if(!box)return;const on=docOn();box.hidden=!on;$("#right").classList.toggle("ondoc",!!on);
  if(!on){docHome();return}
  box.querySelectorAll(".ds.on").forEach(x=>x.classList.remove("on"));
  const mine=[...box.querySelectorAll(`.ds[data-ref="${CSS.escape(S.ref||"")}"]`)];
  mine.forEach(x=>x.classList.add("on"));
  const tb=mine.find(x=>x.classList.contains("tb"));
  box.querySelectorAll(".dact").forEach(x=>x.remove());
  if(tb&&S.el&&S.el.ref===S.ref){const body=tb.querySelector(".dsb"),el=$("#tabEl");if(el.parentNode!==body){docHoldLive();body.appendChild(el)}tb.classList.add("live");requestAnimationFrame(()=>{if(!TZ.user)tzFit()});
    const cap=tb.querySelector(".dst");if(cap){const nc=(S.notes||[]).filter(n=>n.open&&n.ref===S.ref).length;
      cap.insertAdjacentHTML("beforeend",`<span class="dact"><button type="button" data-dact="hist">history</button><button type="button" data-dact="cm">comments${nc?` ${nc}`:""}</button></span>`)}}
  else docHoldLive();
  /* the document is scrolled by going to a part (goNode), nowhere else */}
$("#doc").addEventListener("click",e=>{const da=e.target.closest("[data-dact]");if(da){e.stopPropagation();setTab(da.dataset.dact);return}
  const gh=e.target.closest(".dgh");if(gh){e.stopPropagation();goNode(gh.parentNode.dataset.node,{from:"doc"});return}
  {const sec0=e.target.closest(".ds[data-node]");if(sec0&&!e.target.closest("#tabEl")&&!e.target.closest("[data-cite],.fnk,.tc-pg,button.cite,.dsmore,.dact")){e.stopPropagation();
    const n0=treeNode(sec0.dataset.node);if(n0&&!(n0.kind==="part"&&treeAt(n0.ref))){goNode(sec0.dataset.node,{from:"doc"});return}}}
  const m=e.target.closest(".dsmore");const sec=e.target.closest(".ds");if(!sec)return;
  if(e.target.closest("#tabEl"))return;                               /* inside the live table: its own clicks */
  if(e.target.closest("[data-cite],.fnk,.tc-pg,button.cite"))return;    /* a link to a footnote or a page */
  e.stopPropagation();const ref=sec.dataset.ref,it=DOC.items[+sec.dataset.i];
  if(it&&it.text&&it.row&&ref){const go=()=>{treeToRef(ref,it.row);renderBoxes();renderCells();renderPageTab();if(it.box)focusSet({id:"doc:"+ref+"|"+it.row,ref,page:S.page,boxes:[it.box],tag:false,label:it.name},{pan:true});box_mark(sec)};
    if(S.ref===ref)go();else selectEl(ref,{pan:false}).then(go);return}
  if(it&&it.text&&it.box){S.ref!==ref&&selectEl(ref,{pan:false,user:true});focusSet({id:"doc:"+ref+"|"+(it.blk||""),ref,page:S.page,boxes:[it.box],tag:false,label:it.name},{pan:true});
    box_mark(sec);return}
  selectEl(ref,{pan:true,user:true});void m});
function box_mark(sec){document.querySelectorAll("#doc .ds.pick").forEach(x=>x.classList.remove("pick"));sec.classList.add("pick")}
$("#doc").addEventListener("mouseover",e=>{const sec=e.target.closest(".ds");if(!sec||e.target.closest("#tabEl"))return;const it=DOC.items[+sec.dataset.i];
  document.querySelectorAll("#ov .box.hi").forEach(b=>b.classList.remove("hi"));
  if(it){document.querySelectorAll("#ov .box").forEach(b=>{if((b.dataset.refs||"").split(" ").includes(it.ref)&&!b.dataset.item)b.classList.add("hi")});
    if(it.text&&it.box)band("#hv",it.box);else $("#hv").style.display="none"}});
$("#doc").addEventListener("mouseleave",()=>{document.querySelectorAll("#ov .box.hi").forEach(b=>b.classList.remove("hi"));$("#hv").style.display="none"});
/* back and forth between a place and what it points to (a figure and its footnote on another page, a contents line and its table) */
S.nav=[];S.navFwd=[];
