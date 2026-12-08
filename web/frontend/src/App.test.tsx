import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, it, expect, vi } from "vitest";
import App from "./App";
import * as api from "./api";
import type { FleetSnapshot, SessionDetailView, OperationReceipt } from "./types";
import { orchestrator } from "./test-fixtures";
vi.mock("./api", async () => {
  const actual=await vi.importActual<typeof api>("./api");
  return {...actual,getFleet:vi.fn(),getSession:vi.fn(),getOperation:vi.fn(),postAction:vi.fn(),postSpawn:vi.fn(),getTranscript:vi.fn()};
});
const PID="p-aaaaaaaaaaaa";
const stage={session_pending_stage:null,session_pending_source:"",current_pending:null,concurrent_pending:[],parked:[],running:false,running_evidence:"",active_pipeline:"alpha",last_stage_completed:null,last_stage_status:null,last_worker:null,next_stage_intent:"qa",context_updated_at:null,board_stages:[],ambiguous:false,ambiguity_detail:"",status_excerpt:"context only status"};
function detail(key: string): SessionDetailView {
  return {revision:1,generated_at:"t",identity:{key,name:key,root:"/project",session_id:"$1",created:"1700000000",label:"project",label_source:"root_basename",repo_alias:null,repo_id:null,has_dev:true},objective_excerpt:"Build "+key,objective_source:"Source excerpt",stage,asks:[],board_items:[],feed:[],feed_backlog:false,feed_backlog_detail:"",responses:[],sources:[],callbacks:[],ack_scope:null};
}
function fleet():FleetSnapshot {
  return {revision:1,generated_at:"t",server_instance:"instance",mutations_enabled:true,mutations_detail:"",tmux_state:"ok",tmux_detail:"",board:{schema_name:null,generated_at:null,heartbeat:null,heartbeat_age_s:null,stale:false,busy:false,unavailable_reason:null,exit_code:0,last_success_at:"t",last_success_age_s:8,last_attempt_at:"t",collection_state:"ok",next_attempt_in_s:5},sessions:["a","b"].map(key=>({...detail(key),attention_count:0,open_ask_count:0,partial_startup:false,pane_count:5})),root_notices:[],projects:{state:"ok",detail:"",items:[{id:PID,name:"demo",directory:"/project",origin:"seed",members:[{session_key:"a",location:"root"},{session_key:"b",location:"root"}],launchable:true,launch_blocker:""}],unassigned:[]}};
}
function receipt(state: OperationReceipt["state"]="queued"):OperationReceipt {
  return {operation_id:"instance:1",server_instance:"instance",request_id:"rid",session_key:"a",action:"answer",state,duplicate:false,created_at:"t",finished_at:null,rc:0,summary:state==="exited"?"Answer delivered; callback cleanup FAILED.":"Queued",stdout:"",stderr:"",truncated_output:false,components:{recorded:true,delivered:state==="exited",cleanup:state==="exited"?"failed":null,lock_release_state:null,finalize:null,park_result:null,spawn_result:null,ack_outcome:null,ack_applied_count:null,offers_redispatch:false},uncertainty:""};
}
function mount(){return render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}><App/></QueryClientProvider>);}
beforeEach(()=>{
 vi.resetAllMocks();window.localStorage.clear();window.sessionStorage.clear();
 vi.mocked(api.getFleet).mockResolvedValue(fleet());vi.mocked(api.getSession).mockImplementation(async key=>detail(key));
 vi.mocked(api.postAction).mockResolvedValue(receipt());vi.mocked(api.getOperation).mockResolvedValue(receipt("exited"));
 vi.mocked(api.getTranscript).mockResolvedValue({messages:[],has_older:false,older_cursor:null,coverage:"complete",coverage_note:"",transcript_revision:"r"});
});
it("polls a queued receipt to a partial outcome and keeps it on its originating session",async()=>{
 mount();await screen.findByRole("button",{name:/^a · /});fireEvent.click(screen.getByRole("button",{name:/^a · /}));
 fireEvent.change(await screen.findByLabelText("message"),{target:{value:"hello"}});fireEvent.click(screen.getByRole("button",{name:"Send"}));
 fireEvent.click(screen.getByRole("button",{name:/^b · /}));
 await waitFor(()=>expect(api.getOperation).toHaveBeenCalled());expect(screen.queryByText(/callback cleanup FAILED/)).toBeNull();
 fireEvent.click(screen.getByRole("button",{name:/^a · /}));await screen.findByText(/callback cleanup FAILED/);
 expect(screen.getByLabelText("message")).toHaveValue("");
});
it("reconciles a dropped POST using exactly the original ID and body",async()=>{
 vi.mocked(api.postAction).mockRejectedValueOnce(new TypeError("network"));mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 fireEvent.change(await screen.findByLabelText("message"),{target:{value:"once"}});fireEvent.click(screen.getByRole("button",{name:"Send"}));
 fireEvent.click(await screen.findByRole("button",{name:"Reconcile same request"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalledTimes(2));expect(vi.mocked(api.postAction).mock.calls[0]).toEqual(vi.mocked(api.postAction).mock.calls[1]);
 expect(vi.mocked(api.postAction).mock.calls[0]?.[2].expected_server_instance).toBe("instance");
});
it("shows restart uncertainty without replaying a stored operation",async()=>{
 window.sessionStorage.setItem("forge-web.intents",JSON.stringify({a:{owner:"a",action:"message",instance:"old",body:{request_id:"id",revision:1},receipt:receipt()}}));
 mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));await screen.findByText(/Server restarted: outcome uncertain/);expect(api.postAction).not.toHaveBeenCalled();
});
function launched(spawn_result: OperationReceipt["components"]["spawn_result"], extra: Partial<OperationReceipt> = {}, comps: Partial<OperationReceipt["components"]> = {}): OperationReceipt {
 return {...receipt("exited"),action:"spawn",session_key:null,summary:"Started a in a new worktree at /project.",components:{...receipt().components,delivered:null,cleanup:null,spawn_result,launch_session:"a",launch_root:"/project",...comps},...extra};
}
it("spawns into a project from an empty fleet and displays the launch result",async()=>{
 const empty=fleet();empty.sessions=[];vi.mocked(api.getFleet).mockResolvedValue(empty);
 vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 vi.mocked(api.getOperation).mockResolvedValue(launched("spawned",{summary:"Started desired in a new worktree at /project/.forge-worktrees/project-desired."},{launch_session:"desired",launch_root:"/project/.forge-worktrees/project-desired"}));
 mount();await screen.findByText("No live Forge sessions.");fireEvent.change(screen.getByLabelText("Spawn name"),{target:{value:"desired"}});fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 await screen.findByText("Started desired in a new worktree at /project/.forge-worktrees/project-desired.");
 expect(api.postSpawn).toHaveBeenCalledWith(expect.objectContaining({project_id:PID,name:"desired"}));
 expect(vi.mocked(api.postSpawn).mock.calls[0]?.[0]).not.toHaveProperty("root_key");
});
it("starts a fresh intent after a completed spawn selected its session",async()=>{
 vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 vi.mocked(api.getOperation).mockResolvedValue(launched("spawned"));
 mount();await screen.findByRole("button",{name:/^a · /});
 fireEvent.change(screen.getByLabelText("Spawn name"),{target:{value:"a"}});fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 await screen.findByText("Started a in a new worktree at /project.");await waitFor(()=>expect(window.localStorage.getItem("forge-web.selection")).toBe("a"));
 fireEvent.change(screen.getByLabelText("Spawn name"),{target:{value:"another"}});fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 await waitFor(()=>expect(api.postSpawn).toHaveBeenCalledTimes(2));
 const calls=vi.mocked(api.postSpawn).mock.calls;expect(calls[0]?.[0].request_id).not.toBe(calls[1]?.[0].request_id);
});
it("requires a project: with none, Start is disabled and says to add one",async()=>{
 const none=fleet();none.sessions=[];none.projects={state:"ok",detail:"",items:[],unassigned:[]};vi.mocked(api.getFleet).mockResolvedValue(none);
 mount();await screen.findByText("Add a project first.");
 expect(screen.getByRole("button",{name:"Start session"})).toBeDisabled();
 expect(screen.queryByLabelText("Spawn project")).toBeNull();
});
it("disables Start for a project that is not launchable",async()=>{
 const f=fleet();f.projects.items=[{...f.projects.items[0]!,launchable:false,launch_blocker:"no .claude/forge-project.yml in /project"}];vi.mocked(api.getFleet).mockResolvedValue(f);
 mount();await screen.findByRole("button",{name:/^a · /});
 expect(screen.getByRole("button",{name:"Start session"})).toBeDisabled();
 expect(screen.getByRole("button",{name:"Start session in demo"})).toHaveAttribute("title","no .claude/forge-project.yml in /project");
});
it.each([["partial","exited"],["already_running","refused"]] as const)("selects the named session for a %s launch",async(result,state)=>{
 vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 vi.mocked(api.getOperation).mockResolvedValue(launched(result,{state,rc:state==="refused"?null:4,summary:"Session b is alive."},{launch_session:"b"}));
 mount();await screen.findByRole("button",{name:/^b · /});
 fireEvent.change(screen.getByLabelText("Spawn name"),{target:{value:"b"}});fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 await waitFor(()=>expect(screen.getByRole("button",{name:/^b · /})).toHaveAttribute("aria-pressed","true"));
});
it("refused_reuse and a wrong root select nothing",async()=>{
 vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 vi.mocked(api.getOperation).mockResolvedValueOnce(launched("refused_reuse",{summary:"A session was already there; nothing new was started."},{launch_session:null,launch_root:null}));
 mount();await screen.findByRole("button",{name:/^b · /});
 fireEvent.click(screen.getByRole("button",{name:/^a · /}));
 fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 await screen.findByText("A session was already there; nothing new was started.");
 expect(screen.getByText("New session: check the result")).toBeInTheDocument(); // F-2: refused_reuse is not rendered as "done"
 expect(screen.getByRole("button",{name:/^b · /})).toHaveAttribute("aria-pressed","false");
 vi.mocked(api.getOperation).mockResolvedValue(launched("spawned",{summary:"elsewhere"},{launch_session:"b",launch_root:"/somewhere-else"}));
 fireEvent.click(screen.getByRole("button",{name:"Start session"}));await screen.findByText("elsewhere");
 expect(screen.getByRole("button",{name:/^b · /})).toHaveAttribute("aria-pressed","false");
});
it.each([
 ["Started a in a new worktree at /project/w. Uncommitted changes and 2 commit(s) ahead in the project directory were not carried into the worktree."],
 ["Started a in a new worktree at /project/w. 3 untracked file(s) in the project directory were not carried into the worktree."],
 ["Resumed existing worktree /project/w for session a."],
])("shows the whole launch summary and keeps it after the session is selected: %s",async(summary)=>{
 vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 vi.mocked(api.getOperation).mockResolvedValue(launched("spawned",{summary}));
 mount();await screen.findByRole("button",{name:/^a · /});
 fireEvent.click(screen.getByRole("button",{name:"Start session in demo"}));      // opens the launch form
 fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 await screen.findByText(summary);
 await waitFor(()=>expect(screen.getByRole("button",{name:/^a · /})).toHaveAttribute("aria-pressed","true"));
 expect(screen.getByText(summary)).toBeVisible();
});
it("the project panel's Start session preselects that project and opens the form",async()=>{
 const f=fleet();f.projects.items=[...f.projects.items,{id:"p-bbbbbbbbbbbb",name:"other",directory:"/other",origin:"user",members:[],launchable:true,launch_blocker:""}];
 vi.mocked(api.getFleet).mockResolvedValue(f);vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 mount();await screen.findByRole("button",{name:/^a · /});
 fireEvent.click(screen.getByRole("button",{name:"Start session in other"}));
 expect(screen.getByLabelText("Spawn project")).toHaveValue("p-bbbbbbbbbbbb");
 expect(screen.getByLabelText("Spawn name").closest("details")).toHaveAttribute("open");
 fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 await waitFor(()=>expect(api.postSpawn).toHaveBeenCalledWith(expect.objectContaining({project_id:"p-bbbbbbbbbbbb"})));
});
it("tags inbox rows with their project",async()=>{
 mount();const row=await screen.findByRole("button",{name:/^a · /});
 expect(row.getAttribute("title")).toContain("project: demo");
});
it("scope changes replace target and outside-fleet preview before submission",async()=>{
 const d=detail("a");const scope={target:"a",target_kind:"session",visible:[],outside_fleet_count:0,estimate_note:"estimate",available:true,unavailable_reason:""};d.ack_scope=scope;d.ack_scopes={session:scope,root_basename:{...scope,target:"project",target_kind:"root_basename",outside_fleet_count:3}};
 vi.mocked(api.getSession).mockResolvedValue(d);mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));fireEvent.click(await screen.findByRole("button",{name:"Details"}));await screen.findByLabelText("Ack scope");fireEvent.change(screen.getByLabelText("Ack scope"),{target:{value:"root_basename"}});
 await screen.findByText(/Plus 3 matching/);fireEvent.click(screen.getByRole("button",{name:"Acknowledge project"}));await waitFor(()=>expect(api.postAction).toHaveBeenCalledWith("a","ack",expect.objectContaining({scope:"root_basename"})));
});
it("parked-only and concurrent entries submit their own handles and retain notes",async()=>{
 const d=detail("a");const p={object_key:"parked",slug:"alpha",stage:"coding",worker:null,timestamp:"t",parked_at:"t",parked_reason:"wait",uncommitted:null,prompt_sha256:null};
 d.stage={...stage,parked:[p],concurrent_pending:[{...p,object_key:"other",slug:"beta",parked_at:null}]};vi.mocked(api.getSession).mockResolvedValue(d);mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));fireEvent.click(await screen.findByRole("button",{name:"Details"}));
 fireEvent.change(await screen.findByLabelText("note alpha/coding"),{target:{value:"done"}});fireEvent.click(screen.getByRole("button",{name:"Resolve"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalledWith("a","resolve",expect.objectContaining({pending_key:"parked",note:"done"})));
});
it("recovers the exact lost intent after switching, departure and reload",async()=>{
 let mutations=0;const seen=new Set<string>();
 vi.mocked(api.postAction).mockImplementation(async (_owner,_action,body)=>{
   if(!seen.has(body.request_id)){seen.add(body.request_id);mutations++;throw new TypeError("lost response");}
   return {...receipt("exited"),duplicate:true};
 });
 const first=mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 fireEvent.change(await screen.findByLabelText("message"),{target:{value:"exactly once"}});
 fireEvent.click(screen.getByRole("button",{name:"Send"}));await screen.findByRole("button",{name:"Reconcile same request"});
 fireEvent.click(screen.getByRole("button",{name:/^b · /}));
 await waitFor(()=>expect(window.localStorage.getItem("forge-web.selection")).toBe("b"));
 first.unmount();const departed=fleet();departed.sessions=departed.sessions.filter(s=>s.identity.key!=="a");
 vi.mocked(api.getFleet).mockResolvedValue(departed);
 vi.mocked(api.getSession).mockImplementation(async key=>{if(key==='a')throw new api.ApiProblem(404,{code:'not_found',detail:'gone',revision:null,current_object_key:null});return detail(key);});
 mount();fireEvent.click(await screen.findByRole("button",{name:"Recover operation for a"}));
 await screen.findByText(/Session absent from/);
 fireEvent.click(await screen.findByRole("button",{name:"Reconcile same request"}));
 await screen.findByText(/callback cleanup FAILED/);
 expect(mutations).toBe(1);expect(api.postAction).toHaveBeenCalledTimes(2);
 expect(vi.mocked(api.postAction).mock.calls[0]).toEqual(vi.mocked(api.postAction).mock.calls[1]);
});

function echo(state: OperationReceipt["state"], delivered: boolean | null, sessionKey = "a") {
  return async (_o: string, action: string, body: { request_id: string }) => ({ ...receipt(state), action,
    request_id: body.request_id, session_key: sessionKey,
    components: { ...receipt().components, delivered, cleanup: null } });
}
async function send(text: string) {
  fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
  fireEvent.change(await screen.findByLabelText("message"),{target:{value:text}});
  fireEvent.click(screen.getByRole("button",{name:"Send"}));
}
it("empties the reply box as soon as Send is pressed, before any outcome is known",async()=>{
 vi.mocked(api.postAction).mockImplementation(()=>new Promise(()=>{}));mount();await send("ship it");
 expect(screen.getByLabelText("message")).toHaveValue("");
});
it("leaves the reply box empty once delivery is confirmed",async()=>{
 vi.mocked(api.postAction).mockImplementation(echo("exited", true));mount();await send("ship it");
 await waitFor(()=>expect(api.postAction).toHaveBeenCalled());await new Promise(r=>setTimeout(r,50));
 expect(screen.getByLabelText("message")).toHaveValue("");
});
it("puts the text back when delivery failed or the request was lost, and not when the outcome is merely unreported",async()=>{
 const lost=async()=>{throw new TypeError("network");};
 for (const [impl,want] of [[echo("exited", false),"keep me"],[lost,"keep me"],[echo("exited", null),""]] as const) {
   window.sessionStorage.clear();vi.mocked(api.postAction).mockImplementation(impl as never);const ui=mount();await send("keep me");
   await waitFor(()=>expect(api.postAction).toHaveBeenCalled());
   await waitFor(()=>expect(screen.getByLabelText("message")).toHaveValue(want));ui.unmount();vi.mocked(api.postAction).mockClear();
 }
});
it("keeps a draft edited after the send even when delivery is later confirmed",async()=>{
 let release:(v:OperationReceipt)=>void=()=>{};
 vi.mocked(api.postAction).mockImplementation((_o,_a,body)=>new Promise(r=>{release=(v)=>r({...v,request_id:body.request_id});}));
 mount();await send("first");
 fireEvent.change(screen.getByLabelText("message"),{target:{value:"first, then more"}});
 release({...receipt("exited"),action:"message",session_key:"a",components:{...receipt().components,delivered:true}});
 await new Promise(r=>setTimeout(r,50));
 expect(screen.getByLabelText("message")).toHaveValue("first, then more");
});
it("applies the clear rule after a reload using the persisted revision",async()=>{
 let rid="";let delivered=false;
 vi.mocked(api.postAction).mockImplementation(async(_o,action,body)=>{rid=body.request_id;return {...receipt("queued"),action,request_id:rid,session_key:"a"};});
 vi.mocked(api.getOperation).mockImplementation(async()=>delivered
   ?{...receipt("exited"),action:"message",request_id:rid,session_key:"a",components:{...receipt().components,delivered:true}}
   :{...receipt("queued"),action:"message",request_id:rid,session_key:"a"});
 const first=mount();await send("survive reload");await waitFor(()=>expect(api.getOperation).toHaveBeenCalled());
 expect(screen.getByLabelText("message")).toHaveValue("");
 first.unmount();delivered=true;
 mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 await waitFor(()=>expect(screen.getByLabelText("message")).toHaveValue(""));
});
it("reads details for unselected sessions too",async()=>{
 mount();await screen.findByRole("button",{name:/^b · /});
 await waitFor(()=>expect(vi.mocked(api.getSession).mock.calls.map(c=>c[0]).sort()).toEqual(["a","b"]));
});
it("one-second fleet polling re-reads session details only when the fleet revision changes",async()=>{
 mount();await screen.findByRole("button",{name:/^b · /});
 await waitFor(()=>expect(vi.mocked(api.getSession).mock.calls.length).toBe(2));
 const fleetReads=vi.mocked(api.getFleet).mock.calls.length;
 await waitFor(()=>expect(vi.mocked(api.getFleet).mock.calls.length).toBeGreaterThanOrEqual(fleetReads+2),{timeout:8000});
 expect(vi.mocked(api.getSession).mock.calls.length).toBe(2);   // same revision: no per-session polling
 vi.mocked(api.getFleet).mockResolvedValue({...fleet(),revision:2});
 await waitFor(()=>expect(vi.mocked(api.getSession).mock.calls.length).toBe(4),{timeout:8000});
},20000);
it("waits for settled details, then selects the most recently active Running session",async()=>{
 const f=fleet();f.sessions=["a","b","c"].map(key=>({...detail(key),attention_count:0,open_ask_count:0,partial_startup:false,pane_count:5,status:"working" as const}));
 vi.mocked(api.getFleet).mockResolvedValue(f);
 let release:()=>void=()=>{};const gate=new Promise<void>(r=>{release=r;});
 const at:Record<string,string>={a:"2026-12-04T10:00:00Z",b:"2026-12-04T11:00:00Z",c:"2026-12-04T11:30:00Z"};
 vi.mocked(api.getSession).mockImplementation(async key=>{await gate;return {...detail(key),orchestrator:orchestrator({state:"working",activity:"Working.",evidence_at:at[key]!,live:{...orchestrator().summary.live,state:"working",line:"Working."}},{transcript_revision:"r"})};});
 mount();await screen.findAllByText("Loading sessions…");
 expect(window.localStorage.getItem("forge-web.selection")).toBeNull();
 release();
 await waitFor(()=>expect(window.localStorage.getItem("forge-web.selection")).toBe("c"));
 expect(screen.getByRole("button",{name:/^c · /})).toHaveAttribute("aria-pressed","true");
});
it("keeps the stored selection over the default and never takes the owner's choice away",async()=>{
 window.localStorage.setItem("forge-web.selection","b");
 let rev=1;vi.mocked(api.getFleet).mockImplementation(async()=>({...fleet(),revision:rev}));
 vi.mocked(api.getSession).mockImplementation(async key=>({...detail(key),revision:rev}));
 mount();await waitFor(()=>expect(screen.getByRole("button",{name:/^b · /})).toHaveAttribute("aria-pressed","true"));
 fireEvent.click(screen.getByRole("button",{name:/^a · /}));
 rev=2;await waitFor(()=>expect(vi.mocked(api.getSession).mock.calls.length).toBeGreaterThanOrEqual(4),{timeout:5000});
 await new Promise(r=>setTimeout(r,50));
 expect(screen.getByRole("button",{name:/^a · /})).toHaveAttribute("aria-pressed","true");
 expect(window.localStorage.getItem("forge-web.selection")).toBe("a");
});

// Plan §3.5 and §3.6: one reply box, an explicit ask target, and "Send and next".
const theAsk={object_key:"k-a",ask_id:"ask-alpha",mode:"stage",emitted_at:"2026-12-04T11:00:00Z",slug:"alpha",stage:"coding",worker:"codex-a",snippet:"Choose a path",question_text:"Choose a path",text_state:"full" as const,text_label:"Saved question",saved_bytes:1,full_redacted_bytes:1,actionable:true,ownership_note:""};
function withAsks(keys:string[]=["a","b"]){
 const f=fleet();f.sessions=f.sessions.map(c=>keys.includes(c.identity.key)?{...c,open_ask_count:1}:c);vi.mocked(api.getFleet).mockResolvedValue(f);
 vi.mocked(api.getSession).mockImplementation(async key=>({...detail(key),asks:keys.includes(key)?[{...theAsk,object_key:`k-${key}`,ask_id:`ask-${key}`}]:[]}));
}
async function openA(){mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));await screen.findByText(/Plain message/);}
it("with an ask open and nothing chosen, Send posts a plain message (C13)",async()=>{
 withAsks(["a"]);await openA();
 fireEvent.change(screen.getByLabelText("message"),{target:{value:"hello"}});fireEvent.click(screen.getByRole("button",{name:"Send"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalledWith("a","message",expect.objectContaining({text:"hello"})));
});
it("an explicit answer choice posts answer and survives a remount and a reload (C11)",async()=>{
 withAsks(["a"]);const first=mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 fireEvent.change(await screen.findByLabelText("message"),{target:{value:"take path A"}});
 fireEvent.click(await screen.findByRole("button",{name:"Answer ask-a instead"}));
 await screen.findByText(/Answering ask-a from codex-a/);
 expect(JSON.parse(window.sessionStorage.getItem("forge-web.draft-targets")||"{}")).toEqual({"a:composer":"k-a"});
 first.unmount();mount();                                   // a reload: fresh render reading sessionStorage
 await screen.findByText(/Answering ask-a from codex-a/);
 expect(screen.getByLabelText("message")).toHaveValue("take path A");
 fireEvent.click(screen.getByRole("button",{name:"Send"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalledWith("a","answer",expect.objectContaining({ask_key:"k-a",text:"take path A"})));
});
it("an ask arriving mid-draft does not change the target",async()=>{
 mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 fireEvent.change(await screen.findByLabelText("message"),{target:{value:"draft"}});
 expect(screen.queryByText(/Plain message/)).toBeNull();
 withAsks(["a"]);const f=await vi.mocked(api.getFleet)();vi.mocked(api.getFleet).mockResolvedValue({...f,revision:2});
 await screen.findByText(/Plain message/,{},{timeout:5000});
 expect(screen.getByLabelText("message")).toHaveValue("draft");
 fireEvent.click(screen.getByRole("button",{name:"Send"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalledWith("a","message",expect.objectContaining({text:"draft"})));
});
it("clears the draft and its stored choice on confirmed delivery of a composer answer",async()=>{
 withAsks(["a"]);vi.mocked(api.postAction).mockImplementation(echo("exited", true));
 await openA();fireEvent.change(screen.getByLabelText("message"),{target:{value:"path A"}});
 fireEvent.click(screen.getByRole("button",{name:"Answer ask-a instead"}));await screen.findByText(/Answering ask-a/);
 fireEvent.click(screen.getByRole("button",{name:"Send"}));
 await waitFor(()=>expect(screen.getByLabelText("message")).toHaveValue(""));
 await waitFor(()=>expect(JSON.parse(window.sessionStorage.getItem("forge-web.draft-targets")||"{}")).toEqual({}));
 expect(api.postAction).toHaveBeenCalledWith("a","answer",expect.objectContaining({ask_key:"k-a"}));
});
it("Send and next selects the next session that needs the owner on confirmed delivery",async()=>{
 withAsks(["a","b"]);vi.mocked(api.postAction).mockImplementation(echo("exited", true));
 await openA();fireEvent.change(screen.getByLabelText("message"),{target:{value:"go"}});
 fireEvent.click(screen.getByRole("button",{name:"Send and next"}));
 await waitFor(()=>expect(screen.getByRole("button",{name:/^b · /})).toHaveAttribute("aria-pressed","true"));
});
it("does not advance on a failed delivery",async()=>{
 withAsks(["a","b"]);vi.mocked(api.postAction).mockImplementation(echo("exited", false));
 await openA();fireEvent.change(screen.getByLabelText("message"),{target:{value:"go"}});
 fireEvent.click(screen.getByRole("button",{name:"Send and next"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalled());await new Promise(r=>setTimeout(r,100));
 expect(screen.getByRole("button",{name:/^a · /})).toHaveAttribute("aria-pressed","true");
});
it("does not advance after a manual selection or after opening Details",async()=>{
 for (const cancel of ["select","details"]) {
   window.sessionStorage.clear();window.localStorage.clear();vi.mocked(api.postAction).mockReset();
   withAsks(["a","b"]);
   let release:(v:OperationReceipt)=>void=()=>{};
   vi.mocked(api.postAction).mockImplementation((_o,action,body)=>new Promise(r=>{release=(v)=>r({...v,action,request_id:body.request_id});}));
   const ui=mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
   fireEvent.change(await screen.findByLabelText("message"),{target:{value:"go"}});
   fireEvent.click(screen.getByRole("button",{name:"Send and next"}));
   if (cancel==="select") { fireEvent.click(screen.getByRole("button",{name:/^b · /})); fireEvent.click(screen.getByRole("button",{name:/^a · /})); }
   else fireEvent.click(screen.getByRole("button",{name:"Details"}));
   release({...receipt("exited"),session_key:"a",components:{...receipt().components,delivered:true,cleanup:null}});
   await new Promise(r=>setTimeout(r,100));
   expect(screen.getByRole("button",{name:/^a · /})).toHaveAttribute("aria-pressed","true");
   ui.unmount();
 }
});

it("a stored choice whose ask is gone is deleted, says so until the next edit, and sends a plain message (rule 6)",async()=>{
 window.sessionStorage.setItem("forge-web.draft-targets",JSON.stringify({"a:composer":"k-gone"}));
 withAsks(["a"]);await openA();
 await screen.findByText("That question is no longer open. This will be sent as a plain message.");
 await waitFor(()=>expect(JSON.parse(window.sessionStorage.getItem("forge-web.draft-targets")||"{}")).toEqual({}));
 fireEvent.change(screen.getByLabelText("message"),{target:{value:"hi"}});
 expect(screen.queryByText(/no longer open/)).toBeNull();
 fireEvent.click(screen.getByRole("button",{name:"Send"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalledWith("a","message",expect.objectContaining({text:"hi"})));
});
it("an answer recorded but not delivered keeps the draft, drops the vanished choice, and the next Send is a message (rule 11)",async()=>{
 let rev=1;let open=true;
 vi.mocked(api.getFleet).mockImplementation(async()=>{const f=fleet();f.revision=rev;f.sessions=f.sessions.map(c=>c.identity.key==="a"&&open?{...c,open_ask_count:1}:c);return f;});
 vi.mocked(api.getSession).mockImplementation(async key=>({...detail(key),revision:rev,asks:key==="a"&&open?[{...theAsk}]:[]}));
 vi.mocked(api.postAction).mockImplementation(async(_o,action,body)=>{open=false;rev=2;
   return {...receipt("exited"),action,request_id:body.request_id,session_key:"a",summary:"Answer recorded; not delivered.",
     components:{...receipt().components,recorded:true,delivered:false,cleanup:null,offers_redispatch:true}};});
 mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 fireEvent.change(await screen.findByLabelText("message"),{target:{value:"path A"}});
 fireEvent.click(await screen.findByRole("button",{name:"Answer ask-alpha instead"}));await screen.findByText(/Answering ask-alpha/);
 fireEvent.click(screen.getByRole("button",{name:"Send"}));
 await screen.findByText("That question is no longer open. This will be sent as a plain message.",{},{timeout:5000});
 expect(screen.getByLabelText("message")).toHaveValue("path A");
 expect(JSON.parse(window.sessionStorage.getItem("forge-web.draft-targets")||"{}")).toEqual({});
 vi.mocked(api.postAction).mockClear();
 fireEvent.click(screen.getByRole("button",{name:"Send"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalledWith("a","message",expect.objectContaining({text:"path A"})));
});
it("labels Send, not Send and next, when the only other Needs-you row is already covered",async()=>{
 withAsks(["a","b"]);
 const item=(key:string)=>({kind:"ask" as const,text:"Waiting for you.",pane_label:null,question:"Choose a path",options:[],question_count:null,tool_name:null,command:null,ask_key:`k-${key}`,evidence:"record" as const,detail:""});
 vi.mocked(api.getSession).mockImplementation(async key=>({...detail(key),asks:[{...theAsk,object_key:`k-${key}`,ask_id:`ask-${key}`}],
   orchestrator:orchestrator({state:"waiting_owner",activity:"Waiting for you.",awaiting_owner:[item(key)],evidence_at:"2026-12-04T11:00:00Z",
     live:{...orchestrator().summary.live,state:"waiting_owner",line:"Waiting for you."}},{transcript_revision:"r"})}));
 vi.mocked(api.postAction).mockImplementation(()=>new Promise(()=>{}));          // b's answer stays pending
 mount();fireEvent.click(await screen.findByRole("button",{name:/^b · /}));
 fireEvent.change(await screen.findByLabelText("message"),{target:{value:"for b"}});
 fireEvent.click(await screen.findByRole("button",{name:"Answer ask-b instead"}));await screen.findByText(/Answering ask-b/);
 fireEvent.click(screen.getByRole("button",{name:"Send and next"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalledWith("b","answer",expect.objectContaining({ask_key:"k-b"})));
 fireEvent.click(screen.getByRole("button",{name:/^a · /}));
 await screen.findByText(/Plain message/);
 expect(screen.getByRole("button",{name:"Send"})).toBeInTheDocument();
 expect(screen.queryByRole("button",{name:"Send and next"})).toBeNull();
});
it("keeps the spawn form open after the first session goes live, until the owner closes it",async()=>{
 const empty=fleet();empty.sessions=[];vi.mocked(api.getFleet).mockResolvedValue(empty);
 mount();await screen.findByText("No live Forge sessions.");
 fireEvent.change(screen.getByLabelText("Spawn name"),{target:{value:"typed"}});
 vi.mocked(api.getFleet).mockResolvedValue(fleet());                              // a session goes live on the next poll
 await screen.findByRole("button",{name:/^a · /},{timeout:5000});
 const form=screen.getByLabelText("Spawn name").closest("details")!;
 expect(form).toHaveAttribute("open");
 expect(screen.getByLabelText("Spawn name")).toHaveValue("typed");
 form.open=false;fireEvent(form,new Event("toggle"));
 await waitFor(()=>expect(screen.getByLabelText("Spawn name").closest("details")).not.toHaveAttribute("open"));
},15_000);
it("a lost response completed with Reconcile same request still advances",async()=>{
 withAsks(["a","b"]);
 let lost=true;
 vi.mocked(api.postAction).mockImplementation(async(o,action,body)=>{if(lost){lost=false;throw new TypeError("lost response");}return echo("exited",true)(o,action,body);});
 await openA();fireEvent.change(screen.getByLabelText("message"),{target:{value:"go"}});
 fireEvent.click(screen.getByRole("button",{name:"Send and next"}));
 fireEvent.click(await screen.findByRole("button",{name:"Reconcile same request"}));
 await waitFor(()=>expect(screen.getByRole("button",{name:/^b · /})).toHaveAttribute("aria-pressed","true"));
 const calls=vi.mocked(api.postAction).mock.calls;expect(calls[0]?.[2].request_id).toBe(calls[1]?.[2].request_id);
});
it("does not advance when the result is refused, unknown, unconfirmed, or an uncertain server error",async()=>{
 const problem=new api.ApiProblem(409,{code:"stale_revision",detail:"stale",revision:null,current_object_key:null});
 const impls=[echo("refused",null),echo("unknown",null),echo("exited",null),async()=>{throw problem;}];
 for (const impl of impls) {
   window.sessionStorage.clear();window.localStorage.clear();vi.mocked(api.postAction).mockReset();
   withAsks(["a","b"]);vi.mocked(api.postAction).mockImplementation(impl as never);
   const ui=mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
   fireEvent.change(await screen.findByLabelText("message"),{target:{value:"go"}});
   fireEvent.click(screen.getByRole("button",{name:"Send and next"}));
   await waitFor(()=>expect(api.postAction).toHaveBeenCalled());await new Promise(r=>setTimeout(r,100));
   expect(screen.getByRole("button",{name:/^a · /})).toHaveAttribute("aria-pressed","true");
   ui.unmount();
 }
});
// cc-hide-test-sessions: test-fixture sessions are hidden by default behind a show/hide toggle.
function withTests():FleetSnapshot {
 const f=fleet();
 const t=(key:string)=>({...detail(key),identity:{...detail(key).identity,root:"/private/tmp/fbid/"+key,ephemeral:true},attention_count:3,open_ask_count:1,partial_startup:false,pane_count:5});
 f.sessions=[...f.sessions,t("fbid1-9"),t("fbguard-9")];
 return f;
}
it("hides test sessions by default and offers a count to show them",async()=>{
 vi.mocked(api.getFleet).mockResolvedValue(withTests());mount();
 await screen.findByRole("button",{name:/^a · /});
 expect(screen.queryByRole("button",{name:/^fbid1-9 · /})).toBeNull();
 expect(screen.queryByText(/need you/)).toBeNull();
 expect(screen.getByRole("button",{name:"Show 2 test sessions"})).toBeInTheDocument();
});
it("shows test sessions tagged, then hides them again, and remembers the choice",async()=>{
 vi.mocked(api.getFleet).mockResolvedValue(withTests());const first=mount();
 fireEvent.click(await screen.findByRole("button",{name:"Show 2 test sessions"}));
 const row=await screen.findByRole("button",{name:/^fbid1-9 · /});
 expect(row).toHaveTextContent("test");
 expect(screen.getByText("2 need you")).toBeInTheDocument();
 expect(window.localStorage.getItem("forge-web.show-test-sessions")).toBe("1");
 first.unmount();mount();
 await screen.findByRole("button",{name:/^fbguard-9 · /});
 fireEvent.click(screen.getByRole("button",{name:"Hide test sessions"}));
 await waitFor(()=>expect(screen.queryByRole("button",{name:/^fbid1-9 · /})).toBeNull());
 expect(window.localStorage.getItem("forge-web.show-test-sessions")).toBe("0");
});
it("renders no test-session control when none are hidden",async()=>{
 mount();await screen.findByRole("button",{name:/^a · /});
 expect(screen.queryByRole("button",{name:/test session/})).toBeNull();
});
