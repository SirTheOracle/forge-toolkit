import { useState } from "react";
import type { EndComponent, EndNotice } from "../types";
import { componentLabel, componentStateLabel, willCloseLabel } from "../endLabels";
const KEY="forge-web.dismissed-ends";
const load=():string[]=>{try{return JSON.parse(localStorage.getItem(KEY)||"[]");}catch{return[];}};

function Card({n,onFinish,onDismiss}:{n:EndNotice;onFinish:(n:EndNotice)=>void;onDismiss:(id:string)=>void}){
 // V2-1: "still running" is a backend fact (`running`, collector._process_running: the
 // journal's own recorded pid and start stamp, re-checked on every read), never guessed from
 // how many of the 12 named components a mid-run journal happens to have written so far --
 // that heuristic could never tell a genuinely slow End apart from one whose process had
 // already crashed, and left the owner with no action forever (V2-1). `finished_at` alone
 // short-circuits this for the `ended`/`not_ended` results that carry it.
 if(!n.finished_at&&n.running) return <article className="card end-notice" key={n.end_id}>
  <h3>Ending session {n.name}…</h3>
  <p>Closing panes, broker, lock and pending work. This updates automatically.</p>
 </article>;
 const tmux=n.components.find(c=>c.name==="tmux"); const bad=n.components.filter(c=>["failed","unknown","pending"].includes(c.state));
 // A journal without a tmux component never reads as ended, process or no process (A9).
 const tmuxUnknown=!tmux||tmux.state==="unknown";
 const actions=n.components.find(c=>c.name==="session_actions"&&c.state==="pending");
 const waiting=actions?Math.max(1,actions.detail.split(",").filter(Boolean).length):0;
 const headline=tmuxUnknown?`Whether session ${n.name} ended is unknown`:tmux?.state==="failed"?`Session ${n.name} was not ended`:bad.length?`Session ${n.name} ended — cleanup incomplete`:`Session ${n.name} ended`;
 const finished=Boolean(n.finished_at)&&(n.result==="ended"||n.result==="not_ended");
 const next=n.next_start; const nextState=next?String(next.state??"unknown"):"";
 const changed=n.tracking?.mode==="tracked"?n.tracking.changed_paths:[];
 return <article className="card end-notice" key={n.end_id}><h3>{headline}</h3>
  {tmuxUnknown&&<p>The Command Center could not confirm whether tmux closed the session. Nothing else was changed.</p>}
  {actions&&<p>Waiting for {waiting} earlier {waiting===1?"action":"actions"} to finish</p>}
  {/* V2-2: the cause goes right under the headline, not after the full component list. */}
  {bad.length>0&&<ul className="end-bad">{bad.map(c=><li key={c.name}>{componentLabel(c.name)}: {componentStateLabel(c.state)} — {c.detail}</li>)}</ul>}
  {n.closed.length>0&&<details><summary>Closed work</summary><ul>{n.closed.map((row,index)=><li key={index}>
    {willCloseLabel(row)}
    {row.reason?` — ${String(row.reason)}`:""}{row.uncommitted?" — has uncommitted work":""}
  </li>)}</ul></details>}
  {/* V-1: every journal component, folded by default -- expanded automatically when something
      needs a look -- so a clean End has a durable, owner-readable record, not just the
      transient in-pane receipt (plan 3.10). */}
  <details className="end-components" open={bad.length>0}>
    <summary>What happened ({n.components.length})</summary>
    <ul>{n.components.map((c:EndComponent)=><li key={c.name}>{componentLabel(c.name)}: {componentStateLabel(c.state)}
      {c.detail&&<span className="end-fact-detail"> — {c.detail}</span>}</li>)}</ul>
  </details>
  {changed&&changed.length>0&&<details><summary>This project tracks .dev/; these runtime files changed ({changed.length})</summary>
    <ul>{changed.map(path=><li key={path}>{path}</li>)}</ul>
  </details>}
  {next&&nextState!=="not_applicable"&&<div className="next-start" role="group" aria-label="Next start at this root (not part of this end)">
    <h4>Next start at this root (not part of this end)</h4>
    <p>{nextState==="yes"?"Ready for the next start."
      :nextState==="no"?`Not ready for the next start${next.detail?`: ${String(next.detail)}`:"."}`
      :`Could not check whether the next start is ready${next.detail?`: ${String(next.detail)}`:"."}`}</p>
  </div>}
  {finished?<button onClick={()=>onDismiss(n.end_id)}>Dismiss</button>
    :<button disabled={Boolean(actions)} onClick={()=>onFinish(n)}>{tmuxUnknown?"Check again":"Finish cleanup"}</button>}
 </article>;
}

/** One card per recent End, driven by `fleet.ended` (not the transient in-pane operation
 *  receipt, which can vanish the moment the session leaves the selection). A card is
 *  dismissible once its journal is finished (`ended`, or `not_ended`: the kill did not happen
 *  and there is nothing left to finish); otherwise it offers Finish cleanup, or Check again
 *  when whether tmux closed is unknown -- or, while still running, nothing at all (V-2).
 *  V-5: more than two stack into a compact summary row, expandable. */
export default function EndNotices({notices,truncated,incomplete,onFinish}:{notices:EndNotice[];truncated:number;incomplete:boolean;onFinish:(n:EndNotice)=>void}){
 const [dismissed,setDismissed]=useState<string[]>(load);
 const [expanded,setExpanded]=useState(false);
 const dismiss=(id:string)=>{const next=[...dismissed,id].slice(-100);setDismissed(next);localStorage.setItem(KEY,JSON.stringify(next));};
 const visible=notices.filter(n=>!dismissed.includes(n.end_id));
 const collapse=visible.length>2&&!expanded;
 const shown=collapse?visible.slice(0,2):visible;
 const hidden=visible.length-shown.length;
 return <section className="end-notices" aria-label="Ended sessions">
  {shown.map(n=><Card key={n.end_id} n={n} onFinish={onFinish} onDismiss={dismiss} />)}
  {hidden>0&&<button type="button" className="end-collapsed" onClick={()=>setExpanded(true)}>
    {hidden} more ended session{hidden===1?"":"s"} — Show all
  </button>}
  {expanded&&visible.length>2&&<button type="button" className="end-collapsed" onClick={()=>setExpanded(false)}>Show less</button>}
  {truncated>0&&<p>{truncated} more unfinished ends not shown</p>}
  {incomplete&&<p>Some end records could not be listed; the count above may be incomplete.</p>}
 </section>;
}
