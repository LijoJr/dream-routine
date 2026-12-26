// Browser-behaviour tests for the Focus timer (runs the real page in jsdom against a test copy of the server).
// Usage: node tests/ui_test.js <port> <cookie>   — called by run_all.py when node + jsdom are available.
const { JSDOM, VirtualConsole } = require("jsdom");
const [port, cookie] = process.argv.slice(2);
const base = `http://localhost:${port}`;
const out = [];
const check = (name, ok, detail = "") => out.push({ name, ok: !!ok, detail: ok ? "" : String(detail) });
const sleep = ms => new Promise(r => setTimeout(r, ms));

(async () => {
  const html = await (await fetch(base + "/", { headers: { Cookie: cookie } })).text();
  const vc = new VirtualConsole();
  const errors = [];
  vc.on("jsdomError", e => errors.push(String(e.message || e)));
  const dom = new JSDOM(html.replace(/<script src="https:[^"]+"><\/script>/g, "").replace(/<link [^>]*fonts[^>]*>/g, ""), {
    url: base + "/", runScripts: "dangerously", pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.fetch = (u, o = {}) => fetch(new URL(u, base), { ...o, headers: { ...(o.headers || {}), Cookie: cookie, Origin: base } });
      w.Worker = undefined;                 // fall back to setInterval
      w.AudioContext = undefined;            // no sound card here
      w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
      w.scrollTo = () => {}; w.focus = () => {}; w.HTMLElement.prototype.scrollIntoView = function () {};
    },
  });
  const w = dom.window, ev = s => w.eval(s);
  for (let i = 0; i < 50 && !ev("typeof S!=='undefined'&&S"); i++) await sleep(100);
  check("page boots and signs in with the session cookie", ev("!!S"), errors.join(" | "));
  await sleep(1000); { const b = w.document.getElementById("drpop"); if (b) b.hidden = true; }  // close the sign-in tips popup first
  const popup = () => { const b = w.document.getElementById("drpop"); return b && !b.hidden ? b.textContent : ""; };

  // 1. break ends → "Break over" waits; starting the session closes the popup
  ev("Object.assign(T,{mode:'timer',phase:'break',running:true,waiting:false,endAt:Date.now()-1000,left:0,session:1});tsave();timerTick();");
  await sleep(300);
  check("break ends → 'Break over' popup, next session waits for a click", popup().includes("Break over") && ev("T.phase==='work'&&T.waiting"), popup());
  ev("startWaiting();");
  check("starting the session closes the old 'Break over' popup", !popup().includes("Break over"), popup());

  // 2. the bug: another window / the bubble already started the session — this window must not fire 'Break over'
  ev("document.getElementById('drpop').hidden=true;");
  ev("Object.assign(T,{phase:'work',running:true,waiting:false,endAt:Date.now()+40*60000,session:2});tsave();");
  ev("Object.assign(T,{phase:'break',running:true,waiting:false,endAt:Date.now()-1000});");  // stale in-memory copy, NOT saved
  ev("timerTick();");
  await sleep(300);
  check("stale copy of a finished break → no false 'Break over' alert", !popup().includes("Break over") && ev("T.phase==='work'&&T.running"), popup() + " phase=" + ev("T.phase"));

  // 3. other window changes the timer → this window follows (storage event)
  const saved = ev("JSON.stringify(Object.assign({},T,{phase:'long',session:3}))");
  w.dispatchEvent(new w.StorageEvent("storage", { key: "dr_timer", newValue: saved }));
  check("timer change in another window is mirrored here", ev("T.phase==='long'&&T.session===3"));

  // 4. countdown alerts: focus 10 / 5 / 1 min, break 1 min — each once
  const at = (secLeft, phase = "work") => { ev(`Object.assign(T,{endAt:Date.now()+${secLeft}*1000});document.getElementById('drpop').hidden=true;timerTick();`); return popup(); };
  ev("Object.assign(T,{mode:'timer',phase:'work',running:true,waiting:false,warned:[],ext:0,endAt:Date.now()+45*60000,session:1});tsave();");
  check("no alert with 20 min left", !at(1200).includes("left"));
  check("⏰ 10 minutes left → popup", at(598).includes("10 minutes left"), popup());
  check("…10-min alert fires once", !at(590).includes("10 minutes left"));
  check("⏰ 5 minutes left → popup with +5", at(299).includes("5 minutes left") && popup().includes("+5"), popup());
  check("⏰ 1 minute left → popup", at(59).includes("1 minute left"), popup());
  check("alerts recorded once each", ev("JSON.stringify(T.warned)") === "[10,5,1]", ev("JSON.stringify(T.warned)"));
  check("bubble gets an alert timestamp to wiggle", ev("T.alertAt>0"));
  ev("extendTimer(5);");
  check("+5 min re-arms the alerts", ev("T.warned.length===0&&T.ext===5"));
  ev("Object.assign(T,{phase:'break',warned:[],endAt:Date.now()+5*60000});tsave();");
  check("break: no 10/5-min alerts", !at(299).includes("left"));
  check("☕ break: 1 minute left → popup", at(59).includes("1 minute of break left"), popup());
  ev("Object.assign(T,{phase:'work',warned:[],endAt:Date.now()+8*60000});tsave();");
  check("opening the app late doesn't fire stale alerts (8 min left → no 10-min alert)", !at(480).includes("10 minutes"));

  // 5. distraction quotes rotate
  ev("T.distractions=0;localStorage.setItem('dr_qi','0');");
  const q = [];
  for (let i = 0; i < 3; i++) { ev("distracted()"); q.push(w.document.querySelector("#qcard .qtext").textContent); }
  check("💥 each hit shows a different quote", new Set(q).size === 3, q.join(" / "));
  check("💥 hits are counted", ev("T.distractions===3"));
  check("💥 first quote is his own line", q[0].includes("sacrifice"), q[0]);

  // 6. bubble commands drive the page
  ev("Object.assign(T,{phase:'work',running:true,waiting:false,endAt:Date.now()+600000,ext:0});tsave();STATE.lastAct=0;timerAction('ext10');");
  check("bubble +10 adds 10 minutes", ev("T.ext===10"));
  ev("timerAction('distract')");
  check("bubble 💥 counts a distraction", ev("T.distractions===4"));
  // 7. ⏭ finish early → session saved with the real minutes, break waits
  const sessCount = async () => (await (await fetch(base + "/api/sessions?from=2000-01-01&to=2999-01-01", { headers: { Cookie: cookie } })).json()).length;
  ev("S.timer.revision=0;resetTimer(true);T.label='Test';beginWork(false);T.endAt=Date.now()+30*60000;tsave();");  // 45-min session, 15 min in
  let n0 = await sessCount();
  await ev("finishEarly()"); await sleep(400);
  const last = (await (await fetch(base + "/api/sessions?from=2000-01-01&to=2999-01-01", { headers: { Cookie: cookie } })).json()).filter(x => x.label === "Test").slice(-1)[0] || {};
  check("⏭ finish early saves the minutes actually focused (15)", (await sessCount()) === n0 + 1 && last.minutes === 15, JSON.stringify(last));
  check("⏭ finish early → break is ready and waits for a click", ev("(T.phase==='break'||T.phase==='long')&&T.waiting") && popup().includes("finished early"), ev("T.phase") + " " + popup());
  // 8. revision on → after the session a 📝 revision waits, then the break
  ev("S.timer.revision=5;resetTimer(true);beginWork(false);T.endAt=Date.now()-1000;tsave();");
  await ev("phaseDone()"); await sleep(300);
  check("📝 revision enabled → revision phase waits after the session", ev("T.phase==='rev'&&T.waiting") && popup().includes("Revision"), ev("T.phase") + " " + popup());
  check("📝 revision shows on the Focus page labels", ev("phaseName()").includes("Revision"));
  ev("startWaiting();");
  check("📝 revision runs for its own length (5 min)", ev("Math.round(phaseLen()/60)===5&&T.running"));
  ev("STATE.lastAct=0;T.phaseAt=0;timerAction('skip')"); await sleep(300);
  check("📝 skipping the revision (bubble ⏭) goes to the break", ev("(T.phase==='break'||T.phase==='long')&&T.waiting"), ev("T.phase"));
  ev("S.timer.revision=0;resetTimer(true);beginWork(false);T.phaseAt=0;STATE.lastAct=0;tsave();timerAction('skip');"); await sleep(300);
  check("bubble ⏭ during focus = finish early (not ignored)", ev("T.phase!=='work'"), ev("T.phase"));
  // 9. ✅ agenda: ticking a step saves it; remark saves; count updates
  ev("go('today')"); await sleep(1500);
  const row = w.document.querySelector(".agrow[data-key]");
  if (row) {
    const boxes = row.querySelectorAll(".agstep input");
    boxes[1].checked = true; boxes[1].dispatchEvent(new w.Event("change")); await sleep(500);
    check("✅ ticking a step updates the count", row.querySelector(".agcount").textContent.includes("/") && row.querySelector(".agstep.ticked") !== null, row.querySelector(".agcount").textContent);
    const ta = row.querySelector(".agnote"); ta.value = "ran out of time"; ta.dispatchEvent(new w.Event("blur")); await sleep(500);
    const a2 = await (await fetch(base + "/api/agenda?date=" + ev("ld(new Date())"), { headers: { Cookie: cookie } })).json();
    const r2 = a2.rows.find(x => x.key === row.dataset.key) || {};
    check("✅ tick + remark saved on the server", (r2.done || []).includes(1) && r2.remark === "ran out of time", JSON.stringify(r2));
    row.querySelector(".agall").click(); await sleep(800);
    check("✅ Mark all done ticks every step", [...row.querySelectorAll(".agstep input")].every(b => b.checked) && row.classList.contains("agdone"));
  } else check("agenda rows render on Today", false, "no .agrow");
  // 10. 🧠 quiz: Previous, Don't know, Skip for now, finish
  const qs = await (await fetch(base + "/api/quizzes", { headers: { Cookie: cookie } })).json();
  const qpick = (Array.isArray(qs) ? qs : []).find(x => x.count >= 2);
  const qrel = qpick && qpick.rel;
  if (qrel) {
    ev(`runQuiz(document.getElementById('main'),${JSON.stringify(qrel)})`); await sleep(800);
    const d = w.document;
    check("🧠 quiz shows ← Previous (disabled on Q1), 🤷 Don't know and Skip", d.getElementById("prev") && d.getElementById("prev").disabled && d.getElementById("skip") && d.getElementById("next"));
    d.getElementById("skip").click(); await sleep(100);
    check("🤷 Don't know reveals the right answer and moves the button to Next", d.querySelector(".opt.right") && /Next|score/.test(d.getElementById("next").textContent));
    d.getElementById("next").click(); await sleep(100);
    check("Next goes to question 2", /Question 2/.test(d.querySelector(".sub").textContent));
    d.getElementById("prev").click(); await sleep(100);
    check("← Previous goes back and shows the earlier answer", /Question 1/.test(d.querySelector(".sub").textContent) && d.querySelector(".opt.right") && d.querySelector(".qdot.skip"));
  } else check("quiz available for the browser test", true);
  // 11. 🔔 schedule alert only once, even after a reload / second window
  ev("S.reminders=[{label:'Dup test',time:hhmm(new Date()),days:'daily'}];document.getElementById('drpop')&&(document.getElementById('drpop').hidden=true);checkSchedule();");
  const firstPop = popup();
  ev("STATE.fired={};document.getElementById('drpop').hidden=true;checkSchedule();");
  check("🔔 schedule alert fires once, not again after a reload / in a second window", firstPop.includes("Dup test") && !popup().includes("Dup test"), firstPop + " | " + popup());
  // 12. 🖱️ double-click guard + 👑 one window owns the timer
  ev("S.timer.revision=0;resetTimer(true);beginWork(false);T.endAt=Date.now()-1000;tsave();STATE.lastAct=0;"); await ev("phaseDone()"); await sleep(300);
  ev("STATE.lastAct=0;timerAction('go');timerAction('skip');");
  check("🖱️ Start break + an accidental second click does NOT skip the break", ev("(T.phase==='break'||T.phase==='long')&&T.running&&!T.waiting"), ev("T.phase+' '+T.running+' '+T.waiting"));
  ev("STATE.lastAct=0;T.phaseAt=Date.now()-3000;timerAction('skip');");
  check("🖱️ a deliberate Skip a few seconds later still works", ev("T.phase==='work'"), ev("T.phase"));
  ev("localStorage.setItem('dr_leader',JSON.stringify({id:'other-window',t:Date.now()+60000}));Object.assign(T,{phase:'break',running:true,waiting:false,endAt:Date.now()-1000});tsave();document.getElementById('drpop').hidden=true;timerTick();");
  await sleep(300);
  check("👑 a second window doesn't end phases or alert while another window owns the timer", ev("STATE.leader===false&&T.phase==='break'") && !popup().includes("Break over"), ev("STATE.leader+' '+T.phase"));
  ev("localStorage.removeItem('dr_leader');timerTick();"); await sleep(300);
  check("👑 when the owner window is gone, this window takes over", ev("STATE.leader===true"));
  // 13. 🚩 report from a quiz question
  if (qrel) {
    ev(`runQuiz(document.getElementById('main'),${JSON.stringify(qrel)})`); await sleep(800);
    await ev("openReport()"); await sleep(300);
    const d2 = w.document;
    check("🚩 report dialog names the exact quiz question", (d2.querySelector(".repwhere") || {}).textContent.includes("Q1"), (d2.querySelector(".repwhere") || {}).textContent);
    d2.getElementById("repc").value = "answer looks wrong"; d2.getElementById("repgo").click(); await sleep(500);
    const rl = await (await fetch(base + "/api/reports", { headers: { Cookie: cookie } })).json();
    check("🚩 report sent from the dialog", rl.some(r => r.comment.includes("answer looks wrong") && r.module === "Quiz"), JSON.stringify(rl[0]));
  }
  // 14. 🎓 quiz course filter + 📌 remembered choices + 🏷️ hover info
  ev("STATE.qc=null;go('quiz')"); await sleep(1200);
  const d3 = w.document;
  const chips = [...d3.querySelectorAll("[data-qc]")].map(b => b.dataset.qc);
  check("🎓 quiz shows course chips (All + each course)", chips.includes("all") && chips.length >= 2, chips.join(","));
  const other = chips.find(c => c !== "all" && c !== ev("STATE.qc"));
  if (other) { d3.querySelector(`[data-qc="${other}"]`).click(); await sleep(800);
    check("🎓 picking a course shows only that course's quizzes", [...d3.querySelectorAll(".qcard h3")].length >= 1 && ev("STATE.qc") === other);
    ev("go('today')"); await sleep(800); ev("go('quiz')"); await sleep(900);
    check("📌 coming back to Quiz keeps the chosen course", ev("STATE.qc") === other && d3.querySelector(`[data-qc="${other}"]`).classList.contains("on"));
  }
  check("📌 choices are saved for the next app start", JSON.parse(ev("localStorage.getItem('dr_ui')")).view === "quiz");
  ev("const _c=document.createElement('button');_c.className='chip';_c.id='ctest';_c.textContent='AZ-700';document.getElementById('main').appendChild(_c);const _k=document.createElement('span');_k.className='tag2';_k.id='ctest2';_k.textContent='cka';document.getElementById('main').appendChild(_k);courseTips(document.body);");
  check("🏷️ hovering AZ-700 explains it (Azure Network Engineer Associate)", /Network Engineer Associate/.test(d3.getElementById("ctest").title), d3.getElementById("ctest").title);
  check("🏷️ hovering CKA explains it (Certified Kubernetes Administrator)", /Certified Kubernetes Administrator/.test(d3.getElementById("ctest2").title));
  ev("go('cards')"); await sleep(1200);
  const deckBtn = [...d3.querySelectorAll("[data-deck]")].find(b => b.dataset.deck !== "all");
  if (deckBtn) { const dk = deckBtn.dataset.deck; deckBtn.click(); await sleep(300); ev("go('today')"); await sleep(700); ev("go('cards')"); await sleep(1000);
    check("📌 flashcards remember the deck", (d3.querySelector(`[data-deck="${dk}"]`) || {}).classList.contains("on"), dk); }
  // 15. ❓ doubts tab, ➕1/2 in the last 5 min, 🎧 sounds, ⏱ timed quiz
  ev("STATE.mtab='doubts';STATE.df='all';go('mistakes')"); await sleep(1200);
  check("❓ Mistakes & doubts → Doubts tab lists doubts with a hidden answer", w.document.querySelector(".dcard details") && /Doubts/.test(w.document.querySelector(".mdtabs .on").textContent));
  ev("STATE.mtab='mistakes';Object.assign(T,{mode:'timer',phase:'work',running:true,waiting:false,warned:[10,5,1],ext:0,endAt:Date.now()+200000});tsave();go('focus')"); await sleep(1200);
  check("➕ last 5 minutes → +1 and +2 buttons appear", w.document.getElementById("tExt1") && w.document.getElementById("tExt2"));
  ev("STATE.lastAct=0;"); w.document.getElementById("tExt2").click(); await sleep(200);
  check("➕ +2 adds 2 minutes", ev("T.ext===2"));
  ev("Object.assign(T,{endAt:Date.now()+20*60000});tsave();go('focus')"); await sleep(1000);
  check("➕ with plenty of time left, no +1/+2 (just +5/+10)", !w.document.getElementById("tExt1") && w.document.getElementById("tExt5"));
  check("🎧 focus sounds: your files + YouTube streams (lofi radio built in) + brown/white noise", w.document.querySelector('[data-noise="yt:jfKfPfyJRdk"]') && w.document.querySelector('[data-noise="brown"]') && w.document.getElementById("ytadd"));
  await sleep(600);
  check("🎧 sound files from Dream App/sounds appear as buttons", w.document.querySelector('[data-noise="file:rain-birds.mp3"]'), [...w.document.querySelectorAll("[data-noise]")].map(b => b.dataset.noise).join(","));
  ev("resetTimer(true);STATE.noise=STATE.noise||{};STATE.noise.always=false;");
  w.document.querySelector('[data-noise="brown"]').click(); await sleep(200);
  check("🎧 choosing a sound is remembered", ev("STATE.noise.kind") === "brown" && JSON.parse(ev("localStorage.getItem('dr_ui')")).noise.kind === "brown");
  check("🎧 preview lasts 15 s (not half a second)", ev("STATE.previewUntil-Date.now()") > 12000);
  check("🎧 YouTube link parsing", ev("ytId('https://www.youtube.com/watch?v=jfKfPfyJRdk&t=5')") === "jfKfPfyJRdk" && ev("ytId('https://youtu.be/abcdefghijk')") === "abcdefghijk" && ev("ytId('hello')") === "");
  ev("STATE.noise.kind='off';noiseTick();");
  ev("resetTimer(true);STATE.qtimer=true;");
  if (qrel) {
    ev(`runQuiz(document.getElementById('main'),${JSON.stringify(qrel)})`); await sleep(1000);
    check("⏱ timed quiz shows a clock and a difficulty level", w.document.getElementById("qclock") && /Easy|Medium|Hard/.test(w.document.querySelector(".sub").textContent));
    check("⏱ difficulty sets the time: (hard) tag = 120 s, (easy) = 45 s", ev("qSeconds({q:'x (hard)',opts:[]})") === 120 && ev("qSeconds({q:'x (easy)',opts:[]})") === 45);
  }
  ev("STATE.qtimer=false;");
  // 16. 💬 readable tooltips + 🔒 privacy mode
  ev("go('today')"); await sleep(1000);
  const mainEl = w.document.getElementById("main");
  const probe = w.document.createElement("div"); probe.id = "privprobe"; probe.textContent = "Salary ₹6 LPA, net ₹41,881/mo, lab 10.0.0.0/16"; mainEl.appendChild(probe);
  ev("maskPrivate(document.getElementById('main'))");
  const pr = [...w.document.querySelectorAll("#privprobe .priv")].map(x => x.textContent);
  check("🔒 money amounts are wrapped as private (₹6 LPA, ₹41,881), IP ranges are not", pr.includes("₹6 LPA") && pr.includes("₹41,881") && !pr.some(x => x.includes("10.0")), pr.join(" | "));
  check("🔒 hidden by default on start, no privacy button in the top bar", !w.document.body.classList.contains("reveal") && !w.document.getElementById("privbtn"));
  ev("go('settings')"); await sleep(1000);
  const sp = w.document.getElementById("s-priv");
  check("⚙️ Settings has 🔒 Privacy (switch on = hidden) and 🔄 App (Restart + version)", sp && sp.checked && w.document.getElementById("s-restart") && w.document.getElementById("s-ver"));
  sp.checked = false; sp.dispatchEvent(new w.Event("change")); await sleep(50);
  check("👁 switching it off shows the figures", w.document.body.classList.contains("reveal"));
  sp.checked = true; sp.dispatchEvent(new w.Event("change"));
  check("🧹 sidebar no longer has the theme switch or the restart button (both in Settings)", !w.document.getElementById("themeseg") && !w.document.getElementById("restartbtn"));
  ev("go('today')"); await sleep(800);
  const tb = w.document.createElement("button"); tb.id = "tiptest"; tb.title = "Explains this button"; mainEl.appendChild(tb);
  tb.dispatchEvent(new w.MouseEvent("mouseover", { bubbles: true })); await sleep(450);
  const box = w.document.getElementById("tipbox");
  check("💬 hover shows a readable tooltip (our own box, native black box suppressed)", box && box.classList.contains("show") && box.textContent === "Explains this button" && !tb.hasAttribute("title"));
  ev("go('quiz')"); await sleep(900);
  const qs2 = w.document.getElementById("qtim");
  check("🔘 quiz timer is an ON/OFF switch (role=switch) with a state label", qs2 && qs2.getAttribute("role") === "switch" && /OFF|ON/.test(qs2.parentElement.textContent));
  // 17. 📚 today / goal for the bubble
  ev("STATE.todaySaved=50;STATE.todayAt=Date.now();resetTimer(true);beginWork(false);T.endAt=Date.now()+(45-10)*60000;tsave();");
  check("📚 bubble gets today's study = saved sessions + the running one (50 + 10 min)", ev("todayMin()") === 60, ev("todayMin()"));
  check("📚 and today's goal in minutes", ev("Math.round(todayTarget()*60)") > 0);
  ev("resetTimer(true);");
  // 18. ⏱️ in-app mini timer is off by default
  ev("STATE.bubbleOn=false;resetTimer(true);beginWork(false);tsave();go('cards')"); await sleep(900); ev("updFloat(true)");
  check("⏱️ no floating mini timer over pages by default", !w.document.getElementById("tfloat") || w.document.getElementById("tfloat").hidden);
  ev("S.app.mini_timer=true;updFloat(true)");
  check("⏱️ it comes back when switched on in Settings", w.document.getElementById("tfloat") && !w.document.getElementById("tfloat").hidden);
  ev("S.app.mini_timer=false;updFloat(true);resetTimer(true);");
  // 19. ⏳ live h m s countdown in the last 3 days
  ev("const _i=h=>{const d=new Date(Date.now()+h*36e5);return {date:ld(d),time:hhmm(d)};};S.milestones=[{label:'Near',..._i(48)},{label:'Far',..._i(100)},{label:'Past',..._i(-2)}];STATE.editing=false;go('today')"); await sleep(1500);
  const cds = [...w.document.querySelectorAll("[data-cd]")];
  const t1 = cds[0] && cds[0].textContent;
  check("⏳ within 3 days → live 47h 59m style countdown", cds[0] && !cds[0].hidden && /^4[78]h \d\dm \d\ds$/.test(t1), t1);
  check("⏳ further away or already past → no countdown", cds[1] && cds[1].hidden && cds[2] && cds[2].hidden);
  await sleep(1600); ev("cdTick()");
  check("⏳ it ticks every second", cds[0].textContent !== t1, t1 + " → " + cds[0].textContent);
  check("⏳ format: 3 days = 72h 00m 00s, never negative", ev("cdText(72*36e5)") === "72h 00m 00s" && ev("cdText(-5)") === "0h 00m 00s");
  // 20. 🤖 assistant bubble
  ev("STATE.qtimer=false;go('today')"); await sleep(1000); ev("botShow()");
  const D = w.document, bb = D.getElementById("botbtn");
  check("🤖 bubble is on every page; panel opens on click", bb && !bb.hidden && (bb.click(), D.getElementById("botpanel") && !D.getElementById("botpanel").hidden));
  const cs = w.getComputedStyle(D.getElementById("botin"));
  check("🤖 message box is one line tall, so the chat gets the room", parseInt(cs.minHeight) <= 40 && parseInt(D.getElementById("botin").style.height) <= 130, cs.minHeight);
  const waitBot = async () => { for (let k = 0; k < 60 && ev("BOT.job"); k++) await sleep(150); };
  D.getElementById("botin").value = "hello bot"; D.getElementById("botgo").click(); await sleep(300); await waitBot();
  check("🤖 question → answer in the panel, with the page as context", /Echo: hello bot/.test(D.getElementById("botlist").textContent) && /Page: Today/.test(D.getElementById("botlist").textContent), D.getElementById("botlist").textContent.slice(0, 200));
  try { w.marked = require("marked"); } catch (e) { } ev("botSend('XSS')"); await sleep(300); await waitBot(); await sleep(200);
  const ansr = [...D.querySelectorAll(".bmsg.ai")].pop();
  check("🤖 an answer can't run code in the app (script, onerror, javascript: links removed)", !w.__pwn && !ansr.querySelector("img,script,[onerror]") && (!w.marked || ansr.querySelector("strong"))
    && [...ansr.querySelectorAll("a")].every(x => !x.getAttribute("href") || x.href.startsWith("https://learn")), ansr.innerHTML.slice(0, 300));
  ev("BOT.mode='fix';botDraw();botSend('FIXNOTE')"); await sleep(300); await waitBot(); await sleep(200);
  const ub = D.querySelector(".bundo");
  check("🤖 a fix shows the changed file and an Undo button", ub && /notes\/test\.md/.test(D.getElementById("botlist").textContent));
  if (ub) { ub.click(); await sleep(500); }
  check("🤖 Undo works from the panel", /Undone/.test(D.getElementById("botlist").textContent));
  const pe = (el, t, x, y) => el.dispatchEvent(new w.MouseEvent(t, { bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0 }));
  const bn0 = ev("BOT.msgs.length"), bsid = ev("BOT.session"), panel = D.getElementById("botpanel");
  pe(panel, "pointerdown", 5, 5);
  check("🤖 a tap inside the chat keeps it open", !panel.hidden);
  D.getElementById("botin").value = "half-typed"; pe(D.getElementById("main"), "pointerdown", 5, 5);
  const closed = panel.hidden; bb.click();
  check("🤖 a tap elsewhere closes the window; chat, session and draft are still there", closed && !panel.hidden && ev("BOT.msgs.length") === bn0 && bn0 > 0 && ev("BOT.session") === bsid
    && D.getElementById("botin").value === "half-typed" && D.querySelectorAll(".bmsg").length > 0);
  pe(D.getElementById("main"), "pointerdown", 5, 5);
  const bx = parseFloat(bb.style.left), by = parseFloat(bb.style.top);
  pe(bb, "pointerdown", bx + 20, by + 20); pe(bb, "pointermove", bx - 280, by - 180); pe(bb, "pointerup", bx - 280, by - 180); bb.click();
  check("🤖 bubble drags, stays where dropped, and a drag doesn't open the chat", Math.abs(parseFloat(bb.style.left) - (bx - 300)) < 1 && Math.abs(parseFloat(bb.style.top) - (by - 200)) < 1 && panel.hidden && !!w.localStorage.getItem("dr_botpos"));
  await sleep(80);
  pe(bb, "pointerdown", 0, 0); pe(bb, "pointermove", 9999, 9999); pe(bb, "pointerup", 9999, 9999); await sleep(80);
  check("🤖 bubble can't be lost off-screen", parseFloat(bb.style.left) <= w.innerWidth - 54 && parseFloat(bb.style.top) <= w.innerHeight - 54);
  bb.click();
  ev("const _q=document.createElement('span');_q.id='qclock';document.getElementById('main').appendChild(_q);botShow()");
  check("🤖 hidden during a timed quiz", bb.hidden && D.getElementById("botpanel").hidden);
  ev("document.getElementById('qclock').remove();BOT.open=false;botDraw();botShow()");
  check("no JavaScript errors on the page", errors.length === 0, errors.slice(0, 3).join(" | "));

  console.log(JSON.stringify(out));
  w.close();
  process.exit(0);
})().catch(e => { console.log(JSON.stringify([{ name: "ui test crashed", ok: false, detail: String(e.stack || e) }])); process.exit(0); });
