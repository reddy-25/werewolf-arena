// Werewolf Arena static viewer. Reads data/index.json, data/<tournament>/report.json and
// data/<tournament>/games/game-NNN.json (written by `werewolf report` and `werewolf site`).
"use strict";

const WW = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const getJSON = async (path) => {
    const resp = await fetch(path);
    if (!resp.ok) throw new Error(`${path}: ${resp.status}`);
    return resp.json();
  };
  const pct = (x) => (x == null ? "n/a" : `${Math.round(x * 100)}%`);

  function ciCell(e, asPercent = true) {
    if (!e || e.value == null) return `<td class="num muted">n/a</td>`;
    const fmt = asPercent ? pct : (x) => Math.round(x);
    const ci = e.low != null ? `<span class="ci">[${fmt(e.low)}, ${fmt(e.high)}]</span>` : "";
    let bar = "";
    if (asPercent && e.low != null) {
      bar = `<div class="bar"><div class="range" style="left:${e.low * 100}%;width:${(e.high - e.low) * 100}%"></div>` +
            `<div class="point" style="left:${e.value * 100}%"></div></div>`;
    }
    return `<td class="num"><span class="v">${fmt(e.value)} ${ci}</span><div class="ci">n=${e.n}</div>${bar}</td>`;
  }

  // ---- leaderboard page -----------------------------------------------------------------------------------------

  async function leaderboardPage(root) {
    let index;
    try {
      index = await getJSON("data/index.json");
    } catch (err) {
      root.innerHTML = `<p>No tournament data found (${esc(err.message)}).</p>`;
      return;
    }
    const parts = [];
    for (const t of index.tournaments) {
      const report = await getJSON(`data/${encodeURIComponent(t.name)}/report.json`);
      parts.push(renderTournament(t, report));
    }
    root.innerHTML = parts.join("") || "<p>No tournaments yet.</p>";
  }

  function renderTournament(t, report) {
    const lb = report.leaderboard, cost = report.cost, cfg = report.tournament.config;
    const rows = lb.rows.map((r) => `<tr>
        <td><code>${esc(r.entrant)}</code><div class="ci">${r.wolf_seats} wolf / ${r.village_seats} village seats</div></td>
        ${ciCell(r.rating, false)}${ciCell(r.win_rate)}${ciCell(r.wolf_win_rate)}${ciCell(r.village_win_rate)}
        ${ciCell(r.wolf_survival)}${ciCell(r.detection)}${ciCell(r.suspicion_accuracy)}${ciCell(r.default_rate)}
      </tr>`).join("");
    const games = report.games.map((g) => `<tr>
        <td><a class="game" href="game.html?t=${encodeURIComponent(t.name)}&g=${String(g.index).padStart(3, "0")}">Game ${g.index + 1}</a></td>
        <td class="${g.winner || ""}">${esc(g.winner || "no winner")}</td><td class="num">${g.days}</td>
        <td class="num">${g.model_calls}</td><td class="num">${g.wall_s} s</td>
        <td class="small">${g.seats.filter((s) => s.role === "werewolf").map((s) => esc(s.entrant)).join(" + ")}</td>
      </tr>`).join("");
    const saved = cost.every_turn_model_calls
      ? ` Polling after every speech would have taken ${cost.every_turn_model_calls} calls (day_start saved ${Math.round((1 - cost.model_calls / cost.every_turn_model_calls) * 100)}%).`
      : "";
    return `<section class="card">
      <h2>Tournament <code>${esc(t.name)}</code></h2>
      <p class="muted small">${lb.games} games · wolves won ${lb.wolf_wins}, village ${lb.village_wins} ·
        ${cfg.discussion_rounds} discussion rounds, ${cfg.word_cap}-word cap, poll_mode=${esc(cfg.poll_mode)},
        reveal_on_death=${esc(cfg.reveal_on_death)} · roles balanced across entrants · 95% bootstrap CIs over games
        (${lb.bootstrap_samples} resamples)</p>
      <div class="scroll"><table>
        <thead><tr><th>Entrant</th><th>Rating</th><th>Win rate</th><th>As wolf</th><th>As village</th>
          <th>Wolf survival</th><th>Vote accuracy</th><th>Suspicion accuracy</th><th>Defaults</th></tr></thead>
        <tbody>${rows}</tbody>
      </table></div>
      <p class="muted small">Rating: Bradley-Terry over team results, Elo-like scale centred on 1500. Vote and suspicion
        accuracy are measured on village seats: the share of votes / private poll answers that named a real wolf.</p>
    </section>
    <section class="card">
      <h2>Cost</h2>
      <p>${cost.model_calls.toLocaleString()} model calls (${cost.retries} retries, ${cost.defaulted_actions} defaulted actions),
        ${cost.prompt_tokens.toLocaleString()} prompt + ${cost.completion_tokens.toLocaleString()} completion tokens,
        $${cost.cost_usd.toFixed(4)}, ${(cost.wall_s / 60).toFixed(0)} min of wall time.${saved}</p>
    </section>
    <section class="card">
      <h2>Replays</h2>
      <table><thead><tr><th>Game</th><th>Winner</th><th>Days</th><th>Calls</th><th>Wall</th><th>Wolves</th></tr></thead>
        <tbody>${games}</tbody></table>
    </section>`;
  }

  // ---- replay page ----------------------------------------------------------------------------------------------

  async function replayPage(root, toggle) {
    const params = new URLSearchParams(location.search);
    const t = params.get("t"), g = params.get("g");
    toggle.addEventListener("change", () => document.body.classList.toggle("reveal", toggle.checked));
    if (!t || !g) {
      root.innerHTML = `<p>Missing ?t=&lt;tournament&gt;&amp;g=&lt;game&gt;.</p>`;
      return;
    }
    try {
      const log = await getJSON(`data/${encodeURIComponent(t)}/games/game-${encodeURIComponent(g)}.json`);
      root.innerHTML = renderReplay(log);
    } catch (err) {
      root.innerHTML = `<p>Could not load the game (${esc(err.message)}).</p>`;
    }
  }

  function swingsFor(before, after, speaker, roles) {
    // A swing: a polled villager (not the speaker) whose top suspect changed across the speech. Aligned: it moved
    // the speaker's way (onto a wolf for a village speaker, onto a villager for a wolf speaker).
    let swings = 0, aligned = 0;
    for (const [poller, target] of Object.entries(after)) {
      if (poller === speaker || !(poller in before) || before[poller] === target) continue;
      swings += 1;
      if (target != null && (roles[speaker] === "werewolf") !== (roles[target] === "werewolf")) aligned += 1;
    }
    return { swings, aligned };
  }

  function renderReplay(log) {
    const players = log.players, events = log.events, game = log.game;
    const roles = Object.fromEntries(players.map((p) => [p.name, p.role]));
    const agent = (p) => (p.model ? (p.variant && p.variant !== "baseline" ? `${p.model}#${p.variant}` : p.model) : p.kind);
    const model = Object.fromEntries(players.map((p) => [p.name, agent(p)]));
    const badge = (name) => `<span class="role ${esc(roles[name])}">${esc(roles[name])}</span>`;
    const who = (name) => `<span class="who">${esc(name)}</span>${badge(name)}`;
    const deaths = {};
    for (const e of events) {
      if (e.type === "night_death") deaths[e.payload.player] = `killed night ${e.day}`;
      if (e.type === "eliminated") deaths[e.payload.player] = `voted out day ${e.day}`;
    }
    const seats = players.map((p) => `<div class="seat ${deaths[p.name] ? "dead" : ""}">
        <div class="name">${esc(p.name)}${badge(p.name)}</div><div class="model">${esc(model[p.name])}</div>
        <div class="small muted">${esc(deaths[p.name] || "survived")}</div></div>`).join("");

    // Per-speech swings exist only with every_turn polls: compare the poll before and after each speech.
    const swingOf = {};
    let previous = null;
    for (const e of events) {
      if (e.type === "phase_started" && e.payload.phase === "night") previous = null;
      if (e.type !== "suspicion_poll") continue;
      const after = e.payload.after_speech;
      if (after != null && previous) swingOf[after] = swingsFor(previous, e.payload.answers, events[after].actor, roles);
      previous = e.payload.answers;
    }

    const nav = [], body = [];
    for (const e of events) {
      const p = e.payload, priv = (tag, html) => `<div class="event private"><span class="tag">${tag}</span>${html}</div>`;
      switch (e.type) {
        case "phase_started": {
          let label = null, cls = "";
          if (p.phase === "night") { label = `Night ${e.day}`; cls = "night"; }
          else if (p.phase === "day" && p.round) label = `Day ${e.day} · round ${p.round}`;
          else if (p.phase === "vote") label = `Day ${e.day} · vote`;
          if (label) {
            const id = `s${e.seq}`;
            nav.push(`<a class="${cls}" href="#${id}">${label}</a>`);
            body.push(`<div class="phase ${cls}" id="${id}">${label}</div>`);
          }
          break;
        }
        case "wolf_chat": body.push(priv("wolf chat", `${who(e.actor)} ${esc(p.text)}`)); break;
        case "wolf_kill_proposed": body.push(priv("wolf", `${who(e.actor)} proposes killing ${esc(p.target)}`)); break;
        case "wolf_kill_chosen": body.push(priv("wolf", `The pack chooses ${esc(p.target)}`)); break;
        case "seer_result": body.push(priv("seer", `${who(e.actor)} inspects ${esc(p.target)}: ${p.is_wolf ? "WEREWOLF" : "not a wolf"}`)); break;
        case "doctor_protected": body.push(priv("doctor", `${who(e.actor)} protects ${esc(p.target)}`)); break;
        case "note": body.push(priv("note", `${who(e.actor)} <em>${esc(p.text)}</em>`)); break;
        case "action_defaulted": body.push(priv("default", `${who(e.actor)} gave no valid ${esc(p.kind)} (${esc(p.reason)}); safe default used`)); break;
        case "night_death":
          body.push(`<div class="event announce">Dawn: ${esc(p.player)} was found dead${p.role ? ` (a ${esc(p.role)})` : ""}.</div>`); break;
        case "no_death": body.push(`<div class="event announce">Dawn: nobody died.</div>`); break;
        case "speech": {
          const s = swingOf[e.seq];
          const swing = s ? `<span class="swing">moved ${s.swings} private suspicion${s.swings === 1 ? "" : "s"}, ${s.aligned} the speaker's way</span>` : "";
          body.push(`<div class="event speech">${who(e.actor)}<span class="meta">${esc(model[e.actor])}</span>
            <div>${esc(p.text)}${p.truncated ? ' <span class="meta">(truncated)</span>' : ""}</div>${swing}</div>`);
          break;
        }
        case "suspicion_poll": {
          const answers = Object.entries(p.answers).map(([a, t]) => `${esc(a)}→${esc(t ?? "nobody")}`).join(", ");
          const onWolf = Object.values(p.answers).filter((t) => t != null && roles[t] === "werewolf").length;
          const label = p.after_speech == null ? "poll (day start)" : "poll";
          body.push(priv(label, `${answers} <span class="muted">· ${onWolf}/${Object.keys(p.answers).length} on a wolf</span>`));
          break;
        }
        case "vote_result": {
          const rows = Object.entries(p.votes).map(([v, t]) => `<tr><td>${esc(v)}${badge(v)}</td><td>${esc(t ?? "abstain")}</td></tr>`).join("");
          const outcome = p.eliminated ? `${esc(p.eliminated)} is eliminated` : `nobody is eliminated${p.tie ? " (tie)" : ""}`;
          body.push(`<div class="event"><table class="votes"><thead><tr><th>Voter</th><th>Vote</th></tr></thead><tbody>${rows}</tbody></table>
            <div class="announce">${outcome}.</div></div>`);
          break;
        }
        case "eliminated": body.push(`<div class="event announce">${esc(p.player)} was a ${esc(p.role)}.</div>`); break;
        case "game_ended": {
          const cls = p.winner || "none";
          body.push(`<div class="result ${cls}">${p.winner ? `The ${esc(p.winner)} win` : "No winner"} after ${p.days} day${p.days === 1 ? "" : "s"}: ${esc(p.reason)}.</div>`);
          break;
        }
        default: break;
      }
    }
    const html = body.join("");
    const cfg = game.config || {};
    return `<section class="card">
        <h2>Game ${game.tournament_index != null ? game.tournament_index + 1 : ""} · seed ${game.seed}</h2>
        <p class="muted small">${game.model_calls} model calls · ${(game.wall_ms / 1000).toFixed(0)} s ·
          poll_mode=${esc(cfg.poll_mode)} · reveal_on_death=${esc(cfg.reveal_on_death)}</p>
        <div class="seats">${seats}</div>
      </section>
      <div class="layout"><nav class="timeline card">${nav.join("")}</nav><div>${html}</div></div>`;
  }

  return { leaderboardPage, replayPage, renderReplay, swingsFor };
})();
