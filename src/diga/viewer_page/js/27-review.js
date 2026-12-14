/* ---------------- the review inbox (R17): every comment, open doubt, held digit, misprint kept and printed line no cell
   holds, across all books, from /api/review (cached per book on the server). One click goes to the spot. ---------------- */
const RV={data:null,loading:null,open:false,back:false,land:null,closed:new Set(),exp:new Set(),more:new Set(),seenAt:null,
  st:{tab:"all",sort:"page",book:"",q:"",author:"",cstatus:"all",kind:"",why:"",scope:"you"}};
try{const o=JSON.parse(localStorage.getItem("fv-review")||"{}");if(!o.v3){delete o.sort;delete o.tab;o.v3=1}delete o.scope;Object.assign(RV.st,o)}catch(e){}   /* v2: most at stake first is the new default, once (R123) */
RV.st.q="";
const RV_TABS=[["all","All"],["comment","Comments"],["doubt","Doubts"],["held","Unclear digits"],["misprint","Misprints"],["unclaimed","Lines not held"],["restored","Restored"]];
const RV_ICON={all:"list",activity:"clock",comment:"bubble",doubt:"flag",held:"hold",misprint:"dagger",unclaimed:"region",restored:"seal"};
const RV_INFO={all:"One list of everything in the scope chosen above, in the order chosen at the right: the kinds beside this tab are the same things, split by kind.",activity:"",comment:"Every comment left in the viewer, with the answers agents gave.",doubt:"Doubts nobody has settled yet, with what was decided meanwhile.",
  held:"Cells kept with ? where the scan does not show a digit clearly, and the value used meanwhile.",misprint:"Figures the book prints wrongly: kept as printed, with a note.",
  restored:"What the print does not show and other print settles: a sum that closes one way, a printed rate, the same figure printed elsewhere. Restored by an agent, checked by dig-a, or read at the print by a reviewer who chose the value. The cell keeps what is printed; exports carry the value to use. Nothing to decide.",
  unclaimed:"Printed lines with figures inside a table's region that no cell holds (strong lines only): a skipped row, or not part of the table."};
const rvSave=()=>{try{const {q,...keep}=RV.st;localStorage.setItem("fv-review",JSON.stringify(keep))}catch(e){}};
function rvSeen(){try{return localStorage.getItem("fv-review-seen")||""}catch(e){return ""}}
function ago(t){const d=(Date.now()-Date.parse(t))/1000;if(!t||!isFinite(d))return"";if(d<3600)return Math.max(1,Math.round(d/60))+" min";if(d<172800)return Math.round(d/3600)+" h";if(d<5184000)return Math.round(d/86400)+" d";return Math.round(d/2592000)+" mo"}
function rvKindClass(f){f=String(f||"");return /^check|sum|mean|shape|place/.test(f)?"k-check":f==="reader"?"k-reader":f==="person"?"k-person":f==="pin"||f==="check:unclaimed"?"k-pin":"k-other"}
async function reviewLoad(force){
  /* the book open now only (the maintainer, 2026-11-24: per book, not every book in the library, which took minutes) */
  const slug=S.slug;if(!slug)return Promise.resolve(RV.data||null);
  if(RV.loading&&!force&&RV.loadingFor===slug)return RV.loading;RV.loadingFor=slug;
  RV.loading=api("/api/review?slug="+encodeURIComponent(slug)).then(j=>{if(S.slug!==slug)return j;RV.st.book=slug;
    for(const it of j.items)it._h=[it.slug,it.element,it.label,it.column,it.value,it.text,it.found_by,it.by,it.id,it.decision,it.use,it.seen,it.printed&&"p"+it.printed,"pdf "+it.page,...(it.answers||[]).map(a=>a.text+" "+a.by),...(it.targets||[]).map(t=>[t.label,t.column,t.value].filter(x=>x!=null).join(" "))].filter(Boolean).join(" ").toLowerCase();
    RV.data=j;reviewBadge();return j}).finally(()=>{RV.loading=null});
  return RV.loading}
function rvNew(){ /* answers by others to my comments since I last opened the review list */
  if(!RV.data)return[];const me=noteBy(),seen=RV.seenAt||"";
  return RV.data.items.filter(it=>it.kind==="comment"&&it.by===me&&(it.answers||[]).some(a=>a.by!==me&&Date.parse(a.at)>Date.parse(seen||0)))}
function reviewBadge(){const c=RV.data&&RV.data.counts,b=$("#reviewN");if(!c){b.style.display="none";return}
  /* R153: one number: everything that waits for a person, an agent's proposed values among them */
  /* one count, the list's own: what the To check scope lists is what the button says */
  const cnt=sc=>RV.data.items.filter(it=>rvScopeOf(it)===sc&&!rvTwice(it)&&RV_TABS.some(t=>t[0]===it.kind)&&(it.kind!=="comment"||it.open)).length;
  const A=RV.data.asked,F=RV.data.confirm,n=A?cnt("you"):c.open_comments+c.doubt+c.held+c.unclaimed,f=0;b.textContent=n;b.style.display=n?"":"none";
  if(A){$("#reviewBtn").dataset.tip=`Review of this book: <b>${n}</b> wait${n===1?"s":""} for you. Where an agent proposes a value, the line shows it. The rest waits on an agent or on nobody  <kbd>r</kbd>`;return}
  $("#reviewBtn").dataset.tip=`Review of this book: ${c.open_comments} open comment${c.open_comments===1?"":"s"}, ${c.doubt} open doubts, ${c.held} held digits, ${c.unclaimed} printed lines no cell holds (and ${c.misprint} misprints kept)  <kbd>r</kbd>`}
async function reviewOpen(){
  if(!RV_TABS.some(t=>t[0]===RV.st.tab))RV.st.tab="comment";   /* Latest moved to the bell */
  RV.back=false;if(!RV.open){RV.st.scope="you";RV.open=true;RV.seenAt=rvSeen();document.body.classList.add("review");$("#reviewBtn").setAttribute("aria-expanded","true");drawer(false)}
  if(RV.data&&RV.st.book!==S.slug)RV.data=null;
  if(!RV.data){$("#rvB").innerHTML='<div class="rvload"><i></i>Indexing this book ...</div>';$("#rvMeta").textContent="";$("#rvTabs").innerHTML="";$("#rvF").innerHTML=""}
  else reviewRender(true);
  try{await reviewLoad(true)}catch(e){$("#rvB").innerHTML=`<div class="empty warn">${esc(e.message)}</div>`;return}
  if(!RV.open)return;if(rvNew().length&&!RV.shownNew){RV.st.tab="comment";RV.shownNew=true}
  reviewRender(true);setTimeout(()=>{if(RV.open&&document.activeElement===document.body)$("#rvQ").focus({preventScroll:true})},30)}
function reviewClose(){if(!RV.open)return;RV.open=false;document.body.classList.remove("review");$("#reviewBtn").setAttribute("aria-expanded","false");
  try{localStorage.setItem("fv-review-seen",new Date().toISOString())}catch(e){}}
/* R124: a doubt that waits for an agent's first look, or a sum gap noted as the print's own, is not a person's to answer here */
const rvAskedOld=it=>!(it.kind==="doubt"&&(it.waits==="agent"||it.in_print));
/* R153: the list is one of two scopes: what is to check (the header's count: an agent's proposed values are in it) and everything
   else (waits on an agent or on nobody). An item that carries no label (data stored before R153) is in the first */
const rvScopeOf=it=>!it.waits_on?(rvAskedOld(it)?"you":"rest"):it.waits_on!=="person"?"rest":"you";
const RV_SCOPE=[["you","To check","What waits for you: this is the number on the Review button. Where an agent looked and proposes a value, the line shows it: accept it or change it"],["rest","Not asked of you","Waits on an agent, or on nobody: pages no unit has worked yet, misprints kept on checked evidence, cells restored from evidence, what the scan lost. Listed so that nothing is hidden"]];
/* a cell that holds an unclear digit and carries a doubt is one thing to do: it is listed with the doubts, not again with the held digits */
const rvCell=it=>it.slug+"|"+(it.ref||"")+"|"+(it.row||"")+"|"+(it.col||it.column||"");
function rvTwice(it){if(it.kind!=="held"||!it.doubt||!RV.data)return false;   /* as the server counts: a held digit that carries a doubt is the doubt's */
  const D=RV.data._dc||(RV.data._dc=new Set(RV.data.items.filter(x=>x.kind==="doubt").map(rvCell)));return D.has(rvCell(it))}
const rvAsked=it=>rvScopeOf(it)===(RV.st.scope||"you")&&!rvTwice(it);
function rvBase(){ /* items of the current tab and book, before the tab's own filters */
  const st=RV.st;return RV.data.items.filter(it=>(st.tab==="all"?RV_TABS.some(t=>t[0]===it.kind)&&(it.kind!=="comment"||it.open):it.kind===st.tab)&&(!st.book||it.slug===st.book)&&rvAsked(it))}
function rvFiltered(){
  const st=RV.st,q=st.q.trim().toLowerCase().split(/\s+/).filter(Boolean);let l=rvBase();
  if(st.tab==="comment"){if(st.author)l=l.filter(it=>it.by===st.author);if(st.cstatus!=="all")l=l.filter(it=>it.status===st.cstatus)}
  if(st.tab==="unclaimed"&&st.kind)l=l.filter(it=>(it.found_by||"")===st.kind);
  if(st.why&&(st.tab==="doubt"||st.tab==="held"||st.tab==="misprint"))l=l.filter(it=>(it.why||[]).includes(st.why));
  if(q.length)l=l.filter(it=>q.every(w=>it._h.includes(w)));
  return l}
function reviewRender(keepScroll){
  if(!RV.data)return;const st=RV.st,d=RV.data,B=$("#rvB"),top=B.scrollTop;
  const nb=d.books.length,ms=d.ms;
  $("#rvMeta").textContent="";$("#rvMeta").dataset.tip=`across ${nb} book${nb===1?"":"s"} · ${ms} ms`;$("#rvQ").dataset.tip="/ search · click a line to go there · Esc closes, and comes back";
  $("#rvBook").innerHTML=`<option value="">All books</option>`+d.books.map(b=>`<option value="${esc(b.slug)}"${b.slug===st.book?" selected":""}>${esc(b.slug)}</option>`).join("");
  if(st.book&&!d.books.some(b=>b.slug===st.book)){st.book="";$("#rvBook").value=""}
  $("#rvSort").value=st.sort;if($("#rvQ").value!==st.q)$("#rvQ").value=st.q;
  const nNew=rvNew().length,inBook=k=>d.items.filter(it=>(k==="all"?RV_TABS.some(t=>t[0]===it.kind)&&(it.kind!=="comment"||it.open):it.kind===k)&&(!st.book||it.slug===st.book)&&rvAsked(it));
  const inScope=sc=>d.items.filter(it=>(!st.book||it.slug===st.book)&&rvScopeOf(it)===sc&&!rvTwice(it)&&RV_TABS.some(t=>t[0]===it.kind)&&(it.kind!=="comment"||it.open)).length;
  const scopes=`<span class="rvsc" role="tablist" aria-label="what to list">${RV_SCOPE.map(([k,l,tip])=>`<button type="button" data-sc="${k}" class="${(st.scope||"you")===k?"on":""}" aria-selected="${(st.scope||"you")===k}" data-tip="${esc(tip)}">${l}<span class="n">${inScope(k)}</span></button>`).join("")}</span>`;
  $("#rvTabs").innerHTML=scopes+RV_TABS.map(([k,l])=>{const its=inBook(k),n=k==="activity"?rvEvents().filter(x=>Date.now()-Date.parse(x.at)<864e5).length||"":k==="comment"?its.filter(x=>x.open).length+"/"+its.length:its.length;
    return `<button role="tab" data-k="${k}" class="${st.tab===k?"on":""}" aria-selected="${st.tab===k}" data-tip="${esc(RV_INFO[k])}">${ic(RV_ICON[k])} ${l}<span class="n">${n}</span>${k==="comment"&&nNew?'<span class="dot" aria-label="new answers"></span>':""}</button>`}).join("");
  /* the tab's own filters */
  const base=rvBase();let f="";
  const chip=(attr,v,label,n,on)=>`<button data-${attr}="${esc(v)}" class="${on?"on":""}" aria-pressed="${on}">${esc(label)}${n!=null?`<span class="c">${n}</span>`:""}</button>`;
  if(st.tab==="comment"){const me=noteBy(),authors=[...new Set(base.map(it=>it.by))].sort();
    const ichip=(attr,v,icon,tip,n,on)=>(n||on||v==="all"||v==="")?`<button data-${attr}="${esc(v)}" class="ich${on?" on":""}" aria-pressed="${on}" data-tip="${esc(tip)}">${ic(icon)}${n!=null?`<span class="c">${n}</span>`:""}</button>`:"";
    f+=[["all","list","All"],["open","bubble","Open"],["sent","send","Sent to agents, waiting"],["answered","check","Answered"],["closed","archive","Closed"]].map(([k,i,l])=>ichip("cs",k,i,l,k==="all"?base.length:base.filter(it=>it.status===k).length,st.cstatus===k)).join("");
    f+=`<span class="vsep"></span>`+ichip("au","","layers","Everyone",null,!st.author)+ichip("au",me,"person",`Mine (${me})`,base.filter(it=>it.by===me).length,st.author===me)+
      authors.filter(a=>a!==me).map(a=>chip("au",a,a,base.filter(it=>it.by===a).length,st.author===a)).join("")}
  if(st.tab==="doubt"||st.tab==="held"||st.tab==="misprint"){const cnt=new Map();
    for(const it of base)for(const c of (it.chips||[]).filter(c=>c.axis==="why"))cnt.set(c.code,[c,(cnt.get(c.code)||[c,0])[1]+1]);
    const top=[...cnt.values()].sort((a,b)=>b[1]-a[1]).slice(0,12);
    if(top.length)f+=`<span class="rfl">${top.map(([c,n])=>`<button data-wy="${esc(c.code)}" class="rfb g-${esc(c.group)}${st.why===c.code?" on":""}" aria-pressed="${st.why===c.code}" data-tip="${esc(c.means||"")}">${licon(c.icon)}<span>${esc(c.label)}</span><span class="c">${n}</span></button>`).join("")}</span>`}
  if(st.tab==="unclaimed"){const by={};for(const it of base)by[it.found_by||"?"]=(by[it.found_by||"?"]||0)+1;
    const kinds=Object.entries(by).sort((a,b)=>b[1]-a[1]);
    f+=`<span class="lbl">found by</span>`+chip("kd","","Any",base.length,!st.kind)+kinds.slice(0,8).map(([k,n])=>chip("kd",k,k,n,st.kind===k)).join("")+
      (kinds.length>8?`<select id="rvKind" aria-label="other kinds" style="min-height:24px;font-size:12px;max-width:260px"><option value="">${kinds.length-8} more kinds…</option>${kinds.slice(8).map(([k,n])=>`<option value="${esc(k)}"${st.kind===k?" selected":""}>${esc(k)} (${n})</option>`).join("")}</select>`:"")}

  if(st.tab==="activity"){$("#rvF").innerHTML=f;
    B.innerHTML=rvActivity();B.scrollTop=keepScroll?top:0;return}
  $("#rvF").innerHTML=f;
  /* the list: grouped by book, then (by page) by pdf page */
  const l=rvFiltered(),T=it=>Date.parse(it.kind==="comment"?it.last:it.at)||0;
  /* most at stake first (R123: hours on 53? kg against 534 kg): the weight dig-a gives each open doubt, then by page */
  const W=it=>it.weight==null?-1:it.weight,byPage=(a,b)=>a.page-b.page||String(a.element).localeCompare(String(b.element));
  l.sort(st.sort==="weight"?(a,b)=>W(b)-W(a)||byPage(a,b):st.sort==="new"?(a,b)=>T(b)-T(a):(a,b)=>a.page-b.page||String(a.element).localeCompare(String(b.element))||String(a.row||"").localeCompare(String(b.row||""))||String(a.col||"").localeCompare(String(b.col||"")));
  const groups=new Map();for(const it of l){if(!groups.has(it.slug))groups.set(it.slug,[]);groups.get(it.slug).push(it)}
  let order=[...groups.keys()];if(st.sort==="new")order.sort((a,b)=>T(groups.get(b)[0])-T(groups.get(a)[0]));else if(st.sort==="weight")order.sort((a,b)=>W(groups.get(b)[0])-W(groups.get(a)[0]));else order.sort();
  let h="";
  if(st.tab==="comment"&&nNew&&!st.q){const nw=rvNew();h+=`<div class="rvnew"><h3 data-tip="answers to your comments (${esc(noteBy())}) since you last looked">${ic("bell")} new</h3>${nw.map(it=>rvRow(it,true)).join("")}</div>`}
  const CAP=250;
  for(const slug of order){const its=groups.get(slug),b=d.books.find(x=>x.slug===slug),open=!RV.closed.has(st.tab+"|"+slug);
    h+=`<details class="rg" data-g="${esc(st.tab+"|"+slug)}"${open?" open":""}><summary data-tip="${esc(b&&b.title!==slug?b.title:slug)}">${bookTag(slug)}<b>${esc(slug)}</b><span class="c" data-tip="${(n=>`on ${n} page${n===1?"":"s"}`)(new Set(its.map(x=>x.page)).size)}">${its.length}</span></summary>`;
    if(open){const all=RV.more.has(st.tab+"|"+slug),show=all?its:its.slice(0,CAP);let pg=null;
      for(const it of show){h+=rvRow(it,false)}
      if(its.length>show.length)h+=`<button class="more" data-more="${esc(st.tab+"|"+slug)}">Show all ${its.length} (${its.length-show.length} more)</button>`}
    h+="</details>"}
  if(!l.length)h+=`<div class="empty">${st.q?"Nothing matches this search.":"Nothing here"+(st.book?" in "+esc(st.book):"")+"."} ${st.q||st.kind||st.author||st.cstatus!=="all"||st.book?"Clear the filters above to see more.":""}</div>`;
  B.innerHTML=h;B.scrollTop=keepScroll?top:0}
/* the Latest tab: every comment, answer, close and reopen across the books as one timeline, newest first, grouped by day */
function rvEvents(){if(!RV.data)return[];const st=RV.st,out=[];
  for(const it of RV.data.items){if(it.kind!=="comment"||(st.book&&it.slug!==st.book))continue;
    out.push({at:it.at,by:it.by,what:"commented",text:it.text,it});
    for(const a of it.answers||[])out.push({at:a.at,by:a.by,what:a.event==="close"?(a.text?"answered and closed":"closed"):a.event==="reopen"?"reopened":a.event==="edit"?"edited":"answered",text:a.text,it})}
  const q=st.q.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return out.filter(e=>e.at&&(!q.length||q.every(w=>(e.it._h+" "+(e.text||"")+" "+e.by).toLowerCase().includes(w)))).sort((a,b)=>Date.parse(b.at)-Date.parse(a.at))}
/* R45 reason chips: who found it, what is wrong on the print, what the value rests on; the agent's words go in the tooltip */
LUCIDE["grip-vertical"]='<circle cx="9" cy="5" r="1"/><circle cx="9" cy="12" r="1"/><circle cx="9" cy="19" r="1"/><circle cx="15" cy="5" r="1"/><circle cx="15" cy="12" r="1"/><circle cx="15" cy="19" r="1"/>';
const licon=n=>`<svg class="li" viewBox="0 0 24 24" aria-hidden="true">${LUCIDE[n]||LUCIDE["help-circle"]}</svg>`;
{const cap=document.querySelector("#xpC .xcap");if(cap&&!cap.querySelector(".grip"))cap.insertAdjacentHTML("afterbegin",`<span class="grip" data-tip="Drag to move it · double click to put it back">${licon("grip-vertical")}</span>`)}
document.querySelectorAll("[data-li]").forEach(b=>b.insertAdjacentHTML("afterbegin",licon(b.dataset.li)));
$("#xpC .xc").innerHTML=licon("message-square-plus");
/* the book as a strip under the header: one sliver per pdf page; read pages tinted, pages where something waits for a person amber (an
   open doubt, a figure to check, an unclear digit, an open comment: what the page's "Needs attention" list shows, but for the lines not
   captured and the box faults, which are worked out only on the open page), this page marked. Click to go there; hover says what waits */
function pageWaits(r,p){const c=(notesByPage()[p]||0);return{open:r.open||0,ocr:r.ocr||0,held:r.held||0,cmt:c,n:(r.open||0)+(r.ocr||0)+(r.held||0)+c}}
function stripDraw(hov){const cv=$("#bstrip canvas"),B=S.book;if(!cv||!B)return;const W=cv.clientWidth,H=cv.clientHeight,d=devicePixelRatio||1;
  cv.width=W*d;cv.height=H*d;const g=cv.getContext("2d");g.scale(d,d);g.clearRect(0,0,W,H);const n=B.pdf_pages||B.pages.length,cs=getComputedStyle(document.documentElement);
  const col={none:cs.getPropertyValue("--line"),read:cs.getPropertyValue("--box-text"),open:cs.getPropertyValue("--amber")};
  for(let i=0;i<n;i++){const r=B.pages[i]||{},x0=Math.floor(i*W/n),x1=Math.max(x0+1,Math.floor((i+1)*W/n));
    const k=!r.n?"none":pageWaits(r,i+1).n?"open":"read";g.globalAlpha=k==="none"?1:k==="read"?.55:.9;g.fillStyle=col[k];const bh=k==="none"?2:6;g.fillRect(x0,(H-bh)/2,x1-x0,bh)}
  if(hov){g.globalAlpha=.45;const x=Math.floor((hov-.5)*W/n);g.fillStyle=cs.getPropertyValue("--ink");g.fillRect(x-1,H/2-8,3,16)}
  if(S.page){g.globalAlpha=1;const x=Math.floor((S.page-.5)*W/n);g.fillStyle=cs.getPropertyValue("--ink");g.fillRect(x-1,H/2-8,3,16)}}
{const st=$("#bstrip"),at=e=>{const r=st.getBoundingClientRect(),n=S.book?(S.book.pdf_pages||S.book.pages.length):0;return n?Math.min(n,Math.max(1,Math.floor((e.clientX-r.left)/r.width*n)+1)):0};
  const pv=$("#bprev");let pt=0;
  st.addEventListener("mousemove",e=>{const p=at(e);if(!p)return;const r=S.book.pages[p-1]||{},sr=st.getBoundingClientRect();
    pv.hidden=false;pv.style.left=Math.max(4,Math.min(sr.width-pv.offsetWidth-4,e.clientX-sr.left-pv.offsetWidth/2))+"px";
    if(st._h===p)return;st._h=p;stripDraw(p);
    pv.querySelector(".tx").innerHTML=`<b>${r.printed?"Page "+esc(r.printed):"Pdf page "+p}</b>${r.printed?` <span class="dim">pdf ${p}</span>`:""}<span class="w">${r.n?`${r.n} table${r.n===1?"":"s"} or text`:"not read yet"}</span>${(()=>{const w=pageWaits(r,p);if(!w.n)return r.n?`<span class="w">nothing waits</span>`:"";
      return`<span class="w d">${w.n} need${w.n===1?"s":""} attention</span><span class="w">${[w.open&&`${w.open} open doubt${w.open===1?"":"s"}`,w.ocr&&`${w.ocr} figure${w.ocr===1?"":"s"} to check`,w.held&&`${w.held} unclear digit${w.held===1?"":"s"}`,w.cmt&&`${w.cmt} comment${w.cmt===1?"":"s"}`].filter(Boolean).join(", ")}</span>`})()}`;
    /* the picture follows after a short rest, so sweeping across the book does not fetch every page */
    clearTimeout(pt);pt=setTimeout(()=>{if(st._h!==p)return;const u=thumbUrl(p);if(!u){pv.querySelector(".im").replaceChildren();return}
      const im=new Image();im.alt="";im.onload=()=>{if(st._h===p)pv.querySelector(".im").replaceChildren(im)};im.src=u},90)});
  st.addEventListener("mouseleave",()=>{pv.hidden=true;st._h=0;stripDraw()});st.addEventListener("click",e=>{const p=at(e);if(p)openPage(p)});
  addEventListener("resize",()=>stripDraw())}
function rchip(c,withLabel){return`<span class="rc g-${esc(c.group)}" data-tip="${esc(`<b>${esc(c.label)}</b>: ${esc(c.means||"")}`)}">${licon(c.icon)}${withLabel?`<span>${esc(c.label)}</span>`:""}</span>`}
function reasonChips(it,full){const ch=it.chips||[],why=ch.filter(c=>c.axis==="why"),ev=ch.filter(c=>c.axis==="evidence");
  if(!why.length&&!ev.length)return"";
  return`<span class="rcs">${why.map((c,i)=>rchip(c,full||i===0)).join("")}${ev.length?`<span class="rarr" aria-hidden="true">›</span>${ev.map(c=>rchip(c,full)).join("")}`:""}</span>`}
/* a short, coloured tag per book: the reader knows the book by it at a glance */
const BOOK_TAG={"tabgencom-fr-1928-p1":["FR","#4c7dd9"],"indisch-verslag-1940":["ID","#d9822b"],"mulhall-dictionary-1899":["MU","#8d6bd1"],
  "mulhall-dictionary-1903":["MU3","#8d6bd1"],"fao-crops-1949":["FAO","#3aa17e"],"iia-1938-39":["IIA","#c25b7a"],"hertslet-africa-1896-v1":["MAP","#b38b2e"],"hertslet-africa-1896-v3":["MAP","#b38b2e"]};
function bookTag(slug){const t=BOOK_TAG[slug]||[String(slug||"?").slice(0,3).toUpperCase(),"#7a8290"];
  return `<span class="btag" style="--c:${t[1]}" data-tip="${esc(slug)}">${esc(t[0])}</span>`}
function rvActivity(){const ev=rvEvents().slice(0,300);if(!ev.length)return`<div class="empty">${ic("clock")} nothing yet</div>`;
  const day=t=>{const d=new Date(t),n=new Date(),y=new Date(Date.now()-864e5);const k=d.toDateString();return k===n.toDateString()?"Today":k===y.toDateString()?"Yesterday":d.toLocaleDateString(undefined,{weekday:"short",day:"numeric",month:"short"})};
  const WI={commented:"bubble",answered:"send","answered and closed":"check",closed:"check",reopened:"reopen",edited:"pencil"};
  let h="",cur=null;
  for(const e of ev){const d=day(e.at);if(d!==cur){if(cur)h+="</div>";cur=d;h+=`<div class="act-day"><h3>${esc(d)}</h3>`}
    const it=e.it,key=it.kind+"|"+it.slug+"|"+(it.ref||"")+"|"+it.id,w=whoOf(e.by);
    const lab=it.label?String(it.label).replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim().slice(0,30):"";
    const tip=`${esc(w.full||w.t)} ${esc(e.what)} · ${esc(String(e.at).slice(0,16).replace("T"," "))}`;
    h+=`<div class="ri act-ev" tabindex="0" role="link" data-key="${esc(key)}" data-at="${esc(e.at)}" data-tip="${tip}">
      <span class="ae-t">${esc(new Date(e.at).toLocaleTimeString([],{hour:"2-digit",minute:"2-digit",hour12:false}))}</span>
      <span class="ae-who ${w.agent?"agent":"person"}">${ic(w.agent?"robot":"person")}</span>
      <span class="ae-i a-${esc(e.what.split(" ")[0])}">${ic(WI[e.what]||"bubble")}</span>
      <span class="ae-p">${bookTag(it.slug)}<span class="chip">p${it.page}</span>${it.element?`<span class="chip">${esc(it.element)}</span>`:""}${lab?`<span class="ae-l">${esc(lab)}</span>`:""}</span>
      <span class="ae-x">${esc(String(e.text||"").slice(0,220))}</span></div>`}
  return h+"</div>"}
function rvRow(it,isNew){
  const key=it.kind+"|"+it.slug+"|"+(it.ref||"")+"|"+it.id+(isNew?"|n":"");const open=RV.exp.has(key);
  const lab=it.label?String(it.label).replace(/(\s*[—–\-.·…_]\s*){3,}/g," ").trim():"",col=it.column?String(it.column):"";
  const wh=it.targets&&it.targets.length>1?`<i>on ${esc(mCount(it.targets))}</i>`:lab||col?`${esc(lab)}${col?`<i>${lab?" · ":""}${esc(col)}</i>`:""}`:`<i>${it.ref?"the whole element":it.box?"a region of the scan":"the page"}</i>`;
  let val="",kd="";
  if(it.kind==="held"){val=`<span class="h">${esc(it.value)}</span>${it.use!=null&&it.use!==""&&it.use!==it.value?` <span class="u">→ ${esc(it.use)}</span>`:""}`;kd=`<span class="ki held" data-tip="held digit">${ic("hold")}</span>`}
  else if(it.kind==="restored"){val=`<span class="h">${esc(it.value??it.doubted??"")}</span>${it.use!=null&&it.use!==""?` <span class="u">→ ${esc(it.use)}</span>`:""}`;kd=it.person?`<span class="ki" data-tip="restored by a reviewer who read the print (${esc(it.person.by)})">${ic("person")}</span>`:`<span class="ki" data-tip="restored from evidence, checked by dig-a">${ic("seal")}</span>`}
  else if(it.kind==="misprint"){val=esc(it.value??"")+(it.use?` <span class="u">→ ${esc(it.use)}</span>`:"");kd=`<span class="ki mis" data-tip="misprint">${ic("dagger")}</span>`}
  else if(it.kind==="comment"){val=esc(it.value??"");kd=`<span class="ki s-${it.status}" data-tip="${esc(it.status)}">${ic(CM_ICON[it.status]||"bubble")}</span>`}
  else{val=esc(it.value??it.doubted??"");kd=`<span class="ki ${rvKindClass(it.found_by)}" data-tip="${esc("found by "+(it.found_by||"?")+(it.decision?" · decided meanwhile: "+it.decision:""))}">${ic(foundIcon(it.found_by))}</span>`}
  const chk=(it.chips||[]).find(c=>c.axis==="check");if(chk&&it.kind==="doubt")kd=rchip(chk,false);
  const w=it.kind==="comment"?whoOf(it.by):null;
  const rcs=it.kind!=="comment"?reasonChips(it,false):"";
  const text=it.kind==="comment"?`<span class="who ${w.agent?"agent":"person"}" data-tip="${esc(w.full||w.t)}">${ic(w.agent?"robot":"person")}</span>${esc(it.text)}`:rcs?`${rcs}<span class="rtx">${esc(it.text)}</span>`:esc(it.text);
  const t=it.kind==="comment"?it.last:it.at,me=noteBy(),seen=RV.seenAt||"",na=it.kind==="comment"?(it.answers||[]).length:0;
  const fresh=it.kind==="comment"&&it.by===me&&(it.answers||[]).some(a=>a.by!==me&&Date.parse(a.at)>Date.parse(seen||0));
  let row=`<div class="ri${isNew?" new":""}${open?" open":""}" tabindex="0" role="link" data-key="${esc(key)}" data-tip="${esc(`${it.href}${it.at?"\n"+String(it.at).slice(0,16).replace("T"," "):""}`)}">
    <button class="ex" data-ex aria-label="details" aria-expanded="${open}">${open?"▾":"▸"}</button><span class="pg"><span class="chip">p${it.page}</span>${it.weight!=null&&it.kind!=="comment"&&it.kind!=="restored"?`<span class="wt" data-tip="${esc("At stake: "+(it.weight_why||""))}" style="--w:${Math.max(.06,it.weight)}"><i></i></span>`:""}${it.confidence==="low"?`<span class="ki low" data-tip="${esc(`a reviewer's low-confidence answer${it.candidate?": "+it.candidate:""}${it.low_by?" ("+it.low_by+")":""}: a candidate, not evidence`)}">${ic("circle-help")}</span>`:""}</span><span class="el" data-tip="${esc((it.name||"")+(it.element?`\n(${it.element})`:""))}">${esc(it.name?String(it.name).split(" · ")[0]:it.element||"")}</span><span class="kd">${kd}</span><span class="wh">${wh}${val?` <span class="val">${val}</span>`:""}</span><span class="tx">${text}</span><span class="na${fresh?" fresh":""}">${na?`${ic("robot")}${na}`:""}</span><span class="age">${esc(ago(t))}</span></div>`;
  if(open){const kv=[];const add=(k,v)=>{if(v!=null&&v!=="")kv.push(`${k}: ${v}`)};
    add("where",it.href);add("printed page",it.printed);add("line",it.label);add("column",it.column);add(it.kind==="held"?"held as":"value",it.value);
    if(it.kind==="doubt"||it.kind==="unclaimed"){add("doubt",it.raised===false?"not raised yet: drawn pink on the scan; dig-a check raises it":it.id);add("found by",it.found_by);add("value when doubted",it.doubted);add("why",it.why&&it.why!==it.text?it.why:null)}
    if(it.kind==="misprint"){add("seen",it.seen)}
    if(it.kind==="held"&&it.doubt)add("its doubt",it.doubt);
    add("decided meanwhile",it.decision);add("use meanwhile",it.use);add("decided by",it.decided_by);
    if(it.kind==="comment"){add("raised as doubt",it.doubt);add("edited",it.edited&&String(it.edited).slice(0,16).replace("T"," "))}
    add("by",it.by);add("when",it.at&&String(it.at).slice(0,16).replace("T"," "));
    const anH=a=>{const aw=whoOf(a.by);return`<div class="an${it.by===me&&a.by!==me&&Date.parse(a.at)>Date.parse(seen||0)?" new":""}"><span class="who ${aw.agent?"agent":"person"}" data-tip="${esc(aw.full||aw.t)} · ${esc(ago(a.at))} ago">${ic(aw.agent?"robot":"person")}</span><span>${a.event==="close"?`<span class="ki" data-tip="closed">${ic("check")}</span> `:""}${esc(a.text)}</span></div>`};
    const AL=it.kind==="comment"?(it.answers||[]).filter(a=>a.text):[];
    const ans=AL.length?(AL.length>1?`<details class="earlier"><summary data-tip="earlier answers">${ic("bubble")}+${AL.length-1}</summary>${AL.slice(0,-1).map(anH).join("")}</details>`:"")+anH(AL[AL.length-1]):"";
    const send=it.kind==="comment"&&it.open?(it.status==="sent"?`<span class="pill s-sent" data-tip="sent ${esc(ago(it.sent))} ago, waiting for an agent">${ic("send")}waiting</span>`:`<button data-send="${esc(key)}" data-tip="Send it to agents">${ic("send")}${it.answers.length?"Send again":"Send to agents"}</button>`):"";
    row+=`<div class="rd">${it.kind!=="comment"&&reasonChips(it,true)?`<div class="rfull">${reasonChips(it,true)}</div>`:""}<div class="full">${esc(it.text)}</div>${ans?`<div class="ans">${ans}</div>`:""}<div class="act"><button class="primary" data-go="${esc(key)}">${ic("target")}Go</button>${send}<span class="ki inf" data-tip="${esc(kv.join("\n"))}">${ic("note")}</span></div></div>`}
  return row}
function rvItem(key){return RV.data&&RV.data.items.find(it=>it.kind+"|"+it.slug+"|"+(it.ref||"")+"|"+it.id===key.replace(/\|n$/,""))}
function hlComment(id){S.cmX=id;renderNotes(); /* the Comments tab, scrolled to this comment, which glows for a moment */
  const go=()=>{const c=document.querySelector(`#tabCm .cm[data-id="${CSS.escape(id)}"]`);if(!c)return false;
    document.querySelectorAll("#tabCm .cm.hl").forEach(x=>x.classList.remove("hl"));c.classList.add("hl");c.scrollIntoView({block:"center",behavior:"smooth"});return true};
  if(!go())setTimeout(go,300)}
function busy(on,text){document.body.classList.toggle("busy",!!on);clearTimeout(S.busyT);
  if(on){$("#busyT").textContent=text||"Opening …";S.busyT=setTimeout(()=>busy(false),20000)}}
function reviewGo(it){ /* close the list and go to the spot: through the hash, so the back button returns */
  busy(true,`Opening ${bookWords(it.slug)}, ${it.printed?"page "+it.printed:"pdf page "+it.page} …`);
  RV.land=it;reviewClose();RV.back=true;
  const h="#"+it.href.split("/").map(encodeURIComponent).join("/");
  if(location.hash===h)openFromHash(false).catch(e=>status(e.message,"new"));else location.hash=h}
async function land(row,col){ /* after a page and element are open: the focus on what the item or link points at */
  busy(false);const L=RV.land;RV.land=null;row=row||(L&&L.row)||null;col=col||(L&&L.col)||null;
  const back=L?"  (Esc: done; Esc again: back to Review)":"";
  if(L&&L.kind==="comment"&&L.slug===S.slug){   /* a comment: its spots on the scan; its cells in the table, else its card in Comments */
    if(!S.notes.some(x=>x.id===L.id))await loadNotes();try{await S.cellsP}catch(e){}
    const n=S.notes.find(x=>x.id===L.id),onT=n&&(n.targets||[n]).some(t=>(t.ref||n.ref)&&t.row);
    if(onT)setTab("el");
    try{await showNote(L.id)}catch(e){}
    if(!onT){setTab("cm");hlComment(L.id)}
    status(`comment ${L.id}${back}`);return}
  const KW={doubt:"open doubt",held:"held digit",misprint:"misprint kept",unclaimed:"printed, not held"},KI={doubt:"flag",held:"circle-help",misprint:"file-warning",unclaimed:"text-select"};
  const fid=L?"rv:"+L.kind+"|"+L.slug+"|"+(L.ref||"")+"|"+L.id:null;
  const lab=L?`${KW[L.kind]||L.kind}: ${String(L.kind==="held"||L.kind==="misprint"?(L.value??L.text):L.text||"").replace(/\s+/g," ").slice(0,60)}`:"";
  const say=L?{id:fid,label:lab,icon:KI[L.kind],long:L.text}:{tag:false};
  if(L&&!L.ref&&L.box){focusSet({...say,page:S.page,boxes:[L.box],none:"not part of any table or text of this page"},{pan:true});status(`${L.kind} ${L.id}${back}`);return}
  if(!S.el||(L&&L.ref&&S.ref!==L.ref))return;
  if(S.tab!=="el")setTab("el");
  try{await S.cellsP}catch(e){}
  const key=row&&col?row+"|"+col:null,pinned=S.cells&&S.cells.pinned;
  if(L&&L.kind==="unclaimed"){
    const us=(pinned&&S.cells.unclaimed)||[],u=us.find(x=>x.key&&L.id==="line "+x.key)||us.find(x=>x.text===L.text&&Math.abs((x.y||0)-(L.y||0))<3)||{boxes:L.box?[L.box]:[],text:L.text,place:L.place,after:L.after};
    focusSet(lineFocus(u,{id:fid}),{pan:true})}
  else if(key){const t=tdOf(key);if(t)pick(t);
    if(pinned&&S.cells.cells.some(c=>cellKey(c)===key)){focusSet(cellFocus(key,say));selectCell(key,{table:true,scan:true})}
    else{try{await S.rowsP}catch(e){}const f=cellFocus(key,say);if(!f.boxes.length&&L&&L.box)f.boxes=[L.box];focusSet(f,{pan:true})}}
  else if(row){try{await S.rowsP}catch(e){}const t=$("#tw")&&$("#tw").querySelector(`[data-row="${CSS.escape(row)}"]`);if(t)pick(t);
    const f=rowFocus(row,say);if(!f.boxes.length&&L&&L.box)f.boxes=[L.box];focusSet(f,{pan:true})}
  else if(L){const e=S.pv&&S.pv.elements.find(x=>x.ref===S.ref);focusSet({...say,ref:S.ref,page:S.page,boxes:[L.box||(e&&e.box)].filter(Boolean),none:"about the whole table"},{pan:true})}
  if(L)status(`${KW[L.kind]||L.kind} ${L.id} · ${S.ref.split("/").slice(1).join("/")}${key?" "+key.replace("|"," / "):""}${back}`)}
$("#reviewBtn").onclick=()=>RV.open?reviewClose():reviewOpen();
