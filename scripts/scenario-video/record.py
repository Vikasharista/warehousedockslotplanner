"""Records the SetuHaul scenario-run video against the running local stack.

Runs in the setuhaul/recorder container on the compose network:
  scenes replay the real agent conversations from docs/scenario-run/traces.json (written by ./scripts/scenario-run.sh)
  and drive the live web app and agent API (slot race, 10-driver burst, escalation case, check-in re-plan).
"""
import html, json, os, re, shutil, threading, time, urllib.request, urllib.error
import psycopg
from playwright.sync_api import sync_playwright

WEB = "http://web:5173"
API = "http://api:8082"
KEY = "local-agent-key-for-development-only"
DB = "postgresql://postgres:postgres@db:5432/setuhaul"
OUT = "/out"
TRACES = json.load(open("/repo/docs/scenario-run/traces.json"))
W, H = 1440, 900
RESULTS = {}
T0 = [0.0]


def agent(method, path, body=None):
    req = urllib.request.Request(API + "/api/agent" + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-Agent-Key": KEY, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


CAPTION_JS = """([item, text]) => {
  let c = document.getElementById('__cap');
  if (!c) {
    c = document.createElement('div'); c.id = '__cap';
    c.style.cssText = 'position:fixed;left:0;right:0;bottom:0;z-index:99999;pointer-events:none;background:rgba(15,23,42,.94);color:#fff;' +
      'font:500 22px/1.35 DejaVu Sans,sans-serif;padding:16px 28px;display:flex;gap:16px;align-items:center;';
    document.body.appendChild(c);
  }
  c.innerHTML = (item ? '<span style="background:#2563eb;border-radius:6px;padding:4px 10px;font-size:17px;white-space:nowrap">' + item + '</span>' : '') +
    '<span>' + text + '</span>';
}"""


def cap(page, item, text, hold=0):
    page.evaluate(CAPTION_JS, [item, text])
    if hold:
        page.wait_for_timeout(hold)


def click(page, loc, pause=900):
    loc.scroll_into_view_if_needed()
    loc.evaluate("e => { e.style.outline = '4px solid #f59e0b'; e.style.outlineOffset = '2px'; }")
    page.wait_for_timeout(pause)
    loc.click()
    try:
        loc.evaluate("e => { e.style.outline = ''; }")
    except Exception:
        pass


def screen(page, name):
    click(page, page.get_by_role("navigation", name="Screens").get_by_role("button", name=re.compile("^" + name)).first, 600)
    page.wait_for_timeout(1500)


def card(page, title, lines, item="", caption="", hold=6000):
    body = "".join(f"<li>{l}</li>" for l in lines)
    page.set_content(f"""<html><body style="margin:0;background:#0f172a;color:#e2e8f0;font-family:DejaVu Sans,sans-serif;
      display:flex;flex-direction:column;justify-content:center;height:{H}px;padding:0 110px;box-sizing:border-box">
      <div style="color:#60a5fa;font-size:22px;letter-spacing:.08em;text-transform:uppercase">{item}</div>
      <h1 style="font-size:46px;margin:14px 0 26px;color:#fff">{title}</h1>
      <ul style="font-size:25px;line-height:1.6;padding-left:28px;margin:0">{body}</ul></body></html>""")
    if caption:
        cap(page, "", caption)
    page.wait_for_timeout(hold)


def fmt_agent(text):
    t = html.escape(text)
    t = re.sub(r"\[([^\]]+)\]", r'<span class="chip">\1</span>', t)
    return t.replace("\n", "<br>")


def summarize_tool(e):
    args = ", ".join(f"{k}={v}" for k, v in (e.get("args") or {}).items())
    if len(args) > 60:
        args = args[:57] + "…"
    r = e.get("result")
    if not e.get("ok"):
        res = "✗ " + str(e.get("error"))[:60]
    elif isinstance(r, list):
        res = f"✓ {len(r)} item(s)"
    elif isinstance(r, dict):
        k = next((k for k in ("options", "trips", "outcome", "status", "caseId", "message") if k in r), None)
        v = r.get(k) if k else None
        res = "✓ " + (f"{k}: {len(v)}" if isinstance(v, list) else f"{k}: {str(v)[:50]}" if k else "ok")
    else:
        res = "✓"
    return f"<b>{html.escape(e['name'])}</b>({html.escape(args)})<br><span class='res'>{html.escape(res)}</span>"


def replay(page, trace_id, item, caption, extra_notes=None):
    t = next(x for x in TRACES if x["id"] == trace_id)
    evs = []
    for e in t["events"]:
        k = e["kind"]
        if k == "driver":
            evs.append({"k": "driver", "h": html.escape(e["text"])})
        elif k == "agent":
            evs.append({"k": "agent", "h": fmt_agent(e["text"])})
        elif k == "tool":
            evs.append({"k": "tool", "h": summarize_tool(e)})
        elif k == "note":
            evs.append({"k": "note", "h": html.escape(e["text"])})
        elif k == "coordinator":
            evs.append({"k": "coord", "h": "Coordinator: " + html.escape(e["action"]) + f" → HTTP {e['status']}"})
        elif k == "notice":
            evs.append({"k": "notice", "h": fmt_agent(e["text"])})
    page.goto("about:blank")
    page.set_content(REPLAY_HTML.replace("__TOKEN__", trace_id).replace("__TITLE__", html.escape(t["title"])).replace("__SHIP__", html.escape(
        f"{t['shipment']} · {t['note']}")).replace("__EVS__", json.dumps(evs)))
    cap(page, item, caption)
    page.wait_for_function("id => window.__done === id", arg=trace_id, timeout=180000, polling=500)
    page.wait_for_timeout(2500)


REPLAY_HTML = """<html><head><style>
body{margin:0;background:#e5e7eb;font-family:DejaVu Sans,sans-serif;height:900px;overflow:hidden}
header{background:#0f172a;color:#fff;padding:16px 28px}header h1{margin:0;font-size:24px}header p{margin:6px 0 0;color:#94a3b8;font-size:16px}
.tag{display:inline-block;background:#334155;color:#cbd5e1;font-size:13px;border-radius:5px;padding:2px 8px;margin-left:10px;vertical-align:middle}
main{display:flex;gap:20px;padding:18px 28px;height:690px}
#chat{flex:1.25;background:#efeae2;border-radius:14px;padding:16px;overflow-y:auto;scroll-behavior:smooth}
#calls{flex:.9;background:#fff;border-radius:14px;padding:14px;overflow-y:auto;font:14px/1.35 DejaVu Sans Mono,monospace;color:#0f172a;scroll-behavior:smooth}
#calls h2{font:600 15px DejaVu Sans,sans-serif;color:#475569;margin:0 0 10px}
.b{max-width:78%;padding:10px 14px;border-radius:12px;margin:8px 0;font-size:18px;line-height:1.4;box-shadow:0 1px 1px rgba(0,0,0,.12);animation:in .3s}
.driver{background:#d9fdd3;margin-left:auto}.agent{background:#fff}.notice{background:#fff7ed;border:1px solid #fdba74}
.who{font-size:12px;color:#64748b;margin-bottom:3px}
.sys{text-align:center;color:#334155;font-size:15px;margin:10px 30px;background:#fef9c3;border-radius:8px;padding:6px 10px;animation:in .3s}
.chip{display:inline-block;border:1px solid #2563eb;color:#2563eb;border-radius:14px;padding:1px 10px;margin:4px 4px 0 0;font-size:15px}
.call{border-left:3px solid #2563eb;padding:4px 8px;margin:0 0 8px;background:#f8fafc;animation:in .3s}.res{color:#15803d}
@keyframes in{from{opacity:0;transform:translateY(6px)}to{opacity:1}}
</style></head><body>
<header><h1>__TITLE__<span class="tag">replayed from docs/scenario-run/traces.json · real agent run</span></h1><p>__SHIP__</p></header>
<main><div id="chat"></div><div id="calls"><h2>Planner calls behind each reply (dock-api /api/agent/*)</h2></div></main>
<script>
window.__done = false;
const TOKEN = '__TOKEN__';
const evs = __EVS__; const chat = document.getElementById('chat'), calls = document.getElementById('calls');
function add(parent, cls, h){const d=document.createElement('div');d.className=cls;d.innerHTML=h;parent.appendChild(d);parent.scrollTop=parent.scrollHeight;}
let i=0;function step(){ if(i>=evs.length){window.__done=TOKEN;return;} const e=evs[i++]; let wait=400;
 const len=e.h.replace(/<[^>]+>/g,'').length;
 if(e.k==='driver'){add(chat,'b driver','<div class="who">Driver</div>'+e.h);wait=Math.min(1400+len*18,3200);}
 else if(e.k==='agent'){add(chat,'b agent','<div class="who">SetuHaul agent</div>'+e.h);wait=Math.min(1300+len*26,5200);}
 else if(e.k==='notice'){add(chat,'b agent notice','<div class="who">Plan-change notice</div>'+e.h);wait=3000;}
 else if(e.k==='tool'){add(calls,'call',e.h);wait=380;}
 else {add(chat,'sys',e.h);wait=Math.min(1800+len*22,4200);}
 setTimeout(step,wait);}
setTimeout(step,1500);
</script></body></html>"""


def live_race(page):
    a_ship, a_phone, b_ship = "SHP1013", "+91-9000010013", "SHP1017"
    page.goto(WEB)
    page.wait_for_timeout(2000)
    screen(page, "Driver chat")
    cap(page, "Items 3–5 · live", "Live now: driver A (SHP1013, NORMAL) chats through the console. It calls the same agent API a WhatsApp bot would.", 3500)
    page.get_by_label("Driver phone").fill(a_phone)
    click(page, page.get_by_role("button", name="Start chat"))
    page.wait_for_timeout(2500)
    click(page, page.get_by_role("button", name="Another slot?"))
    page.wait_for_timeout(2500)
    first = page.locator(".chat-options button").first
    first_label = first.inner_text()
    cap(page, "Items 3–5 · live", f"Driver A is offered {first_label} first. Driver B (SHP1017, LOW) was offered the same slot in another chat…", 4500)
    opts = agent("GET", f"/shipments/{a_ship}/options?limit=4")[1]
    st, b_hold = agent("POST", "/holds", {"shipmentId": b_ship, "slotId": opts[0]["slotId"]})
    RESULTS["race_b_hold"] = (st, b_hold)
    cap(page, "Items 3–5 · live", f"…and driver B holds {first_label} first (POST /api/agent/holds → HTTP {st}). Now driver A taps the same slot.", 4500)
    click(page, first, 1200)
    page.wait_for_timeout(3000)
    cap(page, "Items 3–5 · live", "Refused: the slot has gone. Driver A is told why, nothing is double-booked, and asks again for fresh options.", 5000)
    click(page, page.get_by_role("button", name="Another slot?"))
    page.wait_for_timeout(2500)
    cap(page, "Items 3–5 · live", f"{first_label} is no longer offered. Driver A holds the next free slot for 15 minutes, then confirms.", 3500)
    click(page, page.locator(".chat-options button").last, 1000)
    page.wait_for_timeout(2500)
    click(page, page.get_by_role("button", name="YES (confirm hold)"))
    page.wait_for_timeout(4000)
    cap(page, "Items 3–5 · live", "Confirmed: a NORMAL load books straight away (HIGH and CRITICAL changes wait for a coordinator, as in the replay).", 5000)
    if st == 201:
        agent("POST", f"/holds/{b_hold['appointmentId']}/release")


def burst(page):
    # A slot that the most trucks could take right now.
    ships = [r[0] for r in psycopg.connect(DB).execute(
        "select shipment_id from shipments where destination_facility_id='FAC-JAI-01' and current_status in "
        "('PLANNED','ASSIGNED','IN_TRANSIT') order by 1").fetchall()]
    offers = {}
    for s in ships:
        st, o = agent("GET", f"/shipments/{s}/options?limit=20")
        if st == 200:
            for x in o:
                offers.setdefault(x["slotId"], []).append(s)
    slot, takers = max(offers.items(), key=lambda kv: len(kv[1]))
    takers = takers[:10]
    barrier = threading.Barrier(len(takers))
    out = {}

    def go(s):
        barrier.wait()
        out[s] = agent("POST", "/holds", {"shipmentId": s, "slotId": slot})

    th = [threading.Thread(target=go, args=(s,)) for s in takers]
    [t.start() for t in th]
    [t.join() for t in th]
    with psycopg.connect(DB) as c:
        active = c.execute("select count(*) from appointments where slot_id=%s and appointment_status in "
                           "('PENDING_CONFIRMATION','CONFIRMED','IN_PROGRESS')", (slot,)).fetchone()[0]
        doubles = c.execute("select count(*) from (select slot_id from appointments where appointment_status in "
                            "('PENDING_CONFIRMATION','CONFIRMED','IN_PROGRESS') group by slot_id having count(*)>1) x").fetchone()[0]
    won = [s for s, (st, _) in out.items() if st == 201]
    lines = []
    for s in takers:
        st, b = out[s]
        lines.append(f"{s}: HTTP {st} " + ("<b style='color:#4ade80'>hold won</b>" if st == 201 else
                                           f"<span style='color:#fca5a5'>refused · {html.escape(str((b or {}).get('code')))}</span>"))
    RESULTS["burst"] = {"slot": slot, "sent": len(takers), "won": won, "active_on_slot": active, "slots_with_two": doubles}
    summary = [f"<b>{len(takers)}</b> hold requests for <b>{slot}</b> released at the same instant",
               f"<b>{len(won)}</b> hold won · <b>{len(takers) - len(won)}</b> refused with a reason",
               f"Database: <b>{active}</b> active booking on that slot · <b>{doubles}</b> slots with two active bookings"]
    page.set_content(f"""<html><body style="margin:0;background:#0f172a;color:#e2e8f0;font-family:DejaVu Sans,sans-serif;padding:50px 110px;box-sizing:border-box;height:{H}px">
      <div style="color:#60a5fa;font-size:20px;letter-spacing:.08em;text-transform:uppercase">Integrity proof · live burst against the running stack</div>
      <h1 style="font-size:40px;margin:12px 0 18px;color:#fff">{len(takers)} drivers, one slot</h1>
      <ul style="font-size:23px;line-height:1.55">{''.join(f'<li>{x}</li>' for x in summary)}</ul>
      <div style="columns:2;font:17px/1.7 DejaVu Sans Mono,monospace;color:#cbd5e1;margin-top:14px">{'<br>'.join(lines)}</div>
      </body></html>""")
    cap(page, "Items 3–4 · integrity", "Per-facility lock plus a unique index: one winner, everyone else refused, 0 double bookings. Full test: ./scripts/integrity-proof.sh", 9000)
    for s in won:
        agent("POST", f"/holds/{out[s][1]['appointmentId']}/release")


def escalation_live(page):
    page.goto(WEB)
    page.wait_for_timeout(2000)
    screen(page, "Driver cases")
    cap(page, "Item 6 · live", "The coordinator's Driver cases screen: the agent handed over what it could not settle safely.", 4000)
    case = page.locator("[data-case]").filter(has_text="SHP1015").first
    case.scroll_into_view_if_needed()
    case.evaluate("e => e.style.background = '#fef3c7'")
    cap(page, "Item 6 · live", "URGENT no feasible slot: SHP1015 (HIGH, reefer). The only reefer dock is in maintenance and nothing is free in 12 hours.", 5000)
    click(page, case.get_by_role("button", name="Open conversation"))
    page.wait_for_timeout(1500)
    page.get_by_label(re.compile("^Conversation")).scroll_into_view_if_needed()
    cap(page, "Item 6 · live", "The whole conversation and the case travel together, so the coordinator does not have to ask the driver again.", 6000)
    click(page, case.get_by_role("button", name="Take"))
    page.wait_for_timeout(2000)
    cap(page, "Item 6 · live", "A coordinator takes the case. The agent never invented a slot or a promise.", 3500)
    screen(page, "Plan")
    cap(page, "Item 6 · live", "On the plan, SHP1015 is listed under exceptions as 'No safe slot' and is not placed automatically.", 5000)


def checkin_replan(page):
    screen(page, "Shipments")
    cap(page, "Item 7 · optional · live", "Optional scheduling tool: a gate check-in triggers a re-plan of the whole facility.", 3500)
    row = page.locator("tr", has_text="SHP1020").first
    click(page, row)
    page.wait_for_timeout(1500)
    btn = page.get_by_role("button", name="Check in now")
    click(page, btn, 1200)
    page.wait_for_timeout(4000)
    cap(page, "Item 7 · optional · live", "SHP1020 checked in. The solver's trigger scanner notices the arrival and re-plans the facility.", 4000)
    screen(page, "Plan")
    click(page, page.get_by_role("tab", name="Runs").first, 800)
    cap(page, "Item 7 · optional · live", "Waiting for the CHECKIN re-plan (the scanner runs every minute; this wait is cut from the video)…", 2500)
    cut_start = time.monotonic() - T0[0]
    with psycopg.connect(DB) as c:
        for _ in range(240):
            row = c.execute("select run_trigger, status, trigger_detail, assigned, trucks_planned, avg_wait_min, "
                            "priority_inversions from solver_run where run_trigger='CHECKIN' order by created_at desc limit 1").fetchone()
            if row and row[1] in ("COMMITTED", "REJECTED"):
                break
            c.commit()
            time.sleep(1)
    RESULTS["checkin_run"] = row
    page.reload()
    page.wait_for_timeout(2500)
    screen(page, "Plan")
    click(page, page.get_by_role("tab", name="Runs").first, 500)
    page.wait_for_timeout(500)
    RESULTS["cut"] = [cut_start, time.monotonic() - T0[0] - 0.3]
    cap(page, "Item 7 · optional · live", f"A minute later: run trigger CHECKIN ({row[2]}) {row[1]}: {row[3]}/{row[4]} trucks placed, "
        f"{row[6]} priority inversions, after the independent validator and stale check.", 8000)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": W, "height": H}, record_video_dir="/tmp/vid",
                                  record_video_size={"width": W, "height": H})
        page = ctx.new_page()
        T0[0] = time.monotonic()
        card(page, "SetuHaul driver delays and dock slots: scenario run",
             ["A late driver chats, the planner offers only slots that really exist, and competing requests never double-book",
              "Live local stack: Postgres 16, Go dock-api, Timefold solver, Python agent, React app",
              "Simulated clock: 4 Aug 2026, from 09:55 IST, on the supplied snapshot",
              "Conversations replayed from ./scripts/scenario-run.sh (14 conversations, all acceptable)"],
             item="FDE Mini Project 2 · deliverable 4", hold=7000)
        page.goto(WEB)
        page.get_by_label("Email").fill("demo@setuhaul.local")
        page.get_by_label("Password").fill("setuhaul-demo-2026")
        page.get_by_role("button", name=re.compile("sign in", re.I)).click()
        page.wait_for_timeout(3000)
        cap(page, "Overview", "The coordinator's plan for Jaipur DC: every truck on a dock and slot, with priorities, holds, blocked slots and exceptions.", 7000)

        replay(page, "S1-delay-clarify-compare", "Items 1–2",
               "A driver reports a breakdown, answers only what the planner cannot look up, then compares later options.")
        replay(page, "S2a-high-truck-loses-the-race", "Items 3–5",
               "Two drivers were shown the same slot. The other driver held it first, so this one is told it has gone and gets fresh options.")
        live_race(page)
        burst(page)
        replay(page, "S4-no-slot-escalates", "Item 6",
               "No safe automatic outcome: the reefer dock is in maintenance, so the agent escalates instead of promising.")
        escalation_live(page)
        checkin_replan(page)
        card(page, "Result", [
            "14 of 14 scripted conversations reviewed <b>acceptable</b>",
            "6 deterministic evals pass: approval before commit, no invented availability, every claim backed by the planner…",
            "Database invariants pass: no slot or truck with two active bookings, no overlaps on a dock",
            f"Live burst: {RESULTS['burst']['sent']} requests → {len(RESULTS['burst']['won'])} hold, "
            f"{RESULTS['burst']['slots_with_two']} double bookings",
            "Evidence: docs/scenario-run/ · docs/integrity-proof.md"], item="Scenario run", hold=8000)
        video = page.video
        ctx.close()
        browser.close()
        shutil.copy(video.path(), f"{OUT}/raw.webm")
    json.dump(RESULTS, open(f"{OUT}/results.json", "w"), indent=1, default=str)
    print(json.dumps(RESULTS, indent=1, default=str))


main()
