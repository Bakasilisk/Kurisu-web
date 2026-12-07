// Memory page (memory.html): manage Kurisu's notes. Like export.js this is
// plain fetch against the page's own /data/ routes, which forward to the bot
// with the signed-in user's id; every changing request carries
// X-Requested-With (the routes refuse it otherwise). Note text only ever
// reaches the DOM through textContent / input values, never innerHTML.

function initMemory(gid) {
  const root = document.getElementById("memory");
  if (!root) return;
  const base = `/guild/${gid}/data/memory`;
  const message = document.getElementById("memory-message");
  // A channel row's outcome shows in the row itself: the page-wide message
  // sits above the list and can be scrolled out of sight on a long one.
  const rowMessage = document.createElement("p");
  rowMessage.className = "form-message";
  rowMessage.setAttribute("role", "status");
  rowMessage.hidden = true;
  let target = message;

  function say(text, critical) {
    // One message at a time: whichever isn't speaking now goes quiet.
    for (const el of [message, rowMessage]) if (el !== target) el.hidden = true;
    target.textContent = text;
    target.classList.toggle("form-message-critical", !!critical);
    target.hidden = !text;
  }

  // -> {status, data}, or null after showing why the request got nowhere.
  async function send(method, url, body) {
    let resp;
    try {
      resp = await fetch(url, {
        method,
        headers: { "X-Requested-With": "fetch", "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (e) {
      say("Couldn't reach the server. Nothing was changed.", true);
      return null;
    }
    const contentType = resp.headers.get("content-type") || "";
    if (resp.redirected) {
      say("Session expired — reload the page.", true);
      return null;
    }
    if (!contentType.includes("application/json")) {
      say("Something went wrong on the server. Reload the page to see the current state.", true);
      return null;
    }
    let data = {};
    try { data = await resp.json(); } catch (e) { /* keep {} */ }
    return { status: resp.status, data };
  }

  // Shows the reason for a refused change; true if the request succeeded.
  function succeeded(result) {
    if (!result) return false;
    if (result.status >= 200 && result.status < 300) return true;
    const reasons = {
      403: "You're no longer permitted to manage this server's notes.",
      409: "She already has that note.",
      // The bot may have got the request before the connection gave up.
      502: "The bot didn't answer. Reload the page to see whether the change went through.",
      503: "The bot can't do that right now. Nothing was changed.",
    };
    let text = reasons[result.status];
    if (!text && result.data.error === "unknown note") text = "That note no longer exists — reload the page.";
    if (!text && result.data.error === "empty text") text = "That note is empty.";
    if (!text && result.data.error === "invalid about") text = "That isn't a user ID.";
    if (!text && result.data.error === "unknown channel") text = "That channel is no longer in the list — reload the page.";
    say(text || "That didn't work. Nothing was changed.", true);
    return false;
  }

  // --- On / off ---------------------------------------------------------
  // Two switches: memory itself, and (if the bot has it) listening in public
  // channels. Both rows are drawn from one state, because listening only
  // runs while memory is on, and after a change the bot's answer carries
  // both values as they now are.
  const memoryToggle = document.getElementById("memory-toggle");
  const listenToggle = document.getElementById("listen-toggle");
  const state = {
    enabled: memoryToggle.dataset.enabled === "true",
    listening: listenToggle ? listenToggle.dataset.enabled === "true" : null,
  };

  // [badge, badge class, hint] per state of a row.
  const MEMORY_LOOK = {
    on: ["On", "badge-good", "She reads her notes and takes new ones."],
    off: ["Off", "badge-neutral", "She neither reads nor takes notes. The existing ones are kept."],
  };
  const LISTEN_LOOK = {
    on: ["On", "badge-good", "Every few hours she reads the active public channels and may note something."],
    off: ["Off", "badge-neutral", "She only takes notes when someone talks to her."],
    paused: ["Paused", "badge-neutral", "Paused while memory is off."],
  };

  function drawRow(prefix, label, on, [badgeText, badgeClass, hint]) {
    document.getElementById(`${prefix}-toggle`).textContent = `Turn ${label} ${on ? "off" : "on"}`;
    const badge = document.getElementById(`${prefix}-state`);
    badge.textContent = badgeText;
    badge.className = `badge ${badgeClass}`;
    document.getElementById(`${prefix}-hint`).textContent = hint;
  }

  // The channel list (if the bot sends one) is dimmed while she listens
  // nowhere, but stays usable: exclusions can be set up beforehand.
  const channels = document.getElementById("listen-channels");
  const channelsHint = document.getElementById("channels-hint");

  // "Listen now" (if the bot can report on its runs): disabled while memory
  // or listening is off, and while a run is going on.
  const listenNow = document.getElementById("listen-now");
  const listenNowHint = document.getElementById("listen-now-hint");
  const listenLast = document.getElementById("listen-last");
  let listenRunning = !!listenNow && listenNow.dataset.state === "running";

  function drawListenNow() {
    if (!listenNow) return;
    const off = !state.enabled ? "memory" : !state.listening ? "listening" : null;
    listenNow.disabled = !!off || listenRunning;
    listenNow.textContent = listenRunning ? "Listening…" : "Listen now";
    listenNowHint.textContent = listenRunning
      ? "She is reading the last 6 hours. This can take a few minutes."
      : off
        ? `Needs ${off} to be on.`
        : "Reads the last 6 hours now (at most every 15 minutes).";
  }

  function drawSwitches() {
    drawRow("memory", "memory", state.enabled, MEMORY_LOOK[state.enabled ? "on" : "off"]);
    if (listenToggle) {
      const mode = !state.listening ? "off" : state.enabled ? "on" : "paused";
      drawRow("listen", "listening", state.listening, LISTEN_LOOK[mode]);
    }
    if (channels) {
      const off = !state.enabled ? "Memory" : state.listening === false ? "Listening" : null;
      channels.classList.toggle("is-paused", !!off);
      channelsHint.textContent = off
        ? `${off} is off, so she isn't listening anywhere right now. Exclusions set here apply once it's back on.`
        : "";
      channelsHint.hidden = !off;
    }
    drawListenNow();
  }
  drawSwitches();

  function wireSwitch(toggle, key, label) {
    if (!toggle) return;
    toggle.addEventListener("click", async () => {
      const enable = !state[key];
      toggle.disabled = true;
      const result = await send("PUT", base, { [key]: enable });
      toggle.disabled = false;
      if (!succeeded(result)) return;
      state[key] = enable;
      // What the bot says wins; an older bot answers with less.
      for (const k of ["enabled", "listening"]) {
        if (typeof result.data[k] === "boolean" && state[k] !== null) state[k] = result.data[k];
      }
      drawSwitches();
      say(`${label} is ${state[key] ? "on" : "off"}.`);
    });
  }
  wireSwitch(memoryToggle, "enabled", "Memory");
  wireSwitch(listenToggle, "listening", "Listening");

  // --- Listen now ---------------------------------------------------------
  // The bot runs it in the background (up to a few minutes), so after the
  // start the page asks every 3 seconds until she is done. The result's
  // wording comes from the server (app.notes.listen_result).
  let polling = false;

  function stopListening() {
    polling = false;
    listenRunning = false;
    drawListenNow();
  }

  async function pollListen() {
    if (polling) return;
    polling = true;
    while (polling) {
      await new Promise((resolve) => setTimeout(resolve, 3000));
      const result = await send("GET", `${base}/listen`);
      if (!result) { stopListening(); return; }  // send() said why
      if (result.status !== 200) {
        say(result.status === 403
          ? "You're no longer permitted to manage this server's notes."
          : "Couldn't find out whether she is done. Reload the page to see.", true);
        stopListening();
        return;
      }
      if (result.data.state === "running") continue;
      const text = typeof result.data.text === "string" ? result.data.text : "";
      if (listenLast && text) {
        listenLast.textContent = text;
        listenLast.hidden = false;
      }
      stopListening();
      say(text || "She is done listening.");
      return;
    }
  }

  function startPolling() {
    listenRunning = true;
    drawListenNow();
    pollListen();
  }

  if (listenNow) {
    listenNow.addEventListener("click", async () => {
      listenNow.disabled = true;
      const result = await send("POST", `${base}/listen`);
      if (!result) { drawListenNow(); return; }
      if (result.status === 202) {
        startPolling();
        say("She is listening now. This can take a few minutes.");
        return;
      }
      if (result.status === 409) {
        const reason = result.data.error;
        if (reason === "busy") {
          say("She is listening right now.");
          startPolling();
          return;
        }
        drawListenNow();
        if (reason === "early") {
          const minutes = Math.max(1, Math.ceil((Number(result.data.retry_after) || 0) / 60));
          say(`She listened only a short while ago. Try again in ${minutes} minute${minutes === 1 ? "" : "s"}.`, true);
        } else if (reason === "off") {
          say("Listening is off here.", true);
        } else if (reason === "disabled") {
          say("Memory is off here.", true);
        } else {
          say("She can't listen right now.", true);
        }
        return;
      }
      drawListenNow();
      succeeded(result);
    });
    // A run already going on when the page loaded: wait for it as well.
    if (listenRunning) startPolling();
  }

  // --- Listening report -----------------------------------------------------
  // The period select fetches the report again and redraws it from the
  // route's answer, which comes worded (app.notes.listen_report_view): this
  // only builds elements and sets textContent.
  const reportDays = document.getElementById("report-days");
  if (reportDays) {
    const reportMessage = document.getElementById("report-message");
    let reportRequest = 0;
    // The period of the report on display, to go back to if a fetch fails.
    let shownDays = reportDays.value;

    function cell(row, text) {
      const td = document.createElement("td");
      td.textContent = text;
      row.append(td);
    }

    function fillRows(id, items, keys) {
      const rows = items.map((item) => {
        const tr = document.createElement("tr");
        for (const k of keys) cell(tr, item[k] == null ? "" : String(item[k]));
        return tr;
      });
      document.getElementById(id).replaceChildren(...rows);
    }

    function drawReport(view) {
      document.getElementById("report-head").textContent = view.head || "";
      const tiles = (view.tiles || []).map((t) => {
        const card = document.createElement("div");
        card.className = "card card-sm";
        for (const k of ["label", "value", "caption"]) {
          const span = document.createElement("span");
          span.className = k;
          span.textContent = t[k] || "";
          card.append(span);
        }
        return card;
      });
      document.getElementById("report-tiles").replaceChildren(...tiles);
      fillRows("report-per-day", view.per_day || [], ["day", "runs", "lines", "notes", "cost"]);
      fillRows("report-runs", view.runs || [], ["when", "via", "outcome", "read", "notes"]);
      const empty = document.getElementById("report-empty");
      empty.textContent = view.empty || "";
      empty.hidden = !view.empty;
      document.getElementById("report-content").hidden = !!view.empty;
    }

    reportDays.addEventListener("change", async () => {
      // Only the latest choice gets drawn if answers cross.
      const mine = ++reportRequest;
      reportMessage.hidden = true;
      reportDays.disabled = true;
      let resp = null, view = null;
      try {
        resp = await fetch(`${base}/listen/report?days=${encodeURIComponent(reportDays.value)}`);
        if (resp.ok && !resp.redirected) view = await resp.json();
      } catch (e) { /* view stays null */ }
      if (mine !== reportRequest) return;
      reportDays.disabled = false;
      if (view && Array.isArray(view.tiles)) {
        drawReport(view);
        shownDays = reportDays.value;
        return;
      }
      reportDays.value = shownDays;
      reportMessage.textContent = resp && resp.redirected
        ? "Session expired — reload the page."
        : resp && resp.status === 403
          ? "You're no longer permitted to manage this server's notes."
          : "Couldn't load the report for that period.";
      reportMessage.hidden = false;
    });
  }

  // --- Add ----------------------------------------------------------------
  const form = document.getElementById("note-add");
  const about = document.getElementById("note-about");
  const aboutId = document.getElementById("note-about-id");
  const aboutIdWrap = document.getElementById("note-about-id-wrap");
  const text = document.getElementById("note-text");
  const count = document.getElementById("note-count");
  const limit = Number(root.dataset.limit) || 200;

  about.addEventListener("change", () => {
    const other = about.value === "other";
    aboutIdWrap.hidden = !other;
    aboutId.required = other;
    // A hidden field still takes part in form validation: an unfinished ID
    // left in it would block "Add note" without any visible reason.
    aboutId.disabled = !other;
    if (!other) aboutId.value = "";
  });
  text.addEventListener("input", () => { count.textContent = `${text.value.length}/${limit}`; });

  form.addEventListener("submit", async (evt) => {
    evt.preventDefault();
    const subject = about.value === "other" ? aboutId.value.trim() : about.value;
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    const result = await send("POST", `${base}/notes`, { text: text.value, about: subject || null });
    button.disabled = false;
    // The list is grouped and ordered by the server, so show the new note by
    // reloading instead of guessing where it belongs.
    if (succeeded(result)) window.location.reload();
  });

  // --- Edit and delete one note ---------------------------------------------
  // A destructive button asks once more in place: the first click arms it for
  // a few seconds, the second one acts. No browser dialog.
  function armed(button, label) {
    if (button.dataset.armed === "true") return true;
    const original = button.textContent;
    button.dataset.armed = "true";
    button.textContent = label;
    setTimeout(() => {
      if (!button.isConnected) return;
      button.dataset.armed = "false";
      button.textContent = original;
    }, 4000);
    return false;
  }

  function startEdit(item) {
    if (item.querySelector(".note-edit")) return;
    const body = item.querySelector(".note-body");
    const shown = item.querySelector(".note-text");
    const box = document.createElement("div");
    box.className = "note-edit";
    const area = document.createElement("textarea");
    area.className = "field";
    area.rows = 2;
    area.maxLength = limit;
    area.value = shown.textContent;
    const row = document.createElement("div");
    row.className = "note-form-row";
    const save = document.createElement("button");
    save.type = "button";
    save.className = "button button-sm";
    save.textContent = "Save";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "button button-quiet button-sm";
    cancel.textContent = "Cancel";
    row.append(save, cancel);
    box.append(area, row);
    shown.hidden = true;
    body.prepend(box);
    area.focus();
    const close = () => { box.remove(); shown.hidden = false; };
    cancel.addEventListener("click", close);
    save.addEventListener("click", async () => {
      // Cancel is locked too: closing mid-request would let a second editor
      // open on this note before the answer arrives.
      save.disabled = true;
      cancel.disabled = true;
      const result = await send("PATCH", `${base}/notes/${item.dataset.id}`, { text: area.value });
      save.disabled = false;
      cancel.disabled = false;
      if (!succeeded(result)) return;
      shown.textContent = result.data.text;
      const origin = item.querySelector(".note-origin");
      if (origin && result.data.origin) {
        origin.textContent = result.data.origin;
      }
      close();
      say(`Note #${item.dataset.id} updated.`);
    });
  }

  // --- Listening channels ----------------------------------------------------
  // A row is redrawn from the bot's answer. An exclusion whose channel is gone
  // or no longer public comes back as excluded: false, eligible: false once
  // removed; there is nothing left to show for it then.
  function drawChannel(row, entry) {
    if (!entry.eligible && !entry.excluded) {
      const group = row.closest(".channel-group");
      row.remove();
      if (group && !group.querySelector(".channel-item")) group.remove();
      return;
    }
    row.dataset.excluded = entry.excluded ? "true" : "false";
    const badge = row.querySelector(".badge");
    badge.textContent = entry.excluded ? "Excluded" : "Listening";
    badge.className = `badge ${entry.excluded ? "badge-neutral" : "badge-good"}`;
    if (!row.hasAttribute("data-orphan")) {
      row.querySelector("[data-channel-toggle]").textContent = entry.excluded ? "Include" : "Exclude";
    }
    // The caption comes worded from the server (app.notes.channel_depth).
    // Only this row is redrawn: excluding the busiest channel moves the
    // deeper read to another one, which shows after a reload.
    if (typeof entry.depth === "string") {
      let depth = row.querySelector(".channel-depth");
      if (!depth && entry.depth) {
        depth = document.createElement("span");
        depth.className = "caption channel-depth";
        row.querySelector(".channel-name").append(depth);
      }
      if (depth) {
        depth.textContent = entry.depth;
        depth.hidden = !entry.depth;
      }
    }
  }

  async function toggleChannel(button, row) {
    const exclude = row.dataset.excluded !== "true";
    row.append(rowMessage);
    target = rowMessage;
    try {
      say("");
      button.disabled = true;
      // `counted` only picks the caption's wording (the bot's answer
      // doesn't say how it counted); the route forwards `excluded` alone.
      const result = await send("PUT", `${base}/channels/${row.dataset.channel}`,
                                { excluded: exclude, counted: channels.dataset.counted });
      button.disabled = false;
      if (!succeeded(result)) return;
      const entry = result.data;
      const label = entry.name ? `#${entry.name}` : "the deleted channel";
      drawChannel(row, entry);
      if (!entry.eligible && !entry.excluded) {
        // The row (and the message in it) is gone: say it at the top.
        target = message;
        say(`Removed the exclusion of ${label}.`);
      } else {
        say(entry.excluded ? `She no longer listens in ${label}.` : `She listens in ${label} again.`);
      }
    } finally {
      // Everything else on the page keeps speaking at the top.
      target = message;
    }
  }

  root.addEventListener("click", async (evt) => {
    const button = evt.target.closest("button");
    if (!button) return;
    const item = button.closest(".note-item");
    const channelRow = button.closest(".channel-item");
    if (button.hasAttribute("data-channel-toggle") && channelRow) {
      toggleChannel(button, channelRow);
    } else if (button.hasAttribute("data-edit") && item) {
      startEdit(item);
    } else if (button.hasAttribute("data-delete") && item) {
      if (!armed(button, "Really delete?")) return;
      button.disabled = true;
      const result = await send("DELETE", `${base}/notes/${item.dataset.id}`);
      button.disabled = false;
      // Deletes reload: the counts, the empty state and the danger zone are
      // all rendered by the server from the list.
      if (succeeded(result)) window.location.reload();
    } else if (button.dataset.forgetMember) {
      if (!armed(button, "Really delete all of them?")) return;
      button.disabled = true;
      const result = await send("DELETE", `${base}/notes?about=${encodeURIComponent(button.dataset.forgetMember)}`);
      button.disabled = false;
      if (succeeded(result)) window.location.reload();
    }
  });

  // --- Delete everything ------------------------------------------------------
  const clear = document.getElementById("notes-clear");
  if (clear) {
    const word = document.getElementById("notes-clear-word");
    const button = clear.querySelector("button[type=submit]");
    word.addEventListener("input", () => { button.disabled = word.value.trim() !== "confirm"; });
    clear.addEventListener("submit", async (evt) => {
      evt.preventDefault();
      if (word.value.trim() !== "confirm") return;
      button.disabled = true;
      const result = await send("DELETE", `${base}/notes?all=confirm`);
      if (succeeded(result)) window.location.reload();
      else button.disabled = false;
    });
  }

  // --- Filter -------------------------------------------------------------------
  const search = document.getElementById("note-search");
  if (search) {
    search.addEventListener("input", () => {
      const needle = search.value.trim().toLowerCase();
      root.querySelectorAll(".note-group:not(.channel-group)").forEach((group) => {
        // Only what the placeholder promises: the subject's name, the note's
        // text and its number. Not the buttons, dates or counts around them.
        const name = (group.dataset.name || "").toLowerCase();
        let any = false;
        group.querySelectorAll(".note-item").forEach((item) => {
          const own = `#${item.dataset.id} ${item.querySelector(".note-text").textContent}`.toLowerCase();
          const hit = !needle || name.includes(needle) || own.includes(needle);
          item.hidden = !hit;
          any = any || hit;
        });
        group.hidden = !any;
      });
    });
  }
}

window.initMemory = initMemory;
