function treeNode(id){let ns=(S.pv&&S.pv.tree)||[],n=null;for(const k of String(id).split(".")){n=ns[+k];if(!n)return null;ns=n.children||[]}return n}
function treeChainOf(test){const walk=(ns,ch)=>{for(const n of ns){const c=ch.concat(n.id);if(test(n))return c;const r=walk(n.children||[],c);if(r)return r}return null};return walk((S.pv&&S.pv.tree)||[],[])}
/* Going to a part of the page is one thing, wherever it is asked from (the scan, the path, the document, the page in small, a
   link): the tree opens down to it, the scan's camera goes to it and rings it, the document scrolls to it, the address names it.
   `id`: a node of pv.tree (null: the whole page). `o.from`: where it was asked ("doc": the document is not scrolled under the
   reader's hand). Nothing else moves the camera to a part. */
async function goNode(id,o={}){const n=id!=null&&id!==""?treeNode(id):null;
  if(S.selCell){S.focusOff=S.selCell;S.selCell=null}
  if(S.selHead){S.selHead=null;document.querySelectorAll("#tw th.hsel").forEach(x=>x.classList.remove("hsel"))}
  if(!n){S.treeOpen=[];focusClear();renderBoxes();renderCells();renderPageTab();crumbNow();fitPage();setHash();docSee(null,o);return}
  if(n.ref&&n.ref!==S.ref){try{await selectEl(n.ref,{pan:false,user:true});await S.rowsP}catch(e){}}
  if(n.ref){const e=S.pv.elements.find(x=>x.ref===n.ref);if(e&&e.item)S.itemSel=e.item.id}   /* its cells are drawn with the item it is part of */
  S.treeOpen=treeChainOf(x=>x.id===n.id)||[];
  renderBoxes();renderCells();renderPageTab();crumbNow();setHash();
  if(n.box)focusSet({id:"node:"+n.id+"@"+S.page,node:n.id,ref:n.ref||S.ref,page:S.page,boxes:[n.box],tag:false,rows:n.rows||undefined,label:n.kind==="block"?(BLAB[n.role]||n.role):n.label,
    els:()=>[document.querySelector(`#doc [data-node="${CSS.escape(n.id)}"]`)]},{pan:true});
  docSee(n,o)}
function docSee(n,o={}){const box=$("#doc");if(!box||box.hidden)return;if(!n&&o.from!=="doc")box.scrollTo({top:0,behavior:"smooth"})}   /* a part's place in the document is its focus's (focusRight) */
function treeGo(id,o){return goNode(id,o)}
/* open the tree down to a part (or to one block of a text): the page's levels go all the way: group, table or text, row or cell */
function treeToRef(ref,row){const ch=treeChainOf(n=>row?n.kind==="block"&&n.ref===ref&&n.row===row:n.kind==="part"&&n.ref===ref);if(!ch)return false;
  const same=ch.length===S.treeOpen.length&&ch.every((id,k)=>S.treeOpen[k]===id);S.treeOpen=ch;return!same}
function treeAt(ref){const o=S.treeOpen.length?treeNode(S.treeOpen[S.treeOpen.length-1]):null;return!!(o&&o.ref===ref)}
function crumbNow(){crumbDraw((S.treeOpen||[]).map(treeNode).filter(Boolean))}
function treeBack(){if((S.selCell||S.selHead)&&treeAt(S.ref)){goNode(S.treeOpen[S.treeOpen.length-1]);return true}return treeUp()}
function treeUp(){if(!S.treeOpen||!S.treeOpen.length)return false;const up=S.treeOpen.slice(0,-1);treeGo(up[up.length-1]||null);return true}
function crumbDraw(openNs){let c=$("#crumb");if(!c){c=document.createElement("div");c.id="crumb";view.appendChild(c);
    c.addEventListener("pointerdown",e=>e.stopPropagation());c.addEventListener("click",e=>{if(e.target.closest("[data-back]")){e.stopPropagation();treeBack();return}
      if(PHONE.matches&&e.target.closest(".lv.cur")){e.stopPropagation();c.classList.toggle("open");return}   /* a phone shows where the reader is; a tap shows the levels above */
      const b=e.target.closest("[data-go]");if(b){e.stopPropagation();c.classList.remove("open");
      goNode(b.dataset.go||null,{from:"path"})}})}
  c.hidden=!openNs.length||!S.showBoxes;
  const last=openNs[openNs.length-1],cell=S.selCell&&last&&last.ref===S.ref?String(S.selCell).split("|"):null;
  const nm=n=>{const e=n.kind==="part"&&S.pv.elements.find(x=>x.ref===n.ref);return e?elName(e).split(" · ")[0]:n.kind==="block"?(BLAB[n.role]||n.role)+": "+n.label:n.label};
  let cl="";if(cell){try{const hs=(S.cells&&S.cells.header||[]).filter(h=>h.cols.includes(cell[1])&&h.box).sort((x,y)=>y.box[1]-x.box[1]),hd=hs.length?headText(hs[0].text):cell[1]&&colHead(cell[1]);cl=[cellLabel(cell[0]),hd].filter(Boolean).join(" · ")}catch(e){}cl=cl||"cell"}
  /* the nest, one level a line, each a step further in: where the reader is, read top to bottom */
  const head=!cell&&S.selHead&&last&&last.ref===S.ref?String(S.selHead).split("\u241f")[0]:null;   /* a column head picked: a level like a cell */
  const kOf=n=>n.kind==="group"?"group":n.kind==="part"?(n.role==="figure"?"figure":/foot|note/.test(n.role||"")?"notes":/head/.test(n.role||"")?"head":/table/.test(n.role||"")||(S.pv.elements.find(e=>e.ref===n.ref)||{}).kind==="table"?"table":"text"):(/foot/.test(n.role||"")?"notes":/head|page-number/.test(n.role||"")?"head":n.role==="heading"?"heading":"text");
  const IC={page:"file",group:"rows-3",table:"table-2",text:"text",heading:"bookmark",head:"panel-top",notes:"asterisk",figure:"image",cell:"square-dashed",colhead:"panel-top"};
  const crumbs=[{go:"",t:"Page",k:"page"}].concat(openNs.map(n=>({go:n.id,t:String(nm(n)),k:kOf(n)}))).concat(cell?[{go:null,t:String(cl),k:"cell"}]:head!=null?[{go:null,t:headText(head),k:"colhead"}]:[]);
  c.innerHTML=`<i class="bk" data-back="1" data-tip="Back one level (Esc)">${licon("chevron-left")}</i>`+crumbs.map((x,i)=>`<button type="button" class="lv${i===crumbs.length-1?" cur":""}" data-k="${x.k}" style="--d:${i}"${x.go!=null?` data-go="${esc(x.go)}"`:""}>${licon(IC[x.k]||"text")}<span class="cnm">${esc(x.t)}</span></button>`).join("")}
