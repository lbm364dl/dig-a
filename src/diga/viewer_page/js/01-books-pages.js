/* ---------------- books and pages ---------------- */
/* a book's name in words: "indisch-verslag-1940" reads "Indisch verslag 1940" */
function bookWords(slug){const w=String(slug).replace(/-p(\d+)$/," part $1").split("-");const t=w.join(" ");return t.charAt(0).toUpperCase()+t.slice(1)}
async function loadBooks(){
  const j=await api("/api/books");S.books=j.books;
  const read=S.books.filter(b=>b.elements_on_disk),rest=S.books.filter(b=>!b.elements_on_disk),opt=b=>`<option value="${esc(b.slug)}">${esc(bookWords(b.slug))}</option>`;
  $("#bookSel").innerHTML=`<optgroup label="Being read">${read.map(opt).join("")}</optgroup>`+(rest.length?`<optgroup label="Not started">${rest.map(opt).join("")}</optgroup>`:"");
}
/* counted page by page on the server: asked again every few seconds until every page is counted */
function bookToCheck(slug){api("/api/tocheck",{slug}).then(j=>{if(S.slug!==slug||!S.book)return;/* one count for the reviewer: what nobody has answered and what an agent proposes a value for (R153) */
    const cp=j.confirm_pages||{};j.total=(j.total||0)+(j.confirm_total||0);j.confirm_total=0;for(const k of Object.keys(cp))j.pages[k]=(+j.pages[k]||0)+(+cp[k]||0);j.confirm_pages={};j.pages_with=Object.values(j.pages).filter(x=>+x>0).length;
    S.book.chk=j;for(const p of S.book.pages)p.chk=+(j.pages[p.pdf]||0);renderBookCard();
    if(document.body.classList.contains("drawer")||j.done)renderPages();if(!j.done)setTimeout(()=>bookToCheck(slug),3000)}).catch(()=>{})}
async function openBook(slug,keepPage){if(slug!==S.slug)focusClear();
  S.slug=slug;$("#bookSel").value=slug;$("#bookName").textContent=bookWords(slug);status("loading "+slug+" ...");
  S.book=await api("/api/book",{slug});S.sig=S.book.sig;status("");
  renderBookCard();renderPages();loadNotes();
  /* what waits for a person on every page, counted as each page's own "To check" counts it; it arrives after the book (it reads every page) */
  if(!window.DIGA_STATIC)bookToCheck(slug);
  else if(S.book.chk){for(const p of S.book.pages)p.chk=+(p.chk||0);renderBookCard();renderPages()}   /* published: counted when the site was built */
  if(!keepPage){const first=S.book.pages.find(p=>p.n>0)||S.book.pages.find(p=>p.map)||S.book.pages[0];await openPage(first.pdf)}
}
function renderBookCard(){
  const b=S.book,t=b.totals,u=b.units;
  const pct=Math.round(100*b.pages_read/b.pdf_pages);
  $("#bookT").textContent=b.title;$("#bookT").dataset.tip=esc(b.title);
  const more=`${t.elements} tables and texts${u?`<br>${u.done||0} of ${u.total} units done`:""}<br>${t.open} open doubts, ${t.held} held digits, ${t.misprints} misprints kept`;
  const k=b.chk,chk=k?(k.total?`<button type="button" class="bchk" data-f="issues" data-tip="What waits for you in the whole book, counted as each page's To check list counts it. Click to show only those pages; <kbd>[</kbd> <kbd>]</kbd> step through them">${k.total} to check on ${k.pages_with} page${k.pages_with===1?"":"s"}</button>`:k.done?`<span class="bchk none">${licon("circle-check")}Nothing to check in this book</span>`:""):"";
  const cnt=k&&!k.done?`<span class="bchk wait">counting what is to check: ${k.seen} of ${k.of} pages …</span>`:!k?`<span class="bchk wait">counting what is to check …</span>`:"";
  /* the same count at the top, beside the book's name, where it is seen without opening the page list */
  {const h=$("#bookChk");if(h){const st=window.DIGA_STATIC;h.hidden=!!st||!k;if(k&&!st){h.className="bkchk"+(k.total?"":" none")+(k.done?"":" wait");
    h.innerHTML=k.total?`<b>${k.total}</b> to check${k.done?"":" …"}`:k.done?`${licon("circle-check")}nothing to check`:`counting ${k.seen}/${k.of} …`;
    h.dataset.tip=k.total?`${k.total} thing${k.total===1?"":"s"} to check on ${k.pages_with} page${k.pages_with===1?"":"s"} of this book${k.done?"":` (counted ${k.seen} of ${k.of} pages so far)`}. Click: the page list with only those pages; <kbd>[</kbd> <kbd>]</kbd> step through them`:k.done?"Nothing waits for you in this book":"Counting what waits for you in this book"}}}
  $("#bookCard").innerHTML=`<div class="prog" data-tip="${esc(more)}"><span>${b.pages_read} of ${b.pdf_pages} pages read</span><i style="--p:${pct}%"></i></div>${window.DIGA_STATIC?"":chk+cnt}`;
}
function pageFilter(p,f){
  switch(f){case"read":return p.n>0;case"unread":return p.n===0;case"open":return p.open>0;case"held":return p.held>0;case"big":return p.big>0;
   case"mis":return p.misprints>0;case"ocr":return p.ocr>0;case"issues":if(S.book&&S.book.chk)return p.chk>0;return p.open>0||p.held>0||p.big>0||p.ocr>0||!!notesByPage()[p.pdf];case"cmt":return !!notesByPage()[p.pdf];case"map":return !!p.map;default:return true}
}
/* what each badge means, said once and used everywhere */
const BADGE={open:n=>`${n} open doubt${n===1?"":"s"}: a value someone questioned and nobody has settled yet`,
  held:n=>`${n} held cell${n===1?"":"s"}: digits the scan does not show clearly, kept with ?`,
  mis:n=>`${n} misprint${n===1?"":"s"} kept: the book prints a wrong figure; dig-a keeps it, with a note`,
  big:n=>`${n} element${n===1?"":"s"} with big repairs: many cells changed since the first reading`,
  cmt:n=>`${n} open comment${n===1?"":"s"} left in the viewer`,
  ocr:n=>`${n} figure${n===1?"":"s"} the page's OCR reads otherwise, not yet checked against the print`,
  old:n=>`${n} element${n===1?"":"s"} with boxes made before the latest improvements: they are redone when the page is pinned again`};
const badge=(k,n,label)=>n?`<span class="bd ${k}" data-tip="${esc(BADGE[k](n))}">${label??n}</span>`:"";
const FILTERS=[["all","All"],["issues","Anything to check"],["open","Doubts"],["held","Held digits"],["mis","Misprints"],["big","Big repairs"],["ocr","OCR differs"],["cmt","Comments"],["unread","Not read"],["read","Read"],["map","Maps"]];
function renderFilters(){
  /* one row: how far the reading is, then "To check" (any of the things below), which opens a short menu of what to check */
  const n=k=>S.book.pages.filter(p=>pageFilter(p,k)).length,on=k=>S.filter===k;
  const btn=([k,l])=>{const c=k==="all"?S.book.pdf_pages:n(k);return`<button data-f="${k}" class="${on(k)?"on":""}" aria-pressed="${on(k)}"${!c&&!on(k)?" disabled":""}>${l}<span>${c}</span></button>`};
  const L1=[["all","All"],["read","Read"],["unread","Not read"],...((S.book.maps||[]).length?[["map","Maps"]]:[])];
  const CHK=[["issues","Anything"],["open","Doubts"],["held","Held digits"],["mis","Misprints"],["big","Repairs"],["ocr","OCR differs"],["cmt","Comments"]];
  const cur=CHK.find(([k])=>on(k)),cn=cur?n(cur[0]):n("issues");
  $("#filters").innerHTML=`<div class="fl">${L1.map(btn).join("")}
    <span class="chkm"><button class="chkb${cur?" on":""}" data-chk="1" aria-haspopup="menu" aria-expanded="${!!S.chkOpen}">${cur&&cur[0]!=="issues"?esc(cur[1]):"To check"}<span class="w">${cn}</span>${licon("chevron-down")}</button>
    ${S.chkOpen?`<div class="chkmenu" role="menu">${CHK.map(([k,l])=>{const c=n(k);return`<button role="menuitemradio" aria-checked="${on(k)}" data-f="${k}" class="${on(k)?"on":""}"${!c?" disabled":""}><span>${l}</span><span class="c">${c}</span></button>`}).join("")}</div>`:""}</span></div>`;
  const f=$("#fcount");f.textContent=S.filter==="all"?"":FILTERS.find(x=>x[0]===S.filter)[1];f.classList.toggle("on",S.filter!=="all");
  $("#drawerBtn").dataset.tip=S.filter==="all"?"Pages of this book  <kbd>p</kbd>":`Pages: showing ${esc(FILTERS.find(x=>x[0]===S.filter)[1].toLowerCase())} only, and [ ] step through them  <kbd>p</kbd>`;
}
function renderPages(){
  const f=S.filter,box=$("#pages");renderFilters();
  const list=S.book.pages.filter(p=>pageFilter(p,f));S.list=list;
  const nc=notesByPage();
  /* a contact sheet: each page as a small picture, its number under it, and a mark for what waits on it */
  box.innerHTML=list.length?`<div class="sheet">${list.map(p=>{const c=nc[p.pdf]||0,what=[p.n?`${p.n} table${p.n===1?"":"s"} or text`:"not read yet",p.open?`${p.open} open doubt${p.open===1?"":"s"}`:"",p.held?`${p.held} held digit${p.held===1?"":"s"}`:"",p.chk?`<b>${p.chk} to check</b>`:"",p.ocr?`${p.ocr} figure${p.ocr===1?"":"s"} the OCR reads otherwise`:"",c?`${c} open comment${c===1?"":"s"}`:""].filter(Boolean).join("<br>");
    const a=(p.w&&p.h)?p.w/p.h:.72;
    return `<div class="pg th${p.n?"":" unread"}${p.pdf===S.page?" cur":""}" style="--a:${a.toFixed(3)}" data-p="${p.pdf}" role="button" tabindex="-1" aria-label="${p.printed?"page "+esc(p.printed):"pdf page "+p.pdf}">
     <span class="im">${p.open||c?`<span class="rib">${p.open?`<i class="d"></i>`:""}${c?`<i class="c"></i>`:""}</span>`:""}</span><span class="cap">${p.printed?esc(p.printed):p.pdf}${p.chk?`<b class="pchk">${p.chk}</b>`:""}</span></div>`}).join("")}</div>`
   :'<div class="pad dim">No page matches this filter. Choose All to see every page.</div>';
  thumbsWatch();listTo();
}
function drawer(open){open=open??!document.body.classList.contains("drawer");document.body.classList.toggle("drawer",open);
  $("#drawerBtn").setAttribute("aria-expanded",open);if(open){listTo(true);setTimeout(()=>{const b=$("#filters .on");if(b)b.focus({preventScroll:true})},60)}}
/* scroll only the page list to the current page (scrollIntoView would also shift the whole window, which hides overflow) */
/* thumbnails load as they scroll into view (set as a property, so the online copy maps them to its published files) */
let THO=null;
function thumbUrl(n){if(window.DIGA_STATIC&&S.book.published&&!S.book.published.includes(n))return null;return`/img?slug=${encodeURIComponent(S.slug)}&page=${n}&w=240`}
function thumbsWatch(){THO?.disconnect();THO=new IntersectionObserver(es=>{for(const e of es){if(!e.isIntersecting)continue;const t=e.target;THO.unobserve(t);const u=thumbUrl(+t.dataset.p);if(!u)continue;
    const im=new Image();im.alt="";im.decoding="async";im.onload=()=>t.querySelector(".im").prepend(im);im.src=u}},{root:$("#pages"),rootMargin:"400px 0px"});
  document.querySelectorAll("#pages .th").forEach(t=>THO.observe(t))}
/* hovering a page in the drawer shows it large in the free space beside the drawer: the thumbnail at once (already loaded),
   then a sharper picture; the size follows the page's shape and the room on screen */
{let bt=0,cur=0;const bp=$("#bigprev");
  const hide=()=>{clearTimeout(bt);cur=0;bp.hidden=true};
  $("#pages").addEventListener("mouseover",e=>{const t=e.target.closest(".th");if(!t){hide();return}const n=+t.dataset.p;if(n===cur)return;cur=n;clearTimeout(bt);
    bt=setTimeout(()=>{if(cur!==n)return;const r=S.book.pages[n-1]||{},L=$("#left").getBoundingClientRect(),room=innerWidth-L.right-16-12-22;if(room<260){bp.hidden=true;return}
      const row=S.book.pages[n-1]||{},sm=t.querySelector(".im img"),asp=sm&&sm.naturalWidth?sm.naturalHeight/sm.naturalWidth:(row.h||842)/(row.w||595),H=innerHeight-16-16-22-34,W=Math.min(room,H/asp),h=W*asp;
      bp.style.left=L.right+10+"px";const box=bp.querySelector(".im");box.style.width=W+"px";box.style.height=h+"px";
      const small=t.querySelector(".im img");box.replaceChildren();if(small){const c=small.cloneNode();c.className="lo";c.style.width="100%";c.style.height="100%";c.style.objectFit="contain";box.append(c)}
      const c=S.book.pages[n-1]||{},nc=notesByPage()[n]||0;
      bp.querySelector(".tx").innerHTML=`<b>${c.printed?"Page "+esc(c.printed):"Pdf page "+n}</b>${c.printed?`<span class="dim">pdf ${n}</span>`:""}<span class="w">${c.n?`${c.n} table${c.n===1?"":"s"} or text`:"not read yet"}</span>${c.open?`<span class="w d">${c.open} open doubt${c.open===1?"":"s"}</span>`:""}${c.held?`<span class="w">${c.held} held digit${c.held===1?"":"s"}</span>`:""}${c.ocr?`<span class="w">${c.ocr} figure${c.ocr===1?"":"s"} the OCR reads otherwise</span>`:""}${nc?`<span class="w">${nc} comment${nc===1?"":"s"}</span>`:""}`;
      bp.hidden=false;
      const u=thumbUrl(n);if(!u)return;const big=new Image();big.alt="";big.onload=()=>{if(cur===n)box.replaceChildren(big)};
      {const need=W*(devicePixelRatio||1);big.src=u.replace("&w=240","&w="+(WIDTHS.find(x=>x>=need*.9)||WIDTHS[WIDTHS.length-1]))}},110)});
  $("#pages").addEventListener("mouseleave",hide);$("#pages").addEventListener("scroll",hide,{passive:true});
  new MutationObserver(()=>{if(!document.body.classList.contains("drawer"))hide()}).observe(document.body,{attributes:true,attributeFilter:["class"]})}
function listTo(center){const box=$("#pages"),c=box&&box.querySelector(".cur");if(!c)return;const t=c.offsetTop-box.offsetTop,h=c.offsetHeight;
  if(center)box.scrollTop=t-box.clientHeight/2+h/2;else if(t<box.scrollTop)box.scrollTop=t;else if(t+h>box.scrollTop+box.clientHeight)box.scrollTop=t+h-box.clientHeight}
$("#drawerBtn").onclick=()=>drawer();$("#drawerX").onclick=()=>drawer(false);$("#scrim").onclick=()=>drawer(false);
document.addEventListener("click",e=>{if(S.chkOpen&&!e.target.closest(".chkm")){S.chkOpen=false;renderFilters()}});
$("#bookChk").addEventListener("click",()=>{if(!S.book||!S.book.chk||!S.book.chk.total)return;S.filter=S.filter==="issues"?"all":"issues";renderPages();drawer(S.filter==="issues")});
$("#bookCard").addEventListener("click",e=>{const b=e.target.closest("button[data-f]");if(!b)return;S.filter=S.filter===b.dataset.f?"all":b.dataset.f;renderPages();drawer(true)});
$("#filters").onclick=e=>{if(e.target.closest("[data-chk]")){S.chkOpen=!S.chkOpen;renderFilters();return}S.chkOpen=false;const b=e.target.closest("button[data-f]");if(!b)return;S.filter=b.dataset.f;renderPages()};
$("#pages").onclick=e=>{const r=e.target.closest(".pg");if(r){openPage(+r.dataset.p);if(!e.shiftKey)drawer(false)}};
$("#bookSel").onchange=e=>openBook(e.target.value);
$("#jump").onfocus=e=>e.target.select();
$("#jump").onblur=e=>{e.target.value=S.page||""};
$("#jump").onkeydown=e=>{if(e.key==="Escape"){e.target.blur();return}if(e.key!=="Enter")return;const v=e.target.value.trim().toLowerCase().replace(/^p\.?\s*/,"");if(!v)return;
  let hit=/^\d+$/.test(v)&&S.book.pages.find(p=>p.pdf===+v);
  const pr=S.book.pages.find(p=>p.printed&&String(p.printed).toLowerCase()===v);
  if(!hit||(pr&&e.shiftKey)||(/^p/i.test(e.target.value.trim())&&pr))hit=pr||hit;
  if(hit){openPage(hit.pdf);e.target.blur()}else status("no such page: "+v)};
function step(d){const l=S.list&&S.list.length?S.list:S.book.pages;const i=l.findIndex(p=>p.pdf===S.page);
  const j=i<0?l.findIndex(p=>p.pdf>S.page):i+d;if(l[Math.max(0,Math.min(l.length-1,j))])openPage(l[Math.max(0,Math.min(l.length-1,j))].pdf)}
$("#prev").onclick=()=>step(-1);$("#next").onclick=()=>step(1);

async function openPage(n,keepEl){
  if(n!==S.page){S.treeOpen=[];S._treeRef=null}
  if(!keepEl||n!==S.page)S.itemSel=null;   /* a page opens on its items, none open */
  if(S.page!==n)focusClear();S.page=n;S.cov=null;S.multi=[];renderMulti();hideBands();$("#cropwin").style.display="none";
  const row=S.book.pages[n-1];renderPagesCur();
  const pv=await api("/api/page",{slug:S.slug,page:n});
  /* the page's rough layer (the whole page as the OCR or the PDF's text layer read it) is kept for agents: never shown to a reader */
  pv.elements=pv.elements.filter(e=>!e.rough&&!e.held_by);S.pv=pv;if(S.ref&&keepEl&&!pv.elements.some(e=>e.ref===S.ref))S.ref=null;   /* a text the page's reading already holds is not a part beside it */
  attLoad(n);
  if(document.activeElement!==$("#jump"))$("#jump").value=n;
  $("#pgPrinted").innerHTML=pv.printed?`<span class="pl">page</span> <b>${esc(pv.printed)}</b>`:"";$("#pgTitle").textContent=`of ${S.book.pdf_pages}`;stripDraw();
  document.title=`${S.slug} pdf ${n}${pv.printed?" (p. "+pv.printed+")":""} - dig-a viewer`;
  renderNotes();
  fitPage();renderBoxes();renderLayout();renderChips();renderPageTab();
  await loadMap(n);if(S.page!==n)return;
  let target=keepEl&&pv.elements.find(e=>e.ref===S.ref);
  if(!target&&S.wantRef)target=pv.elements.find(e=>e.ref===S.wantRef);S.wantRef=null;
  const explicit=!!target;
  if(!target&&!(pv.items||[]).length)target=pv.elements.find(e=>e.kind==="table")||pv.elements[0];
  if(S.tab==="el")setTab("el");      /* the one layout (parts above, the open part below) whatever way the page was reached */
  docBuild();
  if(target){await selectEl(target.ref,{pan:true,user:explicit&&!keepEl});navLand()}else{navLand();if((pv.items||[]).length)setTab("pg");S.ref=null;S.el=null;S.cells=null;S.selCell=null;requestAnimationFrame(crossPreview);renderCells();fitPage();renderEl();setHash()}
}
function renderPagesCur(){document.querySelectorAll("#pages .pg").forEach(r=>r.classList.toggle("cur",+r.dataset.p===S.page));
  listTo()}

