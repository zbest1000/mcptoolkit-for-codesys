"""The workspace page: one HTML document, one style sheet, one script.

They are served by dashboard.py as three fixed files. Nothing is fetched
from anywhere else, and there is no build step.

The script puts every text on the page with textContent and DOM nodes. It
never builds HTML from data, and the content security policy of the server
forbids inline script, so a log line or a variable name that looks like
markup is shown as the text it is.
"""

HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CODESYS workspace</title>
<link rel="stylesheet" href="/app.css">
</head>
<body>
<header>
 <h1>CODESYS workspace</h1>
 <span id="pill" class="pill none">none</span>
 <span id="project" class="dim"></span>
 <span class="grow"></span>
 <label class="check" id="follow-box" title="Open what the assistant changed last"><input type="checkbox" id="follow"> Follow the assistant</label>
 <button id="refresh" type="button" title="Read the project from CODESYS again" hidden>Read again</button>
 <span class="group">
  <input id="note" type="text" maxlength="200" size="30" placeholder="Note for the assistant (optional)" aria-label="Note for the assistant, sent with the pause" hidden>
  <button id="pause" type="button" title="Tools that change anything are refused until you resume" hidden>Pause the assistant</button>
 </span>
</header>
<div id="paused" class="banner" role="status" hidden></div>
<div id="trouble" class="notice bad" role="alert" hidden></div>
<div id="notice" class="notice" role="status" aria-live="polite" hidden></div>
<div id="dlg"></div>
<section id="gate" class="gate" hidden>
 <p id="gate-text"><b>This page shows status only.</b> To see the project and to accept, revert or pause,
 open the link that the workspace printed in its console window, or paste the token from
 that line here. The token is for you: do not paste it into a chat. The page keeps it in
 memory only, so after a reload it asks again.</p>
 <p id="gate-said" class="why bad" role="alert" hidden></p>
 <form id="gate-form"><input id="token" type="password" autocomplete="off" size="50"
 aria-label="Token"> <button type="submit">Use token</button></form>
</section>
<div id="panes" class="tabs panes" role="tablist" aria-label="Part of the page" hidden></div>
<main id="main" data-pane="side" hidden>
 <nav id="left" aria-label="Project tree">
  <input id="filter" type="search" placeholder="Filter objects" aria-label="Filter objects">
  <div id="tree"><p class="dim">The project has not been read yet.</p></div>
 </nav>
 <section id="view" aria-label="Object">
  <div id="obj-head"></div>
  <div id="obj-tabs" class="tabs" role="tablist" aria-label="What to show of the object"></div>
  <div id="obj-body" tabindex="0"><p class="dim">Choose an object in the tree, or a row in the review list.</p></div>
 </section>
 <aside id="side" aria-label="Review, problems, journal and log">
  <div id="side-tabs" class="tabs" role="tablist" aria-label="Lists"></div>
  <div id="side-body" tabindex="0"></div>
 </aside>
</main>
<section id="cards" class="strip" aria-label="Watcher status"></section>
<script src="/app.js"></script>
</body>
</html>
"""

CSS = """
:root{--bg:#ffffff;--panel:#f6f8fa;--line:#d0d7de;--ink:#1f2328;--dim:#57606a;--blue:#0550ae;
 --add:#dafbe1;--del:#ffebe9;--warn:#7d4e00;--err:#c21c2c;--ok:#116329;--mark:#fff8c5;--paper:#ffffff;
 --hold:#7d4e00;--on:#ffffff;
 --mono:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",Menlo,monospace;
 --sans:system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif}
@media (prefers-color-scheme: dark){:root{--bg:#0d1117;--panel:#161b22;--line:#30363d;--ink:#d6dde4;
 --dim:#9aa4af;--blue:#79c0ff;--add:#12261e;--del:#2d1215;--warn:#e3b341;--err:#ff7b72;--ok:#56d364;
 --mark:#3b2e00;--paper:#141414;--hold:#7d4e00;--on:#0d1117}}
*{box-sizing:border-box}
[hidden]{display:none !important}
html,body{height:100%}
body{font:13px/1.45 var(--sans);background:var(--bg);color:var(--ink);margin:0;padding:10px 12px;
 display:flex;flex-direction:column;gap:8px}
header{display:flex;align-items:center;gap:6px 10px;flex-wrap:wrap}
h1{font-size:15px;margin:0}
.grow{flex:1}
.dim{color:var(--dim)}
.group{display:inline-flex;gap:6px;flex-wrap:wrap}
button,input{font:inherit;color:inherit;background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:4px 10px}
input::placeholder{color:var(--dim);opacity:1}
button{cursor:pointer}
button:hover{border-color:var(--blue)}
button:disabled{opacity:.5;cursor:default}
button.danger{border-color:var(--err);color:var(--err)}
button.go{border-color:var(--ok);color:var(--ok)}
button[data-armed]{background:var(--mark);font-weight:600}
:focus-visible{outline:2px solid var(--blue);outline-offset:1px}
#obj-body:focus-visible,#side-body:focus-visible{outline-offset:-2px}
.check{display:inline-flex;align-items:center;gap:5px}
.check input{padding:0;margin:0}
.strip{display:flex;flex-wrap:wrap;gap:2px 18px;font-size:12px;color:var(--dim);border-top:1px solid var(--line);padding-top:6px}
.card{display:inline-flex;gap:6px;white-space:nowrap}
.v{color:var(--ink);font-family:var(--mono)}
.pill{display:inline-block;padding:1px 9px;border-radius:10px;font-weight:600;color:#fff}
.healthy{background:#116329}.hung{background:#7d4e00}.dead{background:#c21c2c}.none{background:#57606a}
.dlg,.banner{background:var(--hold);color:#fff;padding:8px 10px;border-radius:6px}
.dlg{margin-bottom:6px}
.banner{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.banner span{flex:1 1 240px}
.banner button{background:#fff;color:#1f2328;border-color:#fff}
.notice{border:1px solid var(--line);border-left:4px solid var(--blue);background:var(--panel);padding:6px 10px;border-radius:6px;white-space:pre-wrap;overflow-wrap:anywhere}
.notice.bad{border-left-color:var(--err)}
.gate{border:1px solid var(--line);border-radius:6px;padding:4px 14px 14px;background:var(--panel);max-width:760px}
.gate form{display:flex;gap:8px;flex-wrap:wrap}
.gate input{flex:1 1 220px;min-width:0;max-width:100%;font-family:var(--mono)}
main{flex:1;min-height:0;display:grid;grid-template-columns:minmax(220px,19%) minmax(0,1fr) minmax(300px,27%);gap:10px}
#left,#view,#side{border:1px solid var(--line);border-radius:6px;background:var(--bg);display:flex;flex-direction:column;min-height:0;min-width:0}
#tree,#obj-body,#side-body{flex:1;min-height:0;overflow:auto;padding:8px}
#obj-head{padding:8px 10px 0}
#filter{margin:8px 8px 0}
.tabs.panes{display:none}
.tabs:empty{display:none}
.node{display:flex;align-items:center;gap:3px;min-height:24px}
.node .name{border:0;background:none;padding:1px 5px;text-align:left;border-radius:4px;flex:1 0.01 auto;min-width:3em;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.node .badge{flex:0 0 auto}
.node .badge.now{flex:0 100 auto;min-width:1.2em;overflow:hidden;text-overflow:ellipsis}
.node button.name:hover,.node .name.sel{background:var(--panel)}
.node .name.sel{font-weight:600;box-shadow:inset 3px 0 0 var(--blue)}
.node .notext{color:var(--dim)}
.node span.notext{cursor:default}
.node .twist{flex:0 0 18px;width:18px;border:0;background:none;padding:0;text-align:center;color:var(--dim);border-radius:4px;font-size:14px;line-height:1}
.kids{margin-left:9px;border-left:1px solid var(--line);padding-left:5px}
.badge{font-size:11px;line-height:16px;border-radius:9px;padding:0 6px;font-weight:600;border:1px solid var(--line);white-space:nowrap}
.badge.changed{color:var(--warn);border-color:var(--warn)}
.badge.added{color:var(--ok);border-color:var(--ok)}
.badge.removed,.badge.error{color:var(--err);border-color:var(--err)}
.badge.renamed{color:var(--blue);border-color:var(--blue)}
.badge.warning{color:var(--warn);border-color:var(--warn)}
.badge.now{color:var(--on);background:var(--blue);border-color:var(--blue)}
.tabs{display:flex;gap:2px;border-bottom:1px solid var(--line);padding:4px 8px 0;flex-wrap:wrap}
.tabs button{border:0;border-bottom:2px solid transparent;border-radius:4px 4px 0 0;background:none;padding:5px 10px;color:var(--dim)}
.tabs button:hover{color:var(--ink)}
.tabs button[aria-selected=true]{border-bottom-color:var(--blue);font-weight:600;color:var(--ink)}
.code{border:1px solid var(--line);border-radius:6px;overflow:auto;margin-bottom:12px;font:12.5px/1.5 var(--mono);tab-size:4;-moz-tab-size:4}
.lines{display:inline-block;min-width:100%;vertical-align:top}
.ln{display:flex;white-space:pre;min-height:1.5em;background:var(--bg)}
.ln .no{flex:0 0 3.6em;position:sticky;left:0;background:inherit;text-align:right;padding-right:8px;color:var(--dim);user-select:none;border-right:1px solid var(--line);margin-right:8px}
.ln .tx{flex:1;padding-right:12px}
.ln.add{background:var(--add)}.ln.del{background:var(--del)}
.ln.fold{color:var(--dim);font-style:italic;background:var(--panel)}
.ln.new .no{border-right:3px solid var(--ok)}
.ln.err{background:var(--del)}.ln.warn{background:var(--mark)}
.ln.err .no{color:var(--err);font-weight:600}.ln.warn .no{color:var(--warn);font-weight:600}
.ln.at{outline:2px solid var(--blue);outline-offset:-2px}
.tk{color:var(--blue);font-weight:600}.tt{color:#6639ba}.tc{color:var(--dim);font-style:italic}
.ts{color:#0a6b2d}.tn{color:#953800}.tp{color:#6639ba;font-style:italic}
@media (prefers-color-scheme: dark){.tt,.tp{color:#d2a8ff}.ts{color:#7ee787}.tn{color:#ffa657}}
h2{font-size:13px;margin:2px 0 6px}
h2:not(:first-child){margin-top:14px}
h3{font-size:11px;margin:14px 0 6px;color:var(--dim);text-transform:uppercase;letter-spacing:.04em}
.diagram{border:1px solid var(--line);border-radius:6px;overflow:auto;background:var(--paper);margin-bottom:12px}
.diagram img{display:block}
@media (prefers-color-scheme: dark){.diagram img{filter:invert(.92) hue-rotate(180deg)}}
.row{border:1px solid var(--line);border-radius:6px;padding:7px 9px;margin-bottom:6px}
.row .top{display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.row .name,.headline .title{font-weight:600;overflow-wrap:anywhere}
.row .path,.where,.snip{font-family:var(--mono);font-size:12px;color:var(--dim);overflow-wrap:anywhere}
.snip{color:var(--ink);background:var(--panel);border-radius:4px;padding:1px 6px;margin-top:3px;white-space:pre-wrap}
.plus{color:var(--ok);font-family:var(--mono)}.minus{color:var(--err);font-family:var(--mono)}
.acts{display:flex;gap:6px;flex-wrap:wrap;margin:6px 0 2px}
#side-body>div>.acts{margin-bottom:10px}
.row.sel{border-color:var(--blue);box-shadow:inset 3px 0 0 var(--blue)}
.why{color:var(--dim);font-size:12px;margin:2px 0}
.why.bad{color:var(--err)}
p{margin:4px 0 8px}
ul.plain{margin:4px 0 10px;padding-left:18px}
pre.log{font:12px/1.5 var(--mono);white-space:pre-wrap;overflow-wrap:anywhere;margin:0}
.err{color:var(--err)}.warn{color:var(--warn)}.info{color:var(--dim)}
.headline{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.headline .title{font-size:15px}
.headline .kind{color:var(--dim);font-size:11px;letter-spacing:.04em}
.where{margin:2px 0 4px}
@media (max-width:1000px){
 html,body{height:auto}
 main{display:block}
 .tabs.panes{display:flex;padding:0;position:sticky;top:0;background:var(--bg);z-index:1}
 .panes button{flex:1;padding:9px 6px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
 #left,#view,#side{display:none}
 main[data-pane=tree] #left,main[data-pane=view] #view,main[data-pane=side] #side{display:flex}
 #tree,#obj-body,#side-body{overflow:visible}
 button,input{padding:7px 11px}
 .node{min-height:32px}
 .node .twist{flex-basis:28px;width:28px;padding:5px 0}
 .group{flex:1 1 100%}
 .group input{flex:1;min-width:0}
}
"""

JS = r"""
'use strict';
(function () {
  // Every text is put on the page with textContent. No HTML is built from data.
  var $ = function (id) { return document.getElementById(id); };
  function el(tag, attrs, kids) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (key) {
      var value = attrs[key];
      if (value === null || value === undefined || value === false) { return; }
      if (key === 'text') { node.textContent = String(value); }
      else if (key === 'class') { node.className = value; }
      else if (key === 'on') { Object.keys(value).forEach(function (n) { node.addEventListener(n, value[n]); }); }
      else if (value === true) { node.setAttribute(key, ''); }
      else { node.setAttribute(key, String(value)); }
    });
    (kids || []).forEach(function (kid) { if (kid) { node.appendChild(kid); } });
    return node;
  }
  function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } return node; }
  function fill(node, kids) { clear(node); kids.forEach(function (kid) { if (kid) { node.appendChild(kid); } }); return node; }
  // Fill a part of the page again and keep what the person had there: the
  // control that had the keyboard focus (found again by its data-key) and
  // how far the part, the pane around it and the first thing in it were
  // scrolled.
  function inside(box, node) { while (node) { if (node === box) { return true; } node = node.parentNode; } return false; }
  function refill(box, kids) {
    var had = document.activeElement; var key = null;
    if (had && had !== box && inside(box, had) && had.getAttribute) { key = had.getAttribute('data-key'); }
    var top = box.scrollTop || 0; var inner = box.firstChild ? (box.firstChild.scrollTop || 0) : 0;
    var pane = box.parentNode; var paneTop = pane ? (pane.scrollTop || 0) : 0;
    fill(box, kids);
    if (top) { box.scrollTop = top; }
    if (paneTop) { pane.scrollTop = paneTop; }
    if (inner && box.firstChild) { box.firstChild.scrollTop = inner; }
    if (key !== null) {
      var all = box.querySelectorAll('[data-key]');
      for (var i = 0; i < all.length; i++) {
        if (all[i].getAttribute('data-key') === key) { if (all[i].focus) { all[i].focus(); } break; }
      }
    }
    return box;
  }

  // Only the choice to follow is stored in the browser. The token never is.
  var store = { get: function (k) { try { return window.localStorage.getItem(k); } catch (e) { return null; } },
                set: function (k, v) { try { if (v === null) { window.localStorage.removeItem(k); } else { window.localStorage.setItem(k, v); } } catch (e) { /* kept in memory only */ } } };
  var S = { token: null, rev: -1, state: null, tree: null, review: null, problems: null, journal: null,
            status: null, open: null, object: null, objTab: 'now', sideTab: 'review', worked: null,
            jump: null, scrollTo: false, urls: [], busy: false, closed: {}, openPath: null, objectSeen: null,
            logSeen: null, noToken: false, pane: 'side' };
  function plural(n, word) { return (n || 0) + ' ' + word + (n === 1 ? '' : 's'); }
  function cap(word) { return word ? word.charAt(0).toUpperCase() + word.slice(1) : ''; }
  var DOT = ' \u00b7 ';

  // The token comes in the part of the link after #, which a browser does
  // not send to any server. It is taken out of the address at once and
  // kept in this variable only: not in localStorage and not in
  // sessionStorage, which browsers write to files in the profile. After a
  // reload the page asks for the link again.
  (function takeToken() {
    var m = /(?:^|[#&])t=([A-Za-z0-9_\-]+)/.exec(window.location.hash || '');
    if (m) {
      S.token = m[1];
      try { window.history.replaceState(null, '', window.location.pathname); } catch (e) { window.location.hash = ''; }
    }
  })();

  function notice(text, bad) {
    var box = $('notice');
    if (!text) { box.hidden = true; return; }
    box.textContent = text; box.className = 'notice' + (bad ? ' bad' : ''); box.hidden = false;
  }

  function api(path, body) {
    var opts = { method: body === undefined ? 'GET' : 'POST', headers: {}, cache: 'no-store', credentials: 'omit' };
    if (S.token) { opts.headers['X-Workspace-Token'] = S.token; }
    if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
    return fetch(path, opts).then(function (res) {
      var type = res.headers.get('Content-Type') || '';
      var read = type.indexOf('json') >= 0 ? res.json() : res.text();
      return read.then(function (data) {
        if (res.status === 401 && path !== '/api/status') {
          S.token = null; showGate(true);
          // Why it was refused is said, in the gate.
          var said = $('gate-said'); said.textContent = (data && data.message) || ''; said.hidden = !said.textContent;
        }
        if (!res.ok) {
          var err = new Error((data && data.message) || ('The workspace answered ' + res.status + '.'));
          err.status = res.status; err.data = data; throw err;
        }
        return data;
      });
    });
  }

  function showGate(on) {
    $('gate').hidden = !on; $('main').hidden = on; $('pause').hidden = on; $('note').hidden = on; $('refresh').hidden = on;
    $('panes').hidden = on; $('follow-box').hidden = on;
    if (on) { trouble(''); }
    if (on && S.noToken) {
      // Started with its output in a pipe or a file: there is no token to ask for.
      $('gate-text').textContent = 'This workspace was started without a console window, so no token was made and it shows status only. Start it in a terminal window to see the project and to act.';
      $('gate-form').hidden = true; $('gate-said').hidden = true;
    }
  }

  // ---- status: what the watch page has always shown ----
  function drawStatus(s) {
    var pill = $('pill');
    pill.textContent = s ? s.liveness : 'workspace offline';
    pill.className = 'pill ' + (s && /^(healthy|hung|dead)$/.test(s.liveness) ? s.liveness : 'none');
    if (!s) { return; }
    var hb = s.heartbeat || {};
    var cards = [['pid', s.pid || 'none'], ['mode', hb.mode || 'online'], ['state', hb.state || 'none'], ['busy op', hb.op || 'none'],
      ['heartbeat age', s.heartbeat_age_s != null ? s.heartbeat_age_s + 's' : 'none'],
      ['ready age', s.ready_age_s != null ? s.ready_age_s + 's' : 'none'], ['ops', s.ops_count],
      ['cmd queue', s.command_queue_depth], ['pending results', s.pending_results]];
    // One line at the foot of the page: the project is what the page is for.
    fill($('cards'), cards.map(function (c) {
      return el('span', { class: 'card' }, [el('span', { class: 'k', text: c[0] }), el('span', { class: 'v', text: c[1] })]);
    }));
    var d = s.dialogs || {};
    fill($('dlg'), (d.dialog_count > 0 ? d.dialogs : []).map(function (x) {
      return el('div', { class: 'dlg' }, [el('span', { text: 'A window in CODESYS waits for an answer: ' }),
        el('b', { text: x.title || '' }), el('span', { text: ': ' + (x.text || '') + '  [' + (x.buttons || []).join(', ') + ']' })]);
    }));
  }
  function drawLog() {
    var s = S.status || {};
    return el('pre', { class: 'log' }, (s.log_tail || []).map(function (r) {
      var cls = r.level === 'error' ? 'err' : r.level === 'warn' ? 'warn' : 'info';
      var t = r.ts ? new Date(r.ts * 1000).toLocaleTimeString() : '';
      return el('span', { class: cls, text: t + '  ' + (r.msg || '') + '\n' });
    }));
  }

  // ---- top bar ----
  // What keeps the page from showing the project as it is now. It stands
  // in a line of its own, not in the small print beside the name.
  function trouble(text) {
    var box = $('trouble');
    if (!text) { box.hidden = true; return; }
    if (box.textContent !== text) { box.textContent = text; }
    box.hidden = false;
  }
  function drawState() {
    var st = S.state; if (!st) { return; }
    var p = st.project;
    $('project').textContent = p ? p.name + (st.mirror.age_s != null ? DOT + 'read ' + Math.round(st.mirror.age_s) + ' s ago' : '')
      : (st.mirror.problem ? '' : 'No project read yet.');
    trouble(st.mirror.problem ? st.mirror.problem + (p ? ' The page shows the project as it was last read.' : '') : '');
    var paused = st.pause && st.pause.paused;
    var banner = $('paused');
    banner.hidden = !paused;
    if (paused) {
      fill(banner, [el('span', { text: st.pause.problem ? 'Paused, because the pause state cannot be read: ' + st.pause.problem
        : 'The assistant is paused' + (st.pause.since ? ' since ' + st.pause.since : '') + (st.pause.note ? '. Note: ' + st.pause.note : '') + '. Tools that change anything are refused.' }),
        st.actions ? el('button', { type: 'button', text: 'Resume', on: { click: function () { act('/api/pause', { on: false }); } } }) : null]);
    }
    $('pause').hidden = paused || !st.actions; $('note').hidden = paused || !st.actions;
    $('refresh').hidden = false;
  }

  // ---- the tree ----
  function badge(kind, text, title) { return el('span', { class: 'badge ' + kind, text: text, title: title || kind }); }
  function matches(node, needle) {
    if (!needle) { return true; }
    if ((node.name || '').toLowerCase().indexOf(needle) >= 0) { return true; }
    return (node.children || []).some(function (k) { return matches(k, needle); });
  }
  function drawNode(node, needle) {
    if (!matches(node, needle)) { return null; }
    var kids = node.children || [];
    var shut = !needle && S.closed[node.id];
    function toggle() { S.closed[node.id] = !S.closed[node.id]; drawTree(); }
    // An object with nothing to open and nothing under it is a text, not
    // a button that does nothing.
    var name = !node.has_text && !kids.length ? el('span', { class: 'name notext', text: node.name, title: node.path || node.name })
      : el('button', { type: 'button', text: node.name, title: node.path || node.name, 'data-key': 'tree:' + node.id,
        class: 'name' + (node.has_text ? '' : ' notext') + (S.open === node.id ? ' sel' : ''), 'aria-current': S.open === node.id ? 'true' : null,
        on: { click: function () { if (node.has_text) { show(node.id, false); } else { toggle(); } } } });
    var line = el('div', { class: 'node' }, [
      kids.length ? el('button', { type: 'button', class: 'twist', 'data-key': 'twist:' + node.id, 'aria-expanded': shut ? 'false' : 'true',
        'aria-label': (shut ? 'Open ' : 'Close ') + node.name, text: shut ? '\u25B8' : '\u25BE', on: { click: toggle } })
        : el('span', { class: 'twist' }),
      name,
      S.worked && S.worked.id === node.id ? badge('now', 'assistant', 'The assistant changed this last') : null,
      node.change ? badge(node.change, node.change.charAt(0).toUpperCase(), node.change + ' since the baseline') : null,
      node.errors ? badge('error', String(node.errors), 'errors in the last build') : null,
      node.warnings ? badge('warning', String(node.warnings), 'warnings in the last build') : null]);
    var box = el('div', {}, [line]);
    if (kids.length && !shut) { box.appendChild(el('div', { class: 'kids' }, kids.map(function (k) { return drawNode(k, needle); }))); }
    return box;
  }
  function drawTree() {
    var t = S.tree; if (!t) { return; }
    var needle = $('filter').value.trim().toLowerCase();
    var kids = t.nodes.map(function (n) { return drawNode(n, needle); }).filter(Boolean);
    var gone = (t.removed || []).filter(function (r) { return !needle || (r.path || '').toLowerCase().indexOf(needle) >= 0; });
    if (!kids.length && !gone.length) {
      kids.push(el('p', { class: 'dim', text: needle ? 'No object has "' + $('filter').value.trim() + '" in its name.' : 'The project has no objects to show.' }));
    }
    if (gone.length) {
      kids.push(el('h3', { text: 'Removed since the baseline' }));
      gone.forEach(function (r) {
        kids.push(el('div', { class: 'node' }, [el('span', { class: 'twist' }),
          el('button', { type: 'button', text: (r.path || '').split('/').pop(), title: r.path, 'data-key': 'tree:' + r.id, class: 'name' + (S.open === r.id ? ' sel' : ''),
            on: { click: function () { show(r.id, false); } } }), badge('removed', 'R', 'removed since the baseline')]));
      });
    }
    if (t.problem) { kids.unshift(el('p', { class: 'why bad', text: t.problem })); }
    refill($('tree'), kids);
  }

  // ---- code ----
  var CLS = { k: 'tk', t: 'tt', c: 'tc', s: 'ts', n: 'tn', p: 'tp' };
  function codeLine(no, tokens, cls, title, id) {
    var tx = el('span', { class: 'tx' }, (tokens || []).map(function (tok) {
      return tok[0] ? el('span', { class: CLS[tok[0]] || '', text: tok[1] }) : document.createTextNode(tok[1]);
    }));
    return el('div', { class: 'ln' + (cls ? ' ' + cls : ''), title: title || null, id: id || null }, [el('span', { class: 'no', text: no }), tx]);
  }
  function drawNow(part, side) {
    var lines = part[side]; var marks = {};
    if (side === 'now') { (S.object.problems || []).forEach(function (p) { if (p.part === part.part && p.line) { marks[p.line] = p; } }); }
    var added = {}; (side === 'now' ? part.added || [] : []).forEach(function (i) { added[i] = true; });
    // The last line of a text that ends in a line break is empty: not shown.
    if (lines.length > 1 && !lines[lines.length - 1].length) { lines = lines.slice(0, -1); }
    return code(lines.map(function (tokens, i) {
      var p = marks[i + 1];
      var cls = (added[i] ? 'new ' : '') + (p ? (p.severity === 'error' ? 'err' : 'warn') : '');
      if (S.jump && S.jump.part === part.part && S.jump.line === i + 1) { cls += ' at'; }
      return codeLine(String(i + 1), tokens, cls, p ? p.text : null, 'L-' + part.part + '-' + (i + 1));
    }), part.part + (side === 'now' ? '' : ', at the baseline'));
  }
  // The lines stand in one block as wide as the longest of them, so the
  // colour of a line reaches as far as the text can be scrolled.
  function code(lines, label) {
    return el('div', { class: 'code', role: 'group', 'aria-label': label, tabindex: '0' }, [el('div', { class: 'lines' }, lines)]);
  }
  function drawDiff(part) {
    var ops = part.diff.slice(); var last = ops[ops.length - 1];
    // As in the text itself: the empty last line is not shown.
    if (last && '~-+'.indexOf(last[0]) < 0 && last[2] === part.now.length - 1 && !part.now[last[2]].length) { ops.pop(); }
    return code(ops.map(function (op) {
      if (op[0] === '~') { return el('div', { class: 'ln fold' }, [el('span', { class: 'no', text: '' }), el('span', { class: 'tx', text: op[1] === 1 ? '1 line that did not change' : op[1] + ' lines that did not change' })]); }
      if (op[0] === '-') { return codeLine('-' + (op[1] + 1), part.before[op[1]], 'del', 'Line ' + (op[1] + 1) + ' of the baseline, taken out'); }
      if (op[0] === '+') { return codeLine('+' + (op[2] + 1), part.now[op[2]], 'add', 'Line ' + (op[2] + 1) + ', new'); }
      return codeLine(String(op[2] + 1), part.now[op[2]], '');
    }), part.part + ', what changed');
  }

  function picture(id, side) {
    var img = el('img', { alt: 'Diagram of the object, ' + (side === 'now' ? 'as it is now' : 'at the baseline') });
    var box = el('div', { class: 'diagram', tabindex: '0', role: 'group', 'aria-label': 'Diagram, ' + (side === 'now' ? 'now' : 'at the baseline') }, [img]);
    fetch('/api/diagram.svg?id=' + encodeURIComponent(id) + '&side=' + side, { headers: { 'X-Workspace-Token': S.token || '' }, cache: 'no-store', credentials: 'omit' })
      .then(function (res) { if (!res.ok) { throw new Error('The picture could not be loaded (' + res.status + ').'); } return res.blob(); })
      .then(function (blob) {
        // Shown as an image: a picture in an img element cannot run script.
        var url = URL.createObjectURL(new Blob([blob], { type: 'image/svg+xml' }));
        S.urls.push(url); img.src = url;
      }).catch(function (e) { fill(box, [el('p', { class: 'why bad', text: e.message + ' Use Read again, or open the object in CODESYS.' })]); });
    return box;
  }
  function drawDiagram(side) {
    var d = S.object.diagram; var one = d && d[side]; if (!one) { return null; }
    var kids = [el('h2', { text: (one.name || 'Diagram') + (side === 'now' ? (S.objTab === 'changes' ? ', now' : '') : ', at the baseline') })];
    if (one.error) { kids.push(el('p', { class: 'why bad', text: one.error })); return el('div', {}, kids); }
    (one.notes || []).forEach(function (n) { kids.push(el('p', { class: 'why', text: n })); });
    kids.push(picture(S.object.id, side));
    return el('div', {}, kids);
  }

  function confirmTwice(button, word, go) {
    // A decision takes a second click on the same button. The idea is from
    // johannesPettersson80/codesys-mcp-toolkit (MIT licence). The mark is
    // on the button itself: when the page puts a new button there, for
    // another object or for new content, the first click on it only arms it.
    if (button.dataset.armed) { delete button.dataset.armed; go(); return; }
    var was = button.textContent;
    button.dataset.armed = '1'; button.textContent = word;
    window.setTimeout(function () { delete button.dataset.armed; button.textContent = was; }, 4000);
  }
  function decisions(row) {
    if (!S.state || !S.state.actions || !row.change) { return []; }
    var out = [el('button', { type: 'button', class: 'go', text: 'Accept', 'data-key': 'accept:' + row.id, title: 'This change is fine: make it the baseline',
      on: { click: function (ev) { confirmTwice(ev.currentTarget, 'Click again to accept ' + (row.name || row.path), function () { act('/api/review/accept', { id: row.id, hash: row.hash }, row.name || row.path); }); } } })];
    if (row.can_revert) {
      out.push(el('button', { type: 'button', class: 'danger', text: 'Revert', 'data-key': 'revert:' + row.id, title: 'Put the baseline back in CODESYS',
        on: { click: function (ev) { confirmTwice(ev.currentTarget, 'Click again to revert', function () { act('/api/review/revert', { id: row.id, hash: row.hash }, row.name || row.path); }); } } }));
    }
    return out;
  }

  function drawObject() {
    var o = S.object; var head = $('obj-head'); var body = $('obj-body'); var tabs = $('obj-tabs');
    S.urls.forEach(function (u) { URL.revokeObjectURL(u); }); S.urls = [];
    drawPanes();
    if (!o) { clear(head); clear(tabs); fill(body, [el('p', { class: 'dim', text: 'Choose an object in the tree, or a row in the review list.' })]); return; }
    fill(head, [el('div', { class: 'headline' }, [el('span', { class: 'title', text: o.name || o.path }),
      o.kind ? el('span', { class: 'kind', text: o.kind }) : null,
      o.change ? badge(o.change, o.change) : el('span', { class: 'dim', text: 'as accepted' }),
      S.worked && S.worked.id === o.id ? badge('now', 'assistant: ' + (S.worked.object_tool || S.worked.tool), 'The assistant changed this last') : null,
      el('span', { class: 'grow' }), el('span', { class: 'group' }, decisions(o))]),
      el('div', { class: 'where', text: o.path }),
      o.was ? el('div', { class: 'why', text: 'Was ' + o.was + ' at the baseline.' }) : null,
      o.change && !o.can_revert && o.cannot_revert_because ? el('div', { class: 'why', text: 'Cannot be reverted from here. ' + o.cannot_revert_because }) : null,
      o.body_not_read ? el('div', { class: 'why', text: 'Its body could not be read: ' + o.body_not_read }) : null]);
    var hasBefore = o.texts.some(function (p) { return p.before; }) || (o.diagram && o.diagram.before);
    var hasNow = o.texts.some(function (p) { return p.now; }) || (o.diagram && o.diagram.now);
    var names = [];
    if (hasNow) { names.push(['now', 'Now']); }
    if (o.change && hasBefore && hasNow) { names.push(['changes', 'Changes']); }
    if (o.change && hasBefore) { names.push(['before', 'Baseline']); }
    if (!names.some(function (n) { return n[0] === S.objTab; })) { S.objTab = names.length ? names[0][0] : 'now'; }
    refill(tabs, names.map(function (n) {
      return el('button', { type: 'button', role: 'tab', 'data-key': 'otab:' + n[0], 'aria-selected': S.objTab === n[0] ? 'true' : 'false', text: n[1],
        on: { click: function () { S.objTab = n[0]; drawObject(); } } });
    }));
    var kids = [];
    var side = S.objTab === 'before' ? 'before' : 'now';
    o.texts.forEach(function (part) {
      if (S.objTab === 'changes') {
        if (!part.diff) { return; }
        kids.push(el('h2', { text: cap(part.part) + ': what changed' }));
        kids.push(part.diff.length ? drawDiff(part) : el('p', { class: 'why', text: 'The same as the baseline.' }));
      } else if (part[side]) {
        kids.push(el('h2', { text: cap(part.part) }));
        kids.push(drawNow(part, side));
      }
      if (part.note && S.objTab === 'changes') { kids.push(el('p', { class: 'why', text: part.note })); }
    });
    if (S.objTab === 'changes' && o.diagram) {
      if (o.diagram_differences && o.diagram_differences.length) {
        kids.push(el('h2', { text: 'Diagram: what changed' }));
        kids.push(el('ul', { class: 'plain' }, o.diagram_differences.map(function (d) { return el('li', { text: d }); })));
      }
      kids.push(drawDiagram('before')); kids.push(drawDiagram('now'));
    } else if (o.diagram) { kids.push(drawDiagram(side)); }
    if ((o.problems || []).length && S.objTab === 'now') {
      kids.push(el('h2', { text: 'Problems from the last build' }));
      kids.push(el('ul', { class: 'plain' }, o.problems.map(function (p) {
        return el('li', { class: p.severity === 'error' ? 'err' : 'warn', text: (p.line ? cap(p.part) + ' line ' + p.line + ': ' : '') + p.text });
      })));
    }
    if (!kids.length) { kids.push(el('p', { class: 'dim', text: 'This object has nothing to show here.' })); }
    refill(body, kids);
    if (S.jump && S.scrollTo) {
      // Once: a later redraw leaves the place the person scrolled to.
      S.scrollTo = false;
      var at = document.getElementById('L-' + S.jump.part + '-' + S.jump.line);
      if (at && at.scrollIntoView) { at.scrollIntoView({ block: 'center' }); }
    }
  }

  // `again`: the page reads the open object again after the project was
  // read. Nothing is drawn again when it holds what is on the page.
  function openObject(id, keepTab, jump, again) {
    var other = S.open !== id;
    S.open = id; S.jump = jump || null;
    if (!again) { S.scrollTo = !!jump; }
    if (!keepTab) { S.objTab = 'now'; }
    if (!again || other) { drawTree(); drawSide(); }
    return api('/api/object?id=' + encodeURIComponent(id)).then(function (o) {
      if (S.open !== id) { return; }
      var seen = JSON.stringify(o);
      if (again && !other && seen === S.objectSeen) { return; }
      S.object = o; S.objectSeen = seen; S.openPath = o.path;
      if (!keepTab && o.change && !jump) { S.objTab = 'changes'; }
      drawObject();
    }).catch(function (e) {
      if (S.open !== id) { return; }
      S.object = null; S.objectSeen = null; drawObject();
      fill($('obj-body'), [el('p', { class: 'why bad', text: e.message })]);
    });
  }
  // On a narrow screen one part of the page is shown at a time. What the
  // person asks for is brought in front. What the page opens by itself,
  // when it follows the assistant, is not.
  function setPane(name) { S.pane = name; $('main').setAttribute('data-pane', name); drawPanes(); }
  function show(id, keepTab, jump) { setPane('view'); return openObject(id, keepTab, jump); }
  function drawPanes() {
    var count = S.review && S.review.changes ? S.review.changes.length : 0;
    var names = [['tree', 'Project'], ['view', S.object ? (S.object.name || 'Object') : 'Object'], ['side', 'Review' + (count ? ' (' + count + ')' : '')]];
    refill($('panes'), names.map(function (n) {
      return el('button', { type: 'button', role: 'tab', 'data-key': 'pane:' + n[0], 'aria-selected': S.pane === n[0] ? 'true' : 'false', text: n[1],
        on: { click: function () { setPane(n[0]); } } });
    }));
  }
  // The arrow keys move along a row of tabs and up and down the tree.
  function arrows(box, back, on, press) {
    box.addEventListener('keydown', function (ev) {
      var step = ev.key === on ? 1 : ev.key === back ? -1 : 0;
      if (!step) { return; }
      var all = box.querySelectorAll('[data-key]'); var at = -1;
      for (var i = 0; i < all.length; i++) { if (all[i] === document.activeElement) { at = i; } }
      if (at < 0) { return; }
      var next = all[(at + step + all.length) % all.length];
      ev.preventDefault(); next.focus();
      if (press) { next.click(); }
    });
  }

  // The id an object has now. A graphical write, a revert and an undo
  // put a new object in the place of the old one: the same path, a new id.
  function idAt(path) {
    if (!path) { return null; }
    var want = path.toLowerCase(); var found = null;
    ((S.review && S.review.changes) || []).forEach(function (r) { if (!found && (r.path || '').toLowerCase() === want) { found = r.id; } });
    function walk(nodes) {
      (nodes || []).forEach(function (n) {
        if (!found && n.has_text && (n.path || '').toLowerCase() === want) { found = n.id; }
        walk(n.children);
      });
    }
    walk(S.tree && S.tree.nodes);
    return found;
  }
  function known(id) {
    var found = ((S.review && S.review.changes) || []).some(function (r) { return r.id === id; }) ||
      ((S.tree && S.tree.removed) || []).some(function (r) { return r.id === id; });
    function walk(nodes) { (nodes || []).forEach(function (n) { if (n.id === id) { found = true; } walk(n.children); }); }
    walk(S.tree && S.tree.nodes);
    return found;
  }

  // ---- the side: review, problems, journal, log ----
  function drawReview() {
    var r = S.review; if (!r) { return el('p', { class: 'dim', text: 'Not read yet.' }); }
    if (r.problem) { return el('p', { class: 'why', text: r.problem }); }
    if (r.no_baseline) {
      // Nothing to compare with. The person may start a baseline here.
      var can = S.state && S.state.actions;
      var none = [el('p', { text: 'No review baseline is stored for this project, so nothing is listed as changed and nothing can be accepted or reverted.' }),
        el('p', { class: 'why', text: can ? 'Start one here: the project as it is now becomes the baseline, and what changes from then on is listed.'
          : 'A baseline is taken when the project is opened through the server. This page only looks, so it cannot start one.' })];
      if (can) {
        none.push(el('div', { class: 'acts' }, [el('button', { type: 'button', class: 'go', text: 'Start a baseline', 'data-key': 'baseline',
          title: 'Accept the project as it is now. Changes from then on are listed.',
          on: { click: function (ev) { confirmTwice(ev.currentTarget, 'Click again: accept the project as it is now',
            function () { act('/api/review/baseline', {}); }); } } })]));
      }
      return el('div', {}, none);
    }
    var kids = [el('p', { class: 'why', text: 'Compared with what you last accepted (baseline from ' + r.baseline_from + ').' +
      (r.note ? ' ' + r.note : '') })];
    if (!r.changes.length) { kids.push(el('p', { text: 'Nothing to review. The project is as you accepted it.' })); }
    if (r.changes.length && S.state && !S.state.actions) { kids.push(el('p', { class: 'why', text: 'This page only looks: it accepts and reverts nothing.' })); }
    if (r.changes.length && S.state && S.state.actions) {
      // What is sent is what this list shows: the id and hash of every row.
      // The workspace accepts only if the list is still that.
      var shown = r.changes.map(function (c) { return { id: c.id, hash: c.hash }; });
      kids.push(el('div', { class: 'acts' }, [el('button', { type: 'button', class: 'go', text: 'Accept all (' + r.changes.length + ')', 'data-key': 'accept-all',
        on: { click: function (ev) { confirmTwice(ev.currentTarget, 'Click again to accept all ' + r.changes.length,
          function () { act('/api/review/accept-all', { items: shown }); }); } } })]));
    }
    r.changes.forEach(function (row) {
      var what = row.parts && row.parts.length ? row.parts.join(', ') : '';
      var name = row.name || (row.path || '').split('/').pop();
      var under = (row.path || '').split('/').slice(0, -1).join('/');
      kids.push(el('div', { class: 'row' + (S.open === row.id ? ' sel' : '') }, [
        el('div', { class: 'top' }, [badge(row.change, row.change), el('span', { class: 'name', text: name }),
          row.lines ? el('span', { class: 'plus', text: '+' + row.lines.added, title: plural(row.lines.added, 'line') + ' added' }) : null,
          row.lines ? el('span', { class: 'minus', text: '-' + row.lines.removed, title: plural(row.lines.removed, 'line') + ' taken out' }) : null]),
        under ? el('div', { class: 'path', text: under, title: row.path }) : null,
        el('div', { class: 'why', text: [what, row.language, row.when].filter(Boolean).join(DOT) }),
        row.was ? el('div', { class: 'why', text: 'Was ' + row.was }) : null,
        !row.can_revert && row.cannot_revert_because ? el('div', { class: 'why', text: 'Cannot be reverted from here. ' + row.cannot_revert_because }) : null,
        el('div', { class: 'acts' }, [el('button', { type: 'button', text: 'Show', 'data-key': 'show:' + row.id, 'aria-label': 'Show ' + name, on: { click: function () { S.objTab = 'changes'; show(row.id, true); } } })].concat(decisions(row)))]));
    });
    if (r.reverted && r.reverted.length) {
      kids.push(el('h3', { text: 'Reverted by you' }));
      r.reverted.forEach(function (v) {
        kids.push(el('div', { class: 'row' }, [el('div', { class: 'name', text: (v.path || '').split('/').pop() }), el('div', { class: 'path', text: v.path }),
          el('div', { class: 'why', text: v.unsure ? 'Revert started ' + v.ts + '. CODESYS gave no answer, so it may or may not have been made. What it was to replace is kept. Undo looks at the object first and writes only over what the revert put there.'
            : 'Reverted ' + v.ts + '. What it replaced is kept.' }),
          S.state && S.state.actions ? el('div', { class: 'acts' }, [el('button', { type: 'button', text: 'Undo the revert', 'data-key': 'undo:' + v.journal_id,
            on: { click: function () { act('/api/review/undo', { journal_id: v.journal_id }); } } })]) : null]));
      });
    }
    return el('div', {}, kids);
  }
  function drawProblems() {
    var p = S.problems; if (!p) { return el('p', { class: 'dim', text: 'Not read yet.' }); }
    var kids = [el('p', { class: 'why' + (p.problem ? ' bad' : ''), text: p.problem || ('Messages of the last build: ' + plural(p.errors, 'error') + ', ' + plural(p.warnings, 'warning') +
      '. This page does not build. To build, ask the assistant or build in CODESYS.' + (p.note ? ' ' + p.note : '')) })];
    if (!p.problem && !(p.messages || []).length) { kids.push(el('p', { text: 'The last build left no messages.' })); }
    (p.messages || []).forEach(function (m, i) {
      var where = [m.source, m.line ? m.part + ' line ' + m.line : m.position].filter(Boolean).join(DOT);
      var kind = m.severity === 'error' ? 'error' : m.severity === 'warning' ? 'warning' : '';
      kids.push(el('div', { class: 'row' }, [el('div', { class: 'top' }, [badge(kind, m.severity || 'message', m.severity_raw || m.severity),
        el('span', { class: kind === 'error' ? 'err' : kind === 'warning' ? 'warn' : '', text: m.text })]),
        where ? el('div', { class: 'why', text: where }) : null,
        m.code ? el('div', { class: 'snip', text: m.code }) : null,
        m.object_id ? el('div', { class: 'acts' }, [el('button', { type: 'button', text: 'Go to ' + (m.source || 'object') + (m.line ? ', line ' + m.line : ''), 'data-key': 'goto:' + i,
          on: { click: function () { show(m.object_id, false, m.line ? { part: m.part, line: m.line } : null); } } })]) : null]));
    });
    return el('div', {}, kids);
  }
  function drawJournal() {
    var j = S.journal; if (!j) { return el('p', { class: 'dim', text: 'Not read yet.' }); }
    if (j.problem) { return el('p', { class: 'why bad', text: j.problem }); }
    if (!j.entries.length) { return el('p', { class: 'dim', text: 'Nothing is written in the journal yet. It lists what the assistant and you did to the project, the newest first.' }); }
    return el('div', {}, j.entries.slice().reverse().map(function (e) {
      if (e.unreadable) { return el('div', { class: 'row why', text: 'A line that cannot be read: ' + e.unreadable }); }
      var about = e.about || {};
      var told = Object.keys(about).map(function (k) { return k + ' ' + (typeof about[k] === 'string' ? about[k] : JSON.stringify(about[k])); }).join(', ');
      var head = e.action === 'tool' ? [el('span', { class: 'name', text: e.tool }), badge(e.result === 'ok' ? 'added' : 'error', e.result || '', 'how the tool call ended')]
        : [el('span', { class: 'name', text: e.action + (e.state ? ' ' + e.state : '') })];
      var rest = e.action === 'tool' ? told : [e.path, e.note, e.message].filter(Boolean).join(': ');
      return el('div', { class: 'row' }, [el('div', { class: 'top' }, head), rest ? el('div', { class: 'path', text: rest }) : null,
        el('div', { class: 'why', text: [e.ts, (e.who || '') + (e.via ? ' via ' + e.via : '')].filter(Boolean).join(DOT) })]);
    }));
  }
  function drawSide() {
    var counts = { review: S.review && S.review.changes ? S.review.changes.length : 0,
                   problems: S.problems ? (S.problems.errors || 0) + (S.problems.warnings || 0) : 0 };
    var names = [['review', 'Review' + (counts.review ? ' (' + counts.review + ')' : '')],
      ['problems', 'Problems' + (counts.problems ? ' (' + counts.problems + ')' : '')], ['journal', 'Journal'], ['log', 'Log']];
    refill($('side-tabs'), names.map(function (n) {
      return el('button', { type: 'button', role: 'tab', 'data-key': 'tab:' + n[0], 'aria-selected': S.sideTab === n[0] ? 'true' : 'false', text: n[1],
        on: { click: function () { S.sideTab = n[0]; if (n[0] === 'journal') { loadJournal(); } drawSide(); } } });
    }));
    refill($('side-body'), [S.sideTab === 'review' ? drawReview() : S.sideTab === 'problems' ? drawProblems()
      : S.sideTab === 'journal' ? drawJournal() : drawLog()]);
    drawPanes();
  }
  function loadJournal() { return api('/api/journal').then(function (j) { S.journal = j; if (S.sideTab === 'journal') { drawSide(); } }).catch(function () {}); }

  // ---- actions ----
  // `name`: what the person knows the object by. An answer that names it
  // by its id is shown with the name.
  function act(path, body, name) {
    if (S.busy) { return; }
    S.busy = true; notice('Working...');
    function named(text) { return name && body && body.id ? String(text).split(body.id).join(name) : text; }
    api(path, body).then(function (out) {
      notice(named(out.message || 'Done.'), false);
    }).catch(function (e) {
      notice(named(e.message), true);
    }).then(function () { S.busy = false; S.rev = -1; return tick(); });
  }

  function reload() {
    return Promise.all([api('/api/tree'), api('/api/review'), api('/api/problems')]).then(function (got) {
      S.tree = got[0]; S.review = got[1]; S.problems = got[2];
      drawTree(); drawSide();
      if (S.open) {
        if (!known(S.open)) {
          // The open object was replaced: the object at its place is opened.
          var now = idAt(S.openPath);
          if (!now) {
            S.open = null; S.object = null; S.objectSeen = null; S.openPath = null;
            drawObject(); drawTree();
            return;
          }
          return openObject(now, true, S.jump);
        }
        return openObject(S.open, true, S.jump, true);
      }
    });
  }

  function tick() {
    var status = api('/api/status').then(function (s) {
      S.status = s; S.noToken = s.token === false; drawStatus(s);
      // The log is drawn again only when it has new lines, so reading it
      // is not cut off every two seconds.
      var seen = JSON.stringify(s.log_tail || []);
      if (S.sideTab === 'log' && seen !== S.logSeen) { drawSide(); }
      S.logSeen = seen;
      if (!S.token) { showGate(true); }
    }).catch(function () { drawStatus(null); });
    if (!S.token) { showGate(true); return status; }
    return status.then(function () { return api('/api/state'); }).then(function (st) {
      showGate(false);
      S.state = st; S.worked = st.working_on; drawState();
      var again = st.rev !== S.rev; S.rev = st.rev;
      var chain = again ? reload() : Promise.resolve();
      return chain.then(function () {
        if (S.sideTab === 'journal' && again) { loadJournal(); }
        // Follow: open what the assistant changed last. The idea is from
        // johannesPettersson80/codesys-mcp-toolkit (MIT licence).
        // The mark is the journal line and the id together: a graphical
        // write gives the object a new id under the same journal line.
        var mark = st.working_on ? st.working_on.key + '|' + st.working_on.id : null;
        if ($('follow').checked && st.working_on && st.working_on.id && mark !== S.followed) {
          S.followed = mark;
          if (S.open !== st.working_on.id) { S.objTab = 'changes'; return openObject(st.working_on.id, true); }
        }
      });
    }).catch(function (e) { if (e.status !== 401) { trouble(e.message); } });
  }

  $('gate-form').addEventListener('submit', function (ev) {
    ev.preventDefault();
    var value = $('token').value.trim(); $('token').value = '';
    var m = /t=([A-Za-z0-9_\-]+)/.exec(value);
    S.token = m ? m[1] : value; $('gate-said').hidden = true; S.rev = -1; tick();
  });
  $('pause').addEventListener('click', function () { var note = $('note').value; $('note').value = ''; act('/api/pause', { on: true, note: note }); });
  $('refresh').addEventListener('click', function () { act('/api/refresh', {}); });
  $('filter').addEventListener('input', drawTree);
  arrows($('obj-tabs'), 'ArrowLeft', 'ArrowRight', true);
  arrows($('side-tabs'), 'ArrowLeft', 'ArrowRight', true);
  arrows($('panes'), 'ArrowLeft', 'ArrowRight', true);
  arrows($('tree'), 'ArrowUp', 'ArrowDown', false);
  $('follow').checked = store.get('ws-follow') !== '0';
  $('follow').addEventListener('change', function () { store.set('ws-follow', $('follow').checked ? '1' : '0'); });
  setPane(S.pane);
  drawSide();
  tick();
  window.setInterval(function () { if (!S.busy) { tick(); } }, 2000);
})();
"""
