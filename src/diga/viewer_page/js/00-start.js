"use strict";
const $=s=>document.querySelector(s);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
/* the plain text of a tooltip's HTML (tags dropped, entities undone): a comment's label is text, escaped once where it is shown */
const tipPlain=s=>{const t=document.createElement("textarea");t.innerHTML=String(s??"").replace(/<[^>]+>/g,"");return t.value};
const S={treeOpen:[],books:[],slug:null,book:null,page:null,pv:null,ref:null,el:null,rows:null,mode:"settled",tab:"el",zoom:1,tx:0,ty:0,fitW:1,cropMode:false,noteMode:false,filter:"all",pick:null,notes:[],showBoxes:true,legend:false,showCells:true,showSlots:false,fill:false,showLayout:false,cells:null,selCell:null,sig:null,readingSel:null,cov:null};
const api=async(p,q={})=>{const u=new URL(p,location.href);for(const k in q)if(q[k]!=null)u.searchParams.set(k,q[k]);const r=await fetch(u);const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);return j};
const status=(t,cls)=>{const e=$("#status");e.textContent=t||"";e.className=cls||""};

/* theme: always dark, as in the online copy (the maintainer removed the light/dark switch; the light tokens stay for printing) */
document.documentElement.dataset.theme="dark";
$("#help").onclick=()=>$("#helpDlg").showModal();
/* only what is made to scroll scrolls. A scrollIntoView deep inside a pane also moves every box around it that hides its overflow
   (the window, the panes): the app slid off the screen with no way back. Anything that hides its overflow goes back to its place */
addEventListener("scroll",()=>{if(scrollX||scrollY)scrollTo(0,0)});
document.addEventListener("scroll",e=>{const t=e.target;if(!t||t.nodeType!==1||(!t.scrollLeft&&!t.scrollTop))return;const c=getComputedStyle(t);
  if(t.scrollLeft&&(c.overflowX==="hidden"||c.overflowX==="clip"))t.scrollLeft=0;if(t.scrollTop&&(c.overflowY==="hidden"||c.overflowY==="clip"))t.scrollTop=0},true);
document.querySelectorAll("dialog [data-close]").forEach(b=>b.addEventListener("click",()=>b.closest("dialog").close()));
document.querySelectorAll("dialog").forEach(d=>d.addEventListener("click",e=>{if(e.target===d)d.close()}));   /* a click on the backdrop */

/* tooltip: shown after a short rest, so moving across the page does not flash a tip at every cell; hidden while dragging */
const tip=$("#tip");let tipT=0,tipOn=0,tipEl=null,tipXY=[0,0];
function tipPlace(){const w=tip.offsetWidth,h=tip.offsetHeight,[x,y]=tipXY;tip.style.left=Math.max(8,Math.min(innerWidth-w-8,x+14))+"px";tip.style.top=(y+18+h>innerHeight?Math.max(8,y-h-10):y+18)+"px"}
function tipHide(){clearTimeout(tipT);if(tip.style.display==="block")tipOn=Date.now();tip.style.display="none";tipEl=null}
document.addEventListener("mouseover",e=>{const t=e.target.closest("[data-tip]");if(t===tipEl)return;tipHide();if(!t||e.buttons)return;
  if(t.dataset.cell&&t.dataset.cell===S.selCell&&t.closest("#cells")&&!$("#xpC").hidden)return;   /* its cross-section card is open already */
  tipEl=t;
  tipT=setTimeout(()=>{if(tipEl!==t||!t.isConnected)return;tip.innerHTML=t.dataset.tip;tip.style.display="block";tipPlace()},Date.now()-tipOn<500?40:380)});
document.addEventListener("mousemove",e=>{tipXY=[e.clientX,e.clientY];if(tip.style.display==="block")tipPlace()});
for(const ev of ["pointerdown","wheel","keydown"])document.addEventListener(ev,tipHide,{capture:true,passive:true});

