import {fireEvent,render,screen} from "@testing-library/react";
import {QueryClient,QueryClientProvider} from "@tanstack/react-query";
import {expect,it,vi,beforeEach} from "vitest";
import EndNotices from "../EndNotices";
import EndSession from "../EndSession";
import SessionDetail from "../SessionDetail";
import Inbox from "../Inbox";
import {buildInbox} from "../../inbox";
import {makeCard,makeDetail,makeFleet} from "../../test-fixtures";
import {Receipt} from "../ActionCards";
// A journal is finished (dismissible) for `ended` and `not_ended` only (the B3 rule).
const row=(result:"ended"|"partial"|"unknown"|"not_ended",tmux:string,broker:string)=>({end_id:"e1",end_key:"o-11111111",name:"x",root:"/r",
 finished_at:result==="ended"||result==="not_ended"?"2026-12-01T00:00:00Z":null,result,
 components:[{name:"tmux",state:tmux,detail:"t"},{name:"broker",state:broker,detail:"b"}],closed:[],next_start:null});
beforeEach(()=>localStorage.clear());
it("unknown never asserts success and offers Check again",()=>{
 render(<EndNotices notices={[row("unknown","unknown","pending") as never]} truncated={0} incomplete={false} onFinish={()=>undefined}/>);
 expect(screen.getByRole("heading")).toHaveTextContent("Whether session x ended is unknown");
 expect(screen.getByRole("button",{name:"Check again"})).toBeEnabled();
});
it("clean notice dismisses durably",()=>{
 const {unmount}=render(<EndNotices notices={[row("ended","done","done") as never]} truncated={0} incomplete={false} onFinish={()=>undefined}/>);
 fireEvent.click(screen.getByRole("button",{name:"Dismiss"})); unmount();
 render(<EndNotices notices={[row("ended","done","done") as never]} truncated={0} incomplete={false} onFinish={()=>undefined}/>);
 expect(screen.queryByRole("heading")).toBeNull();
});
it("a journal with no tmux component never reads as ended",()=>{
 const notice={...row("unknown","done","done"),components:[{name:"broker",state:"done",detail:"b"}]};
 render(<EndNotices notices={[notice as never]} truncated={0} incomplete={false} onFinish={()=>undefined}/>);
 expect(screen.getByRole("heading")).toHaveTextContent("Whether session x ended is unknown");
 expect(screen.getByRole("button",{name:"Check again"})).toBeEnabled();
});
it("pending earlier actions disable Finish cleanup",()=>{
 const finish=vi.fn(); const pending={...row("partial","done","pending"),components:[
  {name:"tmux",state:"done",detail:"closed"},{name:"session_actions",state:"pending",detail:"stop:o-1"}]};
 render(<EndNotices notices={[pending as never]} truncated={0} incomplete={false} onFinish={finish}/>);
 expect(screen.getByText("Waiting for 1 earlier action to finish")).toBeVisible();
 fireEvent.click(screen.getByRole("button",{name:"Finish cleanup"}));
 expect(screen.getByRole("button",{name:"Finish cleanup"})).toBeDisabled(); expect(finish).not.toHaveBeenCalled();
});
it("partial End receipt is warning, not done",()=>{
 render(<Receipt receipt={{operation_id:"o",server_instance:"s",request_id:"11111111-1111-4111-a111-111111111111",session_key:"s-11111111",action:"end",state:"exited",duplicate:false,created_at:"t",finished_at:"t",rc:0,summary:"partial",stdout:"",stderr:"",truncated_output:false,uncertainty:"",
 components:{recorded:null,delivered:null,cleanup:null,lock_release_state:null,finalize:null,park_result:null,spawn_result:null,ack_outcome:null,ack_applied_count:null,offers_redispatch:false,end_result:"partial",end_components:[]}} as never}/>);
 expect(screen.getByText("End session: check the result")).toBeInTheDocument();
});
it("confirmation uses only the displayed token, focuses Keep, and Escape cancels",()=>{
 const confirm=vi.fn(),cancel=vi.fn(); const preview={preview_token:"a".repeat(32),identity:{},facts:{
  pipeline_running:{state:"unknown",detail:"unreadable"},worker_mid_stage:{state:"unknown",detail:"unreadable"},
  open_questions:{state:"unknown",detail:"unreadable"},infra_lock_held:{state:"unknown",detail:"unreadable"},
  uncommitted_changes:{state:"unknown",detail:"unreadable"},dev_tracked:{state:"unknown",detail:"unreadable"},
  parked_or_blocked:{state:"unknown",detail:"unreadable"}},will_close:[],kept:["worktree"],notice:""};
 render(<EndSession name="x" root="/r" preview={preview as never} loading={false} message="" disabled={false} onConfirm={confirm} onCancel={cancel}/>);
 expect(screen.getByRole("button",{name:"Keep session"})).toHaveFocus();
 expect(screen.getAllByText(/^Could not check/)).toHaveLength(7);
 // All-unknown is confirmable: the operator is told they are confirming with the facts unknown.
 expect(screen.getByRole("note")).toHaveTextContent("None of these facts could be checked");
 expect(screen.getByRole("button",{name:"End session x"})).toBeEnabled();
 fireEvent.click(screen.getByRole("button",{name:"End session x"})); expect(confirm).toHaveBeenCalledWith("a".repeat(32));
 fireEvent.keyDown(screen.getByRole("group"),{key:"Escape"}); expect(cancel).toHaveBeenCalledTimes(1);
});
it("a refreshed token requires a second explicit press",()=>{
 const confirm=vi.fn(); const base={identity:{},facts:{},will_close:[],kept:[],notice:""};
 const ui=render(<EndSession name="x" root="/r" preview={{...base,preview_token:"a".repeat(32)} as never} loading={false} message="" disabled={false} onConfirm={confirm} onCancel={()=>undefined}/>);
 fireEvent.click(screen.getByRole("button",{name:"End session x"}));
 ui.rerender(<EndSession name="x" root="/r" preview={{...base,preview_token:"b".repeat(32)} as never} loading={false} message="Facts changed" disabled={false} onConfirm={confirm} onCancel={()=>undefined}/>);
 expect(confirm).toHaveBeenCalledTimes(1); expect(screen.getByText("Facts changed")).toBeVisible();
 fireEvent.click(screen.getByRole("button",{name:"End session x"})); expect(confirm).toHaveBeenLastCalledWith("b".repeat(32));
});
it("a non-empty Will be closed list names the open question and the in-flight work, not a bare word",()=>{
 const base={identity:{},facts:{},kept:[],notice:""};
 const willClose=[
  {ask_id:"ask-20991231T000000Z-aaaaaa",session:"x",slug:"release-hotfix",stage:"coding",worker:"claude-sonnet",question_snippet:"should we vendor the patch?"},
  {kind:"running",slug:"release-hotfix",stage:"coding",worker:"claude-sonnet",parked_reason:null,uncommitted:false},
  {kind:"parked",slug:"other-slug",stage:"qa",worker:"codex-a",parked_reason:"waiting",uncommitted:true},
 ];
 render(<EndSession name="x" root="/r" preview={{...base,preview_token:"a".repeat(32),will_close:willClose} as never} loading={false} message="" disabled={false} onConfirm={()=>undefined} onCancel={()=>undefined}/>);
 const items=screen.getAllByRole("listitem").map(li=>li.textContent);
 expect(items).toContain("Open question on release-hotfix/coding from claude-sonnet: should we vendor the patch?");
 expect(items).toContain("Running — release-hotfix/coding — worker claude-sonnet");
 expect(items).toContain("Parked — other-slug/qa — worker codex-a");
 expect(items).not.toContain("runtime item"); expect(items).not.toContain("running"); expect(items).not.toContain("parked");
});
it.each([
 ["partial","done","failed","Session x ended — cleanup incomplete","Finish cleanup"],
 ["not_ended","failed","done","Session x was not ended","Dismiss"],
] as const)("renders %s headline and action",(result,tmux,broker,headline,action)=>{
 render(<EndNotices notices={[row(result,tmux,broker) as never]} truncated={0} incomplete={false} onFinish={()=>undefined}/>);
 expect(screen.getByRole("heading")).toHaveTextContent(headline); expect(screen.getByRole("button",{name:action})).toBeEnabled();
});
it("lists closed parked work, next start, and bounded-list uncertainty separately",()=>{
 const notice={...row("partial","done","failed"),closed:[{label:"qa/coding",reason:"waiting",uncommitted:true}],
  next_start:{state:"unknown",detail:"host record not checked"}};
 render(<EndNotices notices={[notice as never]} truncated={4} incomplete onFinish={()=>undefined}/>);
 fireEvent.click(screen.getByText("Closed work"));
 expect(screen.getByText(/qa\/coding.*waiting.*uncommitted/)).toBeVisible();
 const block=screen.getByRole("group",{name:"Next start at this root (not part of this end)"});
 expect(block).toHaveTextContent("Could not check whether the next start is ready: host record not checked");
 expect(screen.getByRole("heading",{level:3})).toHaveTextContent("Session x ended — cleanup incomplete");
 expect(screen.getByText("4 more unfinished ends not shown")).toBeVisible();
 expect(screen.getByText(/count above may be incomplete/)).toBeVisible();
});
it("keeps Pause and Stop callbacks byte-shaped while exposing End separately",()=>{
 const action=vi.fn(),open=vi.fn(); const detail=makeDetail("x");
 const first=render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}><SessionDetail detail={detail} mutationsEnabled draft="" draftTick={0} onDraftChange={()=>undefined}
  onAction={action} busy={false} receipt={null} problem={null} endOpen={false} onEndOpen={open} endPanel={null}/></QueryClientProvider>);
 fireEvent.click(screen.getByRole("button",{name:"Pause pipeline"})); expect(action).toHaveBeenCalledWith("pause",{control:"pause"});
 fireEvent.click(screen.getByRole("button",{name:"End session"})); expect(open).toHaveBeenCalledTimes(1); first.unmount();
 const fleet=makeFleet([makeCard("x")]),stop=vi.fn();
 render(<Inbox fleet={fleet} rows={buildInbox(fleet,{})} selected="x" onSelect={()=>undefined} filter="all" onFilter={()=>undefined} onStop={stop}/>);
 fireEvent.click(screen.getByRole("button",{name:/Request stop/})); expect(stop).toHaveBeenCalledWith("x");
 expect(screen.getByRole("button",{name:/Request stop/})).toHaveTextContent("Stop pipeline");
});
it("a regular root shows no next-start block",()=>{
 render(<EndNotices notices={[{...row("ended","done","done"),next_start:{state:"not_applicable",detail:"regular root"}} as never]} truncated={0} incomplete={false} onFinish={()=>undefined}/>);
 expect(screen.queryByText(/Next start at this root/)).toBeNull();
});
