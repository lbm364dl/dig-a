/* ---------------- the scan: zoom, pan, boxes ---------------- */
const view=$("#view"),stage=$("#stage"),img=$("#img");
const WIDTHS=[900,1400,2200,3400];
function setImage(){
  const pv=S.pv;if(!pv)return;
  const asp=pv.height_pt/pv.width_pt;
  const need=S.fitW*S.zoom*(devicePixelRatio||1);
  /* the online copy publishes each page at a few fixed widths (pv._img): ask for the one the zoom needs, up to the scan's own */
  const lv=pv._img&&[pv._img.base,pv._img.hi,pv._img.max].filter(Boolean);
  const w=lv?(lv.find(x=>x*1.15>=need)||lv[lv.length-1]):(WIDTHS.find(x=>x>=need)||WIDTHS[WIDTHS.length-1]);
  const src=`/img?slug=${encodeURIComponent(S.slug)}&page=${S.page}&w=${w}`;
  if(img.dataset.base!==`${S.slug}/${S.page}`){img.removeAttribute("src");img.dataset.base=`${S.slug}/${S.page}`;const hi=$("#hires");hi.style.display="none";hi.dataset.key=""}
  if(!img.src.endsWith(src)){const pending=new Image();pending.onload=()=>{img.src=src};pending.src=src;if(!img.src)img.src=src}
  stage.style.width=S.fitW+"px";stage.style.height=S.fitW*asp+"px";
  if(lv)return;
  setHires(need,asp);
}
/* past the sharpest whole-page render the browser would only enlarge it: fetch the visible part of the page at the dpi it needs (up to 600) */
function setHires(need,asp){
  const hi=$("#hires"),top=WIDTHS[WIDTHS.length-1],pv=S.pv;
  if(need<=top||!pv){hi.style.display="none";hi.dataset.key="";return}
  const vw=view.clientWidth,vh=view.clientHeight,W=S.fitW,H=S.fitW*asp,z=S.zoom;
  const q=(v,f)=>Math.max(0,Math.min(1000,f(v/25)*25));
  const x0=q(((-S.tx/z)/W)*1000-20,Math.floor),x1=q((((vw-S.tx)/z)/W)*1000+20,Math.ceil);
  const y0=q(((-S.ty/z)/H)*1000-20,Math.floor),y1=q((((vh-S.ty)/z)/H)*1000+20,Math.ceil);
  if(x1-x0<5||y1-y0<5)return;
  const dpi=Math.min(600,Math.ceil(72*need/pv.width_pt/50)*50);
  const key=`${S.slug}/${S.page}/${x0},${y0},${x1},${y1}@${dpi}`;
  if(hi.dataset.key===key)return;
  const u=`/img?slug=${encodeURIComponent(S.slug)}&page=${S.page}&box=${x0},${y0},${x1},${y1}&dpi=${dpi}`;
  const pending=new Image();
  pending.onload=()=>{if(S.pv!==pv)return;hi.dataset.key=key;hi.src=u;
    Object.assign(hi.style,{display:"block",left:x0/10+"%",top:y0/10+"%",width:(x1-x0)/10+"%",height:(y1-y0)/10+"%"})};
  pending.src=u;
}
