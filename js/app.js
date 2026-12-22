/* Probst's Posse — renders the draft tracker from data/*.json.
   Scoring lives here so the JSON only ever stores facts about the season. */

(function () {
  "use strict";

  const REFRESH_MS = 5 * 60 * 1000;
  // While the episode-night watcher is running, new statuses can land at any minute
  const LIVE_REFRESH_MS = 60 * 1000;
  // After a failed load, try again soon
  const RETRY_MS = 30 * 1000;
  // Give up on a request that never answers, so the next try can start
  const DATA_TIMEOUT_MS = 20 * 1000;
  const API_TIMEOUT_MS = 8 * 1000;
  // GitHub allows 60 anonymous API calls an hour per network, shared by everyone on it
  const SYNC_POLL_MS = 5 * 60 * 1000;
  // An ordinary check takes a minute or two; a sync run older than this is the watcher
  const WATCHER_AGE_MS = 4 * 60 * 1000;
  const RUNS_API = "https://api.github.com/repos/dylanl280/probstsposse/actions/workflows/site.yml/runs";

  const STATUS = {
    active: { label: "Still in the game", tone: "active", out: false },
    voted_out: { label: "Voted out", tone: "out", out: true, spoken: true },
    jury: { label: "Jury member", tone: "out", out: true, spoken: true },
    medevac: { label: "Medically evacuated", tone: "warn", out: true },
    quit: { label: "Quit", tone: "warn", out: true },
    finalist: { label: "Final three", tone: "gold", out: false },
    winner: { label: "Sole Survivor", tone: "gold", out: false },
    unknown: { label: "Pick not found", tone: "warn", out: false },   // see unknownPick
  };

  const TRIBE_COLORS = {
    yellow: { color: "var(--toka-yellow)", ink: "#1d1a0a" },
    purple: { color: "var(--savu-purple)", ink: "#fff" },
    pink: { color: "var(--dina-pink)", ink: "#fff" },
    blue: { color: "var(--tovuto-blue)", ink: "#fff" },
  };

  let state = { cast: null, draft: null, rows: null, castFilter: "all", loaded: "", lastChecked: null, live: false, notice: "",
    seasons: null, archive: null };   // archive: the entry from data/seasons.json being shown, if any

  // ?season=51 shows that season's saved draft instead of the current one
  const wantedSeason = new URLSearchParams(location.search).get("season");

  // js/fx.js is optional polish: if it failed to load, everything still renders
  const FX = window.PosseFX || null;
  if (!FX) document.documentElement.classList.remove("fx");
  // js/council.js is optional too: without it the Boot Order is a plain list
  const Council = window.PosseCouncil && window.PosseCouncil.supported ? window.PosseCouncil : null;
  // Set to " reveal" during a full render, so fresh cards animate in as they scroll into view
  let reveal = "";

  // ---------- helpers ----------
  const $ = (id) => document.getElementById(id);

  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    })[ch]);
  }

  const slug = (s) => String(s).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

  function statusOf(c) {
    return STATUS[c.status] || STATUS.active;
  }

  function tribeStyle(tribeId) {
    const tribe = state.cast.tribes[tribeId] || {};
    const t = TRIBE_COLORS[tribe.color] || { color: "var(--merge-teal)", ink: "#fff" };
    return `--tribe-color:${t.color};--tribe-ink:${t.ink}`;
  }

  function tribeName(tribeId) {
    return (state.cast.tribes[tribeId] || {}).name || tribeId;
  }

  function tribeTag(tribeId) {
    return `<span class="tribe-tag" style="${tribeStyle(tribeId)}">${esc(tribeName(tribeId))}</span>`;
  }

  /** How many castaways this one outlasted: higher = finished higher. Drives the tiebreakers. */
  function longevity(c) {
    const n = state.cast.castaways.length;
    if (c.status === "winner") return n - 1;
    if (c.status === "finalist") {
      // The jury vote separates the losing finalists: the runner-up beats the
      // 2nd runner-up. A tied vote ("co-runner-up") leaves the two level.
      const f = (c.finish || "").toLowerCase();
      if (/\b(2nd|second|3rd|third)\b/.test(f)) return n - 3;
      if (/\bco-?\s*runner/.test(f)) return n - 2.5;
      return n - 2;
    }
    if (!statusOf(c).out) return n - 1;
    return (c.bootOrder || 1) - 1;
  }

  function seasonOver() {
    return state.cast.castaways.some((c) => c.status === "winner");
  }

  function pickedBy(castawayId) {
    return state.draft.players.filter((p) => p.finalThree.includes(castawayId));
  }

  const NO_PHOTO = "data:image/svg+xml," + encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" fill="#3a4640"/>`
    + `<text x="50" y="69" font-family="sans-serif" font-size="54" text-anchor="middle" fill="#d8c6a0">?</text></svg>`);

  /** Stands in for a pick that isn't in the cast, so a typo in draft.json can't stop the page drawing. */
  function unknownPick(id) {
    return { id, name: id, shortName: id || "No pick", photo: NO_PHOTO, status: "unknown" };
  }

  /** A sentence for each pick in draft.json that doesn't match a castaway. */
  function pickProblems() {
    const ids = new Set(state.cast.castaways.map((c) => c.id));
    return state.draft.players.flatMap((p) =>
      [...new Set([p.winner, ...p.finalThree])].filter((id) => !ids.has(id)).map((id) =>
        `${p.name}'s pick “${id ?? ""}” isn't in the cast, so the standings may be wrong. Check the spelling in ${dataFolder()}draft.json.`));
  }

  function statusPill(c) {
    const s = statusOf(c);
    return `<span class="status status--${s.tone}">${esc(s.label)}</span>`;
  }

  function spokenLine(c) {
    return statusOf(c).spoken
      ? `<div class="castaway__spoken">${torchSvg(false)}<span>The tribe has spoken.</span></div>` : "";
  }

  function outDetail(c) {
    if (!statusOf(c).out) return "";
    const bits = [];
    if (c.episodeOut) bits.push(`Episode ${c.episodeOut}`);
    if (c.day) bits.push(`Day ${c.day}`);
    return bits.join(" · ");
  }

  /** A castaway's placement, for display. Text that Wikipedia struck through is
      dropped, along with any other markup left in the cell. */
  function finishText(c) {
    const text = String(c.finish || "")
      .replace(/<(s|del|strike)\b[^>]*>[\s\S]*?<\/\1>/gi, " ")
      .replace(/<[^>]*>/g, " ")
      .replace(/\s+/g, " ")
      .trim();
    return text || statusOf(c).label;
  }

  /** Photo + name + status block used across the page. */
  function castawayBlock(c, { meta = "", showTribe = false, photoOnly = false } = {}) {
    const s = statusOf(c);
    const classes = ["castaway"];
    if (s.out) classes.push("is-out");
    if (c.status === "winner") classes.push("is-winner");
    const badge = s.out && outDetail(c)
      ? `<span class="castaway__badge">${esc(outDetail(c))}</span>` : "";
    const photo = `
        <div class="castaway__photo">
          <img src="${esc(c.photo)}" alt="${esc(c.name)}" loading="lazy" width="300" height="300">
          ${badge}
        </div>`;
    if (photoOnly) {
      return `<div class="${classes.join(" ")}" style="${tribeStyle(c.tribe)}">${photo}</div>`;
    }
    return `
      <div class="${classes.join(" ")}" style="${tribeStyle(c.tribe)}">
        ${photo}
        <div class="castaway__name">${esc(c.shortName)}</div>
        ${statusPill(c)}
        ${spokenLine(c)}
        ${showTribe ? tribeTag(c.tribe) : ""}
        ${meta ? `<div class="castaway__meta">${meta}</div>` : ""}
      </div>`;
  }

  /** Tiki torch: flame on top when lit, a wisp of smoke when snuffed.
      `index` is its place in a row of torches, so they light one after another. */
  function torchSvg(lit, index = 0, snuffing = false) {
    const fire = `<g class="torch__fire"><g class="torch__flame">
           <path class="torch__flame-outer" d="M10 1C13.8 5.6 15.6 8.6 15.1 11.6C14.6 14.4 12.6 15.8 10 15.8S5.4 14.4 4.9 11.6C4.5 9 6.6 7.2 7.6 4.6C8.3 6.4 9.2 7 9.8 7.3C10.4 5.4 10.3 3.2 10 1Z"/>
           <path class="torch__flame-inner" d="M10 7.6C11.8 9.8 12.7 11.2 12.4 12.8C12.1 14.2 11.2 14.9 10 14.9S7.9 14.2 7.6 12.8C7.3 11.2 8.6 9.8 10 7.6Z"/>
         </g></g>`;
    const smoke = `<path class="torch__smoke" d="M10 14.5C8.2 12.4 11.8 10.6 10 8.2C8.6 6.4 11.2 4.6 10.2 2.2"/>`;
    const top = snuffing ? fire + smoke : lit ? fire : smoke;
    const cls = snuffing ? "torch torch--snuffing" : lit ? "torch" : "torch is-snuffed";
    return `<svg class="${cls}" viewBox="0 0 20 44" style="--t:${index}" aria-hidden="true">
      ${top}
      <path class="torch__head" d="M4.2 15.4H15.8L13.8 23.6H6.2Z"/>
      <path class="torch__wrap" d="M4.9 18.2H15.1M5.6 21H14.4M7.4 15.6L9 23.4M12.6 15.6L11 23.4"/>
      <path class="torch__pole" d="M8.6 23.4H11.4L10.8 43.4H9.2Z"/>
    </svg>`;
  }

  /** The finalists aren't "still in" once the season has been decided. */
  function picksLeft(alive) {
    return `${alive} of 3 picks ${seasonOver() ? "made the final three" : "still in"}`;
  }

  function torches(alive) {
    let html = `<span class="torches" role="img" aria-label="${picksLeft(alive)}">`;
    for (let i = 0; i < 3; i++) html += torchSvg(i < alive, i);
    return html + `<span class="torches__label" aria-hidden="true">${alive}/3</span></span>`;
  }

  // ---------- scoring ----------
  function computeStandings() {
    const byId = Object.fromEntries(state.cast.castaways.map((c) => [c.id, c]));
    const over = seasonOver();

    const rows = state.draft.players.map((p) => {
      const picks = p.finalThree.map((id) => byId[id]).filter(Boolean);
      const winnerPick = byId[p.winner];
      return {
        player: p,
        picks,
        winnerPick,
        alive: picks.filter((c) => !statusOf(c).out).length,
        points: picks.filter((c) => c.status === "finalist" || c.status === "winner").length,
        champion: winnerPick && winnerPick.status === "winner",
        tiebreak: winnerPick ? longevity(winnerPick) : 0,
        // Second tiebreaker: how deep all three picks went, combined
        depth: picks.reduce((sum, c) => sum + longevity(c), 0),
      };
    });

    const anyChampion = rows.some((r) => r.champion);
    const keys = (r) => over
      ? [anyChampion && r.champion ? 1 : 0, r.points, r.tiebreak, r.depth]
      : [r.alive, r.tiebreak];

    rows.sort((a, b) => {
      const ka = keys(a), kb = keys(b);
      for (let i = 0; i < ka.length; i++) if (ka[i] !== kb[i]) return kb[i] - ka[i];
      return a.player.name.localeCompare(b.player.name);
    });

    // Equal keys share a rank: mid-season while winner picks are still alive,
    // or after the finale only if every tiebreaker comes out dead level
    rows.forEach((r, i) => {
      const prev = rows[i - 1];
      r.rank = prev && keys(prev).join() === keys(r).join() ? prev.rank : i + 1;
    });
    rows.forEach((r) => {
      r.tied = rows.filter((o) => o.rank === r.rank).length > 1;
    });
    if (over && !anyChampion && rows.length) rows[0].champion = rows[0].rank === 1 && !rows[0].tied;
    return rows;
  }

  function rankLabel(r) {
    if (r.champion && seasonOver()) return "🏆 Champion";
    return `${r.tied ? "T-" : ""}${r.rank}`;
  }

  function ordinal(n) {
    const s = ["th", "st", "nd", "rd"], v = n % 100;
    return n + (s[(v - 20) % 10] || s[v] || s[0]);
  }

  // ---------- renderers ----------
  /** `animate` replays the entrance and counts the numbers up (full renders only). */
  function renderHero(animate) {
    const cast = state.cast.castaways;
    const remaining = cast.filter((c) => !statusOf(c).out).length;
    const activeTribes = new Set(cast.filter((c) => !statusOf(c).out).map((c) => c.tribe)).size;
    // Screen readers get the real number; only the visible copy counts up
    const count = (n) => `<span class="visually-hidden">${n}</span><span data-count="${n}" aria-hidden="true">${n}</span>`;
    const sole = cast.find((c) => c.status === "winner");
    const champion = (state.rows || []).find((r) => r.champion);
    const stats = [
      [count(state.cast.episodesAired), "Episodes aired"],
      // Once the season is decided, the headline is who won it and who won the draft
      ...(sole ? [
        [statWords(sole.shortName), "Sole Survivor"],
        [statWords(champion ? champion.player.name : "Tied"), "Draft champion"],
      ] : [
        [`${count(remaining)}<small class="stat__of"> / ${cast.length}</small>`, "Castaways left"],
        [count(activeTribes), activeTribes === 1 ? "Tribe (merged)" : "Tribes"],
      ]),
      syncStat(),
    ];
    const box = $("hero-stats");
    box.classList.toggle("is-entering", Boolean(animate));
    box.innerHTML = stats.map((stat, i) => `<div class="stat" style="--i:${i}">${statText(stat)}</div>`).join("");
    if (animate && FX) {
      box.querySelectorAll("[data-count]").forEach((el, i) => FX.countUp(el, 300 + i * 80));
    }
  }

  const NUMBER_WORDS = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve"];

  /** The titles and intros that name the season, so a new season needs no edits in index.html. */
  function renderSeasonText() {
    const { cast, archive } = state;
    const players = NUMBER_WORDS[state.draft.players.length] || String(state.draft.players.length);
    const summary = `${players} players, ${players.toLowerCase()} winner picks, one Sole Survivor.`;
    const wikipedia = `<a href="${esc(cast.source)}" rel="noopener">Wikipedia</a>`;
    document.title = archive ? `${archive.label} · Probst's Posse` : `Probst's Posse · ${cast.title} Draft`;
    $("hero-eyebrow").textContent = [cast.title, cast.location].filter(Boolean).join(" · ");
    $("hero-subtitle").textContent = archive
      ? `Final results of our ${cast.title} draft. ${summary}`
      : `${summary} Live standings for our ${cast.title} draft, updated after every Tribal Council.`;
    $("draft-lede").textContent = archive
      ? "Every player's winner pick and final three, and how they all finished."
      : "Every player's winner pick and final three, with live castaway status.";
    $("tribes-lede").textContent = archive
      ? "Every castaway, on the last tribe they belonged to. Those who left the game are shown in grey."
      : "Current tribe lineups. Castaways who have left the game are shown in grey.";
    $("cast-lede").textContent = `All ${cast.castaways.length} castaways of ${cast.title}.`;
    $("footer-updated").innerHTML = archive
      ? `Final results, saved after the finale. Data from ${wikipedia}.`
      : `Statuses sync automatically from ${wikipedia}`
        + (cast.lastUpdated ? ` · last change ${esc(formatTime(cast.lastUpdated))}` : "") + ".";
  }

  /** The nav link to the latest saved draft or, inside the archive, the way back out of it. */
  function renderSeasonLinks() {
    const { seasons, archive } = state;
    const url = (s) => `./?season=${encodeURIComponent(s.season)}`;
    const latest = seasons[seasons.length - 1];
    const link = $("archive-link");
    link.hidden = Boolean(archive) || !latest;
    if (latest) {
      link.href = url(latest);
      link.querySelector("span").textContent = latest.label;
    }
    $("current-link").hidden = !archive;
    $("archive-bar").hidden = !archive;
    if (!archive) return;
    const others = seasons.filter((s) => s !== archive).map((s) => `<a href="${esc(url(s))}">${esc(s.label)}</a>`);
    $("archive-bar").innerHTML = `
      <div class="container archive-bar__inner">
        <span><strong>${esc(archive.title)} archive</strong> · Final results</span>
        <span class="archive-bar__links">${others.join("")}<a href="./">Back to the current season <span aria-hidden="true">→</span></a></span>
      </div>`;
  }

  /** Names and dates are set smaller than the numbers, so they fit their box. */
  function statWords(text) {
    return `<span class="stat__words">${esc(text)}</span>`;
  }

  function statText([value, label]) {
    return `<div class="stat__value">${value}</div><div class="stat__label">${label}</div>`;
  }

  /** The last headline number: what the Wikipedia sync is up to. */
  function syncStat() {
    if (state.archive) return [statWords(formatDate(state.archive.finale)), "Finale"];
    if (!seasonOver()) {
      if (state.live) return [`<span class="live-dot"></span>Live`, "Checking every 5 min"];
      if (state.lastChecked) return [statWords(formatTime(state.lastChecked)), "Last checked"];
    }
    // Nothing left to check for, or GitHub hasn't said when the last check was
    return [statWords(formatTime(state.cast.lastUpdated)), "Last update"];
  }

  function formatTime(iso) {
    return iso
      ? new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
      : "—";
  }

  /** A date without a time, like "2026-12-16", in the visitor's own format. */
  function formatDate(day) {
    return new Date(day).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
  }

  function renderStandings(rows) {
    const over = seasonOver();
    $("standings-lede").textContent = over
      ? "Final results: champion first, then points, then whose winner pick finished higher."
      : "Ranked by picks still in the game, then by whose winner pick has lasted longest. Points are awarded at the finale.";

    // Phones only have room for four columns: mid-season the torches tell the story,
    // after the finale the points do
    const aliveCol = over ? "col-hide-sm" : "";
    const outcomeCol = over ? "" : "col-hide-sm";

    const body = rows.map((r, i) => {
      const w = r.winnerPick || unknownPick(r.player.winner);
      const wOut = statusOf(w).out;
      // The word "Champion" is for wide screens and screen readers; phones show the trophy
      const rank = r.champion && over
        ? `<span aria-hidden="true">🏆</span><span class="rank__word"> Champion</span>`
        : esc(rankLabel(r));
      const outcome = over
        ? `<span class="status status--${r.champion ? "gold" : "active"}">${r.points} pt${r.points === 1 ? "" : "s"}</span>`
        : wOut
          ? `<span class="status status--out">Playing for 2nd</span>`
          : r.winnerPick ? `<span class="status status--active">Winner pick alive</span>` : statusPill(w);
      return `
        <tr${r.champion && over ? ` class="is-champion"` : ""} data-key="${esc(slug(r.player.name))}" style="--d:${i * 60}ms">
          <td class="rank rank--${r.rank}">${rank}</td>
          <td><span class="player-name">${esc(r.player.name)}</span></td>
          <td>
            <span class="mini-pick${wOut ? " is-out" : ""}" style="${tribeStyle(w.tribe)}">
              <img src="${esc(w.photo)}" alt="" width="40" height="40">
              <span>${esc(w.shortName)}</span>
            </span>
          </td>
          <td class="${aliveCol}">${torches(r.alive)}</td>
          <td class="${outcomeCol}">${outcome}</td>
        </tr>`;
    }).join("");

    $("standings-table").innerHTML = `
      <table class="standings__table">
        <thead><tr>
          <th scope="col">Rank</th>
          <th scope="col">Player</th>
          <th scope="col">Winner pick</th>
          <th scope="col" class="${aliveCol}">${over ? "Final three" : "Picks alive"}</th>
          <th scope="col" class="${outcomeCol}">${over ? "Points" : "Status"}</th>
        </tr></thead>
        <tbody>${body}</tbody>
      </table>`;
  }

  function renderDraft(rows) {
    const over = seasonOver();
    $("draft-grid").innerHTML = rows.map((r) => {
      const w = r.winnerPick || unknownPick(r.player.winner);
      const wOut = statusOf(w).out;
      const others = r.picks.filter((c) => c.id !== w.id);
      const f3 = [w, ...others].map((c) => castawayBlock(c, {
        meta: c.id === w.id ? "★ Winner pick" : "",
      })).join("");
      const egg = r.player.easterEgg
        ? `<figure class="easter-egg" aria-hidden="true">
             <img src="${esc(r.player.easterEgg)}" alt="" loading="lazy" width="600" height="800">
             <figcaption>${esc(r.player.name)}</figcaption>
           </figure>`
        : "";
      return `
        <article class="card player-card${egg ? " has-egg" : ""}${r.champion && over ? " is-champion" : ""}${reveal}">
          ${egg}
          <div class="player-card__head">
            <h3 class="player-card__name">${esc(r.player.name)}</h3>
            <span class="player-card__rank">${r.champion && over ? "🏆 Champion" : `${r.tied ? "Tied " : ""}${ordinal(r.rank)} place`}</span>
          </div>
          <div class="player-card__body">
            <div>
              <div class="label">Winner pick</div>
              <div class="winner-pick${wOut ? " is-out" : ""}">
                ${castawayBlock(w, { photoOnly: true })}
                <div class="winner-pick__info">
                  <div class="winner-pick__name">${esc(w.shortName)}</div>
                  ${statusPill(w)}
                  ${spokenLine(w)}
                  ${w.tribe ? tribeTag(w.tribe) : ""}
                  <div class="castaway__meta">${[w.occupation, w.hometown].filter(Boolean).map(esc).join(" · ")}</div>
                  ${wOut ? `<div class="castaway__meta">${esc(finishText(w))}${outDetail(w) ? " · " + esc(outDetail(w)) : ""}</div>` : ""}
                </div>
              </div>
            </div>
            <div>
              <div class="label">Final three</div>
              <div class="f3-grid">${f3}</div>
            </div>
          </div>
          <div class="player-card__foot">
            <span>${picksLeft(r.alive)}</span>
            <span>${over ? `<strong>${r.points}</strong> pt${r.points === 1 ? "" : "s"}` : torches(r.alive)}</span>
          </div>
        </article>`;
    }).join("");
  }

  function renderTribes() {
    const cast = state.cast.castaways;
    const order = [];
    cast.forEach((c) => { if (!statusOf(c).out && !order.includes(c.tribe)) order.push(c.tribe); });
    // The archive also shows the tribes with nobody left
    if (state.archive) {
      order.push(...Object.keys(state.cast.tribes).filter((t) => !order.includes(t) && cast.some((c) => c.tribe === t)));
    }

    $("tribes-grid").innerHTML = order.map((tribeId) => {
      const tribe = state.cast.tribes[tribeId] || {};
      const members = cast.filter((c) => c.tribe === tribeId);
      const active = members.filter((c) => !statusOf(c).out);
      const gone = members.filter((c) => statusOf(c).out).sort((a, b) => a.bootOrder - b.bootOrder);
      const colorClass = tribe.color ? ` tribe--${esc(tribe.color)}` : "";
      const wideClass = state.archive && active.length ? " tribe--wide" : "";
      const meta = [
        active.length && `${active.length} ${seasonOver() ? "in the final three" : "remaining"}`,
        gone.length && `${gone.length} out`,
        tribe.meaning,
      ].filter(Boolean).join(" · ");
      return `
        <article class="card tribe${colorClass}${wideClass}${reveal}" style="${tribe.color ? "" : tribeStyle(tribeId)}">
          <div class="tribe__head">
            <h3 class="tribe__title">${esc(tribeName(tribeId))}</h3>
            <div class="tribe__meta">${esc(meta)}</div>
          </div>
          <div class="tribe__body">
            ${[...active, ...gone].map((c) => castawayBlock(c)).join("")}
          </div>
        </article>`;
    }).join("");
  }

  function renderBootOrder() {
    const out = state.cast.castaways
      .filter((c) => statusOf(c).out)
      .sort((a, b) => a.bootOrder - b.bootOrder);
    const open = Council ? (c) => `<button class="boot__btn" type="button" data-council="${esc(c.id)}">` : () => `<div class="boot__btn">`;
    const close = Council ? "</button>" : "</div>";
    $("boot-list").innerHTML = out.length
      ? out.map((c) => `
          <li class="card boot${reveal}" style="${tribeStyle(c.tribe)}">
            ${open(c)}
              <span class="boot__num">${c.bootOrder}</span>
              <img class="boot__photo" src="${esc(c.photo)}" alt="" width="56" height="56" loading="lazy">
              <span class="boot__text">
                <span class="boot__name">${esc(c.shortName)}</span>
                <span class="boot__detail">${esc(finishText(c))}</span>
                <span class="boot__detail">${esc([outDetail(c), tribeName(c.tribe)].filter(Boolean).join(" · "))}</span>
                ${Council ? `<span class="visually-hidden">Replay the torch snuffing</span>` : ""}
              </span>
              ${torchSvg(false, 0, true)}
            ${close}
          </li>`).join("")
      : `<li class="card empty">No one has been voted out yet.</li>`;
  }

  function renderCastFilters() {
    const cast = state.cast.castaways;
    // Starting tribes first, then any formed by a swap or merge
    const tribes = [...new Set([...cast.map((c) => c.originalTribe), ...cast.map((c) => c.tribe)])];
    const filters = [["all", "All"], ["in", seasonOver() ? "Final three" : "Still in"], ["out", "Out"],
      ...tribes.map((t) => [`tribe:${t}`, tribeName(t)])];
    $("cast-filters").innerHTML = filters.map(([key, label]) =>
      `<button class="chip" type="button" data-filter="${esc(key)}" aria-pressed="${state.castFilter === key}">${esc(label)}</button>`).join("");
  }

  function renderCast() {
    const f = state.castFilter;
    const list = state.cast.castaways.filter((c) => {
      if (f === "in") return !statusOf(c).out;
      if (f === "out") return statusOf(c).out;
      if (f.startsWith("tribe:")) return c.originalTribe === f.slice(6) || c.tribe === f.slice(6);
      return true;
    });
    $("cast-grid").innerHTML = list.map((c) => {
      const drafted = pickedBy(c.id);
      const draftLine = drafted.length
        ? `Drafted by ${drafted.map((p) => esc(p.name) + (p.winner === c.id ? " ★" : "")).join(", ")}`
        : "Undrafted";
      return `<div class="card cast-card${reveal}" style="--vt:cast-${esc(c.id)}">${castawayBlock(c, {
        showTribe: true,
        meta: `${c.age} · ${esc(c.occupation)}<br>${esc(c.hometown)}<br><em>${draftLine}</em>`,
      })}</div>`;
    }).join("");
  }

  function renderAll() {
    const rows = computeStandings();
    // The first render of a visit animates everything in. A live update does not
    // replay entrances: the standings rows glide to their new places instead
    const isUpdate = Boolean(state.rows);
    state.rows = rows;
    reveal = FX && !isUpdate ? " reveal" : "";
    const settle = FX && isUpdate ? FX.trackRows("#standings-table tbody tr[data-key]") : null;
    $("standings-table").classList.toggle("is-entering", !isUpdate);
    renderSeasonText();
    renderHero(!isUpdate);
    renderStandings(rows);
    renderDraft(rows);
    renderTribes();
    renderBootOrder();
    renderCastFilters();
    renderCast();
    reveal = "";
    if (FX) FX.scan();
    if (settle) settle();
    celebrate(rows);
  }

  // ---------- Tribal Council: who has this visitor not seen leave yet? ----------
  function bootsInOrder() {
    return state.cast.castaways.filter((c) => statusOf(c).out && c.bootOrder)
      .sort((a, b) => a.bootOrder - b.bootOrder);
  }

  let seenBoots = null;   // copy in memory, for browsers where storage is unavailable

  /** Ids of the exits this visitor has already been shown, or null on a first visit. */
  function savedBoots(key, out) {
    try {
      const saved = JSON.parse(localStorage.getItem(key));
      if (Array.isArray(saved)) return saved;
      // Until December 2026 this was only the number of the latest exit
      if (typeof saved === "number") return out.filter((c) => c.bootOrder <= saved).map((c) => c.id);
    } catch (e) { /* storage unavailable or unreadable */ }
    return seenBoots;
  }

  /** Castaways eliminated since this visitor last looked, oldest first. Records them
      as seen straight away and never forgets one, so a ceremony can't play twice even
      if Wikipedia takes an exit back for a while. A first visit returns none: the back
      catalogue is not replayed. */
  function unseenBoots() {
    const out = bootsInOrder();
    const key = `posse:s${state.cast.season}:seenBoot`;
    const seen = savedBoots(key, out);
    seenBoots = [...new Set([...(seen || []), ...out.map((c) => c.id)])];
    try {
      localStorage.setItem(key, JSON.stringify(seenBoots));
    } catch (e) { /* storage unavailable: remembered for this visit only */ }
    if (!seen) return [];
    const fresh = out.filter((c) => !seen.includes(c.id));
    // Back after a long break: only the most recent exit plays
    return fresh.length > 2 ? fresh.slice(-1) : fresh;
  }

  /** ?council=latest or ?council=<castaway id> plays a ceremony on load (for previews). */
  function councilFromUrl() {
    const want = new URLSearchParams(location.search).get("council");
    if (!want) return [];
    const out = bootsInOrder();
    const c = want === "latest" ? out[out.length - 1] : out.find((x) => x.id === want);
    return c ? [c] : [];
  }

  function councilData(c) {
    const s = statusOf(c);
    return {
      name: c.name,
      shortName: c.shortName,
      photo: c.photo,
      finish: finishText(c),
      detail: outDetail(c),                                   // "Episode 7 · Day 14"
      line: s.spoken ? "The tribe has spoken." : `${s.label}.`, // medevac and quit get their own line
      style: tribeStyle(c.tribe),
    };
  }

  /** Confetti for the draft champion, once per visit. */
  function celebrate(rows) {
    if (!FX || state.celebrated || !seasonOver() || !rows.some((r) => r.champion)) return;
    state.celebrated = true;
    setTimeout(FX.confetti, 900);
  }

  // ---------- data loading ----------
  async function fetchText(url, timeout) {
    const stop = new AbortController();
    const giveUp = setTimeout(() => stop.abort(), timeout);
    try {
      const res = await fetch(url, { cache: "no-store", signal: stop.signal });
      if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
      return await res.text();
    } finally {
      clearTimeout(giveUp);
    }
  }

  /** What the Wikipedia sync is up to, from GitHub's public API: when it last
      finished a check, and whether the episode-night watcher is running now. */
  async function fetchSyncStatus() {
    try {
      const { workflow_runs: runs = [] } = JSON.parse(await fetchText(`${RUNS_API}?per_page=30`, API_TIMEOUT_MS));
      const syncs = runs.filter((r) => r.display_title !== "Deploy site");
      const live = syncs.some((r) => r.status === "in_progress"
        && Date.now() - Date.parse(r.run_started_at || r.created_at) > WATCHER_AGE_MS);
      const done = syncs.find((r) => r.status === "completed" && r.conclusion === "success");
      return { live, checked: done ? done.updated_at : null };
    } catch (e) {
      return null;
    }
  }

  let syncCache = null, syncAt = 0;

  /** fetchSyncStatus, rationed to stay well inside GitHub's anonymous rate limit. */
  async function syncStatus() {
    if (syncAt && Date.now() - syncAt < SYNC_POLL_MS) return syncCache;
    syncAt = Date.now();
    const fresh = await fetchSyncStatus();
    if (fresh) syncCache = { ...fresh, at: syncAt };
    // After a long stretch without news, stop claiming the watcher is live
    else if (syncCache && syncAt - syncCache.at > 4 * SYNC_POLL_MS) syncCache = { ...syncCache, live: false };
    return syncCache;
  }

  /** Brings the "Live" / "Last checked" number up to date, without redrawing the rest. */
  async function updateSync() {
    const sync = await syncStatus();
    if (!sync) return;
    const before = String(syncStat());
    state.live = sync.live;
    state.lastChecked = sync.checked || state.lastChecked;
    if (String(syncStat()) !== before) $("hero-stats").lastElementChild.innerHTML = statText(syncStat());
  }

  function notice(...lines) {
    const html = lines.map((line) => `<div class="notice">${esc(line)}</div>`).join("");
    if (html === state.notice) return;   // screen readers would announce it again
    state.notice = html;
    $("error").innerHTML = html;
  }

  const dataFolder = () => (state.archive ? state.archive.path : "data/");

  /** The saved drafts, from data/seasons.json. */
  async function loadSeasons() {
    if (state.seasons) return;
    const { seasons } = JSON.parse(await fetchText(`data/seasons.json?t=${Date.now()}`, DATA_TIMEOUT_MS));
    state.archive = seasons.find((s) => String(s.season) === wantedSeason) || null;
    state.seasons = seasons;
    renderSeasonLinks();
  }

  /** Tells someone who followed a link to a season with no saved draft what they're looking at. */
  function seasonProblems() {
    if (!wantedSeason || state.archive || wantedSeason === String(state.cast.season)) return [];
    return [`There's no saved draft for that season, so this is the current one, ${state.cast.title}.`];
  }

  /** Puts new season data on the page, with a ceremony for anyone who has just left. */
  async function update(cast, draft) {
    const isUpdate = Boolean(state.rows);
    state.cast = cast;
    state.draft = draft;
    try {
      // Everyone in the archive left long ago: a ceremony plays there only when asked for
      let queue = Council && !state.archive ? unseenBoots() : [];
      if (Council && !isUpdate && !queue.length) queue = councilFromUrl();
      const show = () => Council.play(queue.map(councilData)).catch(() => {});
      // Live update: the ceremony first, then the standings change behind it
      if (queue.length && isUpdate) await show();
      renderAll();
      notice(...seasonProblems(), ...pickProblems());
      // First render: let the page arrive, then the ceremony
      if (queue.length && !isUpdate) setTimeout(show, 1400);
    } catch (err) {
      console.error(err);
      notice("Something in the season data is stopping this page from showing properly.");
    }
  }

  let loading = false, timer = 0;

  async function load() {
    // A saved season never changes, so it loads only once
    const done = () => Boolean(state.archive && state.cast);
    if (loading || done()) return;
    // Nobody is looking at a hidden tab: it catches up the moment it is shown again
    if (document.hidden && state.cast) return;
    loading = true;
    let next = RETRY_MS;
    try {
      const seasons = loadSeasons();
      // Only an archive link has to wait for the list; the current season works without it
      if (wantedSeason) await seasons;
      else seasons.catch((err) => console.error(err));
      const files = await Promise.all(["castaways", "draft"].map((name) =>
        fetchText(`${dataFolder()}${name}.json?t=${Date.now()}`, DATA_TIMEOUT_MS)));
      const loaded = files.join();
      if (loaded !== state.loaded) {
        await update(...files.map((text) => JSON.parse(text)));
        state.loaded = loaded;
      }
      // The page is drawn by now, so a slow answer from GitHub holds nothing up.
      // Once the season is decided there is nothing to ask
      if (seasonOver()) state.live = false;
      else await updateSync();
      // Check back sooner while the watcher is live
      next = state.live ? LIVE_REFRESH_MS : REFRESH_MS;
    } catch (err) {
      console.error(err);
      if (!state.cast) notice("Couldn't load the season data. Trying again in a moment.");
    } finally {
      loading = false;
      clearTimeout(timer);
      if (!done()) timer = setTimeout(load, next);
    }
  }

  // ---------- interactions ----------
  // Easter eggs: hover shows them on desktop (CSS); on touch screens a tap toggles them
  document.addEventListener("click", (e) => {
    if (matchMedia("(hover: hover)").matches) return;
    const card = e.target.closest(".player-card.has-egg");
    document.querySelectorAll(".player-card.egg-open").forEach((c) => {
      if (c !== card) c.classList.remove("egg-open");
    });
    if (card) card.classList.toggle("egg-open");
  });

  $("cast-filters").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-filter]");
    if (!btn) return;
    if (btn.dataset.filter === state.castFilter) return;
    state.castFilter = btn.dataset.filter;
    // Update the chips in place, so keyboard focus stays on the one just pressed
    $("cast-filters").querySelectorAll("[data-filter]").forEach((chip) => {
      chip.setAttribute("aria-pressed", String(chip.dataset.filter === state.castFilter));
    });
    // Where the browser supports it, the cards glide to their new places
    if (FX) FX.transition(renderCast, "vt-cast");
    else renderCast();
  });

  $("boot-list").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-council]");
    if (!btn || !Council) return;
    const c = state.cast.castaways.find((x) => x.id === btn.dataset.council);
    if (c) Council.play([councilData(c)], { opener: btn, manual: true });
  });

  if (Council) $("boot-hint").hidden = false;

  function applyTheme(theme) {
    if (theme) document.documentElement.dataset.theme = theme;
    else delete document.documentElement.dataset.theme;
    $("theme-toggle").setAttribute("aria-label", theme === "light" ? "Switch to the night theme" : "Switch to the day theme");
  }

  // The head script already applied the saved theme (or the ?theme= preview); this only sets the label
  applyTheme(document.documentElement.dataset.theme);

  $("theme-toggle").addEventListener("click", (e) => {
    const current = document.documentElement.dataset.theme === "light" ? "light" : "dark";
    const next = current === "dark" ? "light" : "dark";
    try { localStorage.setItem("theme", next); } catch (err) { /* storage unavailable */ }
    const apply = () => applyTheme(next);
    const transition = FX ? FX.transition(apply, "vt-theme") : (apply(), null);
    if (!transition) return;
    // The new theme spreads out from the toggle in a growing circle
    const box = e.currentTarget.getBoundingClientRect();
    const x = box.left + box.width / 2, y = box.top + box.height / 2;
    const radius = Math.hypot(Math.max(x, window.innerWidth - x), Math.max(y, window.innerHeight - y));
    transition.ready.then(() => {
      document.documentElement.animate(
        { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
        { duration: 550, easing: "cubic-bezier(0.2, 0.7, 0.2, 1)", pseudoElement: "::view-transition-new(root)" },
      );
    }).catch(() => { /* transition skipped */ });
  });

  // Footer switch: animations off or on, remembered on this device. It stays hidden
  // when the device itself asks for reduced motion: that setting always wins
  const motionToggle = $("motion-toggle");
  if (motionToggle && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    const off = document.documentElement.classList.contains("still");
    motionToggle.textContent = off ? "Turn animations on" : "Turn animations off";
    motionToggle.hidden = false;
    motionToggle.addEventListener("click", () => {
      try {
        if (off) localStorage.removeItem("posse:motion");
        else localStorage.setItem("posse:motion", "off");
      } catch (e) {
        motionToggle.hidden = true;   // nowhere to remember the choice
        return;
      }
      // The head script decides motion before first paint, so start the page again
      location.reload();
    });
  }

  load();
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") load();
  });
  // Pages restored from the back/forward cache pick up where they left off
  window.addEventListener("pageshow", (e) => {
    if (e.persisted) load();
  });
})();
