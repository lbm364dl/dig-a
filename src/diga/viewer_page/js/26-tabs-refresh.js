/* History is the table seen step by step (the timeline), so it is the table tab with the timeline open */
function tabMark(){const tl=!!S.tl&&S.tab==="el";document.querySelector('#right .vt [data-t="el"]')?.classList.toggle("on",S.tab==="el"&&!tl);document.querySelector('#right .vt [data-t="hist"]')?.classList.toggle("on",tl)}
function setTab(t){if(t==="hist"){setTab("el");if(S.tl)return;
    /* the page as a whole is open: the history of its first table (else its first part), as it is laid out on the page */
    const go=()=>tlOpen().catch(e=>status(e.message,"new"));
    if(!S.ref&&S.pv){const m=(S.pv.elements||[]).filter(x=>x.group!=="scratch").sort((a,b)=>((a.box||[0,0])[1]-(b.box||[0,0])[1])||((a.box||[0])[0]-(b.box||[0])[0])),f=m.find(x=>(x.kind||x.role)==="table")||m[0];
      if(f){Promise.resolve(selectEl(f.ref,{pan:true})).then(go);return}}
    go();return}
  if(t==="el"&&S.tab==="el"&&S.tl){tlClose();tabMark();return}
  /* one layout for every page: the page's parts above, the open part below. A part is never opened into a pane of its own with a
     tab for each of its neighbours (a page of fifteen parts made fifteen tabs) */
  if(t==="el"&&S.pv&&(S.pv.tree||[]).length>0)t="pg";
  S.tab=t;$("#right").classList.toggle("onpg",t==="pg");
  document.querySelectorAll(".tabs button").forEach(x=>{const on=x.dataset.t===t||(t==="pg"&&x.dataset.t==="el");x.classList.toggle("on",on);x.setAttribute("aria-selected",on)});
  $("#tabEl").style.display=t==="el"?"flex":"none";$("#tabPg").style.display=t==="pg"?"block":"none";$("#tabCm").style.display=t==="cm"?"block":"none";$("#tabHist").style.display=t==="hist"?"block":"none";$("#tabMap").style.display=t==="map"?"flex":"none";
  tabMark();if(S.pv)renderChips();docSync({scroll:false});if(t==="pg"&&!docOn())pgMainPart();if((t==="el"||t==="pg")&&!TZ.user)requestAnimationFrame(tzFit);if(S.focus)requestAnimationFrame(()=>focusRight(false))}
document.querySelectorAll(".tabs button").forEach(b=>b.onclick=()=>setTab(b.dataset.t));

/* refresh and polling */
async function refresh(){status("refreshing ...");const cur=S.page;
  S.book=await api("/api/book",{slug:S.slug});S.sig=S.book.sig;renderBookCard();renderPages();await loadNotes();await openPage(cur,true);status("refreshed "+new Date().toLocaleTimeString());reviewLoad(true).catch(()=>{})}
$("#refresh").onclick=()=>(S.book?refresh():Promise.resolve(location.reload())).catch(e=>status(e.message,"new"));   /* nothing loaded yet: start again */
/* every 8 s: a record changed on disk is said (Refresh loads it: not by itself, so a batch writing in the background never moves
   the view); a new viewer build offers a reload of the page */
/* hot reload: when the viewer's own code changes, the page reloads itself at the same spot (the hash keeps book, page and
   element), unless the reader is in the middle of something (a dialog open, or typing); then it waits and reloads after */
function busyNow(){return !!document.querySelector("dialog[open]")||/^(INPUT|TEXTAREA|SELECT)$/.test((document.activeElement||{}).tagName||"")}
async function pollSig(){if(document.hidden||!S.slug)return;try{const j=await api("/api/sig",{slug:S.slug||""});
  if(j.ui){if(!S.ui)S.ui=j.ui;else if(j.ui!==S.ui){if(busyNow()){if(!S.uiTold){S.uiTold=true;status("the viewer was updated: it reloads when you finish","new")}}else{setHash&&setHash();location.reload()}}}
  if(S.sig&&j.sig!==S.sig&&!busyNow()&&!S.softing)softRefresh().catch(()=>{})}catch(e){}}
/* an agent changed the book while it is open: load the new record where the reader is, without moving the view or the pick */
async function softRefresh(){S.softing=true;try{const k={tx:S.tx,ty:S.ty,zoom:S.zoom,cell:S.selCell,ref:S.ref,page:S.page,tab:S.tab,cmX:S.cmX,hi:S.noteHi};
  S.book=await api("/api/book",{slug:S.slug});S.sig=S.book.sig;renderBookCard();renderPages();stripDraw();await loadNotes();
  if(S.page!==k.page)return;S.pv=await api("/api/page",{slug:S.slug,page:k.page});attLoad(k.page);renderBoxes();renderChips();renderPageTab();
  /* the reader may have moved on while this was loading (decided a figure and gone to the next): where they are NOW is kept, never
     where they were when the change was noticed (seen on Mappas pdf 28: the pick went back to the figure just decided, its card gone) */
  if(S.page!==k.page||S.ref!==k.ref)return;
  Object.assign(k,{tx:S.tx,ty:S.ty,zoom:S.zoom,cell:S.selCell,tab:S.tab});const flying=typeof FLY!=="undefined"&&!!FLY;
  const tlWas=S.tl&&S.tl.ref===k.ref?S.tl:null;
  if(k.ref&&S.pv.elements.some(e=>e.ref===k.ref))await selectEl(k.ref,{pan:false});
  if(tlWas&&S.ref===k.ref){if(!S.tl)S.tl=tlWas;await tlRefresh(S.el&&S.el.ref===k.ref?S.el:null)}   /* the history stays open, with what happened since */
  const moved=S.selCell&&S.selCell!==k.cell;      /* picked something else during the reload */
  if(!flying&&!moved&&!(typeof FLY!=="undefined"&&FLY)){S.tx=k.tx;S.ty=k.ty;S.zoom=k.zoom;apply()}
  setTab(k.tab);S.cmX=k.cmX;S.noteHi=k.hi;renderNotes();
  if(k.cell&&!moved){try{await S.cellsP}catch(e){}if(S.ref===k.ref&&!S.selCell)selectCell(k.cell,{table:true})}
  status("updated "+new Date().toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"})+": an agent changed this book")}finally{S.softing=false}}
setInterval(pollSig,2000);

/* the splitter */
$("#split").onpointerdown=e=>{S.rwUser=true;e.target.setPointerCapture(e.pointerId);const mv=ev=>{const w=Math.max(320,Math.min(innerWidth-520,innerWidth-ev.clientX));document.querySelector("main").style.setProperty("--rw",w+"px");fitKeep()};
  const up=()=>{removeEventListener("pointermove",mv);removeEventListener("pointerup",up)};addEventListener("pointermove",mv);addEventListener("pointerup",up)};
function fitKeep(){/* the pane changed size: keep the page where it is (the table refits itself through its ResizeObserver) */}
document.addEventListener("keydown",e=>{
  if(document.body.classList.contains("review")){if(e.key==="Escape"&&!document.querySelector("dialog[open]")){e.preventDefault();reviewClose();return}
    if(/INPUT|SELECT|TEXTAREA/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey)return;
    if(e.key==="/"){e.preventDefault();$("#rvQ").focus()}else if(e.key==="r"){e.preventDefault();reviewClose()}return}
  if(e.key==="Escape"){if(document.querySelector("dialog[open]"))return;if(document.body.classList.contains("drawer")){drawer(false);return}if(multiClear())return;if(!RV.back&&treeBack())return;if(!S.focus&&!S.selCell&&!RV.back&&itemClose())return;if(S.cropMode||S.noteMode){setMode(null);return}if($("#cropwin").style.display!=="none"){$("#cropwin").style.display="none";return}
    if(M.pop){M.pop=false;renderMapPanel(true);return}
    if(M.data&&!/INPUT|SELECT|TEXTAREA/.test(e.target.tagName)&&mapClear())return;
    if(RV.back&&!/INPUT|SELECT|TEXTAREA/.test(e.target.tagName)){reviewOpen();return}}
  if(/INPUT|SELECT|TEXTAREA/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||document.querySelector("dialog[open]"))return;
  const k=e.key,click=id=>$(id).click(),keys={"]":()=>step(1),"[":()=>step(-1),"+":()=>click("#zi"),"=":()=>click("#zi"),"-":()=>click("#zo"),f:fitPage,
    b:()=>click("#boxes"),c:()=>click("#cropMode"),n:()=>click("#noteMode"),k:()=>click("#cellsBtn"),s:()=>click("#slotsBtn"),v:()=>click("#fillBtn"),l:()=>click("#layBtn"),
    p:()=>drawer(),o:()=>{if(M.data)click("#mapBtn")},h:()=>{if(M.data)mapDraw()},g:()=>$("#jump").focus(),r:()=>reviewOpen(),a:()=>click("#latestBtn"),R:()=>click("#refresh"),t:()=>{setTab("el");tzFit()},m:()=>noteHere(),".":()=>attStep(1),",":()=>attStep(-1),d:()=>attSwitch(),D:()=>attSwitch(null,true),q:()=>{const b=document.querySelector("#xpC:not([hidden]) [data-cmclose],#fxTag:not([hidden]) [data-cmclose]");if(b)b.click();else status("No answered comment is open to close")},x:()=>{S.ocrOnly=!S.ocrOnly;renderCells();renderOcr()},j:()=>xplStep(1),J:()=>xplStep(-1),u:()=>xplBack(),"?":()=>$("#helpDlg").showModal()};
  if(keys[k]){e.preventDefault();keys[k]()}});
addEventListener("resize",()=>{if(S.pv)fitPage()});

