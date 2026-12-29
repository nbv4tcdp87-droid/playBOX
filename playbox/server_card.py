"""The setup page's card for a media server (Jellyfin, Navidrome): signing in, browsing it, and downloading from it."""
from __future__ import annotations

import html
from dataclasses import dataclass

from .web_common import render_csrf_input

SERVER_CARD_CSS = """
    .server-tools { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; align-items: center; margin: 12px 0 0; }
    .server-tools input, .server-tools button { margin: 0; min-height: 44px; }
    .server-tools button { width: auto; padding: 8px 16px; }
    .server-path { display: flex; flex-wrap: wrap; gap: 4px 6px; align-items: center; margin: 12px 0 0; font-size: 0.92rem; }
    .server-path button, .server-folder { width: auto; min-height: 0; margin: 0; padding: 2px 0; background: none; color: #2e7d79; text-align: left; }
    .server-path button:hover, .server-folder:hover { background: none; text-decoration: underline; }
    .server-card .settings-row > div { min-width: 0; overflow-wrap: anywhere; }
    .server-card .settings-row .small-button { width: auto; margin: 0; }
    .server-bar { height: 6px; margin-top: 6px; border-radius: 3px; background: #e3e9e7; overflow: hidden; }
    .server-bar span { display: block; height: 100%; background: #2e7d79; }
    .server-card [hidden] { display: none; }
"""

SERVER_CARD_JS = r"""
    document.querySelectorAll("[data-server-card]").forEach(function(card) {
      var base = "/" + card.getAttribute("data-server-card");
      var top = card.getAttribute("data-server-top");
      function part(name) { return card.querySelector("[data-server-" + name + "]"); }
      function make(tag, className, text) {
        var element = document.createElement(tag);
        if (className) { element.className = className; }
        if (text) { element.textContent = text; }
        return element;
      }
      function smallButton(text, label, action) {
        var button = make("button", "small-button secondary", text);
        button.type = "button";
        button.setAttribute("aria-label", label);
        button.addEventListener("click", function() { button.disabled = true; action(button); });
        return button;
      }
      function say(text, bad) {
        var box = part("message");
        box.textContent = text || "";
        box.className = "message" + (bad ? " error" : "");
        box.hidden = !text;
      }
      function answer(status, data) { return data || {ok: false, message: "The player did not answer."}; }
      function getJson(path, done) {
        var request = new XMLHttpRequest();
        request.open("GET", path, true);
        request.onloadend = function() {
          var data = null;
          try { data = JSON.parse(request.responseText); } catch (error) {}
          done(answer(request.status, data));
        };
        request.send();
      }

      var signInForm = part("sign-in");
      if (signInForm) {
        signInForm.addEventListener("submit", function(event) {
          event.preventDefault();
          var button = signInForm.querySelector("button[type=submit]");
          var fields = {};
          ["server_url", "username", "password"].forEach(function(name) { fields[name] = signInForm.elements[name].value; });
          button.disabled = true;
          say("Signing in...", false);
          postFields(base + "/sign-in", fields, function(status, data) {
            data = answer(status, data);
            if (data.ok) { window.location.reload(); return; }
            button.disabled = false;
            say("Login failed: " + data.message, true);
          });
        });
      }
      var signOut = part("sign-out");
      if (signOut) {
        signOut.addEventListener("click", function() {
          if (!window.confirm(signOut.getAttribute("data-question"))) { return; }
          signOut.disabled = true;
          postFields(base + "/sign-out", {}, function() { window.location.reload(); });
        });
      }

      var list = part("list");
      if (!list) { return; }
      var trail = [{id: "", title: top}];  // where we are, from the top
      var words = "";
      var shown = 0;
      var asked = 0;

      function rowFor(item) {
        var row = make("div", "settings-row");
        var text = make("div");
        if (item.open) {
          var open = make("button", "server-folder setting-name", item.title);
          open.type = "button";
          open.addEventListener("click", function() {
            if (words) { trail = [trail[0]]; }  // found by a search: the way back from it is the top
            words = "";
            part("search").value = "";
            trail.push({id: item.open === true ? item.id : item.open, title: item.opens || item.title});
            load();
          });
          text.appendChild(open);
        } else {
          text.appendChild(make("div", "setting-name", item.title));
        }
        if (item.note) { text.appendChild(make("div", "hint", item.note)); }
        row.appendChild(text);
        if (item.download) {
          var side = make("div");
          if (item.stored) {
            side.appendChild(make("span", "ok", "On this player"));
          } else {
            var button = smallButton(item.update ? "Update" : "Download", "Download " + item.title + " to the player", function() {
              postFields(base + "/download", {item_id: item.id}, function(status, data) {
                data = answer(status, data);
                if (!data.ok) { button.disabled = false; say(data.message, true); return; }
                say("", false);
                arriving[item.id] = true;
                showDownloads(data.downloads);
              });
            });
            button.setAttribute("data-tv-heavy", "");
            button.setAttribute("data-server-item", item.id);
            button.setAttribute("data-idle-text", button.textContent);
            side.appendChild(button);
          }
          row.appendChild(side);
        }
        return row;
      }
      function showTrail() {
        var path = part("path");
        path.textContent = "";
        var steps = words ? [trail[0], {title: 'Search for "' + words + '"'}] : trail;
        steps.forEach(function(step, index) {
          if (index) { path.appendChild(make("span", "", "\u203a")); }
          if (index === steps.length - 1) { path.appendChild(make("strong", "", step.title)); return; }
          var back = make("button", "", step.title);
          back.type = "button";
          back.addEventListener("click", function() { words = ""; part("search").value = ""; trail = trail.slice(0, index + 1); load(); });
          path.appendChild(back);
        });
      }
      function load(more) {
        var ticket = asked += 1;
        var start = more ? shown : 0;
        if (!more) { list.textContent = ""; showTrail(); }
        part("more").hidden = true;
        part("note").textContent = "Loading...";
        var where = words ? "q=" + encodeURIComponent(words) : "parent=" + encodeURIComponent(trail[trail.length - 1].id);
        getJson(base + "/items?" + where + "&start=" + start, function(data) {
          if (ticket !== asked) { return; }  // something else was opened meanwhile
          part("note").textContent = "";
          if (!data.ok) { say(data.message, true); return; }
          say("", false);
          data.items.forEach(function(item) { list.appendChild(rowFor(item)); });
          shown = start + 40;
          if (!list.children.length) { part("note").textContent = words ? "Nothing matches your search." : "There is nothing in here."; }
          part("more").hidden = !data.more;
          markDownloads();
        });
      }
      part("more").addEventListener("click", function() { load(true); });
      part("search-form").addEventListener("submit", function(event) {
        event.preventDefault();
        words = part("search").value.trim();
        load();
      });

      // Downloads: shown above the list, wherever in it the person goes on looking.
      // A finished one counts only on the page that saw it arrive. After that the lists know what is on the
      // player, also when it has been removed since.
      var downloads = [];
      var arriving = {};
      var polling = false;
      function markDownloads() {
        list.querySelectorAll("[data-server-item]").forEach(function(button) {
          var mine = downloads.filter(function(item) { return item.id === button.getAttribute("data-server-item"); })[0];
          var state = mine ? mine.state : "";
          button.disabled = state === "queued" || state === "working" || state === "done";
          button.textContent = state === "queued" ? "Waiting" : state === "working" ? "Downloading" : state === "done" ? "On this player" : state === "failed" ? "Retry" : button.getAttribute("data-idle-text");
        });
      }
      function showDownloads(items) {
        items.forEach(function(item) { if (item.state === "queued" || item.state === "working") { arriving[item.id] = true; } });
        items = items.filter(function(item) { return item.state !== "done" || arriving[item.id]; });
        downloads = items;
        var box = part("downloads");
        var rows = part("download-rows");
        rows.textContent = "";
        items.forEach(function(item) {
          var row = make("div", "settings-row");
          var text = make("div");
          text.appendChild(make("div", "setting-name", item.title));
          text.appendChild(make("div", item.state === "failed" ? "hint bad" : "hint", item.message));
          if (item.state === "working") {
            var bar = make("div", "server-bar");
            var fill = make("span");
            fill.style.width = item.percent + "%";
            bar.appendChild(fill);
            text.appendChild(bar);
          }
          row.appendChild(text);
          var name = item.state === "failed" || item.state === "done" ? "Clear" : "Cancel";
          row.appendChild(smallButton(name, name + " " + item.title, function() {
            postFields(base + "/cancel", {item_id: item.id}, function(status, data) { if (data && data.ok) { showDownloads(data.downloads); } });
          }));
          rows.appendChild(row);
        });
        box.hidden = items.length === 0;
        part("finished").hidden = !items.some(function(item) { return item.state === "done"; });
        markDownloads();
        var active = items.some(function(item) { return item.state === "queued" || item.state === "working"; });
        if (active && !polling) { polling = true; window.setTimeout(poll, 2000); }
      }
      function poll() {
        polling = false;
        if (document.hidden || card.offsetParent === null) { polling = true; window.setTimeout(poll, 2000); return; }
        getJson(base + "/status", function(data) {
          if (data.ok) { showDownloads(data.downloads); return; }
          polling = true;
          window.setTimeout(poll, 5000);
        });
      }

      // The server is only asked once the card is on the screen, not on every load of the setup page.
      var firstLook = window.setInterval(function() {
        if (document.hidden || card.offsetParent === null) { return; }
        window.clearInterval(firstLook);
        load();
        getJson(base + "/status", function(data) { if (data.ok) { showDownloads(data.downloads); } });
      }, 400);
    });
"""


@dataclass(frozen=True)
class ServerCard:
    """The words and names in which one server's card differs from another's."""

    key: str  # the requests go to "/<key>/..."
    name: str
    example: str  # an address, for the empty field
    intro: str
    password_note: str
    signed_in_note: str
    finished_note: str
    sign_out_question: str
    top: str  # what the first page of the list is called


def render_server_card(card: ServerCard, csrf_token: str, url: str, username: str, signed_in: bool) -> str:
    """The notes in `card` are written by us and may hold markup; the address and the user name are escaped here."""
    key, name = card.key, card.name
    if not signed_in:
        body = f"""
      <p class="hint">{card.intro}</p>
      <p class="hint">{card.password_note}</p>
      <form method="post" action="/{key}/sign-in" data-server-sign-in>
        {render_csrf_input(csrf_token)}
        <label for="{key}-url">{name} server URL</label>
        <input id="{key}-url" name="server_url" value="{html.escape(url, quote=True)}" placeholder="{card.example}" required>
        <label for="{key}-username">Username</label>
        <input id="{key}-username" name="username" autocomplete="username" required>
        <label for="{key}-password">Password</label>
        <input id="{key}-password" name="password" type="password" autocomplete="current-password">
        <button type="submit">Log In Player</button>
      </form>"""
    else:
        body = f"""
      <div class="settings-row">
        <div>
          <div class="setting-name">Signed in{f" as {html.escape(username)}" if username else ""}</div>
          <div class="hint">{html.escape(url)}</div>
        </div>
        <button class="small-button secondary" type="button" data-server-sign-out data-question="{html.escape(card.sign_out_question, quote=True)}">Sign out</button>
      </div>
      <p class="hint">{card.signed_in_note}</p>
      <div data-server-downloads hidden>
        <h3>Downloads</h3>
        <div class="settings-list" data-server-download-rows aria-live="polite"></div>
        <p class="hint" data-server-finished hidden>{card.finished_note}</p>
      </div>
      <form class="server-tools" data-server-search-form>
        <label class="sr-only" for="{key}-search">Search {name}</label>
        <input id="{key}-search" type="search" placeholder="Search {name}" maxlength="100" autocomplete="off" data-server-search>
        <button type="submit">Search</button>
      </form>
      <nav class="server-path" data-server-path aria-label="Where you are in {name}"></nav>
      <div class="settings-list" data-server-list></div>
      <p class="hint" data-server-note aria-live="polite"></p>
      <button class="small-button secondary" type="button" data-server-more hidden>Show more</button>"""
    return f"""
    <section class="card server-card" aria-labelledby="{key}-heading" data-server-card="{key}" data-server-top="{html.escape(card.top, quote=True)}">
      <h2 id="{key}-heading">{name}</h2>
      <p class="message" data-server-message role="status" hidden></p>{body}
    </section>
    """
