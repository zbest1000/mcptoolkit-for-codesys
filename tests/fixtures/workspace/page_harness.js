// Runs the script of the workspace page (app.js) in Node, with a small
// stand-in for the browser, and prints what one scenario saw as JSON.
//
//   node page_harness.js <app.js> <ids.json> <scenario>
//
// No browser and no package is used. The stand-in has no innerHTML: a
// script that sets it fails here, which is the point.
'use strict';
const fs = require('fs');
const vm = require('vm');

const [appFile, idsFile, scenario] = process.argv.slice(2);
const ids = JSON.parse(fs.readFileSync(idsFile, 'utf8'));
const seen = { requests: [], storage: [], replaced: [], scrolled: [], markup: [] };

class El {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.parentNode = null; this.attributes = {};
    this.listeners = {}; this.dataset = {}; this.className = ''; this.hidden = false;
    this.value = ''; this.checked = false; this.scrollTop = 0; this._text = '';
  }
  get textContent() { return this.children.length ? this.children.map((k) => k.textContent).join('') : this._text; }
  set textContent(v) { this.children.forEach((k) => { k.parentNode = null; }); this.children = []; this._text = String(v); }
  set innerHTML(v) { seen.markup.push(String(v)); throw new Error('innerHTML was set'); }
  set outerHTML(v) { seen.markup.push(String(v)); throw new Error('outerHTML was set'); }
  insertAdjacentHTML(_w, v) { seen.markup.push(String(v)); throw new Error('insertAdjacentHTML was called'); }
  get firstChild() { return this.children[0] || null; }
  appendChild(kid) { if (kid.parentNode) { kid.parentNode.removeChild(kid); } kid.parentNode = this; this.children.push(kid); this._text = ''; return kid; }
  removeChild(kid) {
    const i = this.children.indexOf(kid); if (i >= 0) { this.children.splice(i, 1); }
    kid.parentNode = null;
    if (document.activeElement && within(kid, document.activeElement)) { document.activeElement = document.body; }
    return kid;
  }
  setAttribute(k, v) { this.attributes[k] = String(v); if (k === 'id') { byId[v] = this; } }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }
  addEventListener(n, fn) { (this.listeners[n] = this.listeners[n] || []).push(fn); }
  fire(n, more) { (this.listeners[n] || []).forEach((fn) => fn(Object.assign({ currentTarget: this, target: this, preventDefault() {} }, more || {}))); }
  click() { this.fire('click'); }
  focus() { document.activeElement = this; }
  scrollIntoView() { seen.scrolled.push(this.attributes.id || ''); }
  querySelectorAll(sel) {
    if (sel !== '[data-key]') { throw new Error('the stand-in knows [data-key] only, not ' + sel); }
    const out = [];
    (function walk(node) { node.children.forEach((k) => { if (k.getAttribute && k.getAttribute('data-key') !== null) { out.push(k); } if (k.children) { walk(k); } }); })(this);
    return out;
  }
}
function within(box, node) { while (node) { if (node === box) { return true; } node = node.parentNode; } return false; }

const byId = {};
const document = {
  body: new El('body'), activeElement: null,
  getElementById(id) { return byId[id] || null; },
  createElement(tag) { return new El(tag); },
  createTextNode(text) { return { textContent: String(text), parentNode: null, children: [] }; },
};
document.activeElement = document.body;
ids.forEach((id) => { const e = new El('div'); e.setAttribute('id', id); document.body.appendChild(e); });

function storage(name, start) {
  const data = Object.assign({}, start || {});
  return {
    getItem(k) { return Object.prototype.hasOwnProperty.call(data, k) ? data[k] : null; },
    setItem(k, v) { seen.storage.push([name, 'set', k, String(v)]); data[k] = String(v); },
    removeItem(k) { seen.storage.push([name, 'remove', k]); delete data[k]; },
  };
}

// ---- what the workspace answers ----
const TOKEN = 'Tok_en-123';
const world = {
  status: { liveness: 'healthy', pid: 1, heartbeat: { state: 'idle' }, ops_count: 7, command_queue_depth: 0,
            pending_results: 0, dialogs: { dialog_count: 0, dialogs: [] }, log_tail: [{ ts: 1, level: 'info', msg: 'one' }], token: true },
  state: { rev: 1, pause: { paused: false }, actions: true, project: { name: 'Plant.project', path: 'Plant.project' },
           working_on: null, mirror: { problem: '', age_s: 1 } },
  rows: [
    { id: 'obj-1', path: 'App/FB_Pump', name: 'FB_Pump', kind: 'FUNCTION_BLOCK', change: 'changed', parts: ['implementation'], hash: 'h1', can_revert: true },
    { id: 'obj-2', path: 'App/Conveyor', name: 'Conveyor', kind: 'PROGRAM', change: 'changed', parts: ['diagram'], hash: 'h2', can_revert: true }],
  reverted: [], unauthorised: null, noBaseline: false, refuse: null,
};
function tree() {
  return { rev: world.state.rev, problem: '', removed: [], nodes: [{ id: 'at:App', name: 'App', path: 'App', has_text: false, children:
    world.rows.map((r) => ({ id: r.id, name: r.name, path: r.path, kind: r.kind, has_text: true, change: r.change, errors: 0, warnings: 0, children: [] })) }] };
}
function answer(method, path, body) {
  const at = path.split('?')[0];
  if (at === '/api/status') { return [200, world.status]; }
  if (world.unauthorised) { return [401, { ok: false, error_kind: 'NoToken', message: world.unauthorised }]; }
  if (at === '/api/state') { return [200, world.state]; }
  if (at === '/api/tree') { return [200, tree()]; }
  if (at === '/api/review') {
    return [200, { rev: world.state.rev, project: 'Plant.project', baseline_from: world.noBaseline ? null : 'then', note: world.noBaseline ? 'No review baseline is stored for this project.' : '',
                   no_baseline: world.noBaseline, count: world.noBaseline ? 0 : world.rows.length, changes: world.noBaseline ? [] : world.rows, reverted: world.reverted }];
  }
  if (at === '/api/problems') { return [200, { rev: world.state.rev, errors: 0, warnings: 0, messages: [], note: '', problem: '' }]; }
  if (at === '/api/journal') { return [200, { entries: [] }]; }
  if (at === '/api/object') {
    const id = decodeURIComponent(path.split('id=')[1]);
    const row = world.rows.find((r) => r.id === id);
    if (!row) { return [404, { ok: false, error_kind: 'NotFound', message: 'No object with this id is in the project as it was last read.' }]; }
    return [200, Object.assign({ texts: [{ part: 'implementation', now: [[['', row.text || 'a := 1;']]], before: [[['', 'a := 0;']]], diff: [['-', 0, null], ['+', null, 0]], added: [0] }],
                                 diagram: null, problems: [] }, row)];
  }
  if (method === 'POST' && world.refuse) { return [409, { ok: false, error_kind: 'ReviewStale', message: world.refuse }]; }
  if (method === 'POST') { return [200, { ok: true, message: 'Done: ' + at, rev: world.state.rev }]; }
  return [404, { ok: false, message: 'nothing here' }];
}
function fetch(path, opts) {
  opts = opts || {};
  const req = { method: opts.method || 'GET', path, token: (opts.headers || {})['X-Workspace-Token'] || null,
                body: opts.body ? JSON.parse(opts.body) : null };
  seen.requests.push(req);
  const [status, data] = answer(req.method, path, req.body);
  return Promise.resolve({ status, ok: status >= 200 && status < 300, headers: { get() { return 'application/json'; } },
                           json() { return Promise.resolve(JSON.parse(JSON.stringify(data))); }, text() { return Promise.resolve(JSON.stringify(data)); } });
}

const timers = { intervals: [], timeouts: [] };
function load(hash, stored) {
  const window = {
    location: { hash: hash || '', pathname: '/' },
    history: { replaceState(_s, _t, url) { seen.replaced.push(url); window.location.hash = ''; } },
    localStorage: storage('localStorage', stored), sessionStorage: storage('sessionStorage'),
    setTimeout(fn) { timers.timeouts.push(fn); return timers.timeouts.length; },
    setInterval(fn) { timers.intervals.push(fn); return timers.intervals.length; },
  };
  const box = { window, document, fetch, URL: { createObjectURL() { return 'blob:x'; }, revokeObjectURL() {} },
                Blob: function Blob() {}, console, Promise, JSON, Date, Math, encodeURIComponent, decodeURIComponent };
  vm.runInNewContext(fs.readFileSync(appFile, 'utf8'), box, { filename: 'app.js' });
  return window;
}
async function settle() { for (let i = 0; i < 30; i++) { await new Promise((r) => setImmediate(r)); } }
async function tick() { timers.intervals.forEach((fn) => fn()); await settle(); }
function key(name, under) { return (under || document.body).querySelectorAll('[data-key]').filter((e) => e.getAttribute('data-key') === name); }
function posts() { return seen.requests.filter((r) => r.method === 'POST').map((r) => [r.path, r.body]); }
function asked(prefix) { return seen.requests.filter((r) => r.path.indexOf(prefix) === 0).map((r) => r.path); }
const $ = (id) => document.getElementById(id);

const scenarios = {
  async token() {
    const window = load('#t=' + TOKEN);
    await settle();
    return { hash: window.location.hash, replaced: seen.replaced, storage: seen.storage,
             tokens: Array.from(new Set(seen.requests.filter((r) => r.path !== '/api/status').map((r) => r.token))),
             gate_hidden: $('gate').hidden, main_hidden: $('main').hidden };
  },
  async reload() {
    // What a version that stored the token would have left behind is not used.
    load('', { 'ws-token': TOKEN, 'ws-follow': '1' });
    await settle(); await tick();
    return { gate_hidden: $('gate').hidden, main_hidden: $('main').hidden, storage: seen.storage,
             with_token: seen.requests.filter((r) => r.token).length, asked: Array.from(new Set(seen.requests.map((r) => r.path))) };
  },
  async no_token() {
    world.status.token = false;
    load('');
    await settle();
    return { gate_hidden: $('gate').hidden, text: $('gate-text').textContent, form_hidden: $('gate-form').hidden };
  },
  async refused() {
    world.unauthorised = 'The token is missing or not the one this workspace printed when it started.';
    load('#t=wrong');
    await settle();
    return { gate_hidden: $('gate').hidden, said: $('gate-said').textContent, said_hidden: $('gate-said').hidden,
             form_hidden: $('gate-form').hidden };
  },
  async follow() {
    world.state.working_on = { key: 'j1', id: 'obj-2', path: 'App/Conveyor', tool: 'codesys.pou.write_ladder' };
    load('#t=' + TOKEN);
    await settle();
    const first = asked('/api/object');
    // The write is read: the object at that place has a new id, the journal line is the same.
    world.rows[1] = Object.assign({}, world.rows[1], { id: 'obj-2b', hash: 'h2b' });
    world.state = Object.assign({}, world.state, { rev: 2, working_on: Object.assign({}, world.state.working_on, { id: 'obj-2b' }) });
    seen.requests.length = 0;
    await tick();
    const second = asked('/api/object');
    seen.requests.length = 0;
    await tick();
    return { first, second, third: asked('/api/object'), head: $('obj-head').textContent, body: $('obj-body').textContent };
  },
  async replaced_without_follow() {
    load('#t=' + TOKEN, { 'ws-follow': '0' });
    await settle();
    key('show:obj-2')[0].click(); await settle();
    world.rows[1] = Object.assign({}, world.rows[1], { id: 'obj-2b', hash: 'h2b' });
    world.state = Object.assign({}, world.state, { rev: 2 });
    seen.requests.length = 0;
    await tick();
    const after = asked('/api/object');
    // And when nothing is at that place any more, the pane is cleared.
    world.rows.pop(); world.state = Object.assign({}, world.state, { rev: 3 });
    seen.requests.length = 0;
    await tick();
    return { follow: $('follow').checked, after, gone: asked('/api/object'), body: $('obj-body').textContent };
  },
  async decisions() {
    load('#t=' + TOKEN, { 'ws-follow': '0' });
    await settle();
    const side = $('side-body'); const out = {};
    const accept = key('accept:obj-1', side)[0];
    accept.click(); await settle();
    out.accept_first = posts().length; out.accept_word = accept.textContent;
    // The page draws the list again: the new button is not armed.
    world.state = Object.assign({}, world.state, { rev: 2 }); await tick();
    const again = key('accept:obj-1', side)[0];
    out.new_button = again !== accept;
    again.click(); await settle();
    out.accept_on_new_button = posts().length;
    again.click(); await settle();
    out.accept_second = posts();
    seen.requests.length = 0;
    const revert = key('revert:obj-2', side)[0];
    revert.click(); await settle(); out.revert_first = posts().length;
    revert.click(); await settle(); out.revert_second = posts();
    seen.requests.length = 0;
    const all = key('accept-all', side)[0];
    all.click(); await settle(); out.all_first = posts().length; out.all_word = all.textContent;
    all.click(); await settle(); out.all_second = posts();
    return out;
  },
  async focus() {
    load('#t=' + TOKEN, { 'ws-follow': '0' });
    await settle();
    const side = $('side-body');
    const show = key('show:obj-2', side)[0];
    show.focus(); side.scrollTop = 120;
    world.rows[0] = Object.assign({}, world.rows[0], { hash: 'h1b' });
    world.state = Object.assign({}, world.state, { rev: 2 }); await tick();
    const out = { key: document.activeElement.getAttribute && document.activeElement.getAttribute('data-key'),
                  new_button: document.activeElement !== show, scroll: side.scrollTop };
    // In the tree and on the tabs as well.
    key('tree:obj-1', $('tree'))[0].focus(); key('tree:obj-1', $('tree'))[0].click(); await settle();
    out.tree = document.activeElement.getAttribute('data-key');
    key('tab:problems', $('side-tabs'))[0].focus(); key('tab:problems', $('side-tabs'))[0].click(); await settle();
    out.tab = document.activeElement.getAttribute('data-key');
    return out;
  },
  async quiet() {
    // The same project read again: the open object and the log are not drawn again.
    load('#t=' + TOKEN, { 'ws-follow': '0' });
    await settle();
    key('show:obj-1')[0].click(); await settle();
    const body = $('obj-body').firstChild;
    world.state = Object.assign({}, world.state, { rev: 2 }); await tick();
    const out = { object_kept: $('obj-body').firstChild === body };
    world.rows[0] = Object.assign({}, world.rows[0], { hash: 'h1b', text: 'a := 2;' });
    world.state = Object.assign({}, world.state, { rev: 3 }); await tick();
    out.object_drawn_when_changed = $('obj-body').firstChild !== body && $('obj-body').textContent.indexOf('a := 2;') >= 0;
    key('tab:log', $('side-tabs'))[0].click(); await settle();
    const log = $('side-body').firstChild; log.scrollTop = 55;
    await tick(); await tick();
    out.log_kept = $('side-body').firstChild === log;
    world.status = Object.assign({}, world.status, { log_tail: world.status.log_tail.concat([{ ts: 2, level: 'warn', msg: 'two' }]) });
    await tick();
    out.log_drawn_when_new = $('side-body').firstChild !== log && $('side-body').textContent.indexOf('two') >= 0;
    out.log_scroll = $('side-body').firstChild.scrollTop;
    return out;
  },
  async markup() {
    const bad = '<img src=x onerror=alert(1)>';
    world.rows[0] = Object.assign({}, world.rows[0], { name: bad, path: 'App/' + bad, text: bad });
    world.status.log_tail = [{ ts: 1, level: 'error', msg: bad }];
    world.state.working_on = { key: 'j1', id: 'obj-1', path: 'App/' + bad, tool: bad };
    load('#t=' + TOKEN);
    await settle();
    key('tab:log', $('side-tabs'))[0].click(); await settle();
    return { markup: seen.markup, tree: $('tree').textContent.indexOf(bad) >= 0, head: $('obj-head').textContent.indexOf(bad) >= 0,
             body: $('obj-body').textContent.indexOf(bad) >= 0, log: $('side-body').textContent.indexOf(bad) >= 0 };
  },
  async look_only() {
    world.state.actions = false;
    load('#t=' + TOKEN, { 'ws-follow': '0' });
    await settle();
    $('refresh').click(); await settle();
    return { refresh_hidden: $('refresh').hidden, posts: posts(), buttons: key('accept:obj-1').length + key('accept-all').length,
             notice: $('notice').textContent };
  },
  async panes() {
    // On a narrow screen one part shows at a time. Following the assistant
    // does not take the person away from the list. Asking for an object does.
    world.state.working_on = { key: 'j1', id: 'obj-2', path: 'App/Conveyor', tool: 'codesys.pou.write_ladder' };
    load('#t=' + TOKEN);
    await settle();
    const out = { start: $('main').getAttribute('data-pane'), followed: asked('/api/object'),
                  names: key('pane:tree', $('panes')).length + key('pane:view', $('panes')).length + key('pane:side', $('panes')).length,
                  view_name: key('pane:view', $('panes'))[0].textContent, side_name: key('pane:side', $('panes'))[0].textContent };
    key('show:obj-1', $('side-body'))[0].click(); await settle();
    out.after_show = $('main').getAttribute('data-pane');
    out.selected = key('pane:view', $('panes'))[0].getAttribute('aria-selected');
    key('pane:tree', $('panes'))[0].click(); await settle();
    out.after_tab = $('main').getAttribute('data-pane');
    key('tree:obj-2', $('tree'))[0].click(); await settle();
    out.after_tree = $('main').getAttribute('data-pane');
    return out;
  },
  async keys() {
    load('#t=' + TOKEN, { 'ws-follow': '0' });
    await settle();
    const tabs = $('side-tabs');
    key('tab:review', tabs)[0].focus();
    tabs.fire('keydown', { key: 'ArrowRight' }); await settle();
    const out = { right: document.activeElement.getAttribute('data-key'), right_selected: document.activeElement.getAttribute('aria-selected') };
    tabs.fire('keydown', { key: 'ArrowLeft' }); tabs.fire('keydown', { key: 'ArrowLeft' }); await settle();
    out.wraps = document.activeElement.getAttribute('data-key');
    tabs.fire('keydown', { key: 'a' }); await settle();
    out.other_key = document.activeElement.getAttribute('data-key');
    // In the tree the arrows move and open nothing.
    seen.requests.length = 0;
    key('twist:at:App', $('tree'))[0].focus();
    $('tree').fire('keydown', { key: 'ArrowDown' }); $('tree').fire('keydown', { key: 'ArrowDown' }); await settle();
    out.tree = document.activeElement.getAttribute('data-key'); out.tree_opened = asked('/api/object');
    out.twist = key('twist:at:App', $('tree'))[0].getAttribute('aria-expanded');
    key('twist:at:App', $('tree'))[0].click(); await settle();
    out.twist_shut = key('twist:at:App', $('tree'))[0].getAttribute('aria-expanded');
    return out;
  },
  async trouble() {
    // What keeps the page from being current stands in a line of its own.
    world.state.mirror = { problem: 'CODESYS is not running behind this workdir.', age_s: 40 };
    load('#t=' + TOKEN, { 'ws-follow': '0' });
    await settle();
    const out = { hidden: $('trouble').hidden, text: $('trouble').textContent, project: $('project').textContent };
    world.state = Object.assign({}, world.state, { mirror: { problem: '', age_s: 1 } }); await tick();
    out.cleared = $('trouble').hidden;
    // A refusal names the object as the person knows it, not by its id.
    world.refuse = 'obj-1 is not in the list of changes any more. Nothing was done.';
    const accept = key('accept:obj-1', $('side-body'))[0];
    accept.click(); accept.click(); await settle();
    out.notice = $('notice').textContent; out.bad = $('notice').className;
    return out;
  },
  async empty() {
    world.rows = [];
    load('#t=' + TOKEN, { 'ws-follow': '0' });
    await settle();
    const out = { review: $('side-body').textContent };
    key('tab:problems', $('side-tabs'))[0].click(); await settle(); out.problems = $('side-body').textContent;
    key('tab:journal', $('side-tabs'))[0].click(); await settle(); out.journal = $('side-body').textContent;
    $('filter').value = 'zzz'; $('filter').fire('input'); await settle(); out.tree = $('tree').textContent;
    return out;
  },
  async no_baseline() {
    world.noBaseline = true;
    load('#t=' + TOKEN, { 'ws-follow': '0' });
    await settle();
    const start = key('baseline', $('side-body'))[0];
    const out = { text: $('side-body').textContent };
    start.click(); await settle(); out.first = posts().length;
    start.click(); await settle(); out.second = posts();
    return out;
  },
};

scenarios[scenario]().then((out) => { process.stdout.write(JSON.stringify(out)); })
  .catch((e) => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
