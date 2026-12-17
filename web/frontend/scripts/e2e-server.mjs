#!/usr/bin/env node
import { execFileSync, spawn } from "node:child_process";
import { chmodSync, cpSync, mkdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
const frontend=resolve(dirname(fileURLToPath(import.meta.url)), "..");
const original=resolve(frontend,"../..");
const base=resolve(frontend,".e2e-checkout");
const port=process.env.FORGE_WEB_E2E_PORT ?? "8799";
rmSync(base,{recursive:true,force:true});
for(const dir of ["bin","lib","tools","web/backend","web/frontend","fixture/.dev/attention/payloads","fixture/.dev/attention/archive","fixture/.dev/forge-tmp/callbacks","home/.config/forge"]) mkdirSync(resolve(base,dir),{recursive:true});
cpSync(resolve(original,"bin/forge-web"),resolve(base,"bin/forge-web"));chmodSync(resolve(base,"bin/forge-web"),0o755);
cpSync(resolve(original,"lib/forge_panes.py"),resolve(base,"lib/forge_panes.py"));
cpSync(resolve(original,"web/backend/src"),resolve(base,"web/backend/src"),{recursive:true});
cpSync(resolve(original,"web/backend/pyproject.toml"),resolve(base,"web/backend/pyproject.toml"));
// FORGE_WEB_E2E_DIST lets a build made into a scratch --outDir stand in for ./dist, so a
// worktree whose own dist/ must stay untouched can still run the e2e suite against its changes.
const distSrc=process.env.FORGE_WEB_E2E_DIST?resolve(process.env.FORGE_WEB_E2E_DIST):resolve(frontend,"dist");
cpSync(distSrc,resolve(base,"web/frontend/dist"),{recursive:true});
cpSync(resolve(frontend,"fixtures/cli.py"),resolve(base,"bin/cli.py"));chmodSync(resolve(base,"bin/cli.py"),0o755);
for(const name of ["forge","forge-bridge","forge-watch","forge-start","forge-broker"]) symlinkSync("cli.py",resolve(base,"bin",name));
cpSync(resolve(base,"bin/cli.py"),resolve(base,"tools/tmux")); chmodSync(resolve(base,"tools/tmux"),0o755);
// cc-worker-live-activity: the fixture's ps lives OFF PATH (only FORGE_WEB_PS_BIN reaches it); the
// worker screens are the real Step 0a captures, so the shipped classifier is what runs.
mkdirSync(resolve(base,"fake-ps"),{recursive:true});
cpSync(resolve(base,"bin/cli.py"),resolve(base,"fake-ps/ps")); chmodSync(resolve(base,"fake-ps/ps"),0o755);
cpSync(resolve(original,"web/backend/tests/fixtures/worker_screens"),resolve(base,"worker-screens"),{recursive:true});
const root=resolve(base,"fixture");
writeFileSync(resolve(base,"fixture-state.json"),JSON.stringify({sessions:[]}));writeFileSync(resolve(base,"stub.log"),"");
writeFileSync(resolve(base,"home/.config/forge/registry.yml"),`repos:\n  fixture:\n    alias: fixture\n    path: ${root}\n`);
// command-center-project-sessions: the fixture root is its OWN git repository (a project must be
// one, C10) with the forge-project.yml a launch needs; worktrees are created by bin/cli.py. The
// non-git folder lives OUTSIDE this checkout (which is itself inside a git repository) and is
// reached by clicks through the `plain` link: Home, Up, plain.
execFileSync("git",["init","-q",root],{stdio:"pipe"});
mkdirSync(resolve(root,".claude"),{recursive:true});writeFileSync(resolve(root,".claude/forge-project.yml"),"project:\n  name: fixture\n");
const plain=resolve(tmpdir(),`forge-web-e2e-plain-${port}`);rmSync(plain,{recursive:true,force:true});mkdirSync(plain,{recursive:true});
symlinkSync(plain,resolve(base,"plain"));
const python=process.env.FORGE_WEB_E2E_PYTHON ?? "python3";
execFileSync(python,["-m","venv",resolve(base,"venv")],{stdio:"inherit"});
execFileSync(resolve(base,"venv/bin/python3"),["-m","pip","install","--quiet","--cache-dir",resolve(base,"pip-cache"),"-e",resolve(base,"web/backend")],{stdio:"inherit"});
const env={...process.env,HOME:resolve(base,"home"),PATH:`${resolve(base,"venv/bin")}:${resolve(base,"tools")}:${process.env.PATH ?? ""}`, FORGE_WEB_ALLOW_TEST_OVERRIDES:"1",FORGE_WATCH_TRIGGER:"0",
  FORGE_WEB_PS_BIN:resolve(base,"fake-ps/ps")};
delete env.TMUX; delete env.TMUX_PANE;
execFileSync(resolve(base,"bin/forge-web"),["--check","--port",port],{env,stdio:"inherit"});
const server=spawn(resolve(base,"bin/forge-web"),["--port",port],{env,stdio:"inherit"});
for(const event of ["SIGINT","SIGTERM"]) process.on(event,()=>server.kill("SIGTERM"));
server.on("exit",code=>process.exit(code ?? 0));