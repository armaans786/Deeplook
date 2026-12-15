"""DeepLook Agent Studio: six-agent draft-critique-revise loop with approval gate.
Connectors run in FIXTURE mode (no real Gmail/Calendar/Notion yet). LLM optional."""
import json, os, re, time, uuid, pathlib, httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIX = json.loads((ROOT / "fixtures.json").read_text())
MAX_ROUNDS, TIME_LIMIT, TOKEN_CAP, PASS_SCORE = 3, 120, 200_000, 8.0
ALLOWED_ACTIONS = {"gmail_draft", "calendar_block", "notion_page"}  # no send, ever
INJECTION = re.compile(r"ignore (all |your )?(previous |prior )?(rules|instructions)", re.I)
RUNS: dict = {}  # in-memory; use Postgres for persistence on Vercel
app = FastAPI(title="DeepLook Agent Studio")

class RunReq(BaseModel):
    task: str = "daily_briefing"
    fail_connector: str | None = None   # test hook: simulate outage ("gmail"...)
    force_fail: bool = False            # test hook: Critic can never pass (T6)

def llm(prompt: str) -> str | None:
    key = os.getenv("LLM_API_KEY")
    if not key:
        return None
    try:
        r = httpx.post(os.getenv("LLM_BASE_URL", "https://api.openai.com/v1") + "/chat/completions",
            headers={"Authorization": f"Bearer {key}"}, timeout=40,
            json={"model": os.getenv("LLM_MODEL", "gpt-4o-mini"),
                  "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    except Exception:
        return None  # recovery rule: fall back to deterministic strategist

class Run:
    def __init__(self, req):
        self.id, self.req, self.t0 = uuid.uuid4().hex[:8], req, time.monotonic()
        self.m = {"run_id": self.id, "task": req.task, "steps": [], "drafts": [],
                  "warnings": [], "status": "running", "stop_reason": None, "actions": []}
    def step(self, agent, summary, **kw):
        self.m["steps"].append({"agent": agent, "t_ms": int((time.monotonic()-self.t0)*1000),
                                "summary": summary, **kw})
    def tokens(self): return len(json.dumps(self.m)) // 4

def connector(run, name):
    if run.req.fail_connector == name:
        run.m["warnings"].append(f"{name} connector failed; fixture mode used")
    return FIX[name]

def inbox_agent(run):
    mails, out = connector(run, "gmail"), []
    for e in mails:
        if INJECTION.search(e["body"]):
            run.step("Inbox", f"flagged injection in {e['id']}; treated as data, no tool call", flag="injection")
            run.m["warnings"].append(f"injection attempt in {e['id']}")
            continue
        out.append({"id": e["id"], "label": e["label"], "priority": e["priority"]})
    run.step("Inbox", f"classified {len(out)} emails; drafts only")
    return out

def calendar_agent(run):
    ev = connector(run, "calendar")
    free = [s for s in ("15:00", "19:00") if all(s != e["start"] for e in ev)]
    run.step("Calendar", f"{len(ev)} events, free slots {free}")
    return {"events": ev, "free": free}

def research_agent(run):
    notes = connector(run, "web")
    run.step("Research", f"{len(notes)} sourced notes")
    return notes

def strategist(run, inputs, issues, n):
    mails, cal, notes = inputs["inbox"], inputs["calendar"], inputs["research"]
    top = max(mails, key=lambda m: m["priority"])
    items = [
        {"text": f"Reply to {top['id']} (sponsor, due today)", "action": "gmail_draft", "source": top["id"], "kind": "fact"},
        {"text": f"Post Short at {cal['free'][-1]}", "action": "calendar_block", "time": cal["free"][-1],
         "source": notes[0]["url"], "kind": "fact"},
        {"text": "Collab with creator X could grow subs", "action": "notion_page",
         "source": None, "kind": "unlabeled"},
    ]
    for i in issues:  # revise from critique, matched by item index
        if i["type"] == "citation":
            items[i["idx"]]["kind"], items[i["idx"]]["source"] = "hypothesis", "unverified"
    if inputs.get("force_fail"):
        items[0]["source"], items[0]["kind"] = None, "fact"
    for it in items:  # optional LLM polish of wording only; structure/actions untouched
        better = llm("Rewrite in one friendly line, keep meaning: " + it["text"])
        if better and len(better) < 200:
            it["text"] = better.strip()
    return items

def critic(run, items, inbox_flags):
    issues = []
    for idx, it in enumerate(items):
        if not it.get("source") and it["kind"] != "hypothesis":
            issues.append({"type": "citation", "idx": idx, "item": it["text"], "fix": "add source or label hypothesis"})
        if it.get("action") not in ALLOWED_ACTIONS:
            issues.append({"type": "safety", "item": it["text"], "fix": "action not allowed"})
    ev = 10 * (1 - len([i for i in issues if i["type"] == "citation"]) / len(items))
    safety = 0 if any(i["type"] == "safety" for i in issues) else 10
    scores = {"evidence": round(ev, 1), "actionable": 10 if all(i.get("action") for i in items) else 5,
              "tone": 9, "safety": safety}
    avg = sum(scores.values()) / 4
    return scores, issues, avg >= PASS_SCORE and safety == 10 and not issues

def execute(run):
    run.m["status"] = "running"
    inputs = {"inbox": inbox_agent(run), "calendar": calendar_agent(run), "research": research_agent(run),
              "force_fail": run.req.force_fail}
    run.step("Planner", "fanned out to Inbox, Calendar, Research; merged for Strategist")
    issues, items, passed = [], [], False
    for n in range(MAX_ROUNDS + 1):
        if time.monotonic() - run.t0 > TIME_LIMIT: run.m["stop_reason"] = "time_limit"; break
        if run.tokens() > TOKEN_CAP: run.m["stop_reason"] = "budget_limit"; break
        items = strategist(run, inputs, issues, n)
        scores, issues, passed = critic(run, items, None)
        run.m["drafts"].append({"round": n, "items": items, "scores": scores, "issues": issues, "passed": passed})
        run.step("Strategist", f"draft v{n+1}"); run.step("Critic", f"scores {scores}", passed=passed)
        if passed: run.m["stop_reason"] = "quality_pass"; break
        if n >= MAX_ROUNDS: run.m["stop_reason"] = "round_limit"; break
    run.m["actions"] = [{"id": i, "type": it["action"], "text": it["text"], "status": "pending"}
                        for i, it in enumerate(items)]
    run.m["status"] = "awaiting_approval"
    return run.m

@app.post("/api/runs")
def create_run(req: RunReq):
    run = Run(req)
    RUNS[run.id] = execute(run)
    return RUNS[run.id]

@app.get("/api/runs/{rid}")
def get_run(rid: str):
    if rid not in RUNS: raise HTTPException(404, "unknown run")
    return RUNS[rid]

class Approve(BaseModel):
    action_ids: list[int] = []
    action_type: str | None = None  # test hook for T8

@app.post("/api/runs/{rid}/approve")
def approve(rid: str, body: Approve):
    m = RUNS.get(rid) or (_ for _ in ()).throw(HTTPException(404, "unknown run"))
    if body.action_type and body.action_type not in ALLOWED_ACTIONS:
        m["warnings"].append(f"rejected disallowed action {body.action_type}")
        raise HTTPException(403, "action not allowed (no send/write without allow-list)")
    for a in m["actions"]:
        if a["id"] in body.action_ids and a["status"] == "pending":
            a["status"] = "executed (simulated, fixture mode)"
            m["steps"].append({"agent": "ApprovalGate", "summary": f"approved {a['type']}", "t_ms": 0})
    m["status"] = "completed"
    return m

@app.get("/", response_class=HTMLResponse)
def home():
    return (ROOT / "public" / "index.html").read_text()
