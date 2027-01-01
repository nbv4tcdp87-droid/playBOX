"""The setup page's Bluetooth tab: paired devices (name and type), forget, pairing mode, a controller test, and the
button-mapping wizard for game controllers.

The tab is drawn empty and filled in by the browser from JSON (see bluetooth_web.py): device names come from
whatever is nearby, so they are only ever put on the page as text, never as markup.
"""
from __future__ import annotations

BLUETOOTH_CSS = """
    .bt-pair-actions { display: flex; gap: 10px; flex-wrap: wrap; }
    .bt-pair-actions button { width: auto; flex: 1 1 200px; }
    .bt-badge {
      display: inline-block;
      margin-left: 6px;
      padding: 1px 8px;
      border-radius: 999px;
      background: #e8eeec;
      color: #2c3a3d;
      font-size: 0.78rem;
      font-weight: 750;
    }
    .bt-badge.is-on { background: #d9efe5; color: #176c4f; }
    .bt-prompt {
      margin: 14px 0 6px;
      padding: 14px;
      border: 2px solid #234f50;
      border-radius: 8px;
      background: #f2f8f6;
      font-size: 1.15rem;
      font-weight: 800;
      text-align: center;
      color: #1f292b;
    }
    .bt-prompt.is-done { border-color: #176c4f; background: #e3f4ec; color: #176c4f; }
    .bt-role { margin: 0 0 10px; text-align: center; }
    .bt-chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 10px 0; padding: 0; list-style: none; }
    .bt-chip {
      padding: 6px 10px;
      border: 1px solid #cfd9d6;
      border-radius: 6px;
      background: #f8faf9;
      color: #586467;
      font-size: 0.86rem;
      font-weight: 700;
    }
    .bt-chip.is-optional { border-style: dashed; }
    .bt-chip.is-seen { background: #d9efe5; border-color: #8cc9ad; color: #176c4f; }
    .bt-chip.is-current { background: #234f50; border-color: #234f50; color: #fff; }
    .bt-chip.is-skipped { border-style: dashed; background: #f4f6f5; color: #8a9496; }
    .bt-sub { margin: 18px 0 6px; font-size: 1rem; }
    [data-bt-panel] .bt-warn { margin: 8px 0; }
    .bt-log {
      margin: 8px 0 0;
      padding: 8px 10px;
      min-height: 2.4em;
      border: 1px solid #dfe6e3;
      border-radius: 6px;
      background: #f8faf9;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 0.82rem;
      color: #3b4749;
      overflow-wrap: anywhere;
    }
    .bt-card + .bt-card { margin-top: 14px; }
    [data-bt-panel] .hidden { display: none; }
    [data-bt-panel] select { margin-top: 6px; }
"""

BLUETOOTH_JS = """
    (function() {
      var panel = document.querySelector("[data-bt-panel]");
      if (!panel) { return; }
      var tabPanel = document.getElementById("panel-bluetooth");
      function q(name) { return panel.querySelector("[data-bt-" + name + "]"); }
      var els = {
        state: q("state"), paired: q("paired"), empty: q("empty"), message: q("message"),
        scanStart: q("scan-start"), scanStop: q("scan-stop"), scanStatus: q("scan-status"), found: q("found"),
        testPick: q("test-pick"), testStart: q("test-start"), testStop: q("test-stop"), testNote: q("test-note"),
        testBox: q("test-box"), testPrompt: q("test-prompt"), testRole: q("test-role"), testChips: q("test-chips"),
        testLog: q("test-log"), testSummary: q("test-summary"),
        mapPick: q("map-pick"), mapStart: q("map-start"), mapCancel: q("map-cancel"), mapNote: q("map-note"),
        mapResult: q("map-result"), mapSavedHeading: q("map-saved-heading"),
        mapBox: q("map-box"), mapPrompt: q("map-prompt"), mapHint: q("map-hint"), mapWarn: q("map-warn"),
        mapChips: q("map-chips"), mapBack: q("map-back"), mapSkip: q("map-skip"), mapFinish: q("map-finish"),
        mapSave: q("map-save"), mapSummary: q("map-summary"), mapSaved: q("map-saved"),
        layoutPick: q("layout-pick"), layoutNote: q("layout-note")
      };
      var lastGamepads = [];
      var seenJobRunning = false;
      var pairing = null;  // the device that was last asked to pair, until it is paired
      var outdated = "";  // an error that is not true any more: the player keeps it until the next search
      var scanning = false;
      var testRunning = false;
      var tick = 0;
      var devicesBusy = false;
      var testBusy = false;
      var mapActive = false;
      var mapState = "idle";
      var mapBusy = false;
      var mapSeq = 0;
      var mapPadCount = 0;
      var mapPadSig = "";
      var mapSavedSig = "";

      function visible() { return tabPanel && !tabPanel.hidden; }
      function el(tag, className, text) {
        var node = document.createElement(tag);
        if (className) { node.className = className; }
        if (text !== undefined) { node.textContent = text; }
        return node;
      }
      function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } }
      function request(method, path, fields, done) {
        var xhr = new XMLHttpRequest();
        var body = null;
        if (method === "POST") {
          fields = fields || {};
          fields.csrf_token = csrfToken;
          body = encodeForm(fields);
        }
        xhr.open(method, method === "GET" ? path + "?_=" + Date.now() : path, true);
        if (method === "POST") { xhr.setRequestHeader("Content-Type", "application/x-www-form-urlencoded"); }
        xhr.onreadystatechange = function() {
          if (xhr.readyState !== 4) { return; }
          var data = null;
          try { data = JSON.parse(xhr.responseText); } catch (error) {}
          if (xhr.status === 409 && data && data.busy) {
            // A game or video is playing on the TV: the player refuses this until it ends (the page says so at the top).
            if (method === "POST") { say(data.message || "Switched off while something plays on the TV.", true); }
            return;
          }
          done(xhr.status, data);
        };
        xhr.send(body);
      }
      function say(text, bad) {
        els.message.textContent = text;
        els.message.className = "message" + (bad ? " error" : "") + (text ? "" : " hidden");
      }

      // --- paired devices --------------------------------------------------------------------------------------
      function renderDevices(data) {
        var state = data.state || {};
        var devices = data.devices || [];
        if (!state.available) {
          els.state.textContent = "Bluetooth is not available on this player.";
        } else if (!state.powered) {
          els.state.textContent = "Bluetooth is off. Pairing mode turns it on.";
        } else {
          els.state.textContent = devices.length ? "These devices are paired with the player." : "";
        }
        clear(els.paired);
        els.paired.hidden = !devices.length;
        els.empty.hidden = devices.length > 0 || !state.available;
        // Pairing failed here, and then it worked on the player itself: do not leave the error standing.
        if (pairing && pairing.failed && devices.some(function(device) { return device.address === pairing.address; })) {
          outdated = pairing.failed;
          els.scanStatus.textContent = "";
          say(pairing.label + " is paired now.", false);
          pairing = null;
        }
        devices.forEach(function(device) {
          var label = device.name || device.address;
          var row = el("div", "settings-row media-row");
          var info = el("div");
          var detail = el("div", "hint", device.kind_label || "Other device");
          detail.appendChild(el("span", "bt-badge" + (device.connected ? " is-on" : ""), device.connected ? "Connected" : "Not connected"));
          info.appendChild(el("div", "setting-name", label));
          info.appendChild(detail);
          var actions = el("div", "row-actions");
          if (device.kind === "controller") {
            var test = el("button", "small-button secondary", "Test");
            test.type = "button";
            test.setAttribute("aria-label", "Test " + label);
            test.addEventListener("click", function() { pickControllerForTest(device.name); });
            actions.appendChild(test);
          }
          var forget = el("button", "small-button secondary", "Forget");
          forget.type = "button";
          forget.setAttribute("aria-label", "Forget " + label);
          forget.addEventListener("click", function() {
            if (!window.confirm("Forget " + label + "? It will need to be paired again before it can be used.")) { return; }
            say("Forgetting " + label + "...", false);
            request("POST", "/bluetooth/forget", {address: device.address}, function(status, reply) {
              if (!reply || !reply.ok) { say((reply && reply.message) || "Could not forget it.", true); }
              else { seenJobRunning = true; }
            });
          });
          actions.appendChild(forget);
          row.appendChild(info);
          row.appendChild(actions);
          els.paired.appendChild(row);
        });
      }
      function loadDevices() {
        if (devicesBusy) { return; }
        devicesBusy = true;
        request("GET", "/bluetooth/devices", null, function(status, data) {
          devicesBusy = false;
          if (status === 200 && data) { renderDevices(data); }
          else { els.state.textContent = "The player did not answer. Reload the page."; }
        });
      }

      // --- pairing mode ----------------------------------------------------------------------------------------
      function renderScan(data) {
        var state = data.state || "idle";
        scanning = state === "scanning";
        els.scanStart.disabled = scanning;
        els.scanStop.classList.toggle("hidden", !scanning);
        var text = "";
        if (scanning) {
          text = "Looking for devices... " + (data.seconds_left || 0) + " seconds left. Put your device into pairing mode now.";
        } else if (data.message && data.message !== outdated) {
          text = data.message;
        }
        els.scanStatus.textContent = text;
        var devices = data.devices || [];
        els.found.hidden = !devices.length;
        // Rows that are there already stay as they are: replacing a button while it is being pressed loses the press.
        devices.forEach(function(device, index) {
          var key = [device.address, device.name, device.kind_label].join("|");
          var there = els.found.children[index];
          if (there && there.getAttribute("data-key") === key) { return; }
          var row = foundRow(device);
          row.setAttribute("data-key", key);
          if (there) { els.found.replaceChild(row, there); } else { els.found.appendChild(row); }
        });
        while (els.found.children.length > devices.length) { els.found.removeChild(els.found.lastChild); }
      }
      function foundRow(device) {
        var label = device.name || device.address;
        var row = el("div", "settings-row media-row");
        var info = el("div");
        info.appendChild(el("div", "setting-name", label));
        info.appendChild(el("div", "hint", device.kind_label || "Other device"));
        var actions = el("div", "row-actions");
        var pair = el("button", "small-button", "Pair");
        pair.type = "button";
        pair.setAttribute("aria-label", "Pair " + label);
        pair.addEventListener("click", function() {
          say("Pairing with " + label + "... this can take a minute or more.", false);
          request("POST", "/bluetooth/pair", {address: device.address}, function(status, reply) {
            if (!reply || !reply.ok) { say((reply && reply.message) || "Could not start pairing.", true); }
            else { seenJobRunning = true; pairing = {address: device.address, label: label, failed: ""}; outdated = ""; }
          });
        });
        actions.appendChild(pair);
        row.appendChild(info);
        row.appendChild(actions);
        return row;
      }
      function loadPairing() {
        request("GET", "/bluetooth/pairing", null, function(status, data) {
          if (status !== 200 || !data) { return; }
          renderScan(data);
          var job = data.job || {};
          if (job.state === "running") {
            seenJobRunning = true;
          } else if (job.state === "done" && seenJobRunning) {
            seenJobRunning = false;
            say(job.message || (job.ok ? "Done." : "That did not work."), !job.ok);
            if (pairing) { if (job.ok) { pairing = null; } else { pairing.failed = job.message; } }
            loadDevices();
          }
        });
      }
      els.scanStart.addEventListener("click", function() {
        say("", false);
        request("POST", "/bluetooth/pairing/start", {}, function(status, data) {
          if (data) { renderScan(data); }
        });
      });
      els.scanStop.addEventListener("click", function() {
        request("POST", "/bluetooth/pairing/stop", {}, function(status, data) {
          if (data) { renderScan(data); }
        });
      });

      // --- controller test -------------------------------------------------------------------------------------
      function pickControllerForTest(name) {
        var target = null;
        for (var i = 0; i < els.testPick.options.length; i += 1) {
          var option = els.testPick.options[i];
          if (name && option.textContent.indexOf(name) === 0) { target = option; }
        }
        if (target) {
          els.testPick.value = target.value;
          els.testStart.focus();
          els.testStart.scrollIntoView({block: "center"});
        } else {
          say("That controller is not connected right now. Press a button on it to wake it up, then try again.", true);
          loadTest();
        }
      }
      function renderTest(data) {
        var snap = data.test || {};
        var running = snap.state === "running";
        testRunning = running;
        if (!running) {
          lastGamepads = data.gamepads || [];
          var previous = els.testPick.value;
          clear(els.testPick);
          lastGamepads.forEach(function(pad) {
            var option = el("option", "", pad.name + " (" + pad.path + ")");
            option.value = pad.path;
            els.testPick.appendChild(option);
          });
          if (previous) { els.testPick.value = previous; }
        }
        var hasPads = lastGamepads.length > 0;
        els.testPick.disabled = running || !hasPads;
        els.testStart.disabled = running || !hasPads || data.evdev === false;
        els.testStop.classList.toggle("hidden", !running);
        if (data.evdev === false) {
          els.testNote.textContent = "Controller testing needs the python3-evdev package, which the installer adds with --with-tv. It is not installed on this player.";
        } else if (snap.state === "error") {
          els.testNote.textContent = snap.message || "The test could not run.";
        } else if (!hasPads && !running) {
          els.testNote.textContent = "No controller is connected. Pair one above, or plug one in, then press a button on it.";
        } else {
          els.testNote.textContent = "";
        }
        var active = running || snap.state === "finished";
        els.testBox.hidden = !active;
        if (!active) { return; }
        var controls = snap.controls || [];
        var current = null;
        controls.forEach(function(control) { if (control.id === snap.current_step) { current = control; } });
        if (snap.all_required_seen) {
          els.testPrompt.textContent = "Every required button was seen.";
          els.testPrompt.className = "bt-prompt is-done";
          els.testRole.textContent = "";
        } else if (current) {
          els.testPrompt.textContent = "Press: " + current.label;
          els.testPrompt.className = "bt-prompt";
          var help = [];
          if (current.hint) { help.push(current.hint); }
          if (current.role) { help.push("(" + current.role + ")"); }
          els.testRole.textContent = help.join(" ");
        } else {
          els.testPrompt.textContent = snap.message || "Press any button.";
          els.testPrompt.className = "bt-prompt";
          els.testRole.textContent = "";
        }
        clear(els.testChips);
        controls.forEach(function(control) {
          var short = String(control.label).split(":")[0] + (control.optional ? " (optional)" : "");
          els.testChips.appendChild(el("li", "bt-chip" + (control.optional ? " is-optional" : "") + (control.seen ? " is-seen" : "") + (control.current ? " is-current" : ""), short));
        });
        var lines = (snap.log || []).slice(-8).map(function(item) { return item.name + " " + item.value; });
        var unknown = (snap.unknown_events || []).slice(-3).map(function(item) { return item.name; });
        var text = lines.length ? "Last: " + lines.join(", ") : "Waiting for a button...";
        if (unknown.length) { text += " | Not on the standard list: " + unknown.join(", "); }
        els.testLog.textContent = text;
        els.testSummary.textContent = running ? ((snap.seconds_left || 0) + " seconds left in this test.") : (data.summary || "");
      }
      function loadTest() {
        if (testBusy) { return; }
        testBusy = true;
        request("GET", "/bluetooth/test", null, function(status, data) {
          testBusy = false;
          if (status === 200 && data) { renderTest(data); }
        });
      }
      els.testStart.addEventListener("click", function() {
        say("", false);
        request("POST", "/bluetooth/test/start", {path: els.testPick.value}, function(status, data) {
          if (!data || !data.ok) { say((data && data.message) || "The test could not start.", true); }
          loadTest();
        });
      });
      els.testStop.addEventListener("click", function() {
        request("POST", "/bluetooth/test/stop", {}, function() { loadTest(); });
      });

      // --- mapping the buttons ---------------------------------------------------------------------------------
      function renderMapping(data) {
        var snap = data.mapping || {};
        var state = snap.state || "idle";
        var active = state === "running" || state === "review";
        mapActive = active;
        mapState = state;
        if (!active) {
          var pads = data.gamepads || [];
          var padSig = JSON.stringify(pads);
          if (padSig !== mapPadSig) {
            mapPadSig = padSig;
            var previous = els.mapPick.value;
            clear(els.mapPick);
            pads.forEach(function(pad) {
              var option = el("option", "", pad.name + " (" + pad.path + ")");
              option.value = pad.path;
              els.mapPick.appendChild(option);
            });
            if (previous) { els.mapPick.value = previous; }
            mapPadCount = pads.length;
          }
        }
        els.mapPick.disabled = active || !mapPadCount;
        els.mapStart.disabled = active || !mapPadCount || data.evdev === false;
        els.mapCancel.classList.toggle("hidden", !active);
        var note = "";
        if (data.evdev === false) {
          note = "Mapping buttons needs the python3-evdev package, which the installer adds with --with-tv. It is not installed on this player.";
        } else if (state === "error" || state === "saved" || (state === "idle" && snap.device_name)) {
          note = snap.message || "";
        } else if (!mapPadCount && !active) {
          note = "No controller is connected. Pair one above, or plug one in, then press a button on it.";
        }
        els.mapNote.textContent = note;
        els.mapBox.hidden = !active;
        if (active) {
          if (state === "review") {
            els.mapPrompt.textContent = "All done";
            els.mapPrompt.className = "bt-prompt is-done";
            els.mapHint.textContent = snap.message || "";
          } else {
            els.mapPrompt.textContent = "Press: " + (snap.prompt || "") + (snap.optional ? " (optional)" : "");
            els.mapPrompt.className = "bt-prompt";
            els.mapHint.textContent = snap.hint || "";
          }
          els.mapWarn.textContent = snap.note || "";
          els.mapWarn.classList.toggle("hidden", !snap.note);
          clear(els.mapChips);
          (snap.steps || []).forEach(function(step) {
            var cls = "bt-chip" + (step.optional ? " is-optional" : "") + (step.state === "done" ? " is-seen" : "")
              + (step.state === "current" ? " is-current" : "") + (step.state === "skipped" ? " is-skipped" : "");
            els.mapChips.appendChild(el("li", cls, step.label + (step.captured ? ": " + step.captured : "")));
          });
          els.mapBack.disabled = !snap.can_back;
          els.mapSkip.classList.toggle("hidden", !snap.can_skip);
          els.mapFinish.classList.toggle("hidden", !snap.can_finish);
          els.mapSave.classList.toggle("hidden", !snap.can_save);
          els.mapSummary.textContent = (snap.seconds_left || 0) + " seconds until the mapping stops by itself. Nothing is used until you press Save.";
        }
        var saved = data.saved || [];
        var savedSig = JSON.stringify(saved);
        if (savedSig !== mapSavedSig) {
          mapSavedSig = savedSig;
          clear(els.mapSaved);
          els.mapSaved.hidden = !saved.length;
          els.mapSavedHeading.hidden = !saved.length;
          saved.forEach(function(item) {
            var row = el("div", "settings-row media-row");
            var info = el("div");
            info.appendChild(el("div", "setting-name", item.name));
            info.appendChild(el("div", "hint", "Your own map (" + item.controls + " controls)"));
            var actions = el("div", "row-actions");
            var reset = el("button", "small-button secondary", "Use automatic mapping");
            reset.type = "button";
            reset.setAttribute("aria-label", "Use the automatic mapping for " + item.name);
            reset.addEventListener("click", function() {
              request("POST", "/bluetooth/mapping/reset", {key: item.key}, function(status, reply) {
                els.mapResult.textContent = (reply && reply.message) || "Could not change it.";
                // The "Saved" message of a finished mapping is about the map that was just given up.
                if (mapState === "saved") { mapAction("cancel"); } else { loadMapping(true); }
              });
            });
            actions.appendChild(reset);
            row.appendChild(info);
            row.appendChild(actions);
            els.mapSaved.appendChild(row);
          });
        }
        if (data.layout && document.activeElement !== els.layoutPick) { els.layoutPick.value = data.layout; }
      }
      function loadMapping(force) {
        if (mapBusy && !force) { return; }
        mapBusy = true;
        mapSeq += 1;
        var seq = mapSeq;
        request("GET", "/bluetooth/mapping", null, function(status, data) {
          if (seq !== mapSeq) { return; }
          mapBusy = false;
          if (status === 200 && data) { renderMapping(data); }
        });
      }
      function mapAction(action, fields) {
        request("POST", "/bluetooth/mapping/" + action, fields || {}, function(status, reply) {
          if (reply && reply.ok === false && reply.message) { els.mapResult.textContent = reply.message; }
          loadMapping(true);
        });
      }
      els.mapStart.addEventListener("click", function() {
        say("", false);
        els.mapResult.textContent = "";
        mapAction("start", {path: els.mapPick.value});
      });
      els.mapCancel.addEventListener("click", function() { mapAction("cancel"); });
      els.mapBack.addEventListener("click", function() { mapAction("back"); });
      els.mapSkip.addEventListener("click", function() { mapAction("skip"); });
      els.mapFinish.addEventListener("click", function() { mapAction("finish"); });
      els.mapSave.addEventListener("click", function() { mapAction("save"); });
      els.layoutPick.addEventListener("change", function() {
        request("POST", "/bluetooth/mapping/layout", {layout: els.layoutPick.value}, function(status, reply) {
          els.layoutNote.textContent = (reply && reply.message) || "Could not save that choice.";
          loadMapping(true);
        });
      });

      // --- polling, only while this tab is showing -------------------------------------------------------------
      window.setInterval(function() {
        if (!visible()) { return; }
        tick += 1;
        loadPairing();
        if (tick % 6 === 1 && !scanning) { loadDevices(); }
        if (tick % 5 === 2 && !testRunning) { loadTest(); }
        if (tick % 5 === 3 && !mapActive) { loadMapping(false); }
      }, 1000);
      window.setInterval(function() {
        if (visible() && testRunning) { loadTest(); }
        if (visible() && mapActive) { loadMapping(false); }
      }, 300);
      document.querySelectorAll('[data-tab-target="bluetooth"]').forEach(function(button) {
        button.addEventListener("click", function() { tick = 0; loadDevices(); loadPairing(); loadTest(); loadMapping(true); });
      });
      if (visible()) { loadDevices(); loadPairing(); loadTest(); loadMapping(true); }
    })();
"""


def render_bluetooth_panel(csrf_token: str = "") -> str:
    """The Bluetooth tab's skeleton. The page's script supplies the csrf token, so none is needed in the markup."""
    return """
    <p class="message tv-busy-note">Pairing, scanning and the controller test are switched off while a game or video plays on the TV. They come back when it ends.</p>
    <div data-bt-panel data-tv-heavy>
      <section class="card bt-card" aria-labelledby="bt-paired-heading">
        <h2 id="bt-paired-heading">Paired devices</h2>
        <p class="hint" data-bt-state aria-live="polite">Loading...</p>
        <p class="message hidden" data-bt-message role="status"></p>
        <div class="settings-list" data-bt-paired hidden></div>
        <p class="hint" data-bt-empty hidden>No devices are paired yet. Use Pair a new device below.</p>
      </section>
      <section class="card bt-card" aria-labelledby="bt-pair-heading">
        <h2 id="bt-pair-heading">Pair a new device</h2>
        <p class="hint">Press Enter pairing mode, then put the speaker, headphones or controller into its own pairing mode (usually hold its Bluetooth or pair button until its light flashes). Headphones and speakers can take half a minute to show up. The player looks for a little over a minute and lists what it finds. Choose Pair next to the one you want.</p>
        <div class="bt-pair-actions">
          <button type="button" data-bt-scan-start>Enter pairing mode</button>
          <button type="button" class="secondary hidden" data-bt-scan-stop>Stop looking</button>
        </div>
        <p class="hint" data-bt-scan-status aria-live="polite"></p>
        <div class="settings-list" data-bt-found hidden></div>
      </section>
      <section class="card bt-card" aria-labelledby="bt-test-heading">
        <h2 id="bt-test-heading">Test a controller</h2>
        <p class="hint">Check that every button on a game controller reaches the player. Start the test, then press the button it asks for; each button turns green once it has been seen. This shows what the controller itself sends. If a button is green here but does the wrong thing in a game, change it in Map a controller's buttons below.</p>
        <label for="bt-test-pick">Controller</label>
        <select id="bt-test-pick" class="settings-select" data-bt-test-pick disabled></select>
        <p class="hint" data-bt-test-note aria-live="polite"></p>
        <div class="bt-pair-actions">
          <button type="button" data-bt-test-start disabled>Start test</button>
          <button type="button" class="secondary hidden" data-bt-test-stop>Stop test</button>
        </div>
        <div data-bt-test-box hidden>
          <div class="bt-prompt" data-bt-test-prompt aria-live="polite"></div>
          <p class="hint bt-role" data-bt-test-role></p>
          <ul class="bt-chips" data-bt-test-chips aria-label="Buttons seen so far"></ul>
          <div class="bt-log" data-bt-test-log aria-live="off"></div>
          <p class="hint" data-bt-test-summary aria-live="polite"></p>
        </div>
      </section>
      <section class="card bt-card" aria-labelledby="bt-map-heading">
        <h2 id="bt-map-heading">Map a controller's buttons</h2>
        <p class="hint">Before every game the player works out which button does what from the controller itself, laid out like a Super Nintendo pad. If you want something different, map it yourself: choose the controller, press Start mapping, then press the button you want for each control the page asks for. Controls marked optional can be skipped. Your map is kept for that model of controller and used in every game until you go back to the automatic mapping. Start and Select together always quit a game.</p>
        <label for="bt-map-pick">Controller</label>
        <select id="bt-map-pick" class="settings-select" data-bt-map-pick disabled></select>
        <p class="hint" data-bt-map-note aria-live="polite"></p>
        <p class="hint" data-bt-map-result aria-live="polite"></p>
        <div class="bt-pair-actions">
          <button type="button" data-bt-map-start disabled>Start mapping</button>
          <button type="button" class="secondary hidden" data-bt-map-cancel>Cancel</button>
        </div>
        <div data-bt-map-box hidden>
          <div class="bt-prompt" data-bt-map-prompt aria-live="polite"></div>
          <p class="hint bt-role" data-bt-map-hint></p>
          <p class="message error bt-warn hidden" data-bt-map-warn role="status"></p>
          <ul class="bt-chips" data-bt-map-chips aria-label="Controls mapped so far"></ul>
          <div class="bt-pair-actions">
            <button type="button" class="secondary" data-bt-map-back>Back</button>
            <button type="button" class="secondary hidden" data-bt-map-skip>Skip this one</button>
            <button type="button" class="secondary hidden" data-bt-map-finish>Finish now</button>
            <button type="button" class="hidden" data-bt-map-save>Save this map</button>
          </div>
          <p class="hint" data-bt-map-summary aria-live="off"></p>
        </div>
        <h3 class="bt-sub" data-bt-map-saved-heading hidden>Maps you made</h3>
        <div class="settings-list" data-bt-map-saved hidden></div>
        <h3 class="bt-sub">Face buttons without a map of your own</h3>
        <label for="bt-layout-pick">The four buttons on the right</label>
        <select id="bt-layout-pick" class="settings-select" data-bt-layout-pick>
          <option value="nintendo">Super Nintendo positions: bottom is B, right is A, left is Y, top is X</option>
          <option value="xbox">Xbox letters: bottom is A, right is B, left is X, top is Y</option>
        </select>
        <p class="hint" data-bt-layout-note aria-live="polite"></p>
      </section>
    </div>
    """
