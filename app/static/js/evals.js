// "Prompt checks" section of the bot health page (health.html). "Run checks"
// starts a run on the bot, which sends fictional cases to Claude in the
// background (minutes, and it costs money), so the button asks
// once more in place first, and the page then asks every 3 seconds until the
// run is over. Like memory.js this is plain fetch against the page's own
// /data/ route, which only the bot's owner may use; the POST carries
// X-Requested-With (the route refuses it otherwise). Every string comes
// worded from the server (app/evals.py evals_view, in the GET's `view`); the
// failures are a model's own words and only ever reach the DOM through
// textContent. The result is redrawn in place rather than by a reload: it is
// read-only, so there is nothing for a reload to refresh but scroll position.
(function () {
  const POLL_MS = 3000;
  const ENDPOINT = "/data/evals";

  function initEvals() {
    const root = document.getElementById("evals");
    if (!root) return;
    const start = document.getElementById("evals-start");
    const status = document.getElementById("evals-status");
    const cooldownEl = document.getElementById("evals-cooldown");
    const message = document.getElementById("evals-message");
    const ready = root.dataset.ready === "true";
    // What the button says when idle, and what its second click costs (the
    // server words both from the bot's request count).
    let idleLabel = root.dataset.label;
    const runningLabel = root.dataset.running;
    let armedLabel = root.dataset.armed;
    // "The checks have started. This can take …", from the bot's request count.
    let startedText = root.dataset.started;
    let running = root.dataset.state === "running";
    let cooling = false;
    let cooldownTimer = null;
    let polling = false;
    // Which result is on the page, to tell a run that left a new one from one
    // that ended without (a bot restart, a reload of its cog).
    let stamp = root.dataset.stamp || "";

    function say(text, critical) {
      message.textContent = text;
      message.classList.toggle("form-message-critical", !!critical);
      message.hidden = !text;
    }

    function drawStart() {
      start.disabled = !ready || running || cooling;
      start.textContent = running ? runningLabel : idleLabel;
      start.dataset.armed = "false";
    }

    // The bot's cooldown: the button comes back, and the caption's "possible
    // in …" goes, once it has run out.
    function coolDown(seconds) {
      if (cooldownTimer) clearTimeout(cooldownTimer);
      cooling = seconds > 0;
      drawStart();
      if (!cooling) return;
      cooldownTimer = setTimeout(() => {
        cooling = false;
        cooldownEl.hidden = true;
        drawStart();
      }, seconds * 1000);
    }

    // Set when the session is gone (a redirect to the login page): the request
    // never reached the bot, and retrying is pointless.
    let sessionGone = false;

    // -> {status, data}, or null after saying (through `speak`) why the
    // request got nowhere.
    async function send(method, body, speak = say) {
      let resp;
      try {
        resp = await fetch(ENDPOINT, {
          method,
          headers: { "X-Requested-With": "fetch", "Content-Type": "application/json" },
          body: body === undefined ? undefined : JSON.stringify(body),
        });
      } catch (e) {
        speak("Couldn't reach the server.", true);
        return null;
      }
      if (resp.redirected) {
        sessionGone = true;
        speak("Session expired — reload the page.", true);
        return null;
      }
      if (!(resp.headers.get("content-type") || "").includes("application/json")) {
        speak("Something went wrong on the server. Reload the page to see the current state.", true);
        return null;
      }
      let data = {};
      try { data = await resp.json(); } catch (e) { /* keep {} */ }
      return { status: resp.status, data };
    }

    function minutes(seconds) {
      const m = Math.max(1, Math.ceil((Number(seconds) || 0) / 60));
      return `${m} minute${m === 1 ? "" : "s"}`;
    }

    // Why a request was refused, worded here (the bot only sends a word).
    function refusal(result) {
      const reason = result.data.error;
      const status = result.status;
      if (status === 403) return "Only the bot's owner can run the checks.";
      if (status === 400) {
        if (reason === "invalid runs") return "The bot doesn't take that number of runs.";
        if (reason === "invalid kinds") return "The bot doesn't know those kinds of checks.";
        if (reason === "no cases") return "The bot has no cases to check.";
        return "The bot refused the request.";
      }
      if (status === 503) {
        return reason === "outdated"
          ? "The bot needs updating before it can run checks."
          : "The bot can't run checks right now.";
      }
      return "That didn't work. Nothing was started.";
    }

    // --- Drawing the result ---------------------------------------------------
    function el(tag, className, text) {
      const node = document.createElement(tag);
      if (className) node.className = className;
      if (text !== undefined) node.textContent = text;
      return node;
    }

    function caseRows(c) {
      const tr = el("tr", `eval-case${c.failures && c.failures.length ? " eval-case-failed" : ""}`);
      tr.append(el("td", "", c.kind || ""), el("td", "", c.title || ""));
      const result = el("td");
      result.append(el("span", `badge ${c.badge || "badge-neutral"}`, c.result || ""));
      if (c.note) result.append(" ", el("span", "caption", c.note));
      tr.append(result);
      const rows = [tr];
      if (c.failures && c.failures.length) {
        const details = el("details", "eval-details");
        details.append(el("summary", "", c.failures_label || ""));
        const list = el("ul");
        for (const f of c.failures) list.append(el("li", "", String(f)));
        details.append(list);
        const td = el("td");
        td.colSpan = 3;
        td.append(details);
        const row = el("tr", "eval-failures");
        row.append(td);
        rows.push(row);
      }
      return rows;
    }

    function drawResult(view) {
      const last = view.last;
      document.getElementById("evals-never").textContent = view.never || "";
      document.getElementById("evals-never").hidden = !!last;
      document.getElementById("evals-last").hidden = !last;
      if (!last) return;
      document.getElementById("evals-summary").textContent = last.summary || "";
      const stopped = document.getElementById("evals-stopped");
      stopped.textContent = last.stopped || "";
      stopped.hidden = !last.stopped;
      const rows = [];
      for (const c of last.cases || []) rows.push(...caseRows(c));
      document.getElementById("evals-cases").replaceChildren(...rows);
    }

    // The state as the server words it: status line, cooldown, button.
    function drawState(view) {
      idleLabel = view.label || idleLabel;
      armedLabel = view.armed || armedLabel;
      startedText = view.started || startedText;
      status.textContent = view.status || "";
      cooldownEl.textContent = view.cooldown || "";
      cooldownEl.hidden = !view.cooldown;
    }

    // --- Polling ---------------------------------------------------------------
    function stopRunning() {
      polling = false;
      running = false;
      drawStart();
    }

    // A poll that fails (no answer, a 502 or 503 while the bot restarts) is
    // tried again, with the same spacing, before the page gives up.
    const POLL_RETRIES = 3;

    async function poll() {
      if (polling) return;
      polling = true;
      let failed = 0;
      while (polling) {
        await new Promise((resolve) => setTimeout(resolve, POLL_MS));
        const result = await send("GET", undefined, () => {});
        const answered = result && result.status === 200 && result.data.view;
        if (!answered) {
          const retry = !sessionGone && (!result || result.status === 502 || result.status === 503);
          if (retry && ++failed <= POLL_RETRIES) continue;
          // Giving up: the progress on show is stale, and nothing more is known.
          status.textContent = "";
          say(sessionGone ? "Session expired — reload the page."
            : result && result.status === 403 ? "Only the bot's owner can run the checks."
            : "Couldn't find out whether the run is done. Reload the page to see.", true);
          stopRunning();
          return;
        }
        failed = 0;
        const view = result.data.view;
        if (view.state === "running") {
          // Progress ("12 of 90 case runs done."), worded by the server.
          status.textContent = view.status || "";
          continue;
        }
        const fresh = !!view.last && view.last.stamp !== stamp;
        stamp = view.last ? view.last.stamp : stamp;
        polling = false;
        running = false;
        drawState(view);
        drawResult(view);
        coolDown(Number(view.retry_after) || 0);
        say(fresh ? "The run is done."
          : "The run ended without a new result. The bot may have restarted.", !fresh);
        return;
      }
    }

    function startPolling() {
      running = true;
      drawStart();
      poll();
    }

    // --- Starting a run ----------------------------------------------------------
    // Spends money, so the first click only arms the button (for a few
    // seconds, as the destructive buttons on the memory page do); the second
    // starts the run. No browser dialog.
    // After a start whose answer didn't arrive: one look at the bot's state.
    async function checkStarted() {
      say("Couldn't get an answer. Checking whether the run started…");
      const again = await send("GET", undefined, () => {});
      const view = again && again.status === 200 && again.data.view;
      if (!view) {
        drawStart();
        say("Couldn't tell whether the run started. Reload the page to see.", true);
        return;
      }
      drawState(view);
      if (view.state === "running") {
        startPolling();
        say(view.started || startedText);
        return;
      }
      drawResult(view);
      if (view.last) stamp = view.last.stamp;
      coolDown(Number(view.retry_after) || 0);
      say("The bot didn't answer, and no run is going on. Nothing was started.", true);
    }

    let disarm = null;
    start.addEventListener("click", async () => {
      if (start.dataset.armed !== "true") {
        start.dataset.armed = "true";
        start.textContent = armedLabel;
        disarm = setTimeout(() => {
          if (start.dataset.armed === "true") drawStart();
        }, 4000);
        return;
      }
      clearTimeout(disarm);
      start.disabled = true;
      // Empty body: the bot's defaults (3 runs of every case), which is what
      // the cost sentence on the page states.
      let why = "";
      const result = await send("POST", {}, (text) => { why = text; });
      // No answer, or one that isn't the bot's: the run may have started
      // anyway (the answer can be lost), so ask once before saying anything.
      if (!result || result.status === 502) {
        if (sessionGone) { drawStart(); say(why, true); return; }
        await checkStarted();
        return;
      }
      if (result.status === 202) {
        startPolling();
        say(startedText);
        return;
      }
      if (result.status === 409) {
        const reason = result.data.error;
        if (reason === "busy") {
          startPolling();
          say("A run is already going on. Its result shows here when it is done.");
          return;
        }
        if (reason === "early") {
          const seconds = Number(result.data.retry_after) || 0;
          coolDown(seconds);
          // The caption's own wording comes from the server (a GET).
          // A tab that missed another tab's run shows its result as well.
          const again = await send("GET");
          if (again && again.status === 200 && again.data.view) {
            drawState(again.data.view);
            drawResult(again.data.view);
            if (again.data.view.last) stamp = again.data.view.last.stamp;
          }
          say(`The last run was only a short while ago. Try again in ${minutes(seconds)}.`, true);
          return;
        }
        drawStart();
        say(reason === "unavailable"
          ? "Checks need an API key for Claude, and the bot has none."
          : "The checks can't start right now.", true);
        return;
      }
      drawStart();
      say(refusal(result), true);
    });

    drawStart();
    coolDown(Number(root.dataset.retryAfter) || 0);
    // A run already going on when the page loaded: wait for it as well.
    if (running) startPolling();
  }

  window.initEvals = initEvals;
})();
