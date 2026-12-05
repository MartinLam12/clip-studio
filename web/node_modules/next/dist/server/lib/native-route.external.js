"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
0 && (module.exports = {
    NativeRouteManager: null,
    observeNativeRouteWorkers: null
});
function _export(target, all) {
    for(var name in all)Object.defineProperty(target, name, {
        enumerable: true,
        get: all[name]
    });
}
_export(exports, {
    NativeRouteManager: function() {
        return NativeRouteManager;
    },
    observeNativeRouteWorkers: function() {
        return observeNativeRouteWorkers;
    }
});
const _child_process = require("child_process");
const _crypto = require("crypto");
const _fs = require("fs");
const _http = require("http");
const _path = require("path");
const _stream = require("stream");
const _zlib = require("zlib");
const _nativerouteproxy = require("./native-route-proxy");
const _nativeheaders = require("./native-headers");
const noop = ()=>{};
// The middleware response pipeline expects decoded bytes and removes the
// encoded body's Content-Encoding and Content-Length headers.
// TODO: Remove this decoder once terminal middleware responses can pass through
// their original encoded body with Content-Encoding and Content-Length intact,
// avoiding decompression here and potential recompression downstream.
function decodeMiddlewareBody(response) {
    const contentEncoding = response.headers['content-encoding'];
    if (!contentEncoding) return response;
    const encodings = contentEncoding.split(',');
    if (encodings.length > 5) {
        throw new Error('Native middleware response has too many Content-Encodings');
    }
    const decoders = [];
    for(let i = encodings.length - 1; i >= 0; i--){
        const encoding = encodings[i].trim().toLowerCase();
        switch(encoding){
            case '':
            case 'identity':
                break;
            case 'gzip':
            case 'x-gzip':
            case 'deflate':
            case 'x-deflate':
                decoders.push(_zlib.createUnzip);
                break;
            case 'br':
                decoders.push(_zlib.createBrotliDecompress);
                break;
            default:
                throw new Error(`Unsupported native middleware Content-Encoding: ${encoding}`);
        }
    }
    if (decoders.length === 0) return response;
    const decoded = new _stream.PassThrough();
    (0, _stream.pipeline)([
        response,
        ...decoders.map((createDecoder)=>createDecoder()),
        decoded
    ], noop);
    return decoded;
}
let workerObserver;
function observeNativeRouteWorkers(observer) {
    workerObserver = observer;
}
function reportGone(worker) {
    if (worker.announced.size === 0) return;
    worker.announced.clear();
    workerObserver == null ? void 0 : workerObserver({
        event: 'gone',
        address: `127.0.0.1:${worker.port}`,
        token: worker.token
    });
}
class NativeRouteManager {
    constructor(distDir, dev){
        this.distDir = distDir;
        this.dev = dev;
        this.workers = new Map();
        this.routes = new Map();
        this.targets = new Map();
        this.closed = false;
        this.allWorkers = new Set();
    }
    async readTarget(entry) {
        const descriptor = JSON.parse(await _fs.promises.readFile(/* turbopackIgnore: true */ (0, _path.join)(/* turbopackIgnore: true */ this.distDir, 'server', entry), 'utf8'));
        if (typeof (descriptor == null ? void 0 : descriptor.executable) !== 'string' || descriptor.route !== undefined && typeof descriptor.route !== 'string') {
            throw new Error('Invalid native route descriptor');
        }
        const goos = process.platform === 'win32' ? 'windows' : process.platform;
        const goarch = process.arch === 'x64' ? 'amd64' : process.arch === 'ia32' ? '386' : process.arch;
        if (descriptor.goos !== goos || descriptor.goarch !== goarch) {
            throw new Error('Native route output was built for a different OS or architecture');
        }
        const serverDir = (0, _path.join)(/* turbopackIgnore: true */ this.distDir, 'server');
        const executable = (0, _path.join)(/* turbopackIgnore: true */ serverDir, descriptor.executable);
        const localPath = (0, _path.relative)(serverDir, executable);
        if (localPath.startsWith('..') || (0, _path.isAbsolute)(localPath)) {
            throw new Error('Native route executable is outside the server output');
        }
        return {
            executable,
            route: descriptor.route
        };
    }
    async start(executable) {
        const token = (0, _crypto.randomBytes)(32).toString('hex');
        // A freshly written executable can briefly stay open for writing, for
        // example in a process forked while Turbopack wrote it. Spawning it then
        // fails with ETXTBSY until that handle closes, so retry for a short while.
        for(let attempt = 0;; attempt++){
            try {
                return await this.launch(executable, token);
            } catch (error) {
                if ((error == null ? void 0 : error.code) !== 'ETXTBSY' || attempt >= 20) throw error;
                await new Promise((resolve)=>setTimeout(resolve, 25 * (attempt + 1)));
            }
        }
    }
    async launch(executable, token) {
        const child = (0, _child_process.spawn)(/* turbopackIgnore: true */ executable, [], {
            stdio: [
                'pipe',
                'pipe',
                'inherit'
            ],
            env: {
                ...process.env,
                __NEXT_GO_TOKEN: token
            },
            windowsHide: true
        });
        const worker = {
            child,
            token,
            port: 0,
            agent: new _http.Agent({
                keepAlive: true
            }),
            active: 0,
            retired: false,
            killTimer: undefined,
            announced: new Set()
        };
        try {
            worker.port = await new Promise((resolve, reject)=>{
                const ready = child.stdout;
                const marker = Buffer.from(`\x1eNEXT_GO_READY:${token}:`);
                let message = Buffer.alloc(0);
                const timeout = setTimeout(()=>{
                    finish(new Error('Native route did not become ready within 10 seconds'));
                }, 10000);
                const finish = (error, port)=>{
                    clearTimeout(timeout);
                    ready.removeAllListeners();
                    child.off('error', onError);
                    child.off('exit', onExit);
                    if (error) reject(error);
                    else {
                        ready.pipe(process.stdout, {
                            end: false
                        });
                        resolve(port);
                    }
                };
                const onError = (error)=>finish(error);
                const onExit = ()=>finish(new Error('Native route exited before readiness'));
                child.once('error', onError);
                child.once('exit', onExit);
                ready.on('error', onError);
                ready.on('data', (data)=>{
                    message = Buffer.concat([
                        message,
                        data
                    ]);
                    const index = message.indexOf(marker);
                    if (index < 0) {
                        // Forward logs while retaining a possible partial readiness marker.
                        const length = Math.max(0, message.length - marker.length + 1);
                        process.stdout.write(message.subarray(0, length));
                        message = message.subarray(length);
                        return;
                    }
                    process.stdout.write(message.subarray(0, index));
                    message = message.subarray(index);
                    const end = message.indexOf(10, marker.length);
                    if (end < 0) {
                        if (message.length > marker.length + 6) finish(new Error('Invalid native route readiness message'));
                        return;
                    }
                    const port = Number(message.subarray(marker.length, end).toString());
                    if (!Number.isInteger(port) || port <= 0 || port > 65535) {
                        finish(new Error('Invalid native route port'));
                        return;
                    }
                    process.stdout.write(message.subarray(end + 1));
                    finish(undefined, port);
                });
            });
        } catch (error) {
            child.kill();
            worker.agent.destroy();
            throw error;
        }
        this.allWorkers.add(worker);
        child.on('error', (error)=>console.error('Native route process error:', error));
        child.once('exit', ()=>{
            worker.retired = true;
            reportGone(worker);
            worker.agent.destroy();
            clearTimeout(worker.killTimer);
            this.allWorkers.delete(worker);
            const pending = this.workers.get(executable);
            pending == null ? void 0 : pending.then((current)=>{
                if (current === worker && this.workers.get(executable) === pending) this.workers.delete(executable);
            }).catch(()=>{});
        });
        if (this.closed) {
            this.retire(worker);
            throw new Error('Next.js server is closing');
        }
        return worker;
    }
    retire(worker) {
        worker.retired = true;
        reportGone(worker);
        worker.killTimer ??= setTimeout(()=>worker.child.kill('SIGKILL'), 21000);
        worker.killTimer.unref();
        if (worker.active === 0) {
            var _worker_child_stdin;
            worker.agent.destroy();
            (_worker_child_stdin = worker.child.stdin) == null ? void 0 : _worker_child_stdin.end();
        }
    }
    async getWorker(page, entry) {
        if (this.closed) throw new Error('Next.js server is closing');
        // Development output can change between requests; production output cannot.
        let target = this.dev ? undefined : this.targets.get(entry);
        if (!target) {
            target = this.readTarget(entry);
            if (!this.dev) this.targets.set(entry, target);
        }
        if (target instanceof Promise) {
            const resolved = await target;
            if (!this.dev) this.targets.set(entry, resolved);
            target = resolved;
        }
        const { executable, route } = target;
        if (this.closed) throw new Error('Next.js server is closing');
        if (this.activePages && !this.activePages.has(page)) {
            throw new Error('Native route was removed; retry the request');
        }
        const previous = this.routes.get(page);
        this.routes.set(page, executable);
        let pending = this.workers.get(executable);
        if (!pending) {
            pending = this.start(executable);
            this.workers.set(executable, pending);
            // Dev caches a broken generation until an edit. Production must recover from
            // transient spawn/readiness failures without requiring a server restart.
            pending.catch(()=>{
                if (!this.dev && this.workers.get(executable) === pending) {
                    this.workers.delete(executable);
                }
            });
        }
        const worker = await pending;
        if (worker.retired) throw new Error('Native route process exited');
        if (this.routes.get(page) !== executable) {
            this.retire(worker);
            throw new Error('Native route was superseded during startup; retry the request');
        }
        if (previous && previous !== executable) {
            const old = this.workers.get(previous);
            this.workers.delete(previous);
            old == null ? void 0 : old.then((value)=>this.retire(value)).catch(()=>{});
        }
        if (workerObserver && !worker.announced.has(page)) {
            worker.announced.add(page);
            workerObserver({
                event: 'worker',
                page,
                ...route !== undefined && {
                    route
                },
                address: `127.0.0.1:${worker.port}`,
                tokenHeader: 'x-next-internal-go-token',
                token: worker.token
            });
        }
        return {
            worker,
            route
        };
    }
    async invoke(page, entry, req, res, url) {
        const { worker, route } = await this.getWorker(page, entry);
        // Production builds compile every route.go into one executable. Its worker
        // serves the route that the compiler wrote into this route's descriptor.
        if (route === undefined) {
            throw new Error('Native route descriptor is missing its route');
        }
        // Disconnects during descriptor resolution or startup predate the
        // transport listeners below. Do not dispatch those requests to Go.
        if (req.aborted || res.destroyed) return;
        worker.active++;
        try {
            await (0, _nativerouteproxy.proxyNativeRequest)(req, res, url, worker, route);
        } finally{
            worker.active--;
            if (worker.retired) this.retire(worker);
        }
    }
    /**
   * Return a response to Next's middleware adapter without finishing the client
   * response. `originalUrl` is the URL before the adapter's proxy.ts
   * normalization: proxy.go applies its own, stricter normalization.
   */ async invokeMiddleware(entry, req, originalUrl = req.url, rawHeaders = []) {
        req.signal.throwIfAborted();
        const { worker } = await this.getWorker('/_middleware', entry);
        req.signal.throwIfAborted();
        const url = new URL(req.url);
        const target = new URL(originalUrl);
        const requestHeaders = Object.fromEntries(req.headers);
        const setCookie = req.headers.getSetCookie();
        if (setCookie.length) requestHeaders['set-cookie'] = setCookie;
        const { headers } = (0, _nativeheaders.prepareNativeRequestHeaders)({
            headers: requestHeaders,
            rawHeaders
        });
        // The adapter clones the body, so its original framing no longer applies.
        delete headers['content-length'];
        delete headers.expect;
        headers.host = headers.host || url.host;
        headers['x-forwarded-proto'] = url.protocol.slice(0, -1);
        headers['x-next-internal-go-token'] = worker.token;
        headers['x-next-internal-go-rewrite-host'] = url.host;
        // The cloned body has no known length. Node does not default to chunked
        // encoding for every method (including DELETE and OPTIONS).
        if (req.body) headers['transfer-encoding'] = 'chunked';
        worker.active++;
        return new Promise((resolve, reject)=>{
            let upstream;
            let finished = false;
            const finish = ()=>{
                if (finished) return;
                finished = true;
                req.signal.removeEventListener('abort', abort);
                worker.active--;
                if (worker.retired) this.retire(worker);
            };
            const abort = ()=>upstream == null ? void 0 : upstream.destroy(req.signal.reason);
            try {
                const connection = (0, _http.request)({
                    hostname: '127.0.0.1',
                    port: worker.port,
                    agent: worker.agent,
                    method: req.method,
                    // Forward the URL exactly, including an empty query.
                    path: target.href.slice(target.origin.length).split('#', 1)[0],
                    headers
                });
                upstream = connection;
                req.signal.addEventListener('abort', abort, {
                    once: true
                });
                if (req.signal.aborted) abort();
                connection.once('error', (error)=>{
                    finish();
                    reject(error);
                });
                connection.once('response', (response)=>{
                    response.once('close', finish);
                    response.once('error', finish);
                    response.once('end', finish);
                    try {
                        const responseHeaders = new Headers();
                        for(let i = 0; i < response.rawHeaders.length; i += 2){
                            const name = response.rawHeaders[i];
                            if (/^(connection|transfer-encoding|keep-alive|content-length|content-encoding)$/i.test(name)) continue;
                            responseHeaders.append(name, response.rawHeaders[i + 1]);
                        }
                        const status = response.statusCode || 502;
                        const noBody = req.method === 'HEAD' || [
                            204,
                            205,
                            304
                        ].includes(status) || responseHeaders.has('x-middleware-next') || responseHeaders.has('x-middleware-rewrite') || status >= 300 && status < 400 && responseHeaders.has('location');
                        if (noBody) response.resume();
                        resolve(new Response(noBody ? null : _stream.Readable.toWeb(decodeMiddlewareBody(response)), {
                            status,
                            headers: responseHeaders
                        }));
                    } catch (error) {
                        response.destroy();
                        finish();
                        reject(error);
                    }
                });
                if (req.body) {
                    const body = _stream.Readable.fromWeb(req.body);
                    body.once('error', (error)=>connection.destroy(error));
                    connection.once('error', ()=>body.destroy());
                    body.pipe(connection);
                } else {
                    connection.end();
                }
            } catch (error) {
                upstream == null ? void 0 : upstream.destroy();
                finish();
                reject(error);
            }
        });
    }
    reconcile(pages) {
        this.activePages = pages;
        for (const [page, executable] of this.routes){
            if (pages.has(page)) continue;
            this.routes.delete(page);
            const worker = this.workers.get(executable);
            this.workers.delete(executable);
            worker == null ? void 0 : worker.then((value)=>this.retire(value)).catch(()=>{});
        }
    }
    async close() {
        this.closed = true;
        await Promise.allSettled(this.workers.values());
        await Promise.allSettled([
            ...this.allWorkers
        ].map(async (worker)=>{
            var _worker_child_stdin;
            worker.retired = true;
            worker.agent.destroy();
            (_worker_child_stdin = worker.child.stdin) == null ? void 0 : _worker_child_stdin.end();
            if (worker.child.exitCode !== null) return;
            await new Promise((resolve)=>{
                const timer = setTimeout(()=>worker.child.kill('SIGKILL'), 21000);
                worker.child.once('exit', ()=>{
                    clearTimeout(timer);
                    resolve();
                });
            });
        }));
        this.workers.clear();
        this.routes.clear();
        this.targets.clear();
    }
}

//# sourceMappingURL=native-route.external.js.map