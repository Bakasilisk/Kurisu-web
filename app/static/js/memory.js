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
  // "Tidy up" speaks in its own section, for the same reason, through its
  // own sayTidy() rather than `target`.
  const tidyMessage = document.getElementById("tidy-message");
  let target = message;

  function say(text, critical) {
    // One message at a time: whichever isn't speaking now goes quiet.
    for (const el of [message, rowMessage, tidyMessage]) if (el && el !== target) el.hidden = true;
    target.textContent = text;
    target.classList.toggle("form-message-critical", !!critical);
    target.hidden = !text;
  }

  // -> {status, data}, or null after showing why the request got nowhere
  // (through `speak`, say() unless the caller has its own place).
  async function send(method, url, body, speak = say) {
    let resp;
    try {
      resp = await fetch(url, {
        method,
        headers: { "X-Requested-With": "fetch", "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (e) {
      speak("Couldn't reach the server. Nothing was changed.", true);
      return null;
    }
    const contentType = resp.headers.get("content-type") || "";
    if (resp.redirected) {
      speak("Session expired — reload the page.", true);
      return null;
    }
    if (!contentType.includes("application/json")) {
      speak("Something went wrong on the server. Reload the page to see the current state.", true);
      return null;
    }
    let data = {};
    try { data = await resp.json(); } catch (e) { /* keep {} */ }
    return { status: resp.status, data };
  }

  // Shows the reason for a refused change; true if the request succeeded.
  function succeeded(result, speak = say) {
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
    if (!text && result.data.error === "unknown member") text = "That member is no longer opted out. Reload the page.";
    if (!text && result.data.error === "invalid names") {
      text = "Those names weren't saved. Use at most 10 names, 3 to 32 characters each, separated by commas.";
    }
    speak(text || "That didn't work. Nothing was changed.", true);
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

  // --- Tidy up --------------------------------------------------------------
  // "Review notes" starts a review by Claude on the bot (up to a few
  // minutes); the page then asks every 3 seconds until it is done. The
  // suggestions are drawn by the server (app.notes.tidy_view), so the page
  // then reloads, unless the review wasn't started here or there is unsaved
  // work on the page: then a button offers the reload. Apply reloads as well,
  // since the notes changed; Dismiss only removes its card. Everything here
  // speaks in the section's own message (sayTidy), never through `target`.
  const tidy = document.getElementById("tidy");
  if (tidy) {
    const tidyStart = document.getElementById("tidy-start");
    const tidyHint = document.getElementById("tidy-hint");
    const tidyEmpty = document.getElementById("tidy-empty");
    const tidyReady = tidy.dataset.ready === "true";
    let reviewing = tidy.dataset.state === "running";
    let startedHere = false;
    let cooling = false;
    let tidyPolling = false;

    // `action`, if given, is a button after the text: {label, run}.
    function sayTidy(text, critical, action) {
      for (const el of [message, rowMessage]) el.hidden = true;
      tidyMessage.textContent = text;
      if (action) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "button button-quiet button-sm";
        button.textContent = action.label;
        button.addEventListener("click", action.run);
        tidyMessage.append(" ", button);
      }
      tidyMessage.classList.toggle("form-message-critical", !!critical);
      tidyMessage.hidden = !text;
    }

    // Something typed on the page that a reload would throw away.
    function unsavedWork() {
      if (root.querySelector(".note-edit")) return true;
      for (const id of ["note-text", "notes-clear-word"]) {
        const field = document.getElementById(id);
        if (field && field.value.trim()) return true;
      }
      // Names typed for an opted-out member and not saved yet.
      for (const f of root.querySelectorAll(".optout-form input")) {
        if (f.value !== f.defaultValue) return true;
      }
      return false;
    }

    function drawTidyStart() {
      tidyStart.disabled = !tidyReady || reviewing || cooling;
      tidyStart.textContent = reviewing ? "Reviewing…" : "Review notes";
      tidyHint.textContent = reviewing ? tidyHint.dataset.running : tidyHint.dataset.idle;
    }

    // The bot's cooldown: the button comes back once it has run out, and the
    // caption's "next one is possible in …" goes with it.
    function coolDown(seconds) {
      if (!(seconds > 0)) return;
      cooling = true;
      drawTidyStart();
      setTimeout(() => {
        cooling = false;
        const said = document.getElementById("tidy-cooldown");
        if (said) said.hidden = true;
        drawTidyStart();
      }, seconds * 1000);
    }

    async function pollTidy() {
      if (tidyPolling) return;
      tidyPolling = true;
      while (tidyPolling) {
        await new Promise((resolve) => setTimeout(resolve, 3000));
        // Silent while all is well: send() only hands its complaint here.
        let why = "";
        const result = await send("GET", `${base}/tidy`, undefined, (text) => { why = text; });
        if (result && result.status === 200 && result.data.state === "running") continue;
        tidyPolling = false;
        reviewing = false;
        if (result && result.status === 200) {
          if (startedHere && !unsavedWork()) {
            sayTidy("The review is done. Loading its suggestions…");
            window.location.reload();
            return;
          }
          coolDown(Number(result.data.retry_after) || 0);
          drawTidyStart();
          sayTidy("The review is done.", false, { label: "Show suggestions", run: () => window.location.reload() });
          return;
        }
        drawTidyStart();
        sayTidy(!result ? why
          : result.status === 403 ? "You're no longer permitted to manage this server's notes."
          : "Couldn't find out whether the review is done. Reload the page to see.", true);
        return;
      }
    }

    function startReview() {
      reviewing = true;
      drawTidyStart();
      pollTidy();
    }

    tidyStart.addEventListener("click", async () => {
      tidyStart.disabled = true;
      const result = await send("POST", `${base}/tidy`, undefined, sayTidy);
      if (!result) { drawTidyStart(); return; }
      if (result.status === 202) {
        startedHere = true;
        startReview();
        sayTidy("The review has started. The page reloads with its suggestions when it is done.");
        return;
      }
      drawTidyStart();
      if (result.status === 409) {
        const reason = result.data.error;
        if (reason === "busy") {
          // Someone else's review: its end is offered, not forced on this page.
          startReview();
          sayTidy("A review is already running. You can load its suggestions here when it is done.");
        } else if (reason === "early") {
          const seconds = Number(result.data.retry_after) || 0;
          const minutes = Math.max(1, Math.ceil(seconds / 60));
          coolDown(seconds);
          sayTidy(`The last review was only a short while ago. Try again in ${minutes} minute${minutes === 1 ? "" : "s"}.`, true);
        } else if (reason === "empty") {
          sayTidy("There are no notes to review.", true);
        } else if (reason === "unavailable") {
          sayTidy("Reviews need an API key for Claude, and the bot has none.", true);
        } else {
          sayTidy("A review can't start right now.", true);
        }
        return;
      }
      succeeded(result, sayTidy);
    });

    coolDown(Number(tidy.dataset.retryAfter) || 0);
    // A review already going on when the page loaded: wait for it as well.
    if (reviewing) startReview();

    function dropCard(card) {
      card.remove();
      tidyEmpty.hidden = !!tidy.querySelector(".tidy-card");
    }

    tidy.addEventListener("click", async (evt) => {
      const button = evt.target.closest("button");
      const card = button && button.closest(".tidy-card");
      if (!card) return;
      const apply = button.hasAttribute("data-tidy-apply");
      if (!apply && !button.hasAttribute("data-tidy-dismiss")) return;
      // Asks once more only when applying deletes a note.
      if (apply && card.dataset.armed && !armed(button, card.dataset.armed)) return;
      const buttons = card.querySelectorAll("button");
      for (const b of buttons) b.disabled = true;
      const result = await send("POST", `${base}/tidy/${encodeURIComponent(card.dataset.key)}`,
                                { action: apply ? "apply" : "dismiss" }, sayTidy);
      const error = result && result.data.error;
      if (result && result.status === 404 && error === "unknown suggestion") {
        dropCard(card);
        sayTidy("That suggestion no longer exists. Nothing was changed.", true);
        return;
      }
      if (result && result.status === 409 && error === "stale") {
        // A note it names was changed or deleted since.
        sayTidy("These notes changed since the suggestion was made. Nothing was changed; reloading…", true);
        setTimeout(() => window.location.reload(), 2000);
        return;
      }
      // Anything else refused keeps the card with its buttons, e.g. a 404
      // "unknown guild" from a bot that has left the server.
      const done = result && result.status >= 200 && result.status < 300;
      if (!done) {
        if (result && (result.status === 404 || result.status === 409)) {
          sayTidy("That didn't work. Nothing was changed.", true);
        } else {
          succeeded(result, sayTidy);
        }
        for (const b of buttons) b.disabled = false;
        return;
      }
      if (apply) {
        // The server groups and counts the notes, as after an add or delete.
        sayTidy("Applied. Loading the notes…");
        window.location.reload();
        return;
      }
      dropCard(card);
      sayTidy("Suggestion dismissed.");
    });
  }

  // --- Opted out ------------------------------------------------------------
  // One row per member (if the bot sends the list). The field holds the names
  // moderators add, comma separated; a save redraws the row from the bot's
  // answer (`view`, worded by app.notes.optout_member), with textContent only.
  // Like a channel row, its outcome shows in the row itself.
  const optout = document.getElementById("optout");
  if (optout) {
    function drawOptout(item, view) {
      const groups = item.querySelector(".optout-groups");
      const rows = (view.groups || []).map((g) => {
        const line = document.createElement("p");
        line.className = "optout-group";
        line.dataset.group = g.key;
        const label = document.createElement("span");
        label.className = "optout-label";
        label.textContent = g.label;
        const values = document.createElement("span");
        values.className = "optout-values";
        values.textContent = (g.names || []).join(", ");
        line.append(label, values);
        return line;
      });
      if (!rows.length) {
        const none = document.createElement("p");
        none.className = "caption optout-none";
        none.textContent = view.no_names || item.dataset.none || "";
        rows.push(none);
      }
      groups.replaceChildren(...rows);
      // What the bot kept: it cleans and deduplicates what was typed.
      const field = item.querySelector("input[name=names]");
      field.value = field.defaultValue = view.mod_value || "";
    }

    optout.addEventListener("submit", async (evt) => {
      const form = evt.target.closest(".optout-form");
      if (!form) return;
      evt.preventDefault();
      const item = form.closest(".optout-item");
      const field = form.querySelector("input[name=names]");
      const button = form.querySelector("button[type=submit]");
      const names = field.value.split(",").map((n) => n.trim()).filter((n) => n);
      item.append(rowMessage);
      target = rowMessage;
      try {
        say("");
        button.disabled = true;
        const result = await send("PUT", `${base}/optout/${item.dataset.member}/names`, { names });
        button.disabled = false;
        if (!succeeded(result)) return;
        if (result.data.view && typeof result.data.view === "object") drawOptout(item, result.data.view);
        say("Saved.");
      } finally {
        target = message;
      }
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
      // The moderator badge and the row's edge (app.notes.note_mod).
      const mark = result.data.mod_mark;
      let badge = item.querySelector(".note-mod");
      if (mark && mark.badge) {
        if (!badge && origin) {
          badge = document.createElement("span");
          badge.className = "badge badge-brand note-mod";
          origin.before(badge);
        }
        if (badge) {
          badge.textContent = mark.badge;
          badge.title = mark.title || "";
        }
      } else if (badge) {
        badge.remove();
      }
      // The edge only while the moderator's text stands (`edge`).
      item.classList.toggle("note-item-mod", !!(mark && mark.badge && mark.edge));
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
