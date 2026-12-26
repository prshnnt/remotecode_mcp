const vscode = require('vscode');
const cp = require('child_process');
const fs = require('fs');
const path = require('path');

let child, info, status, log, context;
let tree, items = [], timer, refreshing = false, again = false;
const changed = new vscode.EventEmitter();

const folder = () => vscode.workspace.workspaceFolders?.[0];

function program() {
  const set = vscode.workspace.getConfiguration('remotecode').get('command');
  if (set) return set;
  if (process.platform === 'win32') {
    const installed = path.join(process.env.LOCALAPPDATA || '', 'remotecode', 'venv', 'Scripts', 'remotecode.exe');
    if (fs.existsSync(installed)) return installed;
  }
  return 'remotecode';
}

function show(text, tip) {
  status.text = `$(plug) MCP: ${text}`;
  status.tooltip = tip || 'remotecode_mcp';
  status.show();
}

function stop() {
  const old = child;
  child = info = undefined;
  changed.fire();
  show('off');
  if (!old || old.exitCode !== null) return Promise.resolve();
  return new Promise((resolve) => {
    const timer = setTimeout(() => { old.kill(); resolve(); }, 15000);
    old.once('exit', () => { clearTimeout(timer); resolve(); });
    old.stdin.end(); // the server shuts down cleanly when this closes
  });
}

async function listRunning() {
  const out = await new Promise((resolve, reject) => {
    cp.execFile(program(), ['list', '--json'], { windowsHide: true, env: { ...process.env, PYTHONUTF8: '1' } },
      (err, stdout, stderr) => (err ? reject(new Error(stderr.trim() || err.message)) : resolve(stdout)));
  });
  return JSON.parse(out);
}

const samePath = (a, b) => (process.platform === 'win32' ? a.toLowerCase() === b.toLowerCase() : a === b);

async function start(mode, extra = []) {
  await stop();
  if (!folder()) return;
  // Started earlier from PowerShell or another window? Offer to take over.
  const other = (await listRunning().catch(() => [])).find((i) => samePath(i.folder, folder().uri.fsPath));
  if (other) {
    show(`${other.mode} :${other.port} (elsewhere)`);
    const answer = await vscode.window.showInformationMessage(
      `remotecode_mcp is already running for this folder (${other.mode} mode, port ${other.port}).`, 'Restart here');
    if (answer !== 'Restart here') return;
    await cli(['stop']);
  }
  const args = ['serve', folder().uri.fsPath, '--mode', mode, '--json', '--parent-pipe', ...extra];
  const proc = cp.spawn(program(), args, {
    windowsHide: true,
    env: { ...process.env, PYTHONUTF8: '1', PYTHONUNBUFFERED: '1' },
  });
  child = proc;
  show(`starting (${mode})`);
  let buffer = '';
  proc.stdout.on('data', (data) => {
    buffer += data;
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop();
    for (const line of lines) {
      if (!line.startsWith('REMOTECODE_READY ')) { log.appendLine(line); continue; }
      if (child !== proc) continue;
      info = JSON.parse(line.slice('REMOTECODE_READY '.length));
      show(`${info.mode} :${new URL(info.url).port}`, info.url);
      changed.fire();
      if (info.mode === 'safe') refresh(true);
      log.appendLine(`Ready at ${info.url} (${info.mode} mode)`);
    }
  });
  proc.stderr.on('data', (data) => {
    const text = data.toString();
    log.append(text);
    watchAgent(text);
  });
  proc.stdin.on('error', () => {});
  proc.on('error', (err) => {
    show('error');
    vscode.window.showErrorMessage(`remotecode_mcp could not start: ${err.message}. Run install.ps1 or set remotecode.command.`);
  });
  proc.on('exit', (code) => {
    if (child !== proc) return;
    child = info = undefined;
    changed.fire();
    show(code ? 'error' : 'off');
    if (code) {
      log.show(true);
      vscode.window.showErrorMessage('remotecode_mcp stopped. See the remotecode_mcp output for the reason.');
    }
  });
}

async function chooseMode() {
  const pick = await vscode.window.showQuickPick([
    { label: 'Safe mode (Docker)', detail: 'Agent works on a copy; you review changes', mode: 'safe' },
    { label: 'Serve this folder', detail: 'Agent works on your real files and can run any command as you', mode: 'direct' },
    { label: 'Off', detail: 'Do not serve this project', mode: 'off' },
  ], { title: 'remotecode_mcp: how should this project be served?', ignoreFocusOut: true });
  if (!pick) return;
  await context.workspaceState.update('mode', pick.mode);
  return pick.mode === 'off' ? stop() : start(pick.mode);
}

function currentMode() {
  const set = vscode.workspace.getConfiguration('remotecode').get('mode');
  return set === 'ask' ? context.workspaceState.get('mode') : set;
}

async function copy(text) {
  if (!info) return vscode.window.showWarningMessage('remotecode_mcp is not running.');
  await vscode.env.clipboard.writeText(text());
  vscode.window.showInformationMessage('Copied. It contains your access token, so keep it private.');
}

const claude = () => `claude mcp add --transport http remotecode_mcp ${info.url} --header "Authorization: Bearer ${info.token}"`;
const json = () => JSON.stringify({ mcpServers: { remotecode_mcp: {
  type: 'http', url: info.url, headers: { Authorization: `Bearer ${info.token}` } } } }, null, 2);

function task(name) {
  if (!folder()) return;
  const run = new vscode.ProcessExecution(program(), [name, folder().uri.fsPath]);
  return vscode.tasks.executeTask(new vscode.Task(
    { type: 'remotecode', name }, folder(), name, 'remotecode_mcp', run, []));
}

// ---- review panel: the agent's sandbox changes as diffs with Accept / Reject

function cli(args) {
  return new Promise((resolve, reject) => {
    cp.execFile(program(), [args[0], folder().uri.fsPath, ...args.slice(1)], {
      windowsHide: true, maxBuffer: 20 * 1024 * 1024, env: { ...process.env, PYTHONUTF8: '1' },
    }, (err, stdout, stderr) => (err ? reject(new Error(stderr.trim() || err.message)) : resolve(stdout)));
  });
}

async function refresh(quiet) {
  if (!folder()) return;
  if (info?.mode === 'direct') {
    tree.message = 'Direct mode edits your files immediately. See them in Source Control.';
    return;
  }
  if (refreshing) { again = true; return; }
  refreshing = true;
  try {
    items = JSON.parse(await cli(['review']));
    tree.message = items.length ? undefined : 'No changes to review.';
  } catch (err) {
    items = [];
    tree.message = err.message;
    if (!quiet) log.appendLine(err.message);
  }
  tree.badge = items.length ? { value: items.length, tooltip: `${items.length} change(s) to review` } : undefined;
  await vscode.commands.executeCommand('setContext', 'remotecode.reviewFiles',
    items.map((i) => vscode.Uri.file(i.right).fsPath));
  reviewChanged.fire();
  refreshing = false;
  if (again) { again = false; await refresh(quiet); }
}

// Called for server output: look again shortly after the agent changes something.
function watchAgent(text) {
  if (info?.mode !== 'safe' || !/\d\d:\d\d:\d\d (Write|Edit|Bash|PowerShell) /.test(text)) return;
  clearTimeout(timer);
  timer = setTimeout(() => refresh(true), 2000);
}

const reviewChanged = new vscode.EventEmitter();
const reviewProvider = {
  onDidChangeTreeData: reviewChanged.event,
  getChildren: (element) => (element ? [] : items),
  getTreeItem(item) {
    const node = new vscode.TreeItem(vscode.Uri.file(path.join(folder().uri.fsPath, item.path)));
    const kind = { A: 'added', M: 'modified', D: 'deleted' }[item.kind];
    node.description = item.note || kind;
    node.tooltip = `${item.path} (${item.note || kind})`;
    node.contextValue = item.note.startsWith('blocked') ? 'blocked' : 'change';
    node.command = { command: 'remotecode.openDiff', title: 'Open diff', arguments: [item] };
    return node;
  },
};

function openDiff(item) {
  return vscode.commands.executeCommand('vscode.diff', vscode.Uri.file(item.left), vscode.Uri.file(item.right),
    `${item.path} (yours \u2194 agent)`, { preview: true });
}

// From the tree we get the item; from a diff editor's title bar we get the file's Uri.
const find = (target) => (target?.right ? target : items.find(
  (i) => vscode.Uri.file(i.right).fsPath === (target || vscode.window.activeTextEditor?.document.uri)?.fsPath));

async function decide(action, chosen) {
  if (!chosen.length) return;
  if (action === 'reject') {
    const what = chosen.length === 1 ? chosen[0].path : `${chosen.length} files`;
    const answer = await vscode.window.showWarningMessage(
      `Discard the agent's changes to ${what}?`, { modal: true }, 'Discard');
    if (answer !== 'Discard') return;
  }
  try {
    log.appendLine((await cli([action, ...chosen.flatMap((i) => ['--item', `${i.hash}:${i.path}`])])).trim());
    const done = new Set(chosen.map((i) => vscode.Uri.file(i.right).fsPath));
    const tabs = vscode.window.tabGroups.all.flatMap((g) => g.tabs)
      .filter((t) => done.has(t.input?.modified?.fsPath));
    if (tabs.length) await vscode.window.tabGroups.close(tabs);
  } catch (err) {
    vscode.window.showErrorMessage(`remotecode_mcp: ${err.message}`);
  }
  await refresh();
}

async function acceptAll() {
  const clean = items.filter((i) => !i.note);
  if (!clean.length) return vscode.window.showInformationMessage('Nothing to accept without looking first.');
  const answer = await vscode.window.showWarningMessage(
    `Apply ${clean.length} change(s) to your real files? Conflicts and blocked files are left out.`,
    { modal: true }, 'Apply');
  if (answer === 'Apply') await decide('accept', clean);
}

async function reviewAll() {
  await refresh();
  await vscode.commands.executeCommand('remotecode.changes.focus');
  if (items.length) await openDiff(items[0]);
}

async function showRunning() {
  const found = await listRunning();
  if (!found.length) return vscode.window.showInformationMessage('Nothing is running.');
  const pick = await vscode.window.showQuickPick(found.map((i) => ({
    label: `$(debug-stop) Port ${i.port}`, description: `${i.mode} mode`, detail: i.folder, port: i.port,
  })), { title: 'remotecode_mcp: running instances (select one to stop it)' });
  if (!pick) return;
  const result = await new Promise((resolve) => {
    cp.execFile(program(), ['stop', '--port', String(pick.port)], { windowsHide: true },
      (err, stdout, stderr) => resolve(err ? stderr || err.message : stdout));
  });
  vscode.window.showInformationMessage(result.trim());
}

// Stops this folder's server, whether this window started it or not.
async function stopProject() {
  if (child) return stop();
  if (!folder()) return showRunning();
  const result = (await cli(['stop'])).trim();
  show('off');
  vscode.window.showInformationMessage(result);
}

async function menu() {
  const names = ['chooseMode', 'copyClaude', 'copyJson', 'review', 'pull', 'fresh', 'init', 'running', 'stop'];
  const all = context.extension.packageJSON.contributes.commands;
  const pick = await vscode.window.showQuickPick(names.map((n) => ({
    label: all.find((c) => c.command === `remotecode.${n}`).title.replace('remotecode_mcp: ', ''), n })));
  if (pick) vscode.commands.executeCommand(`remotecode.${pick.n}`);
}

async function activate(ctx) {
  context = ctx;
  log = vscode.window.createOutputChannel('remotecode_mcp');
  status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left);
  status.command = 'remotecode.menu';
  const commands = {
    menu, chooseMode, openDiff, acceptAll,
    stop: stopProject,
    running: showRunning,
    review: reviewAll,
    refresh: () => refresh(),
    accept: (target) => decide('accept', [find(target)].filter(Boolean)),
    reject: (target) => decide('reject', [find(target)].filter(Boolean)),
    rejectAll: () => decide('reject', items.filter((i) => !i.note.startsWith('blocked'))),
    copyClaude: () => copy(claude),
    copyJson: () => copy(json),
    pull: () => task('pull'),
    init: () => task('init'),
    fresh: () => currentMode() === 'safe'
      ? start('safe', ['--fresh'])
      : vscode.window.showWarningMessage('This is only for safe mode.'),
  };
  for (const [name, fn] of Object.entries(commands)) {
    ctx.subscriptions.push(vscode.commands.registerCommand(`remotecode.${name}`, fn));
  }
  tree = vscode.window.createTreeView('remotecode.changes', { treeDataProvider: reviewProvider });
  tree.onDidChangeVisibility((e) => { if (e.visible && currentMode() === 'safe') refresh(true); });
  ctx.subscriptions.push(log, status, changed, tree, reviewChanged);
  // Makes the tools show up for VS Code's own agent without editing mcp.json.
  ctx.subscriptions.push(vscode.lm.registerMcpServerDefinitionProvider('remotecode.server', {
    onDidChangeMcpServerDefinitions: changed.event,
    provideMcpServerDefinitions: () => info ? [new vscode.McpHttpServerDefinition(
      `remotecode_mcp (${info.mode})`, vscode.Uri.parse(info.url),
      { Authorization: `Bearer ${info.token}` }, '0.1.0')] : [],
  }));
  if (!folder()) return;
  show('off');
  const mode = currentMode();
  if (mode === 'direct' || mode === 'safe') await start(mode);
  else if (!mode) await chooseMode();
}

module.exports = { activate, deactivate: () => stop() };
