/* the bell: what's new (comments and answers), a small dropdown, separate from the Review work list */
function bellSeen(){try{return localStorage.getItem("fv-bell-seen")||""}catch(e){return ""}}
/* an answer is read when it is opened (one by one); "Mark all read" moves the line for the rest */
function bellRead(){try{return new Set(JSON.parse(localStorage.getItem("fv-bell-read")||"[]"))}catch(e){return new Set()}}
const bellKey=x=>x.it.slug+"|"+x.it.id+"|"+x.a.at;
function bellIsNew(x,seen,read){return(!seen||x.a.at>seen)&&!read.has(bellKey(x))}
function bellMarkRead(x){const r=bellRead();r.add(bellKey(x));try{localStorage.setItem("fv-bell-read",JSON.stringify([...r].slice(-400)))}catch(e){}}
function bellCount(){if(!RV.data)return 0;const seen=bellSeen(),read=bellRead();return bellAnswers().filter(x=>bellIsNew(x,seen,read)).length}   /* new answers to comments */
function rvAllEvents(){const keep=RV.st.book,q=RV.st.q;RV.st.book="";RV.st.q="";try{return rvEvents()}finally{RV.st.book=keep;RV.st.q=q}}
function bellRefresh(){const n=bellCount(),d=$("#bellDot");d.hidden=!n;d.textContent=n>9?"9+":n||""}
async function bellOpen(){const pop=$("#latestPop");if(!pop.hidden){pop.hidden=true;return}
  pop.hidden=false;pop.innerHTML='<div class="rvload"><i></i></div>';
  try{if(!RV.data)await reviewLoad(true)}catch(e){pop.innerHTML=`<div class="empty warn">${esc(e.message)}</div>`;return}
  bellRender(bellSeen());
  bellRefresh()}
/* the bell opens on what the agents said back: each comment with its latest answer, the answer first and large, your words quoted under it;
   "All activity" is the full feed as before */
function bellAnswers(){if(!RV.data)return[];const out=[];
  for(const it of RV.data.items){if(it.kind!=="comment")continue;const ans=(it.answers||[]).filter(a=>a.by&&a.by!==it.by&&(a.text||a.event==="close"));if(!ans.length)continue;
    const last=ans[ans.length-1];out.push({it,a:last,n:ans.length,closed:it.status==="closed"||!it.open})}
  return out.sort((x,y)=>Date.parse(y.a.at)-Date.parse(x.a.at))}
function whenWords(at){const d=new Date(at),now=new Date(),m=(now-d)/6e4;if(m<1)return"just now";if(m<60)return`${Math.round(m)} min ago`;
  if(d.toDateString()===now.toDateString())return d.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"});
  const y=new Date(now);y.setDate(now.getDate()-1);if(d.toDateString()===y.toDateString())return"yesterday";return d.toLocaleDateString([],{day:"numeric",month:"short"})}
function whoWords(by){const b=String(by||"");if(/claude|agent|opus|sonnet/i.test(b))return"An agent";return b||"Someone"}
function bellRender(seen){const pop=$("#latestPop"),mode=S.bellMode||"ans";
  let body;
  if(mode==="all"){const keep=RV.st.book,q=RV.st.q;RV.st.book="";RV.st.q="";try{body=rvActivity()}finally{RV.st.book=keep;RV.st.q=q}}
  else{const L=bellAnswers();
    const RD=bellRead();body=L.length?L.map(({it,a,n,closed})=>{
      /* where first: the page small, the spot on it marked; then what it is and the book; the answer as one quiet line */
      const what=it.name?esc(it.name.split(" · ")[0]):it.ref?"a table":"the page";
      const pg=it.printed?`page ${esc(it.printed)}`:`pdf ${it.page}`,b=(it.where||{}).box||it.box||((it.targets||[]).find(t=>t.box)||{}).box;
      const mk=b?`<i style="left:${b[0]/10}%;top:${b[1]/10}%;width:${Math.max(6,(b[2]-b[0])/10)}%;height:${Math.max(4,(b[3]-b[1])/10)}%"></i>`:"";
      const nw=bellIsNew({it,a},seen,RD);
      return`<button class="ans${nw?" new":""}" data-key="${esc(it.slug+"|"+it.id)}">
        <span class="pt"><img alt="" data-src="/img?slug=${encodeURIComponent(it.slug)}&page=${it.page}&w=240">${mk}</span>
        <span class="mn"><span class="l1"><b>${what}</b><span class="pg">${pg}</span><span class="tm">${whenWords(a.at)}</span></span>
        <span class="l2">${esc(bookWords(it.slug))}<span class="stt ${closed?"is-cl":"is-op"}">${closed?"closed":"answered"}</span></span>
        <span class="l3">${esc(a.text||"")}</span></span></button>`}).join(""):`<div class="empty2">No answers yet.</div>`}
  const nNew=bellAnswers().filter(x=>bellIsNew(x,seen,bellRead())).length;
  pop.innerHTML=`<div class="lp-h"><button data-bm="ans" class="${mode==="ans"?"on":""}">Answers${nNew?`<span class="n">${nNew} new</span>`:""}</button><button data-bm="all" class="${mode==="all"?"on":""}">All activity</button>${nNew?`<button class="mall" data-mall="1">Mark all read</button>`:""}</div><div class="lp-b">${body}</div>`;
  pop.querySelectorAll(".pt img[data-src]").forEach(im=>{im.src=im.dataset.src});   /* as a property: the online copy maps it */
  if(mode==="all")pop.querySelectorAll(".act-ev").forEach(r=>{if(seen&&r.dataset.at>seen)r.classList.add("unseen")});
  /* resting on an answer shows its page large beside the dropdown, the spot marked, the comment and the answer under it */
  const ap=$("#actprev");let at=0,cur="";const hideAp=()=>{clearTimeout(at);cur="";ap.hidden=true};
  pop.onmouseover=e=>{const r=e.target.closest(".ans");if(!r){hideAp();return}const key=r.dataset.key;if(key===cur)return;cur=key;clearTimeout(at);
    at=setTimeout(()=>{if(cur!==key||pop.hidden)return;const x=bellAnswers().find(v=>v.it.slug+"|"+v.it.id===key);if(!x)return;const it=x.it,P=pop.getBoundingClientRect();
      const th=r.querySelector(".pt img"),asp=th&&th.naturalWidth?th.naturalHeight/th.naturalWidth:1.4;
      const room=P.left-40,H=innerHeight-56-16-12-170,W=Math.min(room,H/asp),h=W*asp;if(room<240){ap.hidden=true;return}
      const box=ap.querySelector(".im");box.style.width=W+"px";box.style.height=h+"px";box.replaceChildren();
      if(th){const c=th.cloneNode();c.removeAttribute("data-src");box.append(c)}
      const b=(it.where||{}).box||it.box||((it.targets||[]).find(t=>t.box)||{}).box;
      /* zoomed onto the spot: the view is the marked box with room around it (at least a third of the page), the page image moved and
         scaled inside the frame; with no spot, the whole page */
      let z={s:1,x:0,y:0};
      if(b){const bw=(b[2]-b[0])/1000,bh=(b[3]-b[1])/1000,f=Math.min(1,Math.max(.36,bw*2.2,bh*2.2)),cx=(b[0]+b[2])/2000,cy=(b[1]+b[3])/2000;
        z={s:1/f,x:Math.max(0,Math.min(1-f,cx-f/2)),y:Math.max(0,Math.min(1-f,cy-f/2))};
        box.insertAdjacentHTML("beforeend",`<i style="left:${(b[0]/1000-z.x)*z.s*W}px;top:${(b[1]/1000-z.y)*z.s*h}px;width:${bw*z.s*W}px;height:${bh*z.s*h}px"></i>`)}
      const place=im=>Object.assign(im.style,{position:"absolute",width:W*z.s+"px",height:h*z.s+"px",left:-z.x*z.s*W+"px",top:-z.y*z.s*h+"px",maxWidth:"none",objectFit:"fill"});
      {const im=box.querySelector("img");if(im)place(im)}
      const lv=(it.where||{}).level,cellW=[it.label,it.column].filter(x=>x&&!/^[a-z]{0,4}\d{1,3}$/i.test(String(x).trim())).map(x=>esc(String(x).replace(/(\s*[.·…_]\s*){3,}/g," ").trim())).join(", ");
      const mw=lv==="cell"?`the cell${cellW?` ${cellW}`:""}`:lv==="row"?`the row${it.label?` ${esc(it.label)}`:""}`:lv==="table"?`the whole ${it.name?esc(it.name.split(" · ")[0]):"table"}`:lv==="region"?"the part you marked":"the page";
      ap.querySelector(".tx").innerHTML=`<p class="wh">${licon("crosshair")}On ${mw}</p><p class="me"><b>You</b>${esc(it.text)}</p><p class="ag"><b class="${x.closed?"is-cl":"is-op"}">${x.closed?"Closed":"Answered"}</b>${esc(x.a.text||"")}</p>`;
      ap.style.width=W+"px";ap.style.left=Math.max(16,P.left-24-W)+"px";ap.hidden=false;
      const big=new Image();big.alt="";big.onload=()=>{if(cur!==key)return;place(big);const o=box.querySelector("img");if(o)o.replaceWith(big);else box.prepend(big)};
      big.src=`/img?slug=${encodeURIComponent(it.slug)}&page=${it.page}&w=${WIDTHS.find(v=>v>=W*z.s*(devicePixelRatio||1)*.9)||WIDTHS[WIDTHS.length-1]}`},120)};
  pop.onmouseleave=hideAp;
  if(!S._apWatch){S._apWatch=1;new MutationObserver(()=>{if(pop.hidden)$("#actprev").hidden=true}).observe(pop,{attributes:true,attributeFilter:["hidden"]})}
  pop.onclick=e=>{const m=e.target.closest("[data-bm]");if(m){e.stopPropagation();S.bellMode=m.dataset.bm;bellRender(seen);return}
    if(e.target.closest("[data-mall]")){e.stopPropagation();try{localStorage.setItem("fv-bell-seen",new Date().toISOString())}catch(_){}bellRender(bellSeen());bellRefresh();return}
    const a=e.target.closest(".ans");if(a){const x=bellAnswers().find(v=>v.it.slug+"|"+v.it.id===a.dataset.key);if(x)bellMarkRead(x);bellRefresh();pop.hidden=true;if(x)reviewGo(x.it);return}
    const r=e.target.closest(".ri");if(!r)return;const it=rvItem(r.dataset.key);pop.hidden=true;if(it)reviewGo(it)}}
$("#bellIc").innerHTML=ic("bell");
$("#latestBtn").onclick=e=>{e.stopPropagation();bellOpen()};

document.addEventListener("click",e=>{if(!e.target.closest("#latestPop,#latestBtn"))$("#latestPop").hidden=true});
setInterval(()=>{reviewLoad(false).then(bellRefresh).catch(()=>{})},60000);setTimeout(()=>{reviewLoad(false).then(bellRefresh).catch(()=>{})},3000);
$("#rvX").onclick=reviewClose;$("#rvScrim").onclick=reviewClose;
$("#rvTabs").onclick=e=>{const sc=e.target.closest("button[data-sc]");if(sc){RV.st.scope=sc.dataset.sc;rvSave();reviewRender(true);return}
  const b=e.target.closest("button[data-k]");if(!b)return;RV.st.tab=b.dataset.k;rvSave();reviewRender()};
$("#rvBook").onchange=e=>{RV.st.book=e.target.value;rvSave();reviewRender()};
$("#rvSort").onchange=e=>{RV.st.sort=e.target.value;rvSave();reviewRender()};
$("#rvQ").oninput=e=>{RV.st.q=e.target.value;clearTimeout(RV.qt);RV.qt=setTimeout(()=>reviewRender(),120)};
$("#rvQ").onkeydown=e=>{if(e.key==="Escape"&&e.target.value){e.stopPropagation();e.preventDefault();e.target.value="";RV.st.q="";reviewRender()}else if(e.key==="ArrowDown"){const r=$("#rvB .ri");if(r){e.preventDefault();r.focus()}}};
$("#rvF").onchange=e=>{if(e.target.id==="rvKind"){RV.st.kind=e.target.value;rvSave();reviewRender()}};
$("#rvF").onclick=e=>{const b=e.target.closest("button");if(!b)return;const st=RV.st;
  if("cs" in b.dataset)st.cstatus=b.dataset.cs;else if("au" in b.dataset)st.author=b.dataset.au;else if("kd" in b.dataset)st.kind=b.dataset.kd;else if("wy" in b.dataset)st.why=st.why===b.dataset.wy?"":b.dataset.wy;else return;rvSave();reviewRender()};
$("#rvB").addEventListener("toggle",e=>{const g=e.target.closest&&e.target.closest("details.rg");if(!g||e.target!==g)return;const k=g.dataset.g;
  if(g.open===!RV.closed.has(k))return;if(g.open)RV.closed.delete(k);else RV.closed.add(k);if(g.open)reviewRender(true)},true);
$("#rvB").onclick=async e=>{const m=e.target.closest("button[data-more]");if(m){RV.more.add(m.dataset.more);reviewRender(true);return}
  const sd=e.target.closest("button[data-send]");if(sd){const it=rvItem(sd.dataset.send);if(!it)return;sd.disabled=true;
    try{await post("/api/comment/answer",{slug:it.slug,id:it.id,event:"send",by:noteBy()});status(`comment ${it.id} sent to agents`);await reviewLoad(true);reviewRender(true);if(it.slug===S.slug)loadNotes()}catch(err){status(err.message,"new");sd.disabled=false}return}
  const go=e.target.closest("button[data-go]");if(go){const it=rvItem(go.dataset.go);if(it)reviewGo(it);return}
  const r=e.target.closest(".ri");if(!r)return;
  if(e.target.closest("[data-ex]")){const k=r.dataset.key;if(RV.exp.has(k))RV.exp.delete(k);else RV.exp.add(k);reviewRender(true);return}
  const it=rvItem(r.dataset.key);if(it)reviewGo(it)};
$("#rvB").onkeydown=e=>{const r=e.target.closest(".ri");if(!r)return;
  if(e.key==="Enter"){e.preventDefault();const it=rvItem(r.dataset.key);if(it)reviewGo(it)}
  else if(e.key===" "||e.key==="ArrowRight"||e.key==="ArrowLeft"){e.preventDefault();const k=r.dataset.key;if(e.key==="ArrowLeft")RV.exp.delete(k);else if(e.key==="ArrowRight")RV.exp.add(k);else if(RV.exp.has(k))RV.exp.delete(k);else RV.exp.add(k);reviewRender(true);const n=[...$("#rvB").querySelectorAll(".ri")].find(x=>x.dataset.key===k);if(n)n.focus({preventScroll:true})}
  else if(e.key==="ArrowDown"||e.key==="ArrowUp"){e.preventDefault();const all=[...$("#rvB").querySelectorAll(".ri")],i=all.indexOf(r),n=all[i+(e.key==="ArrowDown"?1:-1)];if(n){n.focus();n.scrollIntoView({block:"nearest"})}else if(e.key==="ArrowUp")$("#rvQ").focus()}};

