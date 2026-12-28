import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, it, expect, vi } from "vitest";
import App from "./App";
import * as api from "./api";
import type { DormantSession, DormantSessions, FleetSnapshot, SessionDetailView, OperationReceipt } from "./types";
import { orchestrator } from "./test-fixtures";
vi.mock("./api", async () => {
  const actual=await vi.importActual<typeof api>("./api");
  return {...actual,getFleet:vi.fn(),getSession:vi.fn(),getOperation:vi.fn(),postAction:vi.fn(),postSpawn:vi.fn(),getTranscript:vi.fn(),getDormantSessions:vi.fn()};
});
const PID="p-aaaaaaaaaaaa";
const stage={session_pending_stage:null,session_pending_source:"",current_pending:null,concurrent_pending:[],parked:[],running:false,running_evidence:"",active_pipeline:"alpha",last_stage_completed:null,last_stage_status:null,last_worker:null,next_stage_intent:"qa",context_updated_at:null,board_stages:[],ambiguous:false,ambiguity_detail:"",status_excerpt:"context only status"};
function detail(key: string): SessionDetailView {
  return {revision:1,generated_at:"t",identity:{key,name:key,root:"/project",session_id:"$1",created:"1700000000",label:"project",label_source:"root_basename",repo_alias:null,repo_id:null,has_dev:true},objective_excerpt:"Build "+key,objective_source:"Source excerpt",stage,asks:[],board_items:[],feed:[],feed_backlog:false,feed_backlog_detail:"",responses:[],sources:[],callbacks:[],ack_scope:null};
}
function fleet():FleetSnapshot {
  return {revision:1,generated_at:"t",server_instance:"instance",mutations_enabled:true,mutations_detail:"",tmux_state:"ok",tmux_detail:"",board:{schema_name:null,generated_at:null,heartbeat:null,heartbeat_age_s:null,stale:false,busy:false,unavailable_reason:null,exit_code:0,last_success_at:"t",last_success_age_s:8,last_attempt_at:"t",collection_state:"ok",next_attempt_in_s:5},sessions:["a","b"].map(key=>({...detail(key),attention_count:0,open_ask_count:0,partial_startup:false,pane_count:5})),projects:{state:"ok",detail:"",items:[{id:PID,name:"demo",directory:"/project",origin:"seed",members:[{session_key:"a",location:"root"},{session_key:"b",location:"root"}],launchable:true,launch_blocker:""}],unassigned:[]}};
}
function receipt(state: OperationReceipt["state"]="queued"):OperationReceipt {
  return {operation_id:"instance:1",server_instance:"instance",request_id:"rid",session_key:"a",action:"answer",state,duplicate:false,created_at:"t",finished_at:null,rc:0,summary:state==="exited"?"Answer delivered; callback cleanup FAILED.":"Queued",stdout:"",stderr:"",truncated_output:false,components:{recorded:true,delivered:state==="exited",cleanup:state==="exited"?"failed":null,lock_release_state:null,finalize:null,park_result:null,spawn_result:null,ack_outcome:null,ack_applied_count:null,offers_redispatch:false},uncertainty:""};
}
function mount(){return render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}><App/></QueryClientProvider>);}
/** The launch form lives in the popover anchored to New session (D7). */
async function openSpawn(){fireEvent.click(await screen.findByRole("button",{name:"New session"}));await screen.findByRole("dialog",{name:"Start a new session"});}
beforeEach(()=>{
 vi.resetAllMocks();window.localStorage.clear();window.sessionStorage.clear();
 vi.mocked(api.getFleet).mockResolvedValue(fleet());vi.mocked(api.getSession).mockImplementation(async key=>detail(key));
 vi.mocked(api.postAction).mockResolvedValue(receipt());vi.mocked(api.getOperation).mockResolvedValue(receipt("exited"));
 vi.mocked(api.getTranscript).mockResolvedValue({messages:[],has_older:false,older_cursor:null,coverage:"complete",coverage_note:"",transcript_revision:"r"});
 vi.mocked(api.getDormantSessions).mockImplementation(async id=>dormantList([],id));
});
/** cc-start-session-picker: the dormant-sessions answer for a project. */
function dormantList(items: DormantSession[], project_id=PID, over: Partial<DormantSessions> = {}): DormantSessions {
 return {project_id,state:"ok",detail:"",items,inventory_revision:3,...over};
}
const drow=(name:string, over: Partial<DormantSession> = {}): DormantSession=>({name,branch:"forge/"+name,last_activity:null,status:"dormant",reason:null,...over});
it("shows the brand mark beside the product name as decoration, and the name stays the text (command-center-logo)",async()=>{
 const { container } = mount();
 const name = container.querySelector<HTMLElement>(".fi-brand")!;
 expect(name).toHaveClass("fi-brand");expect(name).toHaveTextContent(/^Forge Command Center$/);
 const mark=name.querySelector(".fi-mark");expect(mark).not.toBeNull();expect(mark).toHaveAttribute("aria-hidden","true");
 expect(mark).toBeEmptyDOMElement();expect(name.firstElementChild).toBe(mark);
 expect(within(name).queryByRole("img")).toBeNull();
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
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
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
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 expect(screen.getByRole("button",{name:"Start session"})).toBeDisabled();
 expect(screen.getByRole("option",{name:/^demo/})).toHaveAttribute("title","no .claude/forge-project.yml in /project");
});
it.each([["partial","exited"],["already_running","refused"]] as const)("selects the named session for a %s launch",async(result,state)=>{
 vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 vi.mocked(api.getOperation).mockResolvedValue(launched(result,{state,rc:state==="refused"?null:4,summary:"Session b is alive."},{launch_session:"b"}));
 mount();await screen.findByRole("button",{name:/^b · /});await openSpawn();
 fireEvent.change(screen.getByLabelText("Spawn name"),{target:{value:"b"}});fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 await waitFor(()=>expect(screen.getByRole("button",{name:/^b · /})).toHaveAttribute("aria-pressed","true"));
});
it("refused_reuse and a wrong root select nothing",async()=>{
 vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 vi.mocked(api.getOperation).mockResolvedValueOnce(launched("refused_reuse",{summary:"A session was already there; nothing new was started."},{launch_session:null,launch_root:null}));
 mount();await screen.findByRole("button",{name:/^b · /});
 fireEvent.click(screen.getByRole("button",{name:/^a · /}));await openSpawn();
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
 await openSpawn();                                                                // opens the launch form
 fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 await screen.findByText(summary);
 await waitFor(()=>expect(screen.getByRole("button",{name:/^a · /})).toHaveAttribute("aria-pressed","true"));
 expect(screen.getByText(summary)).toBeVisible();
});
it("New session preselects the single scoped project, and an all-projects scope lets the owner choose",async()=>{
 const f=fleet();f.projects.items=[...f.projects.items,{id:"p-bbbbbbbbbbbb",name:"other",directory:"/other",origin:"user",members:[],launchable:true,launch_blocker:""}];
 vi.mocked(api.getFleet).mockResolvedValue(f);vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 mount();await screen.findByRole("button",{name:/^a · /});
 await openSpawn();
 expect(screen.getByLabelText("Spawn project")).toHaveValue(PID);                 // all projects: the first launchable
 expect(screen.getAllByRole("option").map(o=>o.textContent)).toEqual(["demo · /project","other · /other"]);
 fireEvent.click(screen.getByRole("button",{name:"New session"}));                // close
 fireEvent.click(screen.getByRole("button",{name:"Show only other"}));
 await openSpawn();
 expect(screen.getByLabelText("Spawn project")).toHaveValue("p-bbbbbbbbbbbb");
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
 const polls = vi.mocked(api.getFleet).mock.calls.length;
 vi.mocked(api.getFleet).mockResolvedValue({ ...departed, revision: departed.revision + 1 });
 await waitFor(() => expect(api.getFleet).toHaveBeenCalledTimes(polls + 1), { timeout: 3000 });
 expect(screen.getByText(/callback cleanup FAILED/)).toBeVisible();
 expect(window.localStorage.getItem("forge-web.selection")).toBe("a");
 expect(mutations).toBe(1);expect(api.postAction).toHaveBeenCalledTimes(2);
 expect(vi.mocked(api.postAction).mock.calls[0]).toEqual(vi.mocked(api.postAction).mock.calls[1]);
 fireEvent.click(screen.getByRole("button",{name:/^b · /}));
 await waitFor(()=>expect(screen.getByRole("heading",{name:"b"})).toBeInTheDocument());
 expect(screen.queryByText(/callback cleanup FAILED/)).toBeNull();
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
 fireEvent.click(await screen.findByRole("button",{name:"Answer"}));
 await screen.findByRole("group",{name:"Answer codex-a's question"});
 expect(JSON.parse(window.sessionStorage.getItem("forge-web.draft-targets")||"{}")).toEqual({"a:composer":"k-a"});
 first.unmount();mount();                                   // a reload: fresh render reading sessionStorage
 await screen.findByRole("group",{name:"Answer codex-a's question"});
 expect(screen.getByLabelText("Your answer to codex-a")).toHaveValue("take path A");
 fireEvent.click(screen.getByRole("button",{name:"Send answer"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalledWith("a","answer",expect.objectContaining({ask_key:"k-a",text:"take path A"})));
});
it("an ask arriving mid-draft does not change the target",async()=>{
 mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 fireEvent.change(await screen.findByLabelText("message"),{target:{value:"draft"}});
 expect(screen.getByText("Plain message to the orchestrator")).toBeVisible();
 expect(screen.queryByRole("button",{name:"Answer"})).toBeNull();
 withAsks(["a"]);const f=await vi.mocked(api.getFleet)();vi.mocked(api.getFleet).mockResolvedValue({...f,revision:2});
 await screen.findByRole("button",{name:"Answer"},{timeout:5000});
 expect(screen.getByLabelText("message")).toHaveValue("draft");
 fireEvent.click(screen.getByRole("button",{name:"Send"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalledWith("a","message",expect.objectContaining({text:"draft"})));
});
it("clears the draft and its stored choice on confirmed delivery of a composer answer",async()=>{
 withAsks(["a"]);vi.mocked(api.postAction).mockImplementation(echo("exited", true));
 await openA();fireEvent.change(screen.getByLabelText("message"),{target:{value:"path A"}});
 fireEvent.click(screen.getByRole("button",{name:"Answer"}));await screen.findByRole("group",{name:"Answer codex-a's question"});
 fireEvent.click(screen.getByRole("button",{name:"Send answer"}));
 await screen.findByText("Answer sent to codex-a",{},{timeout:5000});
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
 fireEvent.click(await screen.findByRole("button",{name:"Answer"}));await screen.findByRole("group",{name:/^Answer .*'s question$/});
 fireEvent.click(screen.getByRole("button",{name:"Send answer"}));
 await screen.findByText("That question is no longer open. This will be sent as a plain message.",{},{timeout:5000});
 expect(screen.getByLabelText("message")).toHaveValue("path A");
 expect(JSON.parse(window.sessionStorage.getItem("forge-web.draft-targets")||"{}")).toEqual({});
 vi.mocked(api.postAction).mockClear();
 fireEvent.click(screen.getByRole("button",{name:"Send"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalledWith("a","message",expect.objectContaining({text:"path A"})));
});
it("labels Send, not Send and next, when the only other Needs-you row is already covered",async()=>{
 withAsks(["a","b"]);
 const item=(key:string)=>({kind:"ask" as const,text:"Waiting for you.",pane_label:null,question:"Choose a path",options:[],question_count:null,tool_name:null,command:null,ask_key:`k-${key}`,answerable:false,dialog_id:null,evidence:"record" as const,detail:""});
 vi.mocked(api.getSession).mockImplementation(async key=>({...detail(key),asks:[{...theAsk,object_key:`k-${key}`,ask_id:`ask-${key}`}],
   orchestrator:orchestrator({state:"waiting_owner",activity:"Waiting for you.",awaiting_owner:[item(key)],evidence_at:"2026-12-04T11:00:00Z",
     live:{...orchestrator().summary.live,state:"waiting_owner",line:"Waiting for you."}},{transcript_revision:"r"})}));
 vi.mocked(api.postAction).mockImplementation(()=>new Promise(()=>{}));          // b's answer stays pending
 mount();fireEvent.click(await screen.findByRole("button",{name:/^b · /}));
 fireEvent.change(await screen.findByLabelText("message"),{target:{value:"for b"}});
 fireEvent.click(await screen.findByRole("button",{name:"Answer"}));await screen.findByRole("group",{name:/^Answer .*'s question$/});
 fireEvent.click(screen.getByRole("button",{name:"Send answer"}));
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
 expect(screen.getByRole("dialog",{name:"Start a new session"})).toBeInTheDocument();
 expect(screen.getByLabelText("Spawn name")).toHaveValue("typed");
 expect(screen.getByRole("button",{name:"New session"})).toHaveAttribute("aria-expanded","true");
 fireEvent.click(screen.getByRole("button",{name:"New session"}));
 await waitFor(()=>expect(screen.queryByRole("dialog",{name:"Start a new session"})).toBeNull());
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
// Test sessions stay hidden until their parent's "Test sessions (N)" is opened (D3); unowned
// fixtures sit under "Unassigned test sessions (N)" beneath No project.
function withTests():FleetSnapshot {
 const f=fleet();
 const t=(key:string)=>({...detail(key),identity:{...detail(key).identity,root:"/private/tmp/fbid/"+key,ephemeral:true},attention_count:3,open_ask_count:1,partial_startup:false,pane_count:5});
 f.sessions=[...f.sessions,t("fbid1-9"),t("fbguard-9")];
 return f;
}
it("hides test sessions by default and offers the unowned ones under No project",async()=>{
 vi.mocked(api.getFleet).mockResolvedValue(withTests());mount();
 await screen.findByRole("button",{name:/^a · /});
 expect(screen.queryByRole("button",{name:/^fbid1-9 · /})).toBeNull();
 expect(screen.queryByText(/need you/)).toBeNull();
 expect(screen.getByRole("button",{name:/Unassigned test sessions \(2\)/})).toHaveAttribute("aria-pressed","false");
 expect(screen.queryByRole("button",{name:/^Test sessions/})).toBeNull();                  // no project has tests
 expect(screen.getByRole("button",{name:"Show only demo"})).toHaveTextContent(/2$/);      // regular count only
});
it("shows the unassigned test sessions labelled Test, then hides them again, and remembers the choice",async()=>{
 vi.mocked(api.getFleet).mockResolvedValue(withTests());const first=mount();
 fireEvent.click(await screen.findByRole("button",{name:/Unassigned test sessions \(2\)/}));
 const row=await screen.findByRole("button",{name:/^fbid1-9 · /});
 expect(row).toHaveTextContent("Test");expect(row).toHaveTextContent("No project");
 expect(screen.getByText("2 need you")).toBeInTheDocument();
 expect(JSON.parse(window.localStorage.getItem("forge-web.test-sessions-shown")!)).toEqual(["unassigned"]);
 first.unmount();mount();
 await screen.findByRole("button",{name:/^fbguard-9 · /});
 fireEvent.click(screen.getByRole("button",{name:/Unassigned test sessions \(2\)/}));
 await waitFor(()=>expect(screen.queryByRole("button",{name:/^fbid1-9 · /})).toBeNull());
 expect(JSON.parse(window.localStorage.getItem("forge-web.test-sessions-shown")!)).toEqual([]);
});
it("renders no test-session control when there are no test sessions",async()=>{
 mount();await screen.findByRole("button",{name:/^a · /});
 expect(screen.queryByRole("button",{name:/test sessions/i})).toBeNull();
});

// command-center-project-inbox: two projects (a in demo, b in other), c with no project.
const QID="p-bbbbbbbbbbbb";
function twoProjects():FleetSnapshot {
 const f=fleet();
 const c={...detail("c"),identity:{...detail("c").identity,root:"/loose/c"},attention_count:0,open_ask_count:0,partial_startup:false,pane_count:5};
 f.sessions=[...f.sessions,c];
 f.projects={state:"ok",detail:"",items:[
   {id:PID,name:"demo",directory:"/project",origin:"seed",members:[{session_key:"a",location:"root",source:"repo"}],launchable:true,launch_blocker:""},
   {id:QID,name:"other",directory:"/other",origin:"user",members:[{session_key:"b",location:"worktree",source:"manual"}],launchable:true,launch_blocker:""},
   {id:"p-cccccccccccc",name:"empty",directory:"/empty",origin:"user",members:[],launchable:true,launch_blocker:""}],
  unassigned:[{session_key:"c",in_git:true,suggested_name:"loose",suggested_directory:"/loose"}]};
 return f;
}
const rail=()=>within(screen.getByRole("navigation",{name:"Projects"}));
const rowNames=()=>[...screen.getByRole("list",{name:"Sessions"}).querySelectorAll(".fi-row-name")].map(n=>n.textContent);
it("lists every saved project once in the rail, zero-session ones too, and each session once in the inbox",async()=>{
 vi.mocked(api.getFleet).mockResolvedValue(twoProjects());mount();
 await screen.findByRole("button",{name:/^a · /});
 expect(rail().getByRole("button",{name:"All projects 3"})).toHaveAttribute("aria-pressed","true");
 expect(screen.getByRole("button",{name:"Show only demo"})).toHaveTextContent(/1$/);
 expect(screen.getByRole("button",{name:"Show only empty"})).toHaveTextContent(/0$/);
 expect(screen.getByRole("button",{name:"Show only sessions with no project"})).toHaveTextContent(/1$/);
 expect(rowNames()).toEqual(["a","b","c"]);
 expect(screen.getByRole("button",{name:/^c · /})).toHaveTextContent("No project");
 expect(screen.queryByRole("button",{name:/^Open /})).toBeNull();                          // no duplicate member rows
});
it("scopes the inbox from the rail and the toolbar, shows chips for a subset, and remembers the scope",async()=>{
 vi.mocked(api.getFleet).mockResolvedValue(twoProjects());const first=mount();
 await screen.findByRole("button",{name:/^a · /});
 fireEvent.click(screen.getByRole("button",{name:"Show only demo"}));
 await waitFor(()=>expect(rowNames()).toEqual(["a"]));
 expect(screen.getByRole("button",{name:"Show only demo"})).toHaveAttribute("aria-pressed","true");
 expect(screen.queryByRole("button",{name:"Show only sessions with no project"})).toBeNull();      // all-projects view only
 expect(JSON.parse(window.localStorage.getItem("forge-web.project-scope")!)).toEqual([PID]);
 const picker=screen.getByRole("button",{name:/^Projects/});
 fireEvent.click(picker);
 const options=screen.getByRole("group",{name:"Visible projects"});
 expect(within(options).getByRole("checkbox",{name:"demo"})).toBeDisabled();                   // the last checked box
 fireEvent.click(within(options).getByRole("checkbox",{name:"other"}));
 await waitFor(()=>expect(rowNames()).toEqual(["a","b"]));
 expect(screen.getByText("Showing 2 projects.")).toBeInTheDocument();
 expect(document.querySelectorAll(".fi-chips .fi-chip")).toHaveLength(2);
 first.unmount();mount();
 await waitFor(()=>expect(rowNames()).toEqual(["a","b"]));
 fireEvent.click(screen.getByRole("button",{name:/^Projects/}));
 fireEvent.click(within(screen.getByRole("group",{name:"Visible projects"})).getByRole("button",{name:/^All projects/}));
 await waitFor(()=>expect(rowNames()).toEqual(["a","b","c"]));
 expect(screen.getByRole("button",{name:"All projects 3",expanded:false})).toBeInTheDocument();
 expect(window.localStorage.getItem("forge-web.project-scope")).toBe("null");
});
it("the No project row scopes the inbox to sessions without a project (D5) and is never a launch choice",async()=>{
 vi.mocked(api.getFleet).mockResolvedValue(twoProjects());mount();
 await screen.findByRole("button",{name:/^c · /});
 fireEvent.click(screen.getByRole("button",{name:"Show only sessions with no project"}));
 await waitFor(()=>expect(rowNames()).toEqual(["c"]));
 await openSpawn();
 expect(screen.getAllByRole("option").map(o=>o.textContent)).not.toContain(expect.stringMatching(/No project/));
 fireEvent.click(screen.getByRole("button",{name:/^Projects/}));
 expect(within(screen.getByRole("group",{name:"Visible projects"})).queryByRole("checkbox",{name:/No project/})).toBeNull();
});
it("drops a deleted project from the saved scope on load",async()=>{
 window.localStorage.setItem("forge-web.project-scope",JSON.stringify(["p-dddddddddddd",QID]));
 vi.mocked(api.getFleet).mockResolvedValue(twoProjects());mount();
 await waitFor(()=>expect(rowNames()).toEqual(["b"]));
 await waitFor(()=>expect(JSON.parse(window.localStorage.getItem("forge-web.project-scope")!)).toEqual([QID]));
});
it("a scope change resets the filter, and a selection that leaves the scope moves to the first visible row, keeping its draft (D9)",async()=>{
 vi.mocked(api.getFleet).mockResolvedValue(twoProjects());mount();
 fireEvent.click(await screen.findByRole("button",{name:/^c · /}));
 fireEvent.change(await screen.findByLabelText("message"),{target:{value:"draft for c"}});
 fireEvent.click(screen.getByRole("button",{name:/^Needs you/}));
 fireEvent.click(screen.getByRole("button",{name:"Show only demo"}));
 await waitFor(()=>expect(screen.getByRole("button",{name:/^a · /})).toHaveAttribute("aria-pressed","true"));
 expect(screen.getByRole("button",{name:"All sessions"})).toHaveAttribute("aria-pressed","true");
 fireEvent.click(rail().getByRole("button",{name:"All projects 3"}));
 fireEvent.click(await screen.findByRole("button",{name:/^c · /}));
 expect(await screen.findByLabelText("message")).toHaveValue("draft for c");
});
it("collapses and expands each panel independently, keeping the selection and the draft, and remembers it",async()=>{
 const first=mount();
 fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 fireEvent.change(await screen.findByLabelText("message"),{target:{value:"kept"}});
 const projects=screen.getByRole("button",{name:"Collapse Projects panel"});
 expect(projects).toHaveAttribute("aria-expanded","true");
 fireEvent.click(projects);
 expect(screen.getByRole("button",{name:"Expand Projects panel"})).toHaveAttribute("aria-expanded","false");
 expect(document.getElementById("forge-project-panel")).not.toBeVisible();
 expect(screen.getByRole("button",{name:/^a · /})).toBeVisible();
 fireEvent.click(screen.getByRole("button",{name:"Collapse Sessions panel"}));
 expect(document.getElementById("forge-inbox-panel")).not.toBeVisible();
 expect(screen.queryByRole("button",{name:"New session"})).toBeNull();                       // hidden with its panel
 expect(screen.getByLabelText("message")).toHaveValue("kept");
 expect(JSON.parse(window.localStorage.getItem("forge-web.collapsed-panels")!)).toEqual({projects:true,sessions:true});
 first.unmount();mount();
 expect(await screen.findByRole("button",{name:"Expand Sessions panel"})).toBeInTheDocument();
 fireEvent.click(screen.getByRole("button",{name:"Expand Sessions panel"}));
 fireEvent.click(screen.getByRole("button",{name:"Expand Projects panel"}));
 await waitFor(()=>expect(screen.getByRole("button",{name:/^a · /})).toHaveAttribute("aria-pressed","true"));
 expect(screen.getByLabelText("message")).toHaveValue("kept");
});
it("with no live session and Sessions collapsed, the launch form is still one control away (D7, D10)",async()=>{
 window.localStorage.setItem("forge-web.collapsed-panels",JSON.stringify({projects:false,sessions:true}));
 const empty=fleet();empty.sessions=[];vi.mocked(api.getFleet).mockResolvedValue(empty);
 mount();
 fireEvent.click(await screen.findByRole("button",{name:"Expand Sessions to start a session"}));
 expect(screen.getByRole("button",{name:"Collapse Sessions panel"})).toHaveAttribute("aria-expanded","true");
 expect(await screen.findByRole("button",{name:"Start session"})).toBeVisible();
 expect(screen.queryByRole("button",{name:"Expand Sessions to start a session"})).toBeNull();
});
it.each([
 { projects: false, sessions: false },
 { projects: true, sessions: false },
 { projects: false, sessions: true },
 { projects: true, sessions: true },
])("Focus restores the exact saved panel pair %o, preserving the selected session and draft", async (initial) => {
 const storageKey = "forge-web.collapsed-panels";
 window.localStorage.setItem(storageKey, JSON.stringify(initial));
 const first = mount();
 const draft = await screen.findByLabelText("message");
 fireEvent.change(draft, { target: { value: "Draft while focused" } });
 const focus = screen.getByRole("button", { name: "Focus on thread" });
 fireEvent.click(focus);
 expect(screen.getByRole("button", { name: "Restore panels" })).toBe(focus);
 expect(document.getElementById("forge-project-panel")).not.toBeVisible();
 expect(document.getElementById("forge-inbox-panel")).not.toBeVisible();
 expect(screen.getByLabelText("message")).toBe(draft);
 expect(draft).toHaveValue("Draft while focused");
 expect(JSON.parse(window.localStorage.getItem(storageKey)!)).toEqual(initial);
 fireEvent.click(focus);
 expect(document.querySelector(".fi-rail")?.hasAttribute("data-collapsed")).toBe(initial.projects);
 expect(document.querySelector(".fi-inbox")?.hasAttribute("data-collapsed")).toBe(initial.sessions);
 fireEvent.click(focus);
 first.unmount();
 mount();
 expect(await screen.findByLabelText("message")).toHaveValue("Draft while focused");
 expect(screen.getByRole("button", { name: "Focus on thread" })).toBeInTheDocument();
 expect(document.querySelector(".fi-rail")?.hasAttribute("data-collapsed")).toBe(initial.projects);
 expect(document.querySelector(".fi-inbox")?.hasAttribute("data-collapsed")).toBe(initial.sessions);
});
it("leaves Focus and persists the visible pair after a manual fold change", async () => {
 mount();
 await screen.findByLabelText("message");
 fireEvent.click(screen.getByRole("button", { name: "Focus on thread" }));
 fireEvent.click(screen.getByRole("button", { name: "Expand Projects panel" }));
 expect(screen.getByRole("button", { name: "Focus on thread" })).toBeInTheDocument();
 expect(screen.getByRole("button", { name: "Collapse Projects panel" })).toBeInTheDocument();
 expect(screen.getByRole("button", { name: "Expand Sessions panel" })).toBeInTheDocument();
 expect(JSON.parse(window.localStorage.getItem("forge-web.collapsed-panels")!)).toEqual({ projects: false, sessions: true });
});
it("the toolbar Needs you count opens the scoped filter and preserves the selected draft", async () => {
 const snapshot = twoProjects();
 snapshot.sessions = snapshot.sessions.map((s) => ({ ...s, open_ask_count: 1 }));
 vi.mocked(api.getFleet).mockResolvedValue(snapshot);
 mount();
 await screen.findByRole("button", { name: /^a · / });
 fireEvent.click(screen.getByRole("button", { name: "Show only demo" }));
 await waitFor(() => expect(rowNames()).toEqual(["a"]));
 fireEvent.change(await screen.findByLabelText("message"), { target: { value: "This draft belongs to a" } });
 fireEvent.click(screen.getByRole("button", { name: "Focus on thread" }));
 fireEvent.click(screen.getByRole("button", { name: "1 needs you" }));
 expect(screen.getByRole("button", { name: "Expand Projects panel" })).toBeInTheDocument();
 expect(within(screen.getByRole("group", { name: "Inbox filter" })).getByRole("button", { name: /^Needs you/ }))
   .toHaveAttribute("aria-pressed", "true");
 expect(rowNames()).toEqual(["a"]);
 expect(screen.getByLabelText("message")).toHaveValue("This draft belongs to a");
 expect(JSON.parse(window.localStorage.getItem("forge-web.project-scope")!)).toEqual([PID]);
});
it("Stop is on the selected row and requests a stop for that exact session after a rapid selection change",async()=>{
 vi.mocked(api.postAction).mockResolvedValue({...receipt("exited"),action:"stop",session_key:"b",summary:"Stop REQUESTED for b."});
 mount();
 fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 expect(screen.getAllByRole("button",{name:/^Request stop for/})).toHaveLength(1);
 fireEvent.click(screen.getByRole("button",{name:/^b · /}));
 fireEvent.click(screen.getByRole("button",{name:"Request stop for b"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalledWith("b","stop",expect.objectContaining({control:"stop"})));
 expect(screen.getByText("Stop requested for b.")).toBeInTheDocument();
 expect(await screen.findByText("Stop REQUESTED for b.")).toBeInTheDocument();
 expect(screen.queryByRole("button",{name:"Stop"})).toBeNull();                              // nothing in the header
});
// command-center-activity-banner (C7, Required behavior "Clear status when changing sessions").
const panes=[{pane:0,label:"orchestrator",used_pct:17,tokens:"170k"},{pane:3,label:"codex-a",used_pct:0,tokens:null}];
const disclosure=()=>document.querySelector(".context-disclosure");
it("keeps the Context used choice across a session switch, a poll and both rail toggles, collapsed on first visit",async()=>{
 let rev=1;vi.mocked(api.getFleet).mockImplementation(async()=>({...fleet(),revision:rev}));
 vi.mocked(api.getSession).mockImplementation(async key=>({...detail(key),revision:rev,pane_context:panes}));
 mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 expect(await screen.findByRole("button", { name: "Context used · 17%" })).toBeInTheDocument();
 expect(disclosure()).toHaveAttribute("hidden");
 fireEvent.click(screen.getByRole("button", { name: /^Context used/ }));
 await waitFor(()=>expect(disclosure()).not.toHaveAttribute("hidden"));
 const first=disclosure();
 fireEvent.click(screen.getByRole("button",{name:/^b · /}));
 await waitFor(()=>expect(screen.getByRole("heading",{name:"b"})).toBeInTheDocument());
 expect(disclosure()).not.toBe(first);                                                    // a new, keyed pane
 expect(disclosure()).not.toHaveAttribute("hidden");
 rev=2;await waitFor(()=>expect(vi.mocked(api.getSession).mock.calls.length).toBeGreaterThanOrEqual(4),{timeout:5000});
 expect(disclosure()).not.toHaveAttribute("hidden");
 fireEvent.click(screen.getByRole("button",{name:"Collapse Projects panel"}));
 fireEvent.click(screen.getByRole("button",{name:"Collapse Sessions panel"}));
 expect(disclosure()).not.toHaveAttribute("hidden");
 fireEvent.click(screen.getByRole("button",{name:"Expand Sessions panel"}));
 fireEvent.click(screen.getByRole("button",{name:"Expand Projects panel"}));
 expect(disclosure()).not.toHaveAttribute("hidden");
 fireEvent.click(screen.getByRole("button", { name: /^Context used/ }));
 await waitFor(()=>expect(disclosure()).toHaveAttribute("hidden"));
 fireEvent.click(screen.getByRole("button",{name:/^a · /}));
 await waitFor(()=>expect(screen.getByRole("heading",{name:"a"})).toBeInTheDocument());
 expect(disclosure()).toHaveAttribute("hidden");                                        // closing is kept too
},15000);
it("switching sessions shows the new session's status, never the previous session's activity",async()=>{
 vi.mocked(api.getSession).mockImplementation(async key=>key==="a"
   ?{...detail(key),orchestrator:orchestrator({state:"working",live:{...orchestrator().summary.live,state:"working",line:"Running a command: pytest -q",kind:"tool",observed_by:"hook"}})}
   :{...detail(key),orchestrator:null});
 mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 const pane=()=>document.querySelector(".session-view") as HTMLElement;
 await waitFor(()=>expect(pane()).toHaveTextContent("Running a command: pytest -q"));
 fireEvent.click(screen.getByRole("button",{name:/^b · /}));
 await waitFor(()=>expect(screen.getByRole("heading",{name:"b"})).toBeInTheDocument());
 const status=within(pane()).getByRole("button",{name:/^Orchestrator activity/});
 expect(status).toHaveTextContent("Status unconfirmed");
 fireEvent.click(status);
 const banner=within(pane()).getByRole("region",{name:"Orchestrator activity"});
 expect(banner).toHaveTextContent("Orchestrator status unavailable for this session.");
 expect(pane()).not.toHaveTextContent("pytest");
});
it("keeps the app-wide Board busy apart from the selected orchestrator's freshness",async()=>{
 vi.mocked(api.getFleet).mockResolvedValue({...fleet(),board:{...fleet().board,busy:true,collection_state:"busy"}});
 vi.mocked(api.getSession).mockImplementation(async key=>({...detail(key),orchestrator:orchestrator({state:"working",live:{...orchestrator().summary.live,state:"working",line:"Working.",kind:"tool",observed_by:"hook"}})}));
 mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 expect(await screen.findByText("Board busy")).toBeInTheDocument();
 const status=await screen.findByRole("button",{name:/^Orchestrator activity/});
 expect(status).toHaveTextContent("Working");
 fireEvent.click(status);
 const banner=await screen.findByRole("region",{name:"Orchestrator activity"});
 expect(banner).not.toHaveTextContent(/Last known|collection deferred|Board/);
});
it("dates the banner against the fleet poll clock, so a retained view's Last observed keeps growing",async()=>{
 vi.mocked(api.getFleet).mockResolvedValue({...fleet(),generated_at:"2026-12-04T12:00:00Z"});
 vi.mocked(api.getSession).mockImplementation(async key=>({...detail(key),generated_at:"2026-12-04T11:50:00Z",
   orchestrator:orchestrator({state:"idle",live:{...orchestrator().summary.live,state:"idle",line:"Idle · last turn complete.",observed_by:"hook",observed_at:"2026-12-04T11:49:00Z"}},{collection:"stale"})}));
 mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 fireEvent.click(await screen.findByRole("button",{name:/^Orchestrator activity/}));
 const banner=await screen.findByRole("region",{name:"Orchestrator activity"});
 await waitFor(()=>expect(banner).toHaveTextContent("Last observed 11m ago"));       // 1m if App stops passing now
});
it("Send and next never jumps to a session outside the scope",async()=>{
 const f=twoProjects();f.sessions=f.sessions.map(c=>({...c,open_ask_count:1}));vi.mocked(api.getFleet).mockResolvedValue(f);
 vi.mocked(api.getSession).mockImplementation(async key=>({...detail(key),asks:[{...theAsk,object_key:`k-${key}`,ask_id:`ask-${key}`}]}));
 mount();await screen.findByRole("button",{name:/^a · /});
 fireEvent.click(screen.getByRole("button",{name:"Show only demo"}));
 fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 await screen.findByText(/Plain message/);
 expect(screen.getByRole("button",{name:"Send"})).toBeInTheDocument();                       // b and c are out of scope
});
it("shows a project's own test sessions once disclosed, and only those, bringing the parent into scope",async()=>{
 const f=twoProjects();
 const t=(key:string)=>({...detail(key),identity:{...detail(key).identity,root:"/private/tmp/"+key,ephemeral:true,parent_session:"a"},attention_count:0,open_ask_count:0,partial_startup:false,pane_count:5});
 f.sessions=[...f.sessions,t("vfy-cc"),t("fbid1-9")];
 f.projects.items[0]!.members.push({session_key:"vfy-cc",location:"worktree",source:"repo"});
 f.projects.unassigned_tests=["fbid1-9"];
 vi.mocked(api.getFleet).mockResolvedValue(f);mount();
 await screen.findByRole("button",{name:/^a · /});
 fireEvent.click(screen.getByRole("button",{name:"Show only other"}));
 await waitFor(()=>expect(rowNames()).toEqual(["b"]));
 fireEvent.click(screen.getByRole("button",{name:"Test sessions (1)"}));
 await waitFor(()=>expect(rowNames()).toEqual(["a","b","vfy-cc"]));
 expect(screen.getByRole("button",{name:/^vfy-cc · /})).toHaveTextContent(/demo.*Test/);
 expect(screen.queryByRole("button",{name:/^fbid1-9 · /})).toBeNull();
 expect(screen.getByRole("button",{name:"Test sessions (1)"})).toHaveAttribute("aria-pressed","true");
});
it("Save as project opens the shared editor prefilled from the suggestion, and Manage projects loads the session's project (D6)",async()=>{
 vi.mocked(api.getFleet).mockResolvedValue(twoProjects());
 const spy=vi.spyOn(api,"listDirectory").mockResolvedValue({path:"/loose",parent:"/",in_git:true,repo_toplevel:"/loose",project:null,entries:[],truncated:false,skipped:0,shortcuts:[]});
 mount();
 fireEvent.click(await screen.findByRole("button",{name:/^c · /}));
 fireEvent.click(await screen.findByRole("button",{name:"Save as project"}));
 const dialog=await screen.findByRole("dialog",{name:"Manage projects"});
 expect(within(dialog).getByRole("heading",{name:"Add project"})).toBeInTheDocument();
 expect(within(dialog).getByLabelText("Project name")).toHaveValue("loose");
 expect(dialog.querySelector(".fi-folder-path")).toHaveTextContent("/loose");
 expect(within(dialog).getByRole("group",{name:"Folder browser"})).toBeInTheDocument();          // D2: the server folder browser
 expect(within(dialog).queryByRole("heading",{name:"Session assignments"})).toBeNull();
 fireEvent.click(within(dialog).getByRole("button",{name:"Close Manage projects"}));
 await waitFor(()=>expect(screen.queryByRole("dialog",{name:"Manage projects"})).toBeNull());
 fireEvent.click(screen.getByRole("button",{name:/^b · /}));
 await waitFor(()=>expect(screen.queryByRole("button",{name:"Save as project"})).toBeNull());  // b has a project
 fireEvent.click(screen.getByRole("button",{name:"Manage projects"}));
 const manager=await screen.findByRole("dialog",{name:"Manage projects"});
 expect(within(manager).getByRole("button",{name:/^other/})).toHaveAttribute("aria-pressed","true");
 expect(within(manager).getByLabelText("Project name")).toHaveValue("other");
 fireEvent.click(within(manager).getByRole("button",{name:"Close Manage projects"}));
 await waitFor(()=>expect(screen.getByRole("button",{name:"Manage projects"})).toHaveFocus());
 spy.mockRestore();
});
it("a fleet poll alone moves a worker seat (cc-worker-live-activity): the detail is never refetched with it",async()=>{
 const block=(state:"idle"|"working")=>({observed_at:new Date().toISOString(),server_now:new Date().toISOString(),inventory_ok:true,
   seats:[{pane:1,label:"claude-opus",state,kind:state==="working"?"turn" as const:"none" as const}]});
 const withWorkers=(state:"idle"|"working")=>{const f=fleet();f.sessions=f.sessions.map(s=>({...s,workers:block(state)}));return f;};
 vi.mocked(api.getFleet).mockResolvedValue(withWorkers("idle"));
 mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));
 fireEvent.click(await screen.findByRole("button",{name:/^Worker activity/}));
 const row=await screen.findByRole("region",{name:"Workers"});
 await within(row).findByText("Idle");
 vi.mocked(api.getFleet).mockResolvedValue(withWorkers("working"));
 await within(row).findByText("Working",{},{timeout:3000});
 expect(vi.mocked(api.getSession).mock.results.every(r=>(r.value as Promise<SessionDetailView>)!==undefined)).toBe(true);
 for (const call of await Promise.all(vi.mocked(api.getSession).mock.results.map(r=>r.value as Promise<SessionDetailView>))) expect(call.workers).toBeUndefined();
});

// ── cc-start-session-picker: the dialog lists the chosen project's not-running sessions ────────
it("opening New session fetches the chosen project's not-running sessions, and only then",async()=>{
 vi.mocked(api.getDormantSessions).mockResolvedValue(dormantList([drow("old-1")]));
 mount();await screen.findByRole("button",{name:/^a · /});
 await new Promise(r=>setTimeout(r,50));
 expect(api.getDormantSessions).not.toHaveBeenCalled();                              // closed: no fetch
 await openSpawn();
 expect(await screen.findByRole("button",{name:"Resume old-1"})).toBeEnabled();
 expect(api.getDormantSessions).toHaveBeenCalledWith(PID);
});
it("never fetches the list for an unlaunchable project",async()=>{
 const f=fleet();f.projects.items=[{...f.projects.items[0]!,launchable:false,launch_blocker:"directory missing"}];vi.mocked(api.getFleet).mockResolvedValue(f);
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 expect(await screen.findByText("demo can't start sessions: its folder is missing.")).toBeInTheDocument();
 await new Promise(r=>setTimeout(r,50));
 expect(api.getDormantSessions).not.toHaveBeenCalled();
});
it("Resume refreshes the list, then posts the unchanged spawn body with the row's name and a fresh request id",async()=>{
 vi.mocked(api.getDormantSessions).mockResolvedValue(dormantList([drow("old-1")]));
 vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 vi.mocked(api.getOperation).mockResolvedValue(launched("spawned",{summary:"Resumed existing worktree /project/w for session old-1."},{launch_session:"old-1",worktree_resumed:true}));
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 fireEvent.click(await screen.findByRole("button",{name:"Resume old-1"}));
 await waitFor(()=>expect(api.postSpawn).toHaveBeenCalledTimes(1));
 const callsAtPost=vi.mocked(api.getDormantSessions).mock.calls.length;
 expect(callsAtPost).toBeGreaterThanOrEqual(2);                                      // refreshed before sending
 const body=vi.mocked(api.postSpawn).mock.calls[0]![0];
 expect(body).toEqual({request_id:expect.stringMatching(/^[0-9a-f-]{36}$/),revision:1,expected_server_instance:"instance",project_id:PID,name:"old-1"});
 await screen.findByText("Resumed existing worktree /project/w for session old-1.");
 expect(screen.queryByText(/could not be resumed/)).toBeNull();
 await waitFor(()=>expect(screen.getByRole("button",{name:"Start session"})).toBeEnabled());
 fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 await waitFor(()=>expect(api.postSpawn).toHaveBeenCalledTimes(2));
 expect(vi.mocked(api.postSpawn).mock.calls[1]![0].request_id).not.toBe(body.request_id);
 expect(vi.mocked(api.postSpawn).mock.calls[1]![0]).not.toHaveProperty("name");
});
it("a Resume whose row vanished on the refresh sends nothing and says the list was refreshed",async()=>{
 vi.mocked(api.getDormantSessions).mockResolvedValueOnce(dormantList([drow("old-1")])).mockResolvedValue(dormantList([]));
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 fireEvent.click(await screen.findByRole("button",{name:"Resume old-1"}));
 expect(await screen.findByText("old-1 can no longer be resumed. The list has been refreshed.")).toBeInTheDocument();
 expect(api.postSpawn).not.toHaveBeenCalled();
 expect(screen.getByText("Nothing to resume in demo. Start a new one below.",{selector:"p.spawn-status"})).toBeInTheDocument();
});
it("a failed refresh before Resume sends nothing and shows the list error",async()=>{
 vi.mocked(api.getDormantSessions).mockResolvedValueOnce(dormantList([drow("old-1")]))
   .mockRejectedValue(new api.ApiProblem(409,{code:"project_store_unavailable",detail:"The project list can't be read right now.",revision:null,current_object_key:null}));
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 fireEvent.click(await screen.findByRole("button",{name:"Resume old-1"}));
 expect(await screen.findByText("Couldn't load this project's sessions. The project list can't be read right now.")).toBeInTheDocument();
 expect(api.postSpawn).not.toHaveBeenCalled();
});
it("hides a dormant row whose name is live in the fleet, but never a not_resumable row",async()=>{
 vi.mocked(api.getDormantSessions).mockResolvedValue(dormantList([drow("a"),drow("b",{status:"not_resumable",reason:"name_in_use"}),drow("old-1")]));
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 await screen.findByRole("button",{name:"Resume old-1"});
 expect(screen.queryByRole("button",{name:"Resume a"})).toBeNull();
 expect(screen.getByText("A running session is already named b.")).toBeInTheDocument();
 expect(within(screen.getByRole("list",{name:"Sessions not running in demo"})).getAllByRole("listitem")).toHaveLength(2);
});
it("switching project while a list is in flight never renders the old project's rows",async()=>{
 const f=fleet();f.projects.items=[...f.projects.items,{id:"p-bbbbbbbbbbbb",name:"other",directory:"/other",origin:"user",members:[],launchable:true,launch_blocker:""}];
 vi.mocked(api.getFleet).mockResolvedValue(f);
 let releaseOld:(v:DormantSessions)=>void=()=>undefined;
 vi.mocked(api.getDormantSessions).mockImplementation(id=>id===PID
   ? new Promise<DormantSessions>(r=>{releaseOld=r;}) : Promise.resolve(dormantList([drow("other-1")],id)));
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 await waitFor(()=>expect(api.getDormantSessions).toHaveBeenCalledWith(PID));
 fireEvent.change(screen.getByLabelText("Spawn project"),{target:{value:"p-bbbbbbbbbbbb"}});
 await screen.findByRole("button",{name:"Resume other-1"});
 releaseOld(dormantList([drow("stale-1")],PID));
 await new Promise(r=>setTimeout(r,50));
 expect(screen.queryByRole("button",{name:"Resume stale-1"})).toBeNull();
 expect(screen.getByRole("button",{name:"Resume other-1"})).toBeInTheDocument();
});
it("a project repointed under the same id refetches its list",async()=>{
 vi.mocked(api.getDormantSessions).mockResolvedValue(dormantList([drow("before-1")]));
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 await screen.findByRole("button",{name:"Resume before-1"});
 const moved=fleet();moved.projects.items=[{...moved.projects.items[0]!,directory:"/moved"}];
 vi.mocked(api.getDormantSessions).mockResolvedValue(dormantList([drow("after-1")]));
 vi.mocked(api.getFleet).mockResolvedValue(moved);
 expect(await screen.findByRole("button",{name:"Resume after-1"},{timeout:3000})).toBeInTheDocument();
});
it("a fleet tmux_state change refetches the list, and an unavailable fleet pauses Resume and Start",async()=>{
 vi.mocked(api.getDormantSessions).mockResolvedValue(dormantList([drow("old-1")]));
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 await screen.findByRole("button",{name:"Resume old-1"});
 const before=vi.mocked(api.getDormantSessions).mock.calls.length;
 const down=fleet();down.tmux_state="unavailable";vi.mocked(api.getFleet).mockResolvedValue(down);
 await waitFor(()=>expect(vi.mocked(api.getDormantSessions).mock.calls.length).toBeGreaterThan(before),{timeout:3000});
 await waitFor(()=>expect(screen.getByRole("button",{name:"Resume old-1"})).toBeDisabled());
 expect(screen.getByRole("button",{name:"Start session"})).toBeDisabled();
 expect(screen.getByText("Can't tell which sessions are running right now, so resuming is paused.",{selector:"p.spawn-status"})).toBeInTheDocument();
 const during=vi.mocked(api.getDormantSessions).mock.calls.length;
 vi.mocked(api.getFleet).mockResolvedValue(fleet());
 await waitFor(()=>expect(vi.mocked(api.getDormantSessions).mock.calls.length).toBeGreaterThan(during),{timeout:3000});
 await waitFor(()=>expect(screen.getByRole("button",{name:"Resume old-1"})).toBeEnabled());
},15_000);
it("a spawn receipt refetches the list",async()=>{
 vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 vi.mocked(api.getOperation).mockResolvedValue(launched("spawned"));
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 await waitFor(()=>expect(api.getDormantSessions).toHaveBeenCalled());
 const before=vi.mocked(api.getDormantSessions).mock.calls.length;
 fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 await screen.findByText("Started a in a new worktree at /project.");
 await waitFor(()=>expect(vi.mocked(api.getDormantSessions).mock.calls.length).toBeGreaterThan(before));
});
it("a lost Resume response renders the error and Reconcile same request in the rewritten form, replays the exact body, and the outcome refetches the list",async()=>{
 vi.mocked(api.getDormantSessions).mockResolvedValue(dormantList([drow("old-1")]));
 vi.mocked(api.postSpawn).mockRejectedValueOnce(new TypeError("network")).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 vi.mocked(api.getOperation).mockResolvedValue(launched("spawned",{summary:"Resumed existing worktree /project/w for session old-1."},{launch_session:"old-1",worktree_resumed:true}));
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 fireEvent.click(await screen.findByRole("button",{name:"Resume old-1"}));
 const dialog=screen.getByRole("dialog",{name:"Start a new session"});
 expect(await within(dialog).findByRole("alert")).toHaveTextContent("Response lost; reconcile this exact request before another action.");
 const before=vi.mocked(api.getDormantSessions).mock.calls.length;
 fireEvent.click(within(dialog).getByRole("button",{name:"Reconcile same request"}));
 await waitFor(()=>expect(api.postSpawn).toHaveBeenCalledTimes(2));
 expect(vi.mocked(api.postSpawn).mock.calls[1]).toEqual(vi.mocked(api.postSpawn).mock.calls[0]);
 expect(vi.mocked(api.postSpawn).mock.calls[0]![0]).toMatchObject({project_id:PID,name:"old-1"});
 await within(dialog).findByText("Resumed existing worktree /project/w for session old-1.");
 await waitFor(()=>expect(vi.mocked(api.getDormantSessions).mock.calls.length).toBeGreaterThan(before));
});
// cc-start-name-error: the operator's own case. Nothing happened, no warning, no error.
it("a spaced name says the rule, sends nothing, and Use My-Project-Headless makes Start work",async()=>{
 vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 fireEvent.change(screen.getByLabelText("Spawn name"),{target:{value:"My Project - Headless"}});
 expect(screen.getByText(/^Name can use letters, digits, - and _ only/)).toBeInTheDocument();
 expect(screen.getByRole("button",{name:"Start session"})).toBeDisabled();
 fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 expect(api.postSpawn).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole("button",{name:"Use My-Project-Headless"}));
 expect(screen.getByLabelText("Spawn name")).toHaveValue("My-Project-Headless");
 expect(screen.getByRole("button",{name:"Start session"})).toBeEnabled();
 fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 await waitFor(()=>expect(api.postSpawn).toHaveBeenCalledWith(expect.objectContaining({name:"My-Project-Headless"})));
});
it("a server refusal of Start shows its sentence under Start, never a code or [object Object], and Start works again",async()=>{
 vi.mocked(api.postSpawn).mockRejectedValueOnce(new api.ApiProblem(422,{code:"invalid_request",detail:"Name can use letters, digits, - and _ only (no spaces or dots), up to 64 characters, and can't start with -.",revision:null,current_object_key:null}))
  .mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 fireEvent.change(screen.getByLabelText("Spawn name"),{target:{value:"ok-name"}});
 fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 const dialog=screen.getByRole("dialog",{name:"Start a new session"});
 const alert=await within(dialog).findByRole("alert");
 expect(alert).toHaveTextContent(/^Name can use letters/);
 expect(alert.textContent).not.toMatch(/undefined|\[object Object\]|invalid_request/);
 expect(within(dialog).getByRole("button",{name:"Start session"})).toBeEnabled();
 fireEvent.click(within(dialog).getByRole("button",{name:"Start session"}));
 await waitFor(()=>expect(api.postSpawn).toHaveBeenCalledTimes(2));
});
it("a 5xx on Start shows its sentence without the code",async()=>{
 vi.mocked(api.postSpawn).mockRejectedValueOnce(new api.ApiProblem(502,{code:"http_502",detail:"Bad Gateway",revision:null,current_object_key:null}));
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 const dialog=screen.getByRole("dialog",{name:"Start a new session"});
 expect(await within(dialog).findByRole("alert")).toHaveTextContent("Bad Gateway");
 expect(within(dialog).getByRole("alert").textContent).not.toContain("http_502");
});
it("a Resume that the launch had to start fresh says so above the backend sentence",async()=>{
 vi.mocked(api.getDormantSessions).mockResolvedValue(dormantList([drow("old-1")]));
 vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 vi.mocked(api.getOperation).mockResolvedValue(launched("spawned",{summary:"Started old-1 in a new worktree at /project/w."},{launch_session:"old-1",worktree_resumed:false}));
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 fireEvent.click(await screen.findByRole("button",{name:"Resume old-1"}));
 const notice=await screen.findByText("old-1 could not be resumed, so a new session was started under that name.");
 const sentence=screen.getByText("Started old-1 in a new worktree at /project/w.");
 expect(notice.compareDocumentPosition(sentence) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});
it("a typed start that created a new worktree shows no resume notice",async()=>{
 vi.mocked(api.postSpawn).mockResolvedValue({...receipt(),action:"spawn",session_key:null});
 vi.mocked(api.getOperation).mockResolvedValue(launched("spawned",{summary:"Started typed in a new worktree at /project/w."},{launch_session:"typed",worktree_resumed:false}));
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 fireEvent.change(screen.getByLabelText("Spawn name"),{target:{value:"typed"}});fireEvent.click(screen.getByRole("button",{name:"Start session"}));
 await screen.findByText("Started typed in a new worktree at /project/w.");
 expect(screen.queryByText(/could not be resumed/)).toBeNull();
});
it("Escape closes New session and returns focus to its button",async()=>{
 mount();await screen.findByRole("button",{name:/^a · /});await openSpawn();
 fireEvent.keyDown(screen.getByLabelText("Spawn name"),{key:"Escape"});
 await waitFor(()=>expect(screen.queryByRole("dialog",{name:"Start a new session"})).toBeNull());
 expect(screen.getByRole("button",{name:"New session"})).toHaveFocus();
});
