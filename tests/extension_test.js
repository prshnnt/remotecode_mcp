// Runs the extension against a stand-in for VS Code and a stand-in for the program.
const Module = require('module');
const assert = require('assert');
const cp = require('child_process');

const calls = [], commands = {}, opened = [];
let tree, provider, pending = [{ path: 'a.py', kind: 'M', note: '', hash: 'h1', left: '/p/a.py', right: '/r/a.py' }];
cp.execFile = (program, args, options, done) => {
  calls.push(args);
  if (args[0] === 'accept') pending = [];
  done(null, args[0] === 'review' ? JSON.stringify(pending) : 'ok', '');
};
const noop = () => ({ dispose() {} });
class Emitter { constructor() { this.event = noop; } fire() {} dispose() {} }
const vscode = {
  EventEmitter: Emitter, StatusBarAlignment: { Left: 1 },
  Uri: { file: (p) => ({ fsPath: p }) },
  workspace: { workspaceFolders: [{ uri: { fsPath: '/p' } }], getConfiguration: () => ({ get: (k) => (k === 'mode' ? 'off' : 'x') }) },
  window: {
    createOutputChannel: () => ({ appendLine() {}, append() {}, dispose() {} }),
    createStatusBarItem: () => ({ show() {}, dispose() {} }),
    createTreeView: (id, o) => { provider = o.treeDataProvider; tree = { onDidChangeVisibility: noop }; return tree; },
    tabGroups: { all: [] }, showErrorMessage: assert.fail,
  },
  commands: {
    registerCommand: (n, f) => { commands[n] = f; return noop(); },
    executeCommand: async (n, ...a) => opened.push([n, ...a]),
  },
  lm: { registerMcpServerDefinitionProvider: noop },
};
const load = Module._load;
Module._load = function (request, ...rest) { return request === 'vscode' ? vscode : load.call(this, request, ...rest); };

(async () => {
  await require('../vscode/extension.js').activate({ subscriptions: [], workspaceState: { get: () => undefined } });
  await commands['remotecode.refresh']();
  assert.strictEqual(provider.getChildren().length, 1);
  assert.strictEqual(tree.badge.value, 1);
  await commands['remotecode.accept']({ fsPath: '/r/a.py' }); // as from the diff editor's button
  assert.deepStrictEqual(calls.find((c) => c[0] === 'accept'), ['accept', '/p', '--item', 'h1:a.py']);
  assert.strictEqual(provider.getChildren().length, 0);
  console.log('extension test passed');
})();
