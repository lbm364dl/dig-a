function navHere(){const e=S.pv&&S.ref&&S.pv.elements.find(x=>x.ref===S.ref);
  return{hash:location.hash,page:S.page,printed:S.pv&&S.pv.printed,name:e?elName(e).split(" · ")[0]:"",cell:S.selCell||null,view:[S.zoom,S.tx,S.ty]}}
function navPush(){S.nav.push(navHere());S.navFwd=[];if(S.nav.length>30)S.nav.shift();navDraw()}
function navDraw(){const n=$("#navb");if(!n)return;const b=S.nav[S.nav.length-1],f=S.navFwd[S.navFwd.length-1];
  const lab=x=>`${x.name?esc(x.name.slice(0,34)):"page"} <i>pdf ${x.page}${x.printed?` · p. ${esc(x.printed)}`:""}</i>`;
  n.innerHTML=(b?`<button data-nav="back" data-tip="Back to where you were  <kbd>Alt</kbd>+<kbd>←</kbd>">${licon("chevron-left")}<span>Back to ${lab(b)}</span></button>`:"")
    +(f?`<button data-nav="fwd" data-tip="Forward again  <kbd>Alt</kbd>+<kbd>→</kbd>"><span>Forward to ${lab(f)}</span>${licon("chevron-right")}</button>`:"");
  n.classList.toggle("on",!!(b||f))}
async function navGo(dir){const from=dir==="back"?S.nav:S.navFwd,to=dir==="back"?S.navFwd:S.nav,x=from.pop();if(!x)return;to.push(navHere());navDraw();
  /* back on the same page (from a note of this page to the cell it was read from): the view and the cell as they were, nothing reloaded */
  if(x.page===S.page&&location.hash===x.hash){S.pendCite=null;focusClear();S.focusOff=null;if(x.view){[S.zoom,S.tx,S.ty]=x.view;apply()}
    if(x.cell){S.selCell=null;try{selectCell(x.cell,{table:true})}catch(_){}}return}
  S.pendCite=null;S.pendNav=x;if(location.hash===x.hash)await openFromHash(false).catch(e=>status(e.message,"new"));else location.hash=x.hash}
function navLand(){   /* called when a page has opened: the cited line lit, or the reader's earlier view and cell restored */
  if(S.pendCite&&S.pendCite.page===S.page){const t=S.pendCite;S.pendCite=null;setTimeout(()=>showCited(t),120)}
  else if(S.pendNav&&S.pendNav.page===S.page){const x=S.pendNav;S.pendNav=null;
    (async()=>{try{await S.cellsP}catch(_){}try{await S.rowsP}catch(_){}        /* the figure the reader had picked, picked again once its page has its boxes */
      if(x.cell&&S.page===x.page){try{selectCell(x.cell,{table:true,scan:true})}catch(_){}}})()}}
document.addEventListener("click",e=>{const b=e.target.closest&&e.target.closest("#navb [data-nav]");if(b){e.preventDefault();e.stopPropagation();navGo(b.dataset.nav)}},true);
for(const ev of ["pointerdown","mousedown","mouseup","pointerup","dblclick","wheel"])document.addEventListener(ev,e=>{if(e.target.closest&&e.target.closest("#navb")){e.stopPropagation();if(ev!=="wheel")e.preventDefault()}},true);
document.addEventListener("keydown",e=>{if(e.altKey&&(e.key==="ArrowLeft"||e.key==="ArrowRight")&&!/^(INPUT|TEXTAREA)$/.test((e.target||{}).tagName||"")){
  if((e.key==="ArrowLeft"?S.nav:S.navFwd).length){e.preventDefault();navGo(e.key==="ArrowLeft"?"back":"fwd")}}},true);
document.addEventListener("click",e=>{const a=e.target.closest&&e.target.closest(".fnk[data-fn],[data-cite]");if(!a)return;e.preventDefault();e.stopPropagation();
  let t=null;try{t=JSON.parse(a.dataset.fnj||a.dataset.cite)}catch(_){}
  /* a short note printed on another page (a symbol's meaning, "* Unofficial figure") is said here; its page is one more step */
  if(t&&t.page&&t.page!==S.page&&!a.dataset.cite&&!a.classList.contains("cfnb")&&String(t.text||"").length<=160){
    toast(`${t.mark?t.mark+"  ":""}${String(t.text||"").replace(/^\s*[*†‡§•]\s*/,"")}`,{label:`Open pdf ${t.page}`,run:async()=>{$("#toast").classList.remove("on");showCited({kind:"footnote",...t})}});return}
  if(t){showCited({kind:"footnote",...t});return}
  const h="#"+a.dataset.fn;if(location.hash===h)openFromHash(false).catch(x=>status(x.message,"new"));else location.hash=h},true);
/* printed formatting (R53, docs/markup.md): the marked text drawn as printed; plain value where a cell has none */
/* formulae: displayed ($$…$$, with \tag{n}) and inline ($…$) typeset with KaTeX when it has loaded, else shown as their LaTeX */
const texOf=(m,disp)=>{const raw=m.replace(/&lt;/g,"<").replace(/&gt;/g,">").replace(/&amp;/g,"&").replace(/&quot;/g,'"');
  if(window.katex)try{return katex.renderToString(raw,{displayMode:disp,throwOnError:false,strict:false})}catch(e){}
  return`<span class="mk-math">${m}</span>`};
