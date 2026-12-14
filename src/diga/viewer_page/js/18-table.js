function renderRowNote(){const n=$("#rown");if(!n)return;
  if(!S.rows||S.rows.why)n.textContent="";
  else{const v=Object.values(S.rows.rows);const approx=v.some(x=>x.approx);n.textContent=v.length?(approx?"≈ rows placed roughly":""):"";n.dataset.tip=v.length?"Hover a row to see its line on the scan"+(approx?" (placed from the rough layer: approximate)":""):"No row positions for this element"}}
function rowAttrs(el,r){return ` data-row="${esc(r.id)}"`}
/* ---- the faithful layer (docs/faithful.md): drawn as printed, never resolved ---- */
const ROLE_WORD={section:"heading over the table",item:"item heading",data:"data",subtotal:"subtotal",total:"total",carried:"carried from the page before",note:"note",units:"units line"};
function structOf(el){ /* the header, roles and spans the viewer can draw; a span over columns the table no longer has, or not side by side, is drawn flat */
  const s=el.structure||{},ids=el.columns.map(c=>c.id),spans={},used={},under={},rowIds=new Set(el.rows.map(r=>r.id));
  for(const x of s.spans||[]){const idx=x.cols.map(c=>ids.indexOf(c)),a=Math.min(...idx),b=Math.max(...idx);
    const rows=(x.rows||[x.row]).filter(r=>rowIds.has(r));   /* a span DOWN rows: one merged cell over these lines (a brace) */
    if((x.cols.length<2&&rows.length<2&&!(rows.length&&rows[0]!==x.row))||idx.some(i=>i<0)||b-a+1!==idx.length||!x.cols.includes(x.anchor))continue;
    const cs=ids.slice(a,b+1);if(rows.some(r=>cs.some(c=>(used[r]||new Set()).has(c))))continue;
    for(const r of rows){const u=used[r]||(used[r]=new Set());cs.forEach(c=>u.add(c))}
    for(const r of rows.slice(1)){const u=under[r]||(under[r]=new Set());cs.forEach(c=>u.add(c))}
    /* the lines shown may begin below the line that holds the value (a part of the table): the merged cell then starts on the first line shown */
    (spans[rows[0]]=spans[rows[0]]||[]).push({...x,cols:cs,rows,cut:rows[0]!==x.row})}
  const header=s.header||[];
  return {header,depth:Math.max(s.header_depth||0,...header.map(h=>h.levels[1])),problems:s.header_problems||[],roles:s.roles||{},spans,under,leaf:s.leaf_heads||{}}}
const headText=t=>String(t??"").replace(/\s*\/\s*/g," ").replace(/[.:,\s]+$/,"").trim();
function spanWords(el,ST,s){ /* "printed across au brut and au net (COMMERCE GÉNÉRAL › QUANTITÉS importées), centred, held in the au brut column" */
  const name=c=>{const others=s.cols.filter(o=>o!==c);
    const own=ST.header.filter(h=>h.cols.includes(c)&&!others.some(o=>h.cols.includes(o))).sort((a,b)=>a.levels[0]-b.levels[0]);
    return own.length?headText(own[0].text):headText((el.columns.find(x=>x.id===c)||{}).name||c)};
  const names=s.cols.map(name),common=ST.header.filter(h=>s.cols.every(c=>h.cols.includes(c))).sort((a,b)=>a.levels[0]-b.levels[0]).map(h=>headText(h.text));
  const list=names.length<3?names.join(" and "):names.slice(0,-1).join(", ")+" and "+names[names.length-1];
  const al={left:"set to the left",right:"set to the right"}[s.align]||"centred";
  const rows=s.rows||[s.row];
  if(rows.length>1)return `printed once for ${rows.length} lines${s.cols.length>1?", across "+list:""} (a brace, or a figure set between the lines), held on the first line in the ${names[s.cols.indexOf(s.anchor)]} column. One figure for these lines together: not a value of one line alone`;
  return `printed across ${list}${common.length?" ("+common.join(" › ")+")":""}, ${al}, held in the ${names[s.cols.indexOf(s.anchor)]} column. One figure over these columns: not a value of that column alone`}
/* a unit line in the printed head ("fr. c.", "Quint¹ métr.", "( . . . 1 000 hectares . . . )", "Millions £"): drawn quieter */
const isUnitHead=t=>{t=String(t??"").trim();return t.length<48&&(/^\(.*\)\.?$/.test(t)||/^(fr\.|francs?\b|mille\b|milliers?\b|quint|millions?\b|thousands?\b|tons?\b|tonnes?\b|metric\b|kg\b|kilo|hectol|hectares?\b|ha\b|acres?\b|bushels?\b|cwt|lbs?\b|£|\$|%|per\s?cent|gulden|fl\.|guilders?\b|in\s+1[ .,]?000|1[ .,]?000\b)/i.test(t))};
function headHtml(el,ST){ /* the printed header: one row per header line, each cell over its columns and lines; the column ids as a last line only with Structure on (R35) */
  const cols=el.columns,ids=cols.map(c=>c.id),N=ids.length,D=ST.depth;
  const SUBH=(el.structure&&el.structure.depth)||{},wOf=cs=>cs.reduce((n,c)=>n+Math.max(1,SUBH[c]||1),0),cspan=cs=>wOf(cs)>1?` colspan="${wOf(cs)}"`:"";
  const tipOf=(text,cs,lv)=>esc(`<b>printed header</b>: ‘${esc(text)}’\nover ${cs.length>1?`${cs.length} columns, ${esc(cs[0])} to ${esc(cs[cs.length-1])}`:"column "+esc(cs[0])}${lv?`, header line${lv[0]===lv[1]?" "+lv[0]:`s ${lv[0]} to ${lv[1]}`}`:""}\nclick to show it on the scan`);
  if(!ST.header.length||!D){
    const th=cols.map((c,i)=>`<th${cspan([c.id])} class="${i===0?"l":""}" data-hk="${esc(headKey({text:c.name,cols:[c.id]}))}" data-cols="${esc(c.id)}" data-tip="${esc(esc(c.id))}">${esc(c.name)}</th>`).join("");
    return {printed:false,html:`<tr><th class="ix">#</th>${th}</tr>`,note:el.kind==="table"&&(el.role||"table")==="table"&&N>1?`<div class="hnote" data-tip="The column names are shown. The header as printed (its lines and the cells spanning columns) is recorded with dig-a header or dig-a structure">no printed header recorded</div>`:""}}
  const occ=Array.from({length:D},()=>Array(N).fill(false)),start={},bad=[];
  const list=ST.header.map(h=>({h,idx:h.cols.map(c=>ids.indexOf(c))})).sort((a,b)=>a.h.levels[0]-b.h.levels[0]||Math.min(...a.idx)-Math.min(...b.idx));
  for(const x of list){const {h,idx}=x,a=Math.min(...idx),b=Math.max(...idx),t=h.levels[0]-1,u=h.levels[1]-1;
    if(idx.some(i=>i<0)||b-a+1!==idx.length||t<0||u<t){bad.push(h);continue}
    let free=true;for(let l=t;l<=u;l++)for(let i=a;i<=b;i++)if(occ[l][i])free=false;
    if(!free){bad.push(h);continue}
    for(let l=t;l<=u;l++)for(let i=a;i<=b;i++)occ[l][i]=true;start[t+","+a]={h,a,b}}
  let html="";
  /* R35: the column ids are an internal name: drawn as a last header line only with Structure on, otherwise in the tooltip */
  const B=S.struct?"":" bot";
  for(let l=0;l<D;l++){let tr=l===0?`<th class="ix${B}" rowspan="${D+(S.struct?1:0)}">#</th>`:"";
    for(let i=0;i<N;i++){const x=start[l+","+i];
      if(x){const h=x.h,cs=ids.slice(x.a,x.b+1),rs=h.levels[1]-h.levels[0]+1,hk=headKey(h);
        tr+=`<th${cspan(cs)}${rs>1?` rowspan="${rs}"`:""} class="${cs.length>1?"wide":i===0?"l":""}${h.levels[1]<D&&cs.length>1?" gr":""}${h.levels[1]>=D?B:""}${h.levels[1]>=D&&h.levels[0]>1&&isUnitHead(h.text)?" unit":""}${S.selHead===hk?" hsel":""}" data-hk="${esc(hk)}" data-cols="${esc(cs.join(" "))}" data-tip="${tipOf(h.text,cs,h.levels)}">${headMarks(h,cs,esc(h.text).split(" / ").join("<br>"))}</th>`;continue}
      if(!occ[l][i])tr+=`<th${cspan([ids[i]])} class="gap${l===D-1?B:""}"></th>`}
    html+=`<tr>${tr}</tr>`}
  if(S.struct)html+=`<tr class="ids">${cols.map(c=>`<th${cspan([c.id])} data-cols="${esc(c.id)}" data-tip="${esc(`column <b>${esc(c.id)}</b>, as refs name it${(ST.leaf[c.id]||[]).length?"\nprinted head: "+esc(ST.leaf[c.id].map(headText).join(" › ")):""}`)}">${esc(c.id)}</th>`).join("")}</tr>`;
  const probs=ST.problems.concat(bad.map(h=>`‘${h.text}’ cannot be drawn where it is recorded (${h.cols.join(", ")}, lines ${h.levels.join("-")})`));
  return {printed:true,html,note:probs.length?`<div class="elwarn" style="padding:0 0 3px">Printed header: ${probs.map(esc).join(" | ")}</div>`:""}}
function fixSpanDiffs(el){ /* a figure printed across columns that the other reading put in one of them is the same figure: not a difference */
  const f=el.first;if(!f||f.spanSame)return;f.spanSame={};
  const sp=(el.structure&&el.structure.spans)||[];if(!sp.length)return;
  const cells=Object.fromEntries(el.rows.map(r=>[r.id,r.cells])),blank=v=>!String(v??"").trim(),drop=new Set();
  for(const s of sp){const c=cells[s.row];if(!c)continue;
    const ds=new Map(f.diffs.filter(d=>d.row===s.row&&s.cols.includes(d.col)).map(d=>[d.col,d]));if(!ds.size)continue;
    const other=s.cols.map(k=>ds.has(k)?ds.get(k).other:c[k]),mine=s.cols.map(k=>c[k]).filter(v=>!blank(v)),theirs=other.filter(v=>!blank(v));
    if(mine.length===1&&theirs.length===1&&String(mine[0]).trim()===String(theirs[0]).trim()){
      for(const k of ds.keys())drop.add(mk(s.row,k));f.spanSame[mk(s.row,s.anchor)]=s.cols[other.findIndex(v=>!blank(v))]}}
  if(drop.size)f.diffs=f.diffs.filter(d=>!drop.has(mk(d.row,d.col)))}
/* R35: figures on a common edge. Per column of figures: the widest decimal part (a separator and 1-2 digits; 3 digits are
   thousands), the widest trailing mark and footnote key; each cell pads on the right by what it lacks, so units, decimals and
   thousands line up whatever the print's convention, and a key hangs to the right of the figure without pushing it */
const isFig=v=>{v=String(v??"").trim();return !!v&&!isText(v)&&/\d/.test(v)};
const figFrac=v=>{const m=String(v??"").trim().match(/[.,·]\d{1,2}(?=\D*$)/);return m?m[0].length:0};
const figTail=v=>{const m=String(v??"").trim().match(/\D*$/);return m?m[0].length:0};
function figPlan(el){const plan={};
  for(const c of el.columns.slice(1)){let n=0,t=0,F=0,T=0,K=0;
    for(const r of el.rows){const v=r.cells[c.id];if(!String(v??"").trim())continue;t++;if(!isFig(v))continue;n++;
      F=Math.max(F,figFrac(v));T=Math.max(T,figTail(v));const k=el.keys[mk(r.id,c.id)];if(k)K=Math.max(K,String(k).length)}
    if(n&&n>=t*.6)plan[c.id]={F,T,K}}
  return plan}
function figPad(p,v){const fig=isFig(v);const d=(p.F-(fig?figFrac(v):0))+.5*(p.T-(fig?figTail(v):0))+.75*p.K;return Math.max(0,Math.round(d*100)/100)}
function tableHtml(el,mode){
  const cols=el.columns,f=el.first;
  const th=cols.map((c,i)=>`<th class="${i===0?"l":""}" data-tip="${esc(c.id)}">${esc(c.name)}</th>`).join("");
  const rowCls=r=>el.rowdoubts[r.id]?"rowdoubt":"";
  const dif=new Map();if(f)for(const d of f.diffs)dif.set(mk(d.row,d.col),d);
  const inv={};if(f)for(const [a,b] of Object.entries(f.rowmap))inv[b]=a;
  const icol={};if(f)for(const [a,b] of Object.entries(f.colmap))icol[b]=a;
  const FP=mode==="settled"||mode==="diff"?figPlan(el):{};
  /* one settled cell; x (optional) draws it over several columns: x.cols (the grid columns it covers), x.anchor (the one holding
     the value), x.align, x.wide (a heading's label run across the rest of the row), x.say (plain words for the tooltip) */
  const settledCell=(r,c,j,d,x)=>{x=x||{};const cs=x.cols||[c.id],at=x.anchor||c.id;
    const m={cls:[],tip:[]};if(x.say)m.tip.push(esc(x.say));
    for(const k of [at,...cs.filter(y=>y!==at)]){const mi=cellInfo(el,r.id,k);for(const y of mi.cls)if(!m.cls.includes(y))m.cls.push(y);m.tip.push(...mi.tip)}
    const cls=m.cls.slice();const v=r.cells[at];if(isText(v))cls.push("tx");let h=cellHtml(el,r.id,at,v);
    if(x.above!=null&&!String(v??"").trim()){h=`<span class="rpv">${esc(x.above)}</span>`;m.tip.push("printed on a line above the ones shown: it holds for these lines too")}
    /* R94: a repeat mark stays as printed; the value it stands for is shown beside it, faint, and said in the tooltip */
    {const rp=el.repeats&&el.repeats[r.id+"|"+at];if(rp){cls.push("rpt");if(rp.value!=null)h+=`<span class="rpv">${esc(rp.value)}</span>`;
      m.tip.push(rp.said?`<b>a repeat mark</b>: it stands for ‘${esc(rp.value)}’, says ${esc(rp.said)}${rp.seen?` (${esc(rp.seen)})`:""}`:rp.from?`<b>same as above</b>: ${rp.part?`read against line ${el.rows.findIndex(y=>y.id===rp.from)+1}, the mark ${esc(rp.mark)} stands for its words: ‘${esc(rp.value)}’`:`the print repeats ‘${esc(rp.value)}’ with the mark ${esc(rp.mark)} (from line ${el.rows.findIndex(y=>y.id===rp.from)+1})`}`
        :rp.far?`<b>same as above</b>: the table goes on from ${esc(rp.far)}, where the print has ‘${esc(rp.value)}’; the mark ${esc(rp.mark)} repeats it`
        :rp.under==="figures"?`<b>a repeat mark</b> written as a word in a column of figures: no value read for it`
        :rp.under?`<b>a repeat mark</b> written as a word under a figure: not read as that figure`
        :rp.either&&rp.either.length?`<b>a repeat mark, not settled</b>: the value above is itself written with a mark, and the print uses this both ways: ${rp.either.map(x=>"‘"+esc(x)+"’").join(" or ")}`
        :`<b>a repeat mark</b> with nothing it can be read against on this page`)}}
    if(j===0||x.wide){for(const i of el.rowdoubts[r.id]||[])m.tip.push(`<b>doubt on the row ${esc(i.id)}</b>: ${esc(i.reason)}`);
      for(const n of el.rownotes[r.id]||[]){m.tip.push(`<b>note n${n.n}</b>: ${esc(n.text)}`);cls.push("note")}}
    const ds=mode==="diff"?cs.map(k=>dif.get(mk(r.id,k))).filter(Boolean):[];
    if(ds.length){h=`<s>${ds.map(y=>esc(y.other)||"(blank)").join(" | ")}</s>${h}`;cls.push("dif");m.tip.push("<b>first reading</b>: "+ds.map(y=>(cs.length>1?esc(y.col)+" ":"")+(esc(y.other)||"(blank)")).join(", "))}
    const same=mode==="diff"&&f&&f.spanSame&&f.spanSame[mk(r.id,at)];
    if(same)m.tip.push(`<b>first reading</b>: the same figure, put in the ${esc(headText((cols.find(y=>y.id===same)||{}).name||same))} column alone (not a difference)`);
    if(mode==="diff"&&f&&!f.rowmap[r.id])cls.push("add");
    {const mn=el.meanings&&el.meanings[mk(r.id,at)];if(mn&&mn.length)m.tip.push("<b>the book's legend</b>: "+mn.map(y=>esc(meanSays(y))).join("; "))}
    if(x.wide){cls.push("wide");h=`<span class="wl">${h}</span>`}else if(cs.length>1||(x.rows||[]).length>1){cls.push("span");if(cs.length<=1){cls.push("vspan");if(/^(before|after|both)$/.test(x.brace||""))cls.push("br-"+x.brace);else if(x.said)cls.push("br-none");h=`<span class="vs">${h}</span>`}}
    let al=(cs.length>1||(x.rows||[]).length>1)&&!x.wide?` style="text-align:${{left:"left",right:"right"}[x.align]||"center"}"`:"";
    if(!al&&!x.wide&&j>0&&FP[at]&&!isText(v)&&mode!=="diff"){cls.push("dn");const p=figPad(FP[at],v);if(p)al=` style="--dp:${p}ch"`}
    const rs=x.rows||[r.id],cover=rs.flatMap(q=>cs.map(k=>mk(q,k)));
    return `<td${cs.length>1?` colspan="${cs.length}"`:""}${rs.length>1?` rowspan="${rs.length}"`:""}${cover.length>1?` data-cover="${esc(cover.join(" "))}"`:""} data-cell="${esc(r.id)}|${esc(at)}" class="${j===0&&!x.wide?"l ":""}${cls.join(" ")}"${al}${m.tip.length?` data-tip="${m.tip.join("\n\n").replace(/"/g,"&quot;")}"`:""}>${h}</td>`};
  if(mode==="settled"||mode==="diff"){
    const ST=structOf(el),ids=cols.map(c=>c.id);
    /* R129.4: a label printed in the margin beside a brace (CÉRÉALES beside Froment … Orge), in no column of the table: one cell
       spanning the lines it encloses, in a margin column of its own; the lines keep their own labels */
    const MG=new Map(),MGin=new Set();
    /* a margin label goes on the first of its lines that is shown (a part may begin inside the brace) */
    {const shown=new Set(el.rows.map(r=>r.id));for(const g0 of ((el.structure&&el.structure.braces)||[]).filter(g=>g.margin&&(g.rows||[]).length>1)){const rows=g0.rows.filter(x=>shown.has(x));if(!rows.length)continue;
      const g={...g0,rows,all:g0.rows.length};MG.set(rows[0],g);rows.slice(1).forEach(x=>MGin.add(x))}}
    const mgCell=rid=>{if(!MG.size||MGin.has(rid))return "";const g=MG.get(rid);
      return g?`<td class="mg" rowspan="${g.rows.length}" data-tip="${esc(`<b>${esc(g.label)}</b>: printed once in the margin beside a brace over ${g.all>g.rows.length?`${g.all} lines, ${g.rows.length} of them shown`:`these ${g.rows.length} lines`}`)}">${esc(g.label)}</td>`:`<td class="mg"></td>`};
    const LN=(el.structure&&el.structure.lines)||{},IND0=Math.max(0,Math.min(...Object.values(LN).filter(x=>x.indent!=null&&x.indent>=0).map(x=>x.indent),Infinity)===Infinity?0:Math.min(...Object.values(LN).filter(x=>x.indent!=null&&x.indent>=0).map(x=>x.indent)));
    /* a printed column that holds labels at nested levels (a good, a brace, its kinds; TOTAUX, a brace, Quantités and Valeurs) is drawn as
       that many sub-columns: a label placed in the column stands at its level over its lines, a plain cell at its own level out to the
       column's right edge. Only what the record says (structure.depth, levels, gathers); a table with none is drawn as before */
    const G=(el.structure&&el.structure.gathers)||[],SUB=(el.structure&&el.structure.depth)||{},subN=id=>Math.max(1,SUB[id]||1),LVS=(el.structure&&el.structure.levels)||{};
    const RID=new Set(el.rows.map(r=>r.id)),LP={},LPin={},CPL={},underOf={};
    for(const g of G)for(const q of g.points||[]){
      if(q.kind==="cell"&&q.level)CPL[q.row+"|"+q.col]=q.level;
      if(q.kind==="label"&&q.place==="in"&&subN(q.col)>1){const rs=(g.rows||[]).filter(x=>RID.has(x));if(!rs.length)continue;const key=q.col+"|"+(q.level||0);
        (LP[rs[0]]||(LP[rs[0]]={}))[key]={q,rs,g};rs.slice(1).forEach(x=>(LPin[x]||(LPin[x]=new Set())).add(key))}}
    for(const x of (el.structure&&el.structure.spans)||[])if((x.rows||[]).length>1&&x.cols.length===1)x.rows.slice(1).forEach(q=>{underOf[q+"|"+x.cols[0]]=x.rows[0]});
    /* a cell printed across several columns cannot cross a label that runs down from a line above: it stops before that column, and a label that would begin on its line begins on the next */
    const held=(rid,cid)=>{let n=0;for(let k=0;k<subN(cid)-1;k++)if(LPin[rid]&&LPin[rid].has(cid+"|"+k))n++;return n};
    const defer=(rid,cid)=>{for(const key of Object.keys(LP[rid]||{})){if(key.slice(0,key.lastIndexOf("|"))!==cid)continue;const lp=LP[rid][key];delete LP[rid][key];lp.rs=lp.rs.slice(1);
      if(lp.rs.length){(LP[lp.rs[0]]||(LP[lp.rs[0]]={}))[key]=lp;LPin[lp.rs[0]]&&LPin[lp.rs[0]].delete(key)}}};
    const reach=(rid,cs)=>{let n=1;while(n<cs.length&&!held(rid,cs[n]))n++;cs=cs.slice(0,n);cs.forEach(c=>defer(rid,c));return cs};

    /* a span whose gather says what marks are printed (even none) draws only those: the plain bracket is kept for a span nobody has said */
    const markSaid=sp=>G.some(g=>g.marks!=null&&(g.points||[]).some(q=>q.kind==="cell"&&q.row===sp.row&&q.col===sp.cols[0]));
    const lvlOf=(rid,cid)=>{const a=(LVS[rid]||{})[cid];return a!=null?a:(CPL[rid+"|"+cid]||0)};
    const sub=(r,c,td,under)=>{const n=subN(c.id);if(n<2)return td;let need=0;for(let k=0;k<n-1;k++)if((LP[r.id]||{})[c.id+"|"+k]||(LPin[r.id]&&LPin[r.id].has(c.id+"|"+k)))need=k+1;
      /* a line a label runs beside stands at least one step inside it, whatever was recorded for the line itself */
      const L=Math.min(n-1,Math.max(need,lvlOf(underOf[r.id+"|"+c.id]||r.id,c.id)));let out="";
      for(let k=0;k<L;k++){const key=c.id+"|"+k,lp=(LP[r.id]||{})[key];
        if(lp)out+=`<td class="tx span vspan lblp${lp.q.brace?" br-"+lp.q.brace:""}${S.selLabel===lp.g.id+"|"+(lp.q.col||"")?" lbl-sel":""}" rowspan="${lp.rs.length}" data-label="${esc(lp.g.id+"|"+(lp.q.col||""))}" data-rows="${esc(lp.rs.join(","))}" data-tip="${esc(esc(`printed once in this column for ${lp.rs.length} lines${(k=>k.length?", with a "+k.join(" and a ")+" to them":lp.g.marks?", with no mark printed":"")([...new Set((lp.g.marks||[]).map(m=>m.kind))])}`))}"><span class="vs">${esc(lp.q.text||"")}</span></td>`;
        else if(!(LPin[r.id]&&LPin[r.id].has(key)))out+=`<td class="sube"></td>`}
      if(under)return out;
      const w=n-L;return out+(w>1&&!/^<td[^>]*\scolspan=/.test(td)?td.replace(/^<td/,`<td colspan="${w}"`):td)};
    const wide=(td,cs,rid)=>{const extra=cs.reduce((m,c)=>m+subN(c)-1-(rid?held(rid,c):0),0);return extra?(/^<td[^>]*\scolspan="(\d+)"/.test(td)?td.replace(/colspan="(\d+)"/,(m,x)=>`colspan="${+x+extra}"`):td.replace(/^<td/,`<td colspan="${1+extra}"`)):td};
    const rowHtml=(r,i)=>{
      const ro=ST.roles[r.id]||{role:"data",recorded:false};
      const rb=ro.role!=="data"?`<span class="rb${ro.recorded?"":" inf"}" data-tip="${esc(ro.recorded?`this line's role, as recorded: <b>${ROLE_WORD[ro.role]||ro.role}</b>${ro.wide?", its label printed across the table":""}`:`this line's role is <b>guessed</b> from the line (nothing recorded): ${ROLE_WORD[ro.role]||ro.role}`)}">${esc(ro.role)}</span>`:"";
      let tds;
      const filled=ids.filter(k=>String(r.cells[k]??"").trim());
      const lab=ro.wide&&(ro.role==="section"||ro.role==="item")?ids.findIndex(k=>isText(r.cells[k])):-1;
      if(lab>=0&&filled.every(k=>ids.indexOf(k)<=lab))   // a heading printed across the table: its label runs over the rest of the row
        {const cs=reach(r.id,ids.slice(lab));tds=cols.slice(0,lab).map((c,j)=>sub(r,c,settledCell(r,c,j,dif.get(mk(r.id,c.id))),false)).join("")+wide(settledCell(r,cols[lab],lab,null,{cols:cs,anchor:ids[lab],wide:true}),cs,r.id)
          +cols.slice(lab+cs.length).map((c,j)=>sub(r,c,settledCell(r,c,lab+cs.length+j,dif.get(mk(r.id,c.id))),false)).join("")}
      else{const start=new Map((ST.spans[r.id]||[]).map(s=>[s.cols[0],s])),skip=new Set(ST.under[r.id]||[]);
        tds=cols.map((c,j)=>{if(skip.has(c.id))return sub(r,c,"",true);const s=start.get(c.id);
          if(s){const sc=s.cols.length>1?reach(r.id,s.cols):s.cols;sc.forEach(k=>skip.add(k));const td=settledCell(r,c,j,null,{cols:sc,rows:s.rows,anchor:sc.includes(s.anchor)?s.anchor:sc[0],align:s.align,say:spanWords(el,ST,s),brace:s.brace,said:markSaid(s),above:s.cut?s.value:null});return sc.length>1?wide(td,sc,r.id):sub(r,c,td,false)}
          return sub(r,c,settledCell(r,c,j,dif.get(mk(r.id,c.id))),false)}).join("")}
      /* a label is set in as far as the page sets it in (its printed or recorded indent); where the page was not measured, not at all */
      const ln=LN[r.id]||{},ind=ln.indent==null?null:Math.max(0,ln.indent-IND0);
      return `<tr class="${rowCls(r)} r-${esc(ro.role)}${ind?" ind":""}${ln.under_how==="assumed"?" und-a":""}"${ind?` style="--ind:${ind}"`:""}${rowAttrs(el,r)}><td class="ix">${i+1}${rb}</td>${mgCell(r.id)}${tds}</tr>`};
    const hd=headHtml(el,ST);
    if(MG.size)hd.html=hd.html.replace(/#<\/th>/,`#</th><th class="mg" rowspan="${hd.printed?(ST.depth||1)+(S.struct?1:0):1}" data-tip="${esc("Labels printed in the margin beside a brace, over the lines the brace encloses (no column of the table holds them)")}"></th>`);
    const nest=false;
    return hd.note+`<table class="t dal${hd.printed?" ph":""}${nest?" nest":""}"><thead>${hd.html}</thead><tbody>`+el.rows.map(rowHtml).join("")+"</tbody></table>"
      +(mode==="diff"&&f&&f.only_first.length?`<div class="sect"><h3>rows only in the first reading</h3>${f.only_first.map(x=>`<div class="mono">${esc(x)}</div>`).join("")}</div>`:"");
  }
  // first reading, or side by side: the first reading's own rows and columns
  const fc=f.columns,fcells=Object.fromEntries(f.rows.map(r=>[r.id,r.cells]));
  const fdif=new Set(f.diffs.map(d=>mk(d.first_row,d.first_col)));
  const matchedFirstRows=new Set(Object.values(f.rowmap));
  const firstCell=(rid,c,j,show)=>{const v=(fcells[rid]||{})[c.id];const d=fdif.has(mk(rid,c.id));
    return `<td class="${j===0?"l ":""}${isText(v)?"tx ":""}${d?"dif":""}${!matchedFirstRows.has(rid)?" only":""}">${esc(v??"")}</td>`};
  if(mode==="reading"){      /* History: one reading as it came, in its own lines and columns, nothing compared */
    return `<table class="t"><thead><tr><th class="ix">#</th>${fc.map((c,i)=>`<th class="${i===0?"l":""}">${esc(c.name)}</th>`).join("")}</tr></thead><tbody>`+
      f.rows.map((r,i)=>`<tr data-row="${esc(r.id)}"><td class="ix">${i+1}</td>${fc.map((c,j)=>{const v=(fcells[r.id]||{})[c.id];return`<td class="${j===0?"l ":""}${isText(v)?"tx":""}" data-cell="${esc(r.id+"|"+c.id)}">${esc(v??"")}</td>`}).join("")}</tr>`).join("")+"</tbody></table>";
  }
  if(mode==="first"){
    return `<div class="dim" style="padding:2px 0 6px">first reading ${esc(f.reader||"")} ${esc((f.model||"").split("/").pop())} · ${esc(f.made)} · ${f.rows.length} rows × ${fc.length} columns. Orange: the settled value differs. Red: row not in the settled content.</div>`+
      `<table class="t"><thead><tr><th class="ix">#</th>${fc.map((c,i)=>`<th class="${i===0?"l":""}">${esc(c.name)}</th>`).join("")}</tr></thead><tbody>`+
      f.rows.map((r,i)=>`<tr data-row="${esc(inv[r.id]||"")}"><td class="ix">${i+1}</td>${fc.map((c,j)=>firstCell(r.id,c,j)).join("")}</tr>`).join("")+"</tbody></table>";
  }
  // side by side, aligned: settled rows in order; first-only rows after the previous matched row
  const order=[];const after={};let prev=null;
  for(const r of f.rows){if(inv[r.id]){prev=inv[r.id]}else{(after[prev||""]=after[prev||""]||[]).push(r.id)}}
  for(const x of after[""]||[])order.push({first:x});
  for(const r of el.rows){order.push({row:r,first:f.rowmap[r.id]});for(const x of after[r.id]||[])order.push({first:x})}
  const pairs=cols.map((c,j)=>({c,fcol:f.colmap[c.id]?fc.find(x=>x.id===f.colmap[c.id]):null,j}));
  let html=`<table class="t cmp"><thead><tr><th class="ix"></th><th class="grp" colspan="${pairs.length}">first reading (${esc(f.reader||"")}${f.model?" "+esc(f.model.split("/").pop()):""})</th><th class="grp sep" colspan="${pairs.length}">settled</th></tr>
   <tr><th class="ix">#</th>${pairs.map((p,i)=>`<th class="${i===0?"l":""}">${esc(p.fcol?p.fcol.name:"")}</th>`).join("")}${pairs.map((p,i)=>`<th class="${i===0?"l ":""}${i===0?"sep":""}" data-tip="${esc(p.c.id)}">${esc(p.c.name)}</th>`).join("")}</tr></thead><tbody>`;
  order.forEach((o,i)=>{
    const L=pairs.map((p,j)=>{if(!o.first)return `<td class="${j===0?"l ":""}add"></td>`;const d=fdif.has(mk(o.first,p.fcol?p.fcol.id:"-"));
      return `<td class="${j===0?"l ":""}${d?"dif":""}${o.row?"":" only"}">${p.fcol?esc((fcells[o.first]||{})[p.fcol.id]??""):""}</td>`}).join("");
    const R=pairs.map((p,j)=>{if(!o.row)return `<td class="${j===0?"sep ":""}only"></td>`;const m=cellInfo(el,o.row.id,p.c.id);const d=dif.get(mk(o.row.id,p.c.id));if(d)m.cls.push("dif");if(!o.first)m.cls.push("add");
      return `<td class="${j===0?"sep l ":""}${m.cls.join(" ")}"${m.tip.length?` data-tip="${m.tip.join("\n\n").replace(/"/g,"&quot;")}"`:""}>${cellHtml(el,o.row.id,p.c.id,o.row.cells[p.c.id])}</td>`}).join("");
    html+=`<tr data-row="${esc(o.row?o.row.id:"")}"><td class="ix">${i+1}</td>${L}${R}</tr>`});
  return html+"</tbody></table><div class='dim' style='padding:6px 0'>Left: first reading, with the settled columns it maps to. Orange: cells that differ. Green on the left: row only in settled; red: row only in the first reading.</div>";
}

/* a label a brace holds is one thing in two places: picking it in the table shows its box on the scan, and the other way round.
   The pick is kept (S.selLabel) because the scan and the table are redrawn after a click */
function showLabelPick(scroll){document.querySelectorAll("[data-label]").forEach(x=>{const on=x.dataset.label===S.selLabel;x.classList.toggle("lbl-sel",on);if(on&&scroll&&x!==scroll)x.scrollIntoView({block:"nearest",inline:"nearest"})})}
/* the scan is redrawn when it is pressed, so a pick there is taken on the press; the click that follows lands on the redrawn layer and must not undo it */
let labelPressed=0;
document.addEventListener("pointerdown",e=>{const t=e.target&&e.target.closest&&e.target.closest(".lblb[data-label]");if(!t)return;labelPressed=Date.now();S.selLabel=t.dataset.label;showLabelPick(t);setTimeout(()=>showLabelPick(null),80)},true);
/* a label picked in the table is shown where it is printed with everything it holds: its own box and every line under it,
   and the pick does not fall through to the first line under it (which would show that line's band instead) */
function labelFocus(key,rows){const L=((S.cells&&S.cells.labels)||[]).find(x=>x.gather+"|"+(x.col||"")===key),box=L&&L.box;
  if(typeof pick==="function")pick(null);
  if(S.selCell){S.focusOff=S.selCell;S.selCell=null;document.querySelectorAll("#tw td.selcell").forEach(x=>x.classList.remove("selcell"));renderCells();requestAnimationFrame(crossPreview)}
  rows=(L&&((L.applies&&L.applies.length&&L.applies)||(L.rows&&L.rows.length&&L.rows))||rows)||[];const boxes=[box,...rows.map(rowBox)].filter(Boolean);
  focusSet({id:"label:"+S.ref+"/"+key,ref:S.ref,page:S.page,rows,cells:[],boxes,tag:false},{pan:true,scroll:false});
  if(!box&&typeof status==="function")status("This label has no box on the scan yet: the lines it holds are shown");return true}
document.addEventListener("click",e=>{if(Date.now()-labelPressed<700){showLabelPick(null);setTimeout(()=>showLabelPick(null),80);return}
  const t=e.target&&e.target.closest&&e.target.closest("[data-label]");S.selLabel=t?t.dataset.label:null;
  if(t&&t.matches("td.lblp")){labelFocus(t.dataset.label,(t.dataset.rows||"").split(",").filter(Boolean));e.stopPropagation();e.preventDefault()}
  showLabelPick(t);setTimeout(()=>showLabelPick(null),80)},true);
