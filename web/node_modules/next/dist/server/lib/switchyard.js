"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
0 && (module.exports = {
    isSwitchyardEnabled: null,
    startSwitchyard: null
});
function _export(target, all) {
    for(var name in all)Object.defineProperty(target, name, {
        enumerable: true,
        get: all[name]
    });
}
_export(exports, {
    isSwitchyardEnabled: function() {
        return isSwitchyardEnabled;
    },
    startSwitchyard: function() {
        return startSwitchyard;
    }
});
const _child_process = require("child_process");
const _fs = /*#__PURE__*/ _interop_require_default(require("fs"));
const _crypto = require("crypto");
const _readline = /*#__PURE__*/ _interop_require_default(require("readline"));
const _debug = /*#__PURE__*/ _interop_require_default(require("next/dist/compiled/debug"));
const _log = /*#__PURE__*/ _interop_require_wildcard(require("../../build/output/log"));
const _startserver = require("./start-server");
const _switchyardbinary = require("./switchyard-binary");
const _switchyardenv = require("./switchyard-env");
const _formathostname = require("./format-hostname");
const _utils = require("./utils");
function _interop_require_default(obj) {
    return obj && obj.__esModule ? obj : {
        default: obj
    };
}
function _getRequireWildcardCache(nodeInterop) {
    if (typeof WeakMap !== "function") return null;
    var cacheBabelInterop = new WeakMap();
    var cacheNodeInterop = new WeakMap();
    return (_getRequireWildcardCache = function(nodeInterop) {
        return nodeInterop ? cacheNodeInterop : cacheBabelInterop;
    })(nodeInterop);
}
function _interop_require_wildcard(obj, nodeInterop) {
    if (!nodeInterop && obj && obj.__esModule) {
        return obj;
    }
    if (obj === null || typeof obj !== "object" && typeof obj !== "function") {
        return {
            default: obj
        };
    }
    var cache = _getRequireWildcardCache(nodeInterop);
    if (cache && cache.has(obj)) {
        return cache.get(obj);
    }
    var newObj = {
        __proto__: null
    };
    var hasPropertyDescriptor = Object.defineProperty && Object.getOwnPropertyDescriptor;
    for(var key in obj){
        if (key !== "default" && Object.prototype.hasOwnProperty.call(obj, key)) {
            var desc = hasPropertyDescriptor ? Object.getOwnPropertyDescriptor(obj, key) : null;
            if (desc && (desc.get || desc.set)) {
                Object.defineProperty(newObj, key, desc);
            } else {
                newObj[key] = obj[key];
            }
        }
    }
    newObj.default = obj;
    if (cache) {
        cache.set(obj, newObj);
    }
    return newObj;
}
// DEBUG=next:switchyard shows what Node tells Switchyard: whether it may
// route route.go requests directly (or why not), and each worker.
const debug = (0, _debug.default)('next:switchyard');
function isSwitchyardEnabled() {
    return process.env[_switchyardenv.SWITCHYARD_ENV] === '1';
}
async function startSwitchyard(options) {
    const binary = (0, _switchyardbinary.findSwitchyardBinary)({
        env: process.env,
        platform: process.platform,
        arch: process.arch,
        exists: _fs.default.existsSync
    });
    if ('error' in binary) {
        return (0, _utils.printAndExit)(binary.error, 1);
    }
    // Start the Node server, on a private loopback port instead of the public
    // one. Once it listens, startServer calls beforeStartLog below, which starts
    // Switchyard on the public port.
    const token = (0, _crypto.randomBytes)(32).toString('hex');
    return (0, _startserver.startServer)({
        ...options,
        hostname: '127.0.0.1',
        port: 0,
        // The OS could hand Node the public port when it is in its ephemeral
        // range; Node then binds again so Switchyard can take it.
        avoidPort: options.port,
        // Switchyard owns client keep-alive; the Node server keeps Node's
        // default.
        keepAliveTimeout: undefined,
        switchyardToken: token,
        // Start Switchyard: it takes the public port and forwards to
        // the Node server above.
        beforeStartLog: (privateServer)=>spawnSwitchyard(binary.path, {
                hostname: options.hostname,
                port: options.port,
                privatePort: privateServer.port,
                token,
                maxHeaderBytes: privateServer.maxHeaderSize,
                // Every value Switchyard uses comes from Node, so it has no defaults
                // of its own: client keep-alive as without Switchyard (--keepAliveTimeout
                // or Node's), Node's header and request timeouts, and a pool idle time
                // a second below Node's keep-alive, so Switchyard never sends a request
                // on a connection Node is closing.
                // Node ignores --keepAliveTimeout 0 and keeps its own value, so 0
                // falls back here too.
                idleTimeoutMs: options.keepAliveTimeout || privateServer.keepAliveTimeout,
                headerTimeoutMs: privateServer.headersTimeout,
                requestTimeoutMs: privateServer.requestTimeout,
                upstreamIdleMs: privateServer.keepAliveTimeout - 1000
            })
    });
}
function spawnSwitchyard(binary, options) {
    const listen = `${options.hostname ? (0, _formathostname.formatHostname)(options.hostname) : ''}:${options.port}`;
    const switchyard = (0, _child_process.spawn)(binary, [
        '--listen',
        listen,
        '--upstream',
        `127.0.0.1:${options.privatePort}`,
        '--idle-timeout-ms',
        String(options.idleTimeoutMs),
        '--header-timeout-ms',
        String(options.headerTimeoutMs),
        '--request-timeout-ms',
        String(options.requestTimeoutMs),
        '--upstream-idle-ms',
        String(options.upstreamIdleMs),
        '--max-header-bytes',
        String(options.maxHeaderBytes)
    ], {
        stdio: [
            'pipe',
            'pipe',
            'inherit'
        ],
        env: {
            ...process.env,
            [_switchyardenv.SWITCHYARD_TOKEN_ENV]: options.token
        },
        // Its own process group: Ctrl+C reaches only Node, whose shutdown then
        // closes Switchyard's stdin. Signals always go through Node's handlers,
        // including NEXT_MANUAL_SIG_HANDLE ones.
        detached: true
    });
    // Writes fail with EPIPE once Switchyard has exited; its exit is handled below.
    switchyard.stdin.on('error', ()=>{});
    const exited = new Promise((resolve)=>switchyard.once('exit', ()=>resolve()));
    let closing = false;
    const close = ()=>{
        closing = true;
        switchyard.stdin.end();
        return exited;
    };
    // Control messages to Switchyard, one JSON object per line on its stdin
    // (src/server/switchyard/control.go): the route table once the router has
    // loaded, then each route.go worker as Node starts or retires it.
    const send = (message)=>{
        if (!closing) switchyard.stdin.write(JSON.stringify(message) + '\n');
    };
    const setRouteTable = (table)=>{
        debug('route table: %s', 'reason' in table ? `every request goes to Node (${table.reason})` : `${Object.keys(table.goExact).length + table.dynamic.filter((route)=>route.go).length} route.go routes`);
        send({
            event: 'table',
            table
        });
        // An app without direct routes has no use for its workers' addresses.
        if ('reason' in table) return;
        const { observeNativeRouteWorkers } = require('./native-route.external');
        observeNativeRouteWorkers((event)=>{
            debug('route.go worker %s: %s', event.event, event.address);
            send(event);
        });
    };
    return new Promise((resolve, reject)=>{
        let ready = false;
        switchyard.once('error', (err)=>{
            if (!ready) reject(err);
        });
        switchyard.once('exit', (code, signal)=>{
            if (!ready) {
                reject(new Error(`switchyard exited before it was ready (${describeExit(code, signal)})`));
            } else if (!closing) {
                _log.error(`switchyard exited unexpectedly (${describeExit(code, signal)})`);
                process.exit(1);
            }
        });
        readSwitchyardStdout(switchyard.stdout, (port)=>{
            ready = true;
            resolve({
                hostname: options.hostname,
                port,
                close,
                setRouteTable
            });
        });
    });
}
/** Calls `onReady` with the port in `NEXT_SWITCHYARD_READY <port>`, and passes any other line on. */ function readSwitchyardStdout(stdout, onReady) {
    const lines = _readline.default.createInterface({
        input: stdout
    });
    lines.on('line', (line)=>{
        const match = /^NEXT_SWITCHYARD_READY (\d+)$/.exec(line);
        if (match) {
            onReady(Number(match[1]));
        } else {
            console.log(line);
        }
    });
}
function describeExit(code, signal) {
    return signal ? `signal ${signal}` : `code ${code}`;
}

//# sourceMappingURL=switchyard.js.map