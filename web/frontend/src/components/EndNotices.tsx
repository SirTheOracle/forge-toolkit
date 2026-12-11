import { useState } from "react";
import type { EndNotice } from "../types";
const KEY="forge-web.dismissed-ends";
const load=():string[]=>{try{return JSON.parse(localStorage.getItem(KEY)||"[]");}catch{return[];}};
/** One card per recent End. A card is dismissible once its journal is finished (`ended`, or
 *  `not_ended`: the kill did not happen and there is nothing left to finish); otherwise it offers
 *  Finish cleanup, or Check again when whether tmux closed is unknown. */
export default function EndNotices({notices,truncated,incomplete,onFinish}:{notices:EndNotice[];truncated:number;incomplete:boolean;onFinish:(n:EndNotice)=>void}){
 const [dismissed,setDismissed]=useState<string[]>(load);
 const dismiss=(id:string)=>{const next=[...dismissed,id].slice(-100);setDismissed(next);localStorage.setItem(KEY,JSON.stringify(next));};
 return <section aria-label="Ended sessions">
  {notices.filter(n=>!dismissed.includes(n.end_id)).map(n=>{
   const tmux=n.components.find(c=>c.name==="tmux"); const bad=n.components.filter(c=>["failed","unknown","pending"].includes(c.state));
   // A journal without a tmux component never reads as ended (A9).
   const tmuxUnknown=!tmux||tmux.state==="unknown";
   const actions=n.components.find(c=>c.name==="session_actions"&&c.state==="pending");
   const waiting=actions?Math.max(1,actions.detail.split(",").filter(Boolean).length):0;
   const headline=tmuxUnknown?`Whether session ${n.name} ended is unknown`:tmux?.state==="failed"?`Session ${n.name} was not ended`:bad.length?`Session ${n.name} ended — cleanup incomplete`:`Session ${n.name} ended`;
   const finished=Boolean(n.finished_at)&&(n.result==="ended"||n.result==="not_ended");
   const next=n.next_start; const nextState=next?String(next.state??"unknown"):"";
   return <article className="card end-notice" key={n.end_id}><h3>{headline}</h3>
    {tmuxUnknown&&<p>The Command Center could not confirm whether tmux closed the session. Nothing else was changed.</p>}
    {actions&&<p>Waiting for {waiting} earlier {waiting===1?"action":"actions"} to finish</p>}
    {n.closed.length>0&&<details><summary>Closed work</summary><ul>{n.closed.map((row,index)=><li key={index}>
      {String(row.label??row.slug??row.kind??"work item")}
      {row.reason?` — ${String(row.reason)}`:""}{row.uncommitted?" — has uncommitted work":""}
    </li>)}</ul></details>}
    <ul>{bad.map(c=><li key={c.name}>{c.name}: {c.state} — {c.detail}</li>)}</ul>
    {next&&nextState!=="not_applicable"&&<div className="next-start" role="group" aria-label="Next start at this root (not part of this end)">
      <h4>Next start at this root (not part of this end)</h4>
      <p>{nextState==="yes"?"Ready for the next start."
        :nextState==="no"?`Not ready for the next start${next.detail?`: ${String(next.detail)}`:"."}`
        :`Could not check whether the next start is ready${next.detail?`: ${String(next.detail)}`:"."}`}</p>
    </div>}
    {finished?<button onClick={()=>dismiss(n.end_id)}>Dismiss</button>
      :<button disabled={Boolean(actions)} onClick={()=>onFinish(n)}>{tmuxUnknown?"Check again":"Finish cleanup"}</button>}
   </article>;
  })}
  {truncated>0&&<p>{truncated} more unfinished ends not shown</p>}
  {incomplete&&<p>Some end records could not be listed; the count above may be incomplete.</p>}
 </section>;
}
