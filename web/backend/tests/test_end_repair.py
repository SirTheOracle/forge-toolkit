from __future__ import annotations
import asyncio,json,time
import pytest
from fastapi.testclient import TestClient
from forge_web import actions,readers
from forge_web.app import create_app
from forge_web.actions import ActionRefused,ActionRunner,Plan
from forge_web.end_previews import EndPreviews
from forge_web.handles import ReceiptStore
from forge_web.models import SessionIdentity
from forge_web.sampler import BoardSampler

def journal(base,name,started,finished=None):
 p=base/name; p.mkdir(); (p/'END.json').write_text(json.dumps({'schema':'forge-end/1','end_id':name,
  'identity':{'name':'x','session_id':'$1','created':'1','root':'/tmp/r'},'started_at':started,'finished_at':finished,'components':{}}))
def test_journals_unfinished_first_newest_and_24h(tmp_path,monkeypatch):
 journal(tmp_path,'u1','2026-01-01T00:00:00Z'); journal(tmp_path,'u2','2026-01-02T00:00:00Z')
 journal(tmp_path,'old','2020-01-01T00:00:00Z','2020-01-01T00:01:00Z')
 rows,hidden,incomplete=readers.end_journals(str(tmp_path))
 assert [r['end_id'] for r in rows]==['u2','u1']; assert hidden==0 and incomplete is False

@pytest.mark.asyncio
async def test_preview_timeout_kills_and_reaps(checkout,monkeypatch):
 class Proc:
  returncode=None
  killed=False
  async def communicate(self): self.returncode=-9 if self.killed else 0; return b'',b''
  def kill(self): self.killed=True
 proc=Proc()
 async def create(*args,**kwargs): return proc
 async def timeout(awaitable,seconds): awaitable.close(); raise asyncio.TimeoutError
 async def live(name): return None
 monkeypatch.setattr(actions.asyncio,'create_subprocess_exec',create)
 monkeypatch.setattr(actions.asyncio,'wait_for',timeout)
 runner=ActionRunner(checkout.cfg(),receipts=ReceiptStore(),sampler=BoardSampler(),
  live_identity=live,mutations_enabled=lambda:(True,''))
 rc,out,err,completed=await runner.run_preview(['/bin/true'],str(checkout.root))
 # A timed-out preview is killed and reaped, and reported as not completed (every fact unknown).
 assert completed is False and proc.killed is True and proc.returncode==-9 and out==''
 facts,_,_=EndPreviews.parse_child(rc,out,err,completed)
 assert {row['state'] for row in facts.values()}=={'unknown'}

def test_problem_preview_round_trip():
 from forge_web.models import Problem
 value=Problem(code='preview_stale',detail='changed',revision=None,current_object_key=None,
  end_preview={'preview_token':'0'*32,'identity':{},'facts':{},'will_close':[],'kept':[],'notice':''})
 assert value.end_preview and value.end_preview.preview_token=='0'*32

def identity():
 return SessionIdentity(key='s-11111111',name='x',root='/tmp/r',session_id='$1',created='1',
  label='x',label_source='root_basename')

def test_preview_token_is_single_use_and_refreshes_on_changed_facts():
 table=EndPreviews('server')
 first=table.issue(identity().key,identity(),{'pipeline_running':{'state':'no','detail':''}},[],[])
 record=table.take(first.preview_token)
 with pytest.raises(ActionRefused) as used: table.take(first.preview_token)
 assert used.value.code=='preview_missing'
 changed=table.compare_child(record,identity().key,identity(),0,
  json.dumps({'facts':{'pipeline_running':{'state':'yes','detail':'running'}},'will_close':[],'kept':[]}),'',True)
 assert changed is not None and changed.preview_token!=first.preview_token

@pytest.mark.asyncio
async def test_queued_session_action_rechecks_end_fence(checkout):
 async def live(name): return None
 runner=ActionRunner(checkout.cfg(),receipts=ReceiptStore(),sampler=BoardSampler(),
  live_identity=live,mutations_enabled=lambda:(True,''))
 runner._ending.add('s-11111111')
 plan=Plan(action='stop',argv=[],cwd=str(checkout.root),lock_key='s-11111111',lock_kind='session')
 with pytest.raises(ActionRefused) as refused: await runner._revalidate(plan)
 assert refused.value.code=='session_ending'

def wait_session(client):
 for _ in range(80):
  fleet=client.get('/api/fleet').json()
  if fleet.get('sessions'): return fleet
  time.sleep(.05)
 raise AssertionError('session not published')

def wait_receipt(client,receipt):
 for _ in range(100):
  row=client.get('/api/operations/'+receipt['operation_id']).json()
  if row['state'] not in ('queued','running'): return row
  time.sleep(.02)
 raise AssertionError('operation did not settle')

def test_http_preview_token_refusal_consumption_stale_and_success(checkout,tmp_path):
 root=tmp_path/'http-root'; (root/'.dev/proposals').mkdir(parents=True); (root/'.dev/attention/payloads').mkdir(parents=True)
 preview=tmp_path/'preview.json'; report=tmp_path/'report.json'; calls=tmp_path/'end.calls'
 def write_preview(state): preview.write_text(json.dumps({'schema':'forge-end-preview/1','facts':{
  'pipeline_running':{'state':state,'detail':'fixture'},'worker_mid_stage':{'state':'no','detail':''},
  'open_questions':{'state':'no','detail':''},'infra_lock_held':{'state':'no','detail':''},
  'uncommitted_changes':{'state':'no','detail':''},'dev_tracked':{'state':'no','detail':''},
  'parked_or_blocked':{'state':'no','detail':''}},'will_close':[],'kept':['worktree']}))
 write_preview('no'); report.write_text(json.dumps({'schema':'forge-end/1','end_id':'e-http','identity':{
  'name':'forge-x','session_id':'$4','created':'1700000000','root':str(root)},'started_at':'2026-01-01T00:00:00Z',
  'finished_at':'2026-01-01T00:00:01Z','components':{'tmux':{'state':'done','detail':'closed'}},'closed':[]}))
 forge=checkout.root/'bin/forge'; forge.write_text(f'''#!/bin/bash
printf '%s\\n' "$*" >> {calls!s}
if [ "$1" = web-contract-version ]; then echo forge-web-contract/1
elif [ "$1" = end ]; then case " $* " in *' --dry-run '*) cat {preview!s};; *) cat {report!s};; esac
fi
'''); forge.chmod(0o755)
 checkout.set_sessions([('forge-x',str(root),'$4','1700000000')])
 with TestClient(create_app(checkout.cfg())) as client:
  fleet=wait_session(client); key=fleet['sessions'][0]['identity']['key']; revision=fleet['revision']; instance=fleet['server_instance']
  assert client.post(f'/api/sessions/{key}/actions/end',json={'request_id':'11111111-1111-4111-a111-111111111111','revision':revision,'expected_server_instance':instance}).status_code==422
  random=client.post(f'/api/sessions/{key}/actions/end',json={'request_id':'22222222-2222-4222-a222-222222222222','revision':revision,'expected_server_instance':instance,'preview_token':'0'*32}).json()
  assert wait_receipt(client,random)['components']['refusal_code']=='preview_missing'
  token=client.post(f'/api/sessions/{key}/end-preview').json()['preview_token']; write_preview('yes')
  stale=client.post(f'/api/sessions/{key}/actions/end',json={'request_id':'33333333-3333-4333-a333-333333333333','revision':revision,'expected_server_instance':instance,'preview_token':token}).json()
  stale=wait_receipt(client,stale); assert stale['components']['refusal_code']=='preview_stale'
  fresh=stale['components']['end_preview']['preview_token']
  accepted=client.post(f'/api/sessions/{key}/actions/end',json={'request_id':'44444444-4444-4444-a444-444444444444','revision':revision,'expected_server_instance':instance,'preview_token':fresh}).json()
  assert wait_receipt(client,accepted)['components']['end_result']=='ended'
  reused=client.post(f'/api/sessions/{key}/actions/end',json={'request_id':'55555555-5555-4555-a555-555555555555','revision':revision,'expected_server_instance':instance,'preview_token':fresh}).json()
  assert wait_receipt(client,reused)['components']['refusal_code']=='preview_missing'
 lines=calls.read_text().splitlines(); assert sum('end ' in line and '--dry-run' not in line for line in lines)==1
 # Round 4, N7: End journals the launching backend (this process) for its pid-less actions.
 import os; assert [l for l in lines if l.startswith('end ') and '--dry-run' not in l][0].endswith(f'--backend-pid {os.getpid()}')

def test_end_command_table_has_no_destructive_argv_and_preserves_existing_controls(checkout):
 table=actions.CommandTable(checkout.cfg()); i=identity()
 end=table.end(i.name,i.root,i.session_id,i.created); finish=table.finish_end('e1',i.root)
 forbidden={'worktree','branch','stash','clean','reset'}
 assert not forbidden.intersection(end+finish)
 assert table.control(i.name,i.root,i.session_id,i.created,'stop')[-1]=='forge-stop'
 assert table.control(i.name,i.root,i.session_id,i.created,'pause')[-1]=='forge-pause'
 assert table.clear(i.session_id)[0].endswith('tmux')
 assert table.spawn(i.root,None)[1:]==['spawn','--root',i.root]

def test_token_expiry_wrong_identity_restart_and_unverifiable_are_consuming():
 now=[0.0]; first=EndPreviews('one',clock=lambda:now[0]); preview=first.issue(identity().key,identity(),{},[],[])
 now[0]=121
 with pytest.raises(ActionRefused) as expired:first.take(preview.preview_token)
 assert expired.value.code=='preview_expired'
 with pytest.raises(ActionRefused) as gone:first.take(preview.preview_token)
 assert gone.value.code=='preview_missing'
 second=EndPreviews('two'); p=second.issue(identity().key,identity(),{},[],[]); record=second.take(p.preview_token)
 other=identity().model_copy(update={'session_id':'$2'})
 with pytest.raises(ActionRefused) as mismatch:second.validate(record,identity().key,other)
 assert mismatch.value.code=='confirmation_mismatch'
 with pytest.raises(ActionRefused) as used:second.take(p.preview_token)
 assert used.value.code=='preview_missing'

@pytest.mark.asyncio
async def test_root_lock_serializes_and_end_wait_is_bounded(checkout,monkeypatch):
 async def live(_name): return None
 runner=ActionRunner(checkout.cfg(),receipts=ReceiptStore(),sampler=BoardSampler(),live_identity=live,mutations_enabled=lambda:(True,''))
 runner.end_lock_wait_s=0.2
 started=[]; release=asyncio.Event()
 async def execute(argv,cwd):
  started.append(argv[0])
  if argv[0].startswith('first'): await release.wait()
  return 0,json.dumps({'end_id':'e','components':{'tmux':{'state':'done','detail':''}}}),'',True
 monkeypatch.setattr(runner,'execute',execute)
 from forge_web.models import OperationReceipt,OperationState
 def receipt(n,action): return OperationReceipt(operation_id=n,server_instance='s',request_id='11111111-1111-4111-a111-111111111111',session_key=None,action=action,state=OperationState.QUEUED,created_at='t',summary='q')
 def plan(n,action): return Plan(action=action,argv=[n],cwd=str(checkout.root),lock_key='project:repo',lock_kind='root',
   finish_identity={'key':'s-1','name':'x','root':'/r','session_id':'$1','created':'1'} if action=='finish' else None)
 # A Finish holding the project lock makes a later New session launch wait, then run.
 a=asyncio.create_task(runner._run(plan('first-finish','finish'),receipt('first-finish','finish')))
 while not started: await asyncio.sleep(0)
 b=asyncio.create_task(runner._run(plan('second-spawn','spawn'),receipt('second-spawn','spawn'))); await asyncio.sleep(0.05)
 assert started==['first-finish']; release.set(); await asyncio.gather(a,b); assert started==['first-finish','second-spawn']
 # A hung launch holding the lock does not make Finish/End wait without bound: refused, nothing launched.
 started.clear(); release.clear()
 a=asyncio.create_task(runner._run(plan('first-spawn','spawn'),receipt('first-spawn','spawn')))
 while not started: await asyncio.sleep(0)
 busy=receipt('second-finish','finish'); t0=time.monotonic()
 await runner._run(plan('second-finish','finish'),busy)
 assert time.monotonic()-t0<2 and started==['first-spawn']
 assert busy.state==OperationState.REFUSED and busy.components.refusal_code=='project_busy'
 # Round 3, N4: the holder is not established, so the copy names none (C6) and names the action.
 assert busy.summary.startswith('Finish cleanup refused before launch: another operation at this project held its lock for ')
 assert busy.summary.endswith(' s. Nothing was changed.') and 'New session' not in busy.summary
 assert busy.components.end_components[0].detail.endswith('; Finish cleanup did not start.')
 assert [(c.name,c.state) for c in busy.components.end_components]==[('project_lock','failed')]
 # Round 4, B1: the End variant of the same refusal names End, never a holder.
 busy_end=receipt('second-end','end'); await runner._run(plan('second-end','end'),busy_end)
 assert busy_end.summary.startswith('End refused before launch: another operation at this project held its lock for ') and busy_end.components.end_components[0].detail.endswith('; End did not start.') and started==['first-spawn']
 release.set(); await a

def test_reader_classifies_before_cap_and_reports_hidden_unfinished(tmp_path):
 for i in range(55): journal(tmp_path,f'u{i:02d}',f'2026-01-01T00:{i:02d}:00Z')
 for i in range(10): journal(tmp_path,f'f{i:02d}',f'2026-01-01T01:{i:02d}:00Z',f'2026-01-01T02:{i:02d}:00Z')
 rows,hidden,incomplete=readers.end_journals(str(tmp_path))
 assert len(rows)==50 and hidden==5 and incomplete is False
 assert all(row['finished_at'] is None for row in rows)
 assert [row['end_id'] for row in rows[:2]]==['u54','u53']

@pytest.mark.parametrize(('tmux','other','expected'),[
 ('done','failed','partial'),('done','unknown','partial'),('done','pending','partial'),
 ('unknown','done','unknown'),('failed','done','not_ended'),('done','done','ended')])
def test_end_worst_component_table(tmux,other,expected):
 report=json.dumps({'end_id':'e','components':{'tmux':{'state':tmux,'detail':'t'},'broker':{'state':other,'detail':'b'}}})
 assert actions.parse_end(report,'',actions_state='done',action_detail='settled').end_result==expected
 assert actions.parse_end('not-json','lost',actions_state='done',action_detail='settled').end_result=='unknown'

def test_failed_preview_has_every_named_unknown_fact():
 facts,closing,kept=EndPreviews.parse_child(4,'','unreadable',False)
 assert set(facts)=={'pipeline_running','worker_mid_stage','open_questions','infra_lock_held','uncommitted_changes','dev_tracked','parked_or_blocked'}
 assert {row['state'] for row in facts.values()}=={'unknown'} and closing==[] and 'worktree' in kept

@pytest.mark.asyncio
async def test_finish_refuses_while_an_earlier_session_child_is_live(checkout,monkeypatch):
 ident=identity()
 async def live(_name): return None
 runner=ActionRunner(checkout.cfg(),receipts=ReceiptStore(),sampler=BoardSampler(),live_identity=live,mutations_enabled=lambda:(True,''))
 from forge_web.models import OperationReceipt,OperationState
 running=OperationReceipt(operation_id='stop',server_instance='s',request_id='66666666-6666-4666-a666-666666666666',session_key=ident.key,action='stop',state=OperationState.RUNNING,created_at='t',summary='running')
 sleeper=asyncio.create_task(asyncio.sleep(3600)); runner._live['stop']=actions._Live(task=sleeper,receipt=running)
 receipt=OperationReceipt(operation_id='finish',server_instance='s',request_id='77777777-7777-4777-a777-777777777777',session_key=ident.key,action='finish',state=OperationState.QUEUED,created_at='t',summary='q')
 finish=Plan(action='finish',argv=['finish'],cwd=str(checkout.root),lock_key='project:r',lock_kind='root',finish_identity={'key':ident.key,'name':ident.name,'root':ident.root,'session_id':ident.session_id,'created':ident.created})
 await runner._run(finish,receipt); assert receipt.state==OperationState.REFUSED and receipt.components.refusal_code=='actions_still_running'
 sleeper.cancel(); await asyncio.gather(sleeper,return_exceptions=True); runner._live.clear()
