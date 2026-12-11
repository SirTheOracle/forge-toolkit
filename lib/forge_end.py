from __future__ import annotations

import argparse, datetime as dt, glob, hashlib, json, os, pathlib, re, shutil, signal, subprocess, sys, tempfile, time, uuid
from dataclasses import asdict, dataclass
from typing import Any

CLEAN={"done","nothing","not_owned","kept"}; RETRY={"failed","unknown","pending"}

@dataclass(frozen=True)
class Identity:
    name:str; session_id:str; created:str; root:str

@dataclass(frozen=True)
class Bins:
    forge:str; bridge:str; broker:str; watch:str; host:str; tmux:str
    @classmethod
    def load(cls)->"Bins":
        root=pathlib.Path(__file__).resolve().parents[1]
        def b(env:str,name:str)->str: return os.path.realpath(os.environ.get(env,str(root/"bin"/name)))
        return cls(b("FORGE_FORGE_BIN","forge"),b("FORGE_BRIDGE_BIN","forge-bridge"),b("FORGE_BROKER_BIN","forge-broker"),b("FORGE_WATCH_BIN","forge-watch"),b("FORGE_ORCHESTRATOR_HOST_BIN","forge-orchestrator-host"),os.path.realpath(os.environ.get("FORGE_TMUX_BIN",shutil.which("tmux") or "/usr/bin/tmux")))
    def env(self)->dict[str,str]:
        value=os.environ.copy(); value.update(FORGE_BIN=self.forge,FORGE_FORGE_BIN=self.forge,FORGE_CODEX_DOCTOR_BIN=self.forge,FORGE_BRIDGE_BIN=self.bridge,FORGE_BROKER_BIN=self.broker,FORGE_WATCH_BIN=self.watch,FORGE_ORCHESTRATOR_HOST_BIN=self.host,FORGE_TMUX_BIN=self.tmux); return value

def run(b:Bins,argv:list[str],cwd:str|None=None,timeout:float|None=None)->subprocess.CompletedProcess[str]:
    return subprocess.run(argv,cwd=cwd,env=b.env(),text=True,capture_output=True,timeout=timeout,check=False)
def utc()->str:return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def jload(proc:subprocess.CompletedProcess[str])->dict[str,Any]|None:
    try:value=json.loads(proc.stdout)
    except (ValueError,TypeError):return None
    return value if isinstance(value,dict) else None

def probe(b:Bins,i:Identity)->tuple[str,str]:
    p=run(b,[b.tmux,"-u","display-message","-p","-t",i.session_id,"#{session_name}\t#{session_id}\t#{session_created}\t#{session_path}"],timeout=5)
    if p.returncode==0:
        f=p.stdout.rstrip("\n").split("\t")
        if len(f)!=4:return "unknown","invalid tmux identity"
        if (f[0],f[1],f[2],os.path.realpath(f[3]))==(i.name,i.session_id,i.created,i.root):return "live","matched"
        return "mismatch","same incarnation, name or root changed" if (f[1],f[2])==(i.session_id,i.created) else "identity changed"
    text=(p.stdout+p.stderr).lower()
    return ("dead","absent") if any(x in text for x in ("no server running","can't find session","session not found")) else ("unknown",text.strip())

def liveness(b:Bins,i:Identity)->tuple[str,str]:
    """Is the recorded incarnation still running? (post-kill probe and Finish). The id naming a
    session with another creation time means ours is gone: ids restart when a server restarts.
    The same id and creation time under another name or root is still ours, renamed: live."""
    state,detail=probe(b,i)
    if state=="mismatch":return ("live",detail) if detail.startswith("same incarnation") else ("dead","the id now names another session")
    return state,detail
def ps()->tuple[dict[int,int],dict[int,str]]:
    p=subprocess.run(["/bin/ps","-axo","pid=,ppid=,lstart="],text=True,capture_output=True,check=False)
    if p.returncode:raise RuntimeError("process table unavailable")
    parents={}; stamps={}
    for line in p.stdout.splitlines():
        m=re.match(r"\s*(\d+)\s+(\d+)\s+(.+?)\s*$",line)
        if m:parents[int(m[1])]=int(m[2]); stamps[int(m[1])]=m[3]
    return parents,stamps
def self_process()->dict[str,Any]:
    """This process's own pid and `ps lstart` start stamp, for the journal's `process` field
    (V2-1): the one liveness signal a reader can re-check after a backend restart, without
    guessing from how many components have been written so far. Queried directly (never via
    `ps()`'s whole-table scan, which a caller may stub out to simulate an unreadable process
    table for an UNRELATED check): a missing stamp here just means `started` is None, never a
    crash, and None is never later read as "running" by anything that checks liveness."""
    pid=os.getpid()
    try:p=subprocess.run(["/bin/ps","-o","lstart=","-p",str(pid)],text=True,capture_output=True,timeout=5,check=False)
    except (OSError,subprocess.TimeoutExpired):return {"pid":pid,"started":None}
    return {"pid":pid,"started":p.stdout.strip() or None}
def descend(seeds:set[int],parents:dict[int,int])->set[int]:
    children={}
    for pid,parent in parents.items():children.setdefault(parent,set()).add(pid)
    found=set(seeds); queue=list(seeds)
    while queue:
        new=children.get(queue.pop(),set())-found; found|=new; queue.extend(new)
    return found
def ascend(pid:int,parents:dict[int,int])->set[int]:
    out=set()
    while pid>0 and pid not in out:out.add(pid); pid=parents.get(pid,0)
    return out
def raw_closure(b:Bins,i:Identity)->dict[int,str]:
    p=run(b,[b.tmux,"-u","list-panes","-s","-t",i.session_id,"-F","#{pane_pid}"],timeout=5)
    if p.returncode:raise RuntimeError("pane inventory unavailable")
    parents,stamps=ps(); roots={int(x) for x in p.stdout.split() if x.isdigit()}; return {pid:stamps[pid] for pid in descend(roots,parents) if pid in stamps}
def inside_target(b:Bins,i:Identity,raw:dict[int,str])->bool:
    parents,_=ps()
    if ascend(os.getpid(),parents)&set(raw):return True
    caller=os.environ.get("TMUX","")
    if not caller:return False
    # Session ids are per server: compare only when the caller's server ($TMUX socket) is the
    # target's server. A different server cannot hold the target session.
    sock=run(b,[b.tmux,"-u","display-message","-p","-t",i.session_id,"#{socket_path}"],timeout=5)
    if sock.returncode or os.path.realpath(caller.split(",",1)[0])!=os.path.realpath(sock.stdout.strip()):return False
    p=run(b,[b.tmux,"-u","display-message","-p","#{session_id}"],timeout=5)
    return p.returncode==0 and p.stdout.strip()==i.session_id
def alive(pid:int,stamp:str)->bool:
    try:return ps()[1].get(pid)==stamp
    except RuntimeError:return False
def broker_alive(pid:int,stamp:str)->bool:
    """The broker records `pid_started` with its own process_stamp(): `ps lstart`, or
    `hermetic-pid:<pid>` when FORGE_BROKER_TEST_ENABLE=1. Compare in the same terms."""
    if stamp.startswith("hermetic-pid:"):
        try:os.kill(pid,0)
        except OSError:return False
        return stamp==f"hermetic-pid:{pid}"
    return alive(pid,stamp)
def process_cleanup(report:dict[str,Any])->tuple[str,str]:
    snap={int(k):v for k,v in report["process_snapshot"].items()}; parents,stamps=ps(); protected=ascend(os.getpid(),parents)|descend({os.getpid()},parents)
    members={p:s for p,s in snap.items() if p not in protected and stamps.get(p)==s}; deadline=time.monotonic()+5
    while time.monotonic()<deadline and any(alive(p,s) for p,s in members.items()):time.sleep(.05)
    term={p:s for p,s in members.items() if alive(p,s)}
    for p,s in term.items():
        if alive(p,s):os.kill(p,signal.SIGTERM)
    deadline=time.monotonic()+5
    while time.monotonic()<deadline and any(alive(p,s) for p,s in term.items()):time.sleep(.05)
    kill={p:s for p,s in term.items() if alive(p,s)}
    for p,s in kill.items():
        if alive(p,s):os.kill(p,signal.SIGKILL)
    survivors=[p for p,s in kill.items() if alive(p,s)]
    return ("failed","survivors="+",".join(map(str,survivors))) if survivors else ("done",f"members={len(members)} term={len(term)} kill={len(kill)}")

def broker_record(b:Bins,i:Identity)->dict[str,Any]:
    p=run(b,[b.broker,"status","--root",i.root,"--json"],timeout=5); value=jload(p)
    if value is None:return {"ownership":"unknown","detail":(p.stderr or p.stdout).strip()}
    paths=jload(run(b,[b.broker,"paths","--root",i.root,"--json"],timeout=5)) or {}; value["pid_json"]=str(pathlib.Path(paths.get("protected",""))/"pid.json")
    value["ownership"]="nothing" if not value.get("live") else "ours" if value.get("session")==i.name and str(value.get("session_incarnation"))==i.created else "other"; return value
def broker_cleanup(report:dict[str,Any])->tuple[str,str]:
    r=report["broker_record"]; own=r.get("ownership")
    if own=="nothing":return "nothing","not live at step 0"
    if own=="other":return "not_owned","another incarnation"
    if own!="ours":return "unknown",r.get("detail","unknown ownership")
    try:pid=int(r["pid"]); stamp=str(r["pid_started"])
    except (KeyError,TypeError,ValueError):return "unknown","missing exact pid/start"
    if broker_alive(pid,stamp):
        os.kill(pid,signal.SIGTERM); deadline=time.monotonic()+10
        while time.monotonic()<deadline and broker_alive(pid,stamp):time.sleep(.05)
    try:current=json.loads(pathlib.Path(r["pid_json"]).read_text())
    except (OSError,ValueError,TypeError):return "failed","pid.json postcondition unreadable"
    okay=not broker_alive(pid,stamp) and ((int(current.get("pid",-1))==pid and current.get("state")=="stopped") or int(current.get("pid",-1))!=pid)
    return ("done","exact broker stopped") if okay else ("failed","pid/start or pid.json did not settle")

def strict_context(i:Identity)->tuple[str,str,dict[str,str]|None]:
    path=pathlib.Path(i.root)/".dev"/f"forge-context.{i.name}.yml"
    try:text=path.read_text()
    except FileNotFoundError:return "no","absent",None
    except OSError as e:return "unknown",str(e),None
    # The bridge writes the pipeline pointer as `active_pipeline:` (`slug:` kept for older files).
    slug=re.search(r"(?m)^(?:active_pipeline|slug):\s*['\"]?([^'\"\s]+)",text); stage=re.search(r"(?m)^next_stage:\s*['\"]?([^'\"\s]+)",text)
    return ("unknown","unparseable",None) if not slug else ("yes",slug[1],{"slug":slug[1],"next_stage":stage[1] if stage else "unknown"})
def strict_asks(i:Identity)->tuple[str,str,list[dict[str,Any]]]:
    try:entries=list(os.scandir(pathlib.Path(i.root)/".dev/attention"))
    except FileNotFoundError:return "no","absent",[]
    except OSError as e:return "unknown",str(e),[]
    rows=[]
    try:
        for entry in entries:
            if entry.name.startswith("ask-") and entry.name.endswith(".json"):
                value=json.loads(pathlib.Path(entry.path).read_text())
                if value.get("session")==i.name and not value.get("closed_at") and not value.get("answered_at"):rows.append(value)
    except (OSError,ValueError,TypeError) as e:return "unknown",str(e),[]
    return ("yes" if rows else "no"),f"count={len(rows)}",rows
ROW=re.compile(r"^(running|blocked|parked) slug=(\S+) stage=(\S+) worker=(\S+) reason=(.*?) uncommitted=(true|false)(?: callback_id=(\S+) prior_status=(\S+))?$")
def owned(proc:subprocess.CompletedProcess[str])->tuple[bool,list[dict[str,Any]],str,list[str]]:
    """Parse `supersede-dead` text output. Returns (known, rows, detail, unknown_lines).
    `known` is False when the verb failed (non-zero exit); other lines are ignored.
    `UNPARSEABLE` and `LEFT owner-unknown` lines are returned in `unknown_lines`: entries
    whose ownership could not be established (C6); `LEFT not-owned` rows are provably
    another session's and are ignored."""
    rows=[]; unknown=[]; known=proc.returncode==0
    for line in proc.stdout.splitlines():
        match=ROW.match(line)
        if line.startswith(("UNPARSEABLE","LEFT owner-unknown")):unknown.append(line); continue
        if not line.strip() or line.startswith("LEFT not-owned"):continue
        if match:
            kind,slug,stage,worker,reason,uncommitted,callback_id,prior_status=match.groups()
            rows.append({"kind":kind,"slug":slug,"stage":stage,"worker":worker,"parked_reason":reason or None,
                         "uncommitted":uncommitted=="true","callback_id":None if callback_id in (None,"none") else callback_id,
                         "prior_status":prior_status})
    return known,rows,(proc.stderr if not known else "\n".join(unknown)).strip(),unknown
def tracking(b:Bins,i:Identity)->tuple[str,list[str]|None]:
    mode=run(b,["/usr/bin/git","--no-optional-locks","-C",i.root,"check-ignore","-q",".dev/"],timeout=5); status=run(b,["/usr/bin/git","--no-optional-locks","-C",i.root,"status","--porcelain","--untracked-files=all","--",".dev"],timeout=5)
    return ("ignored" if mode.returncode==0 else "tracked" if mode.returncode==1 else "unknown",None if status.returncode else sorted({x[3:] for x in status.stdout.splitlines() if len(x)>3}))
def preview(b:Bins,i:Identity)->tuple[dict[str,Any],list[dict[str,Any]],dict[str,Any]]:
    cs,cd,pipeline=strict_context(i); qs,qd,asks=strict_asks(i)
    pp=run(b,[b.bridge,"supersede-dead","--root",i.root,"--session",i.name,"--expected-session-id",i.session_id,"--expected-incarnation",i.created,"--ended-at",utc(),"--end-id","preview","--dry-run"],cwd=i.root,timeout=10); known,rows,pd,unknown_rows=owned(pp)
    lp=run(b,[b.bridge,"infra-lock","release-dead","--expected-session-id",i.session_id,"--expected-incarnation",i.created,"--dry-run"],cwd=i.root,timeout=10)
    gp=run(b,["/usr/bin/git","--no-optional-locks","-C",i.root,"status","--porcelain"],timeout=5); mode,paths=tracking(b,i)
    fact=lambda state,detail:{"state":state,"detail":detail}
    lock_known=lp.returncode in (0,3) and not any(x in lp.stdout for x in ("INSPECT_FAILED","ESCALATE"))
    facts={"pipeline_running":fact(cs,cd),"worker_mid_stage":fact("unknown" if not known or unknown_rows else "yes" if any(r.get("kind")=="running" for r in rows) else "no",pd),"open_questions":fact(qs,qd),"infra_lock_held":fact("unknown" if not lock_known else "yes" if "HOLDER_LIVE" in lp.stdout else "no",(lp.stdout or lp.stderr).strip()),"uncommitted_changes":fact("unknown" if gp.returncode else "yes" if gp.stdout else "no",gp.stderr.strip() if gp.returncode else f"{len(gp.stdout.splitlines())} changed or untracked paths"),"dev_tracked":fact("unknown" if mode=="unknown" else "yes" if mode=="tracked" else "no",",".join(paths or [])),"parked_or_blocked":fact("unknown" if not known or unknown_rows else "yes" if any(r.get("kind") in ("parked","blocked") for r in rows) else "no",pd)}
    return facts,rows+asks,{"mode":mode,"planned_paths":planned_paths(i,rows) if mode!="ignored" else [],"pipeline":pipeline}
def planned_paths(i:Identity,rows:list[dict[str,Any]])->list[str]:
    """Every path under .dev/ that End's owning tools may write, for a project that tracks
    .dev/ (plan 3.6). An entry ending in "/" covers everything beneath it. `.dev/forge-tmp/`
    holds the per-log and lifecycle lock files, the callback archive and the event log;
    `.dev/attention/` holds the ask and recover archives."""
    planned={".dev/forge-tmp/",".dev/attention/",".dev/forge-log.yml",f".dev/forge-status.{i.name}.md",".dev/forge-status.__nosession__.md"}
    planned|={f".dev/proposals/{r['slug']}/forge-log.yml" for r in rows if r.get("slug")}
    for name in (".dev/.forge-session",f".dev/forge-context.{i.name}.yml"):
        if (pathlib.Path(i.root)/name).exists():planned.add(name)
    return sorted(planned)
def covered(path:str,planned:list[str])->bool:return any(path==p or (p.endswith("/") and path.startswith(p)) for p in planned)
def path_digest(root:str,rel:str)->str|None:
    """Content fingerprint of one planned path, or None when absent. A file already dirty
    before End runs stays a member of both the before- and after-status sets (V-6): a
    name-only set difference misses its content changing in place (the `response` field a
    closed log entry gets patched to). Digests catch that; a directory's digest covers every
    file beneath it, by relative path, so an add/remove/edit inside it is never silent."""
    p=pathlib.Path(root)/rel
    try:
        if not p.exists():return None
        if not p.is_dir():return hashlib.sha256(p.read_bytes()).hexdigest()
        parts=[]
        for f in sorted(p.rglob("*")):
            if f.is_file():
                try:parts.append(f"{f.relative_to(root).as_posix()}:{hashlib.sha256(f.read_bytes()).hexdigest()}")
                except OSError:parts.append(f"{f.relative_to(root).as_posix()}:ERR")
        return hashlib.sha256("\n".join(parts).encode()).hexdigest()
    except OSError:return "ERR"
def path_digests(root:str,planned:list[str])->dict[str,str|None]:return {p:path_digest(root,p) for p in planned}

def base()->pathlib.Path:return pathlib.Path(os.environ.get("FORGE_END_DIR",pathlib.Path.home()/".local/state/forge/ends"))
def jpath(end_id:str)->pathlib.Path:return base()/end_id/"END.json"
def write(report:dict[str,Any])->None:
    path=jpath(report["end_id"]); path.parent.mkdir(parents=True,exist_ok=True,mode=0o700); os.chmod(path.parent,0o700); fd,tmp=tempfile.mkstemp(prefix=".END.",dir=path.parent)
    try:
        os.fchmod(fd,0o600)
        with os.fdopen(fd,"w") as stream:json.dump(report,stream,sort_keys=True,indent=2); stream.write("\n"); stream.flush(); os.fsync(stream.fileno())
        os.replace(tmp,path)
    finally:
        try:os.unlink(tmp)
        except FileNotFoundError:pass
def comp(report:dict[str,Any],name:str,state:str,detail:str,**data:Any)->None:report["components"][name]={"state":state,"detail":detail,**data}; write(report)
def result(report:dict[str,Any])->str:
    tmux=report["components"].get("tmux",{}).get("state")
    if tmux=="failed":return "not_ended"
    if tmux!="done":return "unknown"
    return "partial" if any(v.get("state") in RETRY for k,v in report["components"].items() if k!="tmux") else "ended"
def final(report:dict[str,Any])->int:
    # Finished-notice rule (round 2, B3): a journal is finished when no owner action can change
    # it: `ended` (clean), or `not_ended` (tmux still listed the identity, so steps 2-10 never
    # ran and nothing was changed). `partial` and `unknown` stay unfinished: Finish cleanup /
    # Check again is the owner's path, and they are never pruned or dismissible.
    report["result"]=result(report); report["finished_at"]=(report.get("finished_at") or utc()) if report["result"] in ("ended","not_ended") else None; write(report); print(json.dumps(report,sort_keys=True)); return 0 if report["result"]=="ended" else 4
def prune()->None:
    cutoff=dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=7)
    try:dirs=list(base().iterdir())
    except FileNotFoundError:return
    for directory in dirs:
        try:
            value=json.loads((directory/"END.json").read_text()); when=dt.datetime.strptime(value.get("finished_at",""),"%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
            if directory.parent==base() and value.get("result") in ("ended","not_ended") and when<cutoff:shutil.rmtree(directory)
        except (OSError,ValueError,TypeError):pass

def deliveries(b:Bins,i:Identity)->tuple[str,str,dict[str,Any]]:
    p=run(b,[b.broker,"end-deliveries","--root",i.root,"--session",i.name,"--incarnation",i.created,"--json"],cwd=i.root,timeout=15); value=jload(p)
    if value is None:return ("unknown" if p.returncode==4 else "failed"),(p.stderr or p.stdout).strip(),{}
    rows=value.get("deliveries",[]); return ("nothing" if not rows else "done"),f"count={len(rows)}",{"deliveries":rows}
def lock(b:Bins,i:Identity)->tuple[str,str]:
    p=run(b,[b.bridge,"infra-lock","release-dead","--expected-session-id",i.session_id,"--expected-incarnation",i.created],cwd=i.root,timeout=15); text=(p.stdout or p.stderr).strip()
    if "NOT_HELD" in text:return "nothing",text
    if "NOT_OURS" in text:return "not_owned",text
    if "RELEASED" in text:return "done",text
    return ("unknown" if p.returncode==4 or "INSPECT_FAILED" in text else "failed"),text
def pending(b:Bins,report:dict[str,Any],i:Identity)->tuple[str,str,dict[str,Any]]:
    p=run(b,[b.bridge,"supersede-dead","--root",i.root,"--session",i.name,"--expected-session-id",i.session_id,"--expected-incarnation",i.created,"--ended-at",report["started_at"],"--end-id",report["end_id"]],cwd=i.root,timeout=30); known,rows,detail,unknown_rows=owned(p)
    report["closed"]=list(report.get("closed") or [])+rows
    if not known:return "unknown",detail,{"closed":rows}
    if unknown_rows:return "unknown",f"closed={len(rows)}; could not establish the owner of: "+"; ".join(unknown_rows),{"closed":rows,"left":unknown_rows}
    return ("nothing" if not rows else "done"),f"count={len(rows)}",{"closed":rows}
def count(value:dict[str,Any])->int|None:
    if value.get("schema")!="cc-recover-report/1" or not isinstance(value.get("roots"),list):return None
    values=[row.get("candidates") for row in value["roots"] if isinstance(row,dict)]
    return sum(values) if all(isinstance(item,int) and item>=0 for item in values) else None
def attention(b:Bins,report:dict[str,Any],i:Identity)->tuple[str,str,dict[str,Any]]:
    p=run(b,[b.forge,"recover","--root",i.root,"--session",i.name,"--apply","--yes","--json"],cwd=i.root,timeout=60); value=jload(p)
    if value is None or count(value) is None or p.returncode==4:return "unknown",(p.stderr or p.stdout).strip(),{}
    if p.returncode:return "failed",(p.stderr or p.stdout).strip(),{"recover":value}
    roots=[row for row in value["roots"] if isinstance(row,dict)]
    report["recover_archive_id"]=next((row.get("archive_id") for row in roots if row.get("archive_id")),None)
    n=count(value) or 0
    return ("nothing" if n==0 else "done"),f"count={n}",{"recover":value}
def same_name(b:Bins,i:Identity)->str:
    p=run(b,[b.tmux,"-u","list-sessions","-F","#{session_name}\t#{session_path}"],timeout=5)
    if p.returncode and "no server running" not in (p.stdout+p.stderr).lower():return "unknown"
    return "live" if any(x.split("\t",1)[0]==i.name and os.path.realpath(x.split("\t",1)[1])==i.root for x in p.stdout.splitlines() if "\t" in x) else "dead"
def session_files(b:Bins,i:Identity)->tuple[str,str,dict[str,Any]]:
    gate=same_name(b,i)
    if gate=="unknown":return "unknown","successor unknown",{}
    if gate=="live":return "not_owned","same-name successor live",{}
    removed=[]; marker=pathlib.Path(i.root)/".dev/.forge-session"
    try:
        if marker.exists() and marker.read_text().splitlines()[0:1]==[i.name]:marker.unlink(); removed.append(str(marker))
        cache=pathlib.Path(os.environ.get("XDG_CACHE_HOME",pathlib.Path.home()/".cache"))/"forge"
        for spelling in glob.glob(str(cache/(i.name+"-pane*"))):
            path=pathlib.Path(spelling); shutil.rmtree(path) if path.is_dir() and not path.is_symlink() else path.unlink(); removed.append(str(path))
    except OSError as e:return "failed",str(e),{"removed":removed}
    return ("nothing" if not removed else "done"),f"count={len(removed)}",{"removed":removed}
def next_start(b:Bins,i:Identity)->dict[str,Any]:
    # Plan 3.7: informational only, never part of End's result. Read-only `route`: a legacy root
    # has no host record, so there is nothing to report. On a qualified root a host record exists;
    # prior owners and a record left in `preparing` are not evaluated, so the line is `unknown`
    # and says so rather than claiming yes/no.
    p=run(b,[b.host,"route","--root",i.root],cwd=i.root,timeout=15); out=(p.stdout or "").strip()
    if p.returncode==0 and out=="legacy":return {"state":"not_applicable","detail":"regular root"}
    if p.returncode==0 and out=="qualified":
        return {"state":"unknown","detail":"This root has an orchestrator host record; its prior owners and any record left in preparing were not checked."}
    return {"state":"unknown","detail":(p.stderr or p.stdout or f"route exited {p.returncode}").strip()}
def verify(b:Bins,i:Identity)->tuple[str,str,dict[str,Any]]:
    p=run(b,[b.forge,"recover","--root",i.root,"--session",i.name,"--dry-run","--json"],cwd=i.root,timeout=60); value=jload(p); n=count(value or {})
    state="unknown" if value is None or p.returncode==4 else "failed" if p.returncode or n!=0 else "done"; detail=(p.stderr or p.stdout).strip() if state!="done" else "recover dry-run empty"
    ns=next_start(b,i)
    try:subprocess.Popen([b.watch,"check"],cwd=i.root,env=b.env(),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True,close_fds=True)
    except OSError:pass
    return state,detail,{"recover":value or {},"next_start":ns}

def should(report:dict[str,Any],name:str,finishing:bool,force:frozenset[str]=frozenset())->bool:
    state=report["components"].get(name,{}).get("state")
    return not finishing or name in force or state is None or state in RETRY
def cleanup(b:Bins,report:dict[str,Any],i:Identity,finishing:bool,force:frozenset[str]=frozenset())->None:
    if should(report,"processes",finishing):state,detail=process_cleanup(report); comp(report,"processes",state,detail)
    if should(report,"deliveries",finishing):state,detail,data=deliveries(b,i); comp(report,"deliveries",state,detail,**data)
    if should(report,"broker",finishing):state,detail=broker_cleanup(report); comp(report,"broker",state,detail)
    if should(report,"infra_lock",finishing):state,detail=lock(b,i); comp(report,"infra_lock",state,detail)
    if should(report,"pending_work",finishing):state,detail,data=pending(b,report,i); comp(report,"pending_work",state,detail,**data)
    if should(report,"attention",finishing,force):state,detail,data=attention(b,report,i); comp(report,"attention",state,detail,**data)
    if should(report,"session_files",finishing):state,detail,data=session_files(b,i); comp(report,"session_files",state,detail,**data)
    comp(report,"worktree","kept",i.root,branch=report.get("branch"),head=report.get("head"))
    if should(report,"verify",finishing,force):state,detail,data=verify(b,i); report["next_start"]=data["next_start"]; comp(report,"verify",state,detail,**data)
    mode,after=tracking(b,i); report["tracking"]["after_paths"]=after; before=report["tracking"].get("before_paths")
    planned=report["tracking"].get("planned_paths") or []; before_digests=report["tracking"].get("before_digests") or {}
    after_digests=path_digests(i.root,planned); report["tracking"]["after_digests"]=after_digests
    if before is None or after is None:report["tracking"]["changed_paths"]=None
    else:
        # A directory entry (trailing "/") never appears as its own `git status` line -- only the
        # files under it do, already caught by `by_name` when one appears or disappears -- so only
        # a concrete file path is content-compared here (V-6: a file already dirty before AND
        # after, such as a closed log's patched `response` field, stays a member of both sets and
        # is invisible to a name-only diff).
        by_name=set(before)^set(after)
        by_content={p for p in planned if not p.endswith("/") and before_digests.get(p)!=after_digests.get(p)}
        report["tracking"]["changed_paths"]=sorted(by_name|by_content)
    write(report)

def refuse(reason:str,detail:str)->int:
    print(json.dumps({"schema":"forge-end/1","reason":reason,"detail":detail}),file=sys.stderr); return 3
def actions_component(pending:list[str],session_key:str|None,backend_pid:int|None=None)->tuple[str,str,dict[str,Any]]:
    """`session_actions` (plan 3.8): backend operations still running after its 30 s drain,
    passed as LABEL=PID. Each pid is recorded with its start time so Finish can tell, after a
    backend restart too, whether that exact process is still running. The CLI alone has none."""
    if not pending:return "nothing","No backend action was running" if session_key else "CLI",{}
    _,stamps=ps(); rows=[]
    for item in pending:
        label,_,pid=item.rpartition("=")
        try:value=int(pid)
        except ValueError:value=0
        row={"label":label or item,"pid":value or None,"started":stamps.get(value) if value else None}
        # Round 4, N7: a pid-less action runs inside the backend that launched End. Journal that
        # backend's pid and start time so Finish can settle the row once that backend has ended it.
        if not value and backend_pid and stamps.get(backend_pid):row["backend"]={"pid":backend_pid,"started":stamps[backend_pid]}
        rows.append(row)
    live=[r for r in rows if r["started"]]
    # No recorded pid (an in-process action such as ack, or one not yet spawned): whether it
    # is still running cannot be established, so it is never counted as settled (C6/C9). It is
    # reported unknown -- a partial result -- and Finish does not wait on it (round 3, N3).
    unseen=[r["label"] for r in rows if not r["pid"]]
    note="; no process was recorded for: "+", ".join(unseen) if unseen else ""
    if live:return "pending","Still running: "+", ".join(r["label"] for r in live)+note,{"actions":rows}
    if unseen:return "unknown","Could not tell whether these finished (no process was recorded): "+", ".join(unseen),{"actions":rows}
    return "done","Earlier backend actions settled before teardown",{"actions":rows}
def actions_running(report:dict[str,Any])->list[str]:
    rows=report["components"].get("session_actions",{}).get("actions") or []
    return [r["label"] for r in rows if r.get("pid") and r.get("started") and alive(int(r["pid"]),str(r["started"]))]

def start(b:Bins,i:Identity,dry:bool,pending:list[str]|None=None,session_key:str|None=None,backend_pid:int|None=None)->int:
    state,detail=probe(b,i)
    if state!="live":return refuse("identity_mismatch" if state=="mismatch" else "identity_unverifiable",detail)
    facts,will,meta=preview(b,i)
    if dry:print(json.dumps({"schema":"forge-end-preview/1","identity":asdict(i),"facts":facts,"will_close":will,"kept":["worktree","branch","uncommitted files","untracked files","stashes","proposals","QA artifacts","logs"],"tracking":meta},sort_keys=True)); return 0
    raw=raw_closure(b,i)
    if inside_target(b,i,raw):return refuse("inside_target","forge end cannot run inside the session it would end.")
    br=broker_record(b,i); branch=run(b,["/usr/bin/git","--no-optional-locks","-C",i.root,"branch","--show-current"],timeout=5).stdout.strip(); head=run(b,["/usr/bin/git","--no-optional-locks","-C",i.root,"rev-parse","HEAD"],timeout=5).stdout.strip(); mode,before=tracking(b,i)
    planned=meta.get("planned_paths") or []; before_digests=path_digests(i.root,planned)
    report={"schema":"forge-end/1","end_id":uuid.uuid4().hex,"identity":asdict(i),"session_key":session_key,"started_at":utc(),"finished_at":None,"process":self_process(),"process_snapshot":{str(k):v for k,v in raw.items()},"broker_record":br,"components":{},"closed":[],"pipeline":meta.get("pipeline"),"recover_archive_id":None,"branch":branch,"head":head,"tracking":{"mode":mode,"planned_paths":planned,"before_paths":before,"after_paths":None,"changed_paths":None,"before_digests":before_digests,"after_digests":None},"next_start":None}
    state,detail,data=actions_component(pending or [],session_key,backend_pid)
    comp(report,"identity","done","matched"); comp(report,"worktree","kept",i.root,branch=branch,head=head); comp(report,"session_actions",state,detail,**data)
    # Step 1 re-takes the snapshot and unions it; the recorded broker pid is excluded (plan
    # 3.3): it is stopped gracefully at step 4, never signalled by step 2.
    raw.update(raw_closure(b,i))
    try:raw.pop(int(br.get("pid")),None)
    except (TypeError,ValueError):pass
    report["process_snapshot"]={str(k):v for k,v in raw.items()}; write(report)
    guard="#{&&:#{==:#{session_id},%s},#{&&:#{==:#{session_created},%s},#{==:#{session_name},%s}}}"%(i.session_id,i.created,i.name); killed=run(b,[b.tmux,"-u","if-shell","-F","-t",i.session_id,guard,"kill-session -t '%s'"%i.session_id],timeout=10); after,adetail=liveness(b,i)
    if after!="dead":
        comp(report,"tmux","unknown" if after=="unknown" else "failed",adetail)
        for name in ("processes","deliveries","broker","infra_lock","pending_work","attention","session_files","verify"):comp(report,name,"pending","tmux not proven gone")
        return final(report)
    comp(report,"tmux","done",f"absent after kill rc={killed.returncode}"); cleanup(b,report,i,False); prune(); return final(report)
def settled_by_backend(row:dict[str,Any],caller:int|None)->str|None:
    """Round 4, N7: why a pid-less action is settled, or None when that cannot be established.
    It ran inside the backend that launched End (journalled pid and start time). It is settled
    when that backend has exited (an in-process action cannot outlive it), or when that same
    backend launches this Finish: it refuses Finish (`actions_still_running`) while any of its
    operations for the session runs. Only a different live backend, no recorded backend or an
    unreadable process table leaves it unknown (C6)."""
    be=row.get("backend") or {}
    try:pid=int(be.get("pid") or 0)
    except (TypeError,ValueError):return None
    if not pid or not be.get("started"):return None
    try:parents,stamps=ps()
    except RuntimeError:return None
    if stamps.get(pid)!=be["started"]:return "its backend has exited"
    if caller==pid and pid in ascend(os.getpid(),parents):return "the backend that ran it launched this finish"
    return None
def finish(b:Bins,end_id:str,root:str|None,backend_pid:int|None=None)->int:
    if not root:return 2
    try:report=json.loads(jpath(end_id).read_text()); i=Identity(**report["identity"]); assert report["schema"]=="forge-end/1" and report["end_id"]==end_id
    except (OSError,ValueError,KeyError,TypeError,AssertionError) as e:print("invalid journal: "+str(e),file=sys.stderr); return 3
    if os.path.realpath(root)!=i.root:print("--root mismatch",file=sys.stderr); return 3
    tmux=report["components"].get("tmux",{}).get("state")
    state,detail=liveness(b,i)
    if state=="live" and tmux!="done":
        # This end never proved the kill and the identity is still listed: it was not ended.
        # Record that final outcome (nothing else is attempted) instead of refusing forever.
        comp(report,"tmux","failed","the recorded identity is still live at finish; this end did not end it")
        for name in ("processes","deliveries","broker","infra_lock","pending_work","attention","session_files","verify"):
            if report["components"].get(name,{}).get("state") in (None,"pending"):comp(report,name,"pending","tmux not proven gone")
        return final(report)
    if state!="dead":return refuse("identity_live" if state=="live" else "identity_unverifiable","finish refused: "+("identity live" if state=="live" else "liveness unknown: "+detail))
    running=actions_running(report)
    if running:return refuse("actions_still_running","Earlier actions are still running: "+", ".join(running))
    if tmux!="done":comp(report,"tmux","done","proven gone at finish")
    force=frozenset()
    if report["components"].get("session_actions",{}).get("state") in ("pending","unknown"):
        rows=report["components"]["session_actions"].get("actions") or []
        # An action with no recorded pid is settled only when settled_by_backend() establishes it
        # (round 4, N7); otherwise it stays unknown and Finish does not wait on it (round 3, N3).
        # Attention and verify re-run after it either way.
        why={str(r.get("label")):settled_by_backend(r,backend_pid) for r in rows if not r.get("pid")}
        unseen=[label for label,reason in why.items() if not reason]
        if unseen:comp(report,"session_actions","unknown","Could not tell whether these finished (no process was recorded): "+", ".join(unseen)+". Finish did not wait for them.",actions=rows)
        else:comp(report,"session_actions","done","Earlier backend actions settled before finish"+"".join("; %s: %s"%(label,reason) for label,reason in why.items()),actions=rows)
        force=frozenset({"attention","verify"})
    # V2-1: this finish, not whatever process wrote the journal before, is now the one doing
    # the (potentially slow) cleanup; re-stamp and persist its pid/start before that work
    # begins, so a reader mid-run (or after a crash) checks THIS process, not a stale one. Only
    # when `cleanup()` is actually about to redo something: a Finish on an already-settled
    # journal is a byte-identical no-op (case 5c/9), and must stay one.
    if any(should(report,name,True,force) for name in
           ("processes","deliveries","broker","infra_lock","pending_work","attention","session_files","verify")):
        report["process"]=self_process(); write(report)
    cleanup(b,report,i,True,force); prune(); return final(report)
def main(argv:list[str]|None=None)->int:
    p=argparse.ArgumentParser(prog="forge end"); p.add_argument("session",nargs="?"); p.add_argument("--expected-root"); p.add_argument("--expected-session-id"); p.add_argument("--expected-incarnation"); p.add_argument("--finish"); p.add_argument("--root"); p.add_argument("--dry-run",action="store_true"); p.add_argument("--json",action="store_true"); p.add_argument("--session-key"); p.add_argument("--pending-action",action="append",default=[]); p.add_argument("--backend-pid",type=int); a=p.parse_args(argv); signal.signal(signal.SIGHUP,signal.SIG_IGN); signal.signal(signal.SIGPIPE,signal.SIG_IGN); b=Bins.load()
    if a.finish:return finish(b,a.finish,a.root,a.backend_pid)
    if not all((a.session,a.expected_root,a.expected_session_id,a.expected_incarnation)):p.error("session and all --expected-* flags are required")
    return start(b,Identity(a.session,a.expected_session_id,a.expected_incarnation,os.path.realpath(a.expected_root)),a.dry_run,a.pending_action,a.session_key,a.backend_pid)
if __name__=="__main__":raise SystemExit(main())
