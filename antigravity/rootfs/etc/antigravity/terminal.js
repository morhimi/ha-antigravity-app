// Added to the ttyd page by nginx (see nginx.conf) to make Google sign-in usable.
//
// agy prints a sign-in link of about 400 characters. Its own sign-in screen breaks
// that link into separate lines, so the terminal can only open the first piece, and
// tmux mouse mode gets in the way of copying it. While a link is on screen, a bar
// offers the whole link and a box for the authorization code.
(function () {
  "use strict";

  const URL_CHARS = /^[\w\-.~:/?#[\]@!$&'()*+,;=%]+$/;
  const BLANK_OR_RULE = /^[\s─━]*$/;

  // Only Antigravity's own sign-in: the terminal can show text from anywhere.
  function isSignInUrl(text) {
    try {
      const url = new URL(text);
      const redirect = new URL(url.searchParams.get("redirect_uri"));
      return (
        url.origin === "https://accounts.google.com" &&
        url.pathname.startsWith("/o/oauth2/") &&
        redirect.origin === "https://antigravity.google" &&
        Boolean(url.searchParams.get("code_challenge")) &&
        Boolean(url.searchParams.get("state"))
      );
    } catch {
      return false;
    }
  }

  // Returns the last complete sign-in link in the given screen lines, or null.
  function findSignInUrl(lines) {
    for (let first = lines.length - 1; first >= 0; first--) {
      const start = lines[first].indexOf("https://");
      if (start === -1) continue;
      let url = lines[first].slice(start).trimEnd();
      // The link fills each line before it continues on the next, so a shorter line is its last.
      // If its last line happens to be full, the gap that agy leaves below the link ends it.
      const width = lines[first].trimEnd().length;
      let next = first + 1;
      while (
        next < lines.length &&
        lines[next - 1].trimEnd().length >= width &&
        URL_CHARS.test(lines[next].trim())
      ) {
        url += lines[next++].trim();
      }
      // After a full line without a gap below it, the rest of the link may be out of view:
      // below the screen or behind the tmux status bar.
      const ended =
        lines[next - 1].trimEnd().length < width ||
        (next < lines.length && BLANK_OR_RULE.test(lines[next]));
      if (ended && URL_CHARS.test(url) && isSignInUrl(url)) return url;
    }
    return null;
  }

  if (typeof module !== "undefined") {
    module.exports = { findSignInUrl };
    return;
  }

  let signInUrl = null;
  let finishedUrl = null;

  // ttyd silently drops input while disconnected and does not expose its connection.
  // This script loads before ttyd's, so it can keep track of the socket ttyd opens.
  let socket = null;
  window.WebSocket = class extends window.WebSocket {
    constructor(...args) {
      super(...args);
      socket = this;
    }
  };
  const isConnected = () => Boolean(window.term && socket && socket.readyState === WebSocket.OPEN);

  // ttyd opens links by creating an empty window and then pointing it at the address.
  // The Home Assistant apps for iOS and macOS refuse empty windows, so wait for the address.
  const openWindow = window.open.bind(window);
  window.open = function (url, ...rest) {
    if (url) return openWindow(url, ...rest);
    return {
      opener: null,
      location: {
        set href(target) {
          const isPiece = signInUrl && signInUrl.startsWith(target);
          openWindow(isPiece ? signInUrl : target, "_blank", "noopener");
        },
      },
    };
  };

  function screenLines() {
    const term = window.term;
    if (!term) return [];
    const buffer = term.buffer.active;
    const read = (row) => buffer.getLine(row)?.translateToString(true) ?? "";
    // On a short screen the link can start above the first visible line. Go back only
    // while the text looks like part of a link, so older links stay out of reach.
    let top = buffer.viewportY;
    const limit = Math.max(0, top - 25);
    while (top > limit && URL_CHARS.test(read(top).trim())) top--;
    const lines = [];
    for (let row = top; row < buffer.viewportY + term.rows; row++) lines.push(read(row));
    return lines;
  }

  function createBar() {
    const style = document.createElement("style");
    style.textContent = `
      #sign-in-bar { position: fixed; inset: auto 0 0 0; z-index: 10; display: flex; flex-wrap: wrap;
        gap: 8px; align-items: center; padding: 12px; background: #1f2937; color: #fff;
        border-top: 2px solid #38bdf8; font: 16px system-ui, sans-serif; }
      #sign-in-bar[hidden] { display: none; }
      #sign-in-bar form { display: flex; flex: 1 1 260px; gap: 8px; margin: 0; }
      #sign-in-bar a, #sign-in-bar button { padding: 10px 14px; border: 0; border-radius: 6px;
        background: #38bdf8; color: #0b1220; font: inherit; font-weight: 600; text-decoration: none;
        cursor: pointer; }
      #sign-in-bar input { flex: 1; min-width: 0; padding: 10px; border: 1px solid #94a3b8;
        border-radius: 6px; background: #fff; color: #0b1220; font: inherit; }
      #sign-in-bar [role=status] { flex-basis: 100%; }
      #sign-in-bar [role=status]:empty { display: none; }`;
    document.head.append(style);

    const bar = document.createElement("div");
    bar.id = "sign-in-bar";
    bar.hidden = true;
    bar.innerHTML = `
      <a target="_blank" rel="noopener noreferrer">1. Open Google sign-in</a>
      <form autocomplete="off">
        <input aria-label="Authorization code" placeholder="2. Paste the code here"
          autocapitalize="off" autocorrect="off" spellcheck="false" required>
        <button>Send</button>
      </form>
      <button type="button" aria-label="Close" title="Close">&times;</button>
      <span role="status"></span>`;
    document.body.append(bar);

    // A used link stays in the scrollback. Without this, the bar would stay too, and
    // a code sent after signing in would reach the shell. A failed try prints a new link.
    function finish() {
      finishedUrl = signInUrl;
      bar.hidden = true;
      if (window.term) window.term.focus();
    }
    bar.querySelector("[aria-label=Close]").addEventListener("click", finish);

    const input = bar.querySelector("input");
    const status = bar.querySelector("[role=status]");
    bar.querySelector("form").addEventListener("submit", (event) => {
      event.preventDefault();
      const code = input.value.replace(/\s/g, "");
      if (!code) return;
      if (!isConnected()) {
        status.textContent =
          "The terminal is disconnected. Click it and press Enter to reconnect, then send the code again.";
        return;
      }
      status.textContent = "";
      input.value = "";
      window.term.paste(code);
      // Separate from the paste, or agy's sign-in screen can take Enter as part of it
      setTimeout(() => window.term.input("\r"), 200);
      finish();
    });
    return bar;
  }

  document.addEventListener("DOMContentLoaded", () => {
    const bar = createBar();
    const link = bar.querySelector("a");
    const input = bar.querySelector("input");
    let misses = 0;
    let rowsWithLink = 0;

    setInterval(() => {
      const found = findSignInUrl(screenLines());
      // Ignore a single miss, which can be a half-drawn screen
      misses = found ? 0 : misses + 1;
      if (found) rowsWithLink = window.term.rows;
      if (!found && misses < 2) return;
      // An on-screen keyboard shrinks the terminal, which can push the link out of view.
      // At full size a missing link means that sign-in is over, and a code left in the
      // box must not be sent to the shell.
      const inUse = !bar.hidden && (input.value || bar.contains(document.activeElement));
      if (!found && inUse && window.term.rows < rowsWithLink) return;
      if (found === signInUrl) return;
      signInUrl = found;
      if (found) link.href = found;
      bar.hidden = !found || found === finishedUrl;
    }, 500);
  });
})();
