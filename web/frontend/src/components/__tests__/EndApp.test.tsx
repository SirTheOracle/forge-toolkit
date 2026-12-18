import {fireEvent,render,screen,waitFor} from "@testing-library/react";
import {QueryClient,QueryClientProvider} from "@tanstack/react-query";
import {beforeEach,expect,it,vi} from "vitest";
import App from "../../App";
import * as api from "../../api";
import {makeCard,makeDetail,makeFleet} from "../../test-fixtures";
vi.mock("../../api",async()=>{const actual=await vi.importActual<typeof api>("../../api");return {...actual,
 getFleet:vi.fn(),getSession:vi.fn(),getOperation:vi.fn(),postAction:vi.fn(),postSpawn:vi.fn(),
 getTranscript:vi.fn(),postEndPreview:vi.fn(),postFinishEnd:vi.fn()};});
const preview=(token:string,notice="")=>({preview_token:token,identity:{},facts:{pipeline_running:{state:"no",detail:""}},will_close:[],kept:["worktree"],notice});
const queued=(id:string)=>({operation_id:id,server_instance:"instance",request_id:id,session_key:"a",action:"end",state:"queued",duplicate:false,created_at:"t",finished_at:null,rc:null,summary:"Queued",stdout:"",stderr:"",truncated_output:false,uncertainty:"",components:{recorded:null,delivered:null,cleanup:null,lock_release_state:null,finalize:null,park_result:null,spawn_result:null,ack_outcome:null,ack_applied_count:null,offers_redispatch:false,end_result:null,end_components:[],end_id:null,end_key:null,refusal_code:null,end_preview:null}});
const fleet=()=>({...makeFleet([makeCard("a")]),server_instance:"instance",revision:1,ended:[],ended_truncated:0,ended_listing_incomplete:false});
// A real journal's 12 fixed component names (lib/forge_end.py) are always all present once a
// run has settled; the frontend treats a journal missing any of them as still running (V-2).
const fullComponents=(over:Record<string,{state:string;detail:string}>)=>
 ["identity","worktree","session_actions","tmux","processes","deliveries","broker","infra_lock",
  "pending_work","attention","session_files","verify"].map(name=>({name,...(over[name]??{state:"done",detail:""})}));
const mount=()=>render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}><App/></QueryClientProvider>);
beforeEach(()=>{vi.resetAllMocks();localStorage.clear();sessionStorage.clear();vi.mocked(api.getFleet).mockResolvedValue(fleet() as never);vi.mocked(api.getSession).mockResolvedValue(makeDetail("a"));vi.mocked(api.getTranscript).mockResolvedValue({messages:[],has_older:false,older_cursor:null,coverage:"complete",coverage_note:"",transcript_revision:"r"});});
it("first press is preview-only and confirm sends only the token",async()=>{
 vi.mocked(api.postEndPreview).mockResolvedValue(preview("a".repeat(32)) as never);vi.mocked(api.postAction).mockResolvedValue(queued("11111111-1111-4111-a111-111111111111") as never);
 vi.mocked(api.getOperation).mockResolvedValue({...queued("11111111-1111-4111-a111-111111111111"),state:"exited",rc:0,components:{...queued("x").components,end_result:"ended"}} as never);
 mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));fireEvent.click(await screen.findByRole("button",{name:"Session actions"}));fireEvent.click(screen.getByRole("button",{name:"End session"}));
 await screen.findByRole("button",{name:"End session a"});expect(api.postEndPreview).toHaveBeenCalledWith("a");expect(api.postAction).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole("button",{name:"End session a"}));await waitFor(()=>expect(api.postAction).toHaveBeenCalledTimes(1));
 const body=vi.mocked(api.postAction).mock.calls[0]![2];expect(body.preview_token).toBe("a".repeat(32));expect(body).not.toHaveProperty("name");expect(body).not.toHaveProperty("root");expect(body).not.toHaveProperty("session_id");
});
it("stale receipt reopens in place and requires a second press",async()=>{
 vi.mocked(api.postEndPreview).mockResolvedValue(preview("a".repeat(32)) as never);vi.mocked(api.postAction).mockResolvedValue(queued("11111111-1111-4111-a111-111111111111") as never);
 vi.mocked(api.getOperation).mockResolvedValue({...queued("11111111-1111-4111-a111-111111111111"),state:"refused",components:{...queued("x").components,refusal_code:"preview_stale",end_preview:preview("b".repeat(32),"changed")}} as never);
 mount();fireEvent.click(await screen.findByRole("button",{name:/^a · /}));fireEvent.click(await screen.findByRole("button",{name:"Session actions"}));fireEvent.click(screen.getByRole("button",{name:"End session"}));fireEvent.click(await screen.findByRole("button",{name:"End session a"}));
 await screen.findByText(/facts changed/i);expect(api.postAction).toHaveBeenCalledTimes(1);fireEvent.click(screen.getByRole("button",{name:"End session a"}));
 await waitFor(()=>expect(api.postAction).toHaveBeenCalledTimes(2));expect(vi.mocked(api.postAction).mock.calls[1]![2].preview_token).toBe("b".repeat(32));
});
it("selects the next live session when a reconciled End confirms tmux closed", async () => {
 const running = { ...fleet(), sessions: [makeCard("a"), makeCard("b")] };
 vi.mocked(api.getFleet).mockResolvedValue(running);
 vi.mocked(api.getSession).mockImplementation(async key => makeDetail(key, { revision: 1 }));
 vi.mocked(api.postEndPreview).mockResolvedValue(preview("a".repeat(32)) as never);
 vi.mocked(api.postAction).mockRejectedValueOnce(new TypeError("lost response"));
 vi.mocked(api.postAction).mockImplementation(async (_owner, _action, body) => ({
   ...queued(body.request_id),
   state: "exited",
   rc: 0,
   duplicate: true,
   components: {
     ...queued(body.request_id).components,
     end_result: "ended",
     end_components: fullComponents({ tmux: { state: "done", detail: "closed" } }),
   },
 }) as never);

 mount();
 fireEvent.click(await screen.findByRole("button", { name: /^a · / }));
 fireEvent.click(await screen.findByRole("button", { name: "Session actions" }));
 fireEvent.click(screen.getByRole("button", { name: "End session" }));
 fireEvent.click(await screen.findByRole("button", { name: "End session a" }));
 await screen.findByRole("button", { name: "Reconcile same request" });

 vi.mocked(api.getSession).mockImplementation(async key => {
   if (key === "a") throw new api.ApiProblem(404, { code: "not_found", detail: "gone", revision: null, current_object_key: null });
   return makeDetail(key, { revision: 2 });
 });
 vi.mocked(api.getFleet).mockResolvedValue({ ...running, revision: 2, sessions: [makeCard("b")] });
 await waitFor(() => expect(screen.queryByRole("button", { name: /^a · / })).not.toBeInTheDocument(), { timeout: 3000 });
 expect(localStorage.getItem("forge-web.selection")).toBe("a");

 fireEvent.click(screen.getByRole("button", { name: "Reconcile same request" }));
 await screen.findByRole("heading", { name: "b" });
 expect(localStorage.getItem("forge-web.selection")).toBe("b");
 expect(api.postAction).toHaveBeenCalledTimes(2);
 expect(vi.mocked(api.postAction).mock.calls[1]).toEqual(vi.mocked(api.postAction).mock.calls[0]);
});
it("durable notice survives selection loss and Finish uses the persisted intent endpoint",async()=>{
 const f=fleet();f.sessions=[];f.ended=[{end_id:"e1",end_key:"o-11111111",name:"gone",root:"/r",finished_at:null,result:"partial",
  components:fullComponents({tmux:{state:"done",detail:"closed"},broker:{state:"failed",detail:"stuck"}}),closed:[],next_start:null,tracking:null}] as never;
 vi.mocked(api.getFleet).mockResolvedValue(f as never);vi.mocked(api.postFinishEnd).mockResolvedValue({...queued("22222222-2222-4222-a222-222222222222"),action:"finish",session_key:"ended:e1"} as never);
 mount();expect(await screen.findByRole("heading",{name:"Session gone ended — cleanup incomplete"})).toBeVisible();fireEvent.click(screen.getByRole("button",{name:"Finish cleanup"}));
 await waitFor(()=>expect(api.postFinishEnd).toHaveBeenCalledTimes(1));expect(vi.mocked(api.postFinishEnd).mock.calls[0]![0]).toBe("o-11111111");
});
