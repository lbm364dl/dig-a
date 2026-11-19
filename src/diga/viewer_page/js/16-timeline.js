async function tlOpen(){const ref=S.ref;if(!ref||!S.el)return;const t=await api("/api/timeline",{slug:S.slug,ref});if(S.ref!==ref)return;
  S.elNow=S.el;S.tl={ref,steps:t.steps,i:t.steps.length-1};S.mode="settled";await tlGo(t.steps.length-1)}
async function tlGo(i){const T=S.tl;if(!T)return;i=Math.max(0,Math.min(T.steps.length-1,i));T.i=i;const st=T.steps[i];
  const last=i===T.steps.length-1;
  T.cache=T.cache||new Map();
  const get=j=>{const x=T.steps[j];if(!x||j===T.steps.length-1)return null;if(!T.cache.has(x.n))T.cache.set(x.n,api("/api/element",{slug:S.slug,ref:T.ref,upto:x.n}));return T.cache.get(x.n)};
  S.el=last?S.elNow:await get(i);if(S.tl!==T||T.i!==i)return;
  const rx=$("#tlrail")?$("#tlrail").scrollLeft:0;renderEl();if($("#tlrail"))$("#tlrail").scrollLeft=rx;get(i+1);get(i-1);     /* the neighbours load meanwhile: the next step shows at once */
  const tw=$("#tw"),td=document.querySelector("#tw td.tlchg");
  if(tw&&td){const a=tw.getBoundingClientRect(),b=td.getBoundingClientRect();if(b.top<a.top+40||b.bottom>a.bottom-10)td.scrollIntoView({block:"center",inline:"nearest"})}
  const rl=$("#tlrail"),r=$("#tlrail .on");if(rl&&r)rl.scrollLeft=r.offsetLeft-rl.clientWidth/2}
/* the record changed while the history is open (the reader's own decision, or an agent's): its steps are read again. On the latest
   step the reader stays on the latest; on an earlier one they stay on that step. `now` is the part as it stands, when already loaded */
async function tlRefresh(now){const T=S.tl;if(!T||T.ref!==S.ref)return;
  let t,el;try{[t,el]=await Promise.all([api("/api/timeline",{slug:S.slug,ref:T.ref}),now||api("/api/element",{slug:S.slug,ref:T.ref})])}catch(e){return}
  if(S.tl!==T||S.ref!==T.ref)return;
  const wasLast=T.i===T.steps.length-1,n=(T.steps[T.i]||{}).n,same=t.steps.length===T.steps.length&&(t.steps[t.steps.length-1]||{}).n===(T.steps[T.steps.length-1]||{}).n;
  S.elNow=el;if(same&&wasLast){S.el=el;renderEl();return}
  T.steps=t.steps;const at=wasLast?-1:t.steps.findIndex(x=>x.n===n);
  await tlGo(at<0?t.steps.length-1:at)}
function tlClose(){if(!S.tl)return;S.el=S.elNow||S.el;S.tl=null;S.elNow=null;renderEl()}
function tlHtml(){const T=S.tl,st=T.steps[T.i],w=whoOf(st.by),n=T.steps.length;
  const when=new Date(st.at),day=isNaN(when)?"":when.toLocaleDateString(undefined,{day:"numeric",month:"short"})+" "+when.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit",hour12:false});
  const rail=T.steps.map((x,j)=>`<button class="d k-${TL_KIND[x.kind]||"note"}${x.changes?" big":""}${j===T.i?" on":""}" data-tl="${j}" aria-label="step ${j+1}" data-tip="${esc(x.text.slice(0,140))}${x.count>1?` (and ${x.count-1} more)`:""}"></button>`).join("");
  const items=st.items&&st.items.length>1?`<ul data-tip="${esc(st.items.join("\n"))}">${st.items.slice(0,2).map(t=>`<li>${esc(t)}</li>`).join("")}${st.items.length>2?`<li class="more">and ${st.items.length-2} more</li>`:""}</ul>`:`<p data-tip="${st.text.length>150?esc(st.text):""}">${esc(st.text)}</p>`;
  const touched=st.cells.length?`<span class="tlc">${st.cells.length} cell${st.cells.length===1?"":"s"} marked in the table</span>`:st.whole?`<span class="tlc">the whole table read again, laid out differently</span>`:"";
  return`<div class="tl"><div class="tlrail" id="tlrail">${rail}<span class="now${T.i===n-1?" on":""}">now</span></div>
    <div class="tlcard"><button class="ic" data-tlstep="-1" aria-label="earlier" ${T.i?"":"disabled"}>‹</button>
      <div class="tlb"><div class="tlh">${avatar(st.by,18)}<b>${esc(w.t)}</b><span class="dim">${esc(day)}</span><span class="dim tln">step ${T.i+1} of ${n}</span></div>${items}${touched}</div>
      <button class="ic" data-tlstep="1" aria-label="later" ${T.i<n-1?"":"disabled"}>›</button><button class="ic" id="tlX" aria-label="close the timeline" data-tip="Back to the table as it is now">✕</button></div></div>`}
function tlMark(){const T=S.tl;if(!T)return;const st=T.steps[T.i];let first=null;
  for(const k of st.cells){const td=tdOf(k);if(td){td.classList.add("tlchg");first=first||td}}
}
document.addEventListener("click",e=>{const d=e.target.closest&&e.target.closest("#tabEl [data-tl],#tabEl [data-tlstep],#tabEl #tlX");if(!d)return;
  if(d.id==="tlX")tlClose();else if(d.dataset.tl!=null)tlGo(+d.dataset.tl);else tlGo(S.tl.i+(+d.dataset.tlstep))});
