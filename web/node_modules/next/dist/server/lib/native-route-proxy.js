"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
0 && (module.exports = {
    NATIVE_ROUTE_HEADER: null,
    nativeRouteHeaderValue: null,
    proxyNativeRequest: null
});
function _export(target, all) {
    for(var name in all)Object.defineProperty(target, name, {
        enumerable: true,
        get: all[name]
    });
}
_export(exports, {
    NATIVE_ROUTE_HEADER: function() {
        return NATIVE_ROUTE_HEADER;
    },
    nativeRouteHeaderValue: function() {
        return nativeRouteHeaderValue;
    },
    proxyNativeRequest: function() {
        return proxyNativeRequest;
    }
});
const _http = require("http");
const _nativeheaders = require("./native-headers");
// These fields use list syntax (Set-Cookie instead preserves separate field lines).
const MERGED_RESPONSE_HEADERS = new Set([
    'set-cookie',
    'link',
    'vary',
    'warning',
    'www-authenticate',
    'proxy-authenticate',
    'server-timing',
    'cache-control'
]);
const NATIVE_ROUTE_HEADER = 'x-matched-path';
function nativeRouteHeaderValue(route) {
    return Buffer.from(route, 'utf8').toString('latin1');
}
function proxyNativeRequest(req, res, url, target, route) {
    const { headers, hasBody } = (0, _nativeheaders.prepareNativeRequestHeaders)(req, NATIVE_ROUTE_HEADER);
    // Header overrides can remove Content-Length. Transfer-Encoding is hop-by-hop,
    // so regenerate framing for the admitted body instead of relying on Node's
    // method-specific defaults (DELETE and OPTIONS do not default to chunking).
    if (headers['content-length'] === undefined && hasBody) {
        headers['transfer-encoding'] = 'chunked';
    }
    headers['x-next-internal-go-token'] = target.token;
    headers[NATIVE_ROUTE_HEADER] = nativeRouteHeaderValue(route);
    return new Promise((resolve, reject)=>{
        const upstream = (0, _http.request)({
            hostname: '127.0.0.1',
            port: target.port,
            agent: target.agent,
            method: req.method,
            path: url,
            headers
        });
        const cancel = ()=>{
            upstream.destroy();
            done();
        };
        const finish = ()=>done();
        let finished = false;
        const done = (error)=>{
            if (finished) return;
            finished = true;
            req.off('aborted', cancel);
            res.off('close', cancel);
            res.off('finish', finish);
            if (error) reject(error);
            else resolve();
        };
        req.once('aborted', cancel);
        res.once('close', cancel);
        upstream.once('error', done);
        upstream.once('response', (response)=>{
            res.statusCode = response.statusCode || 502;
            // Preserve repeated Set-Cookie and other response fields.
            const responseHeaders = (0, _nativeheaders.distinctHeaders)(response);
            for(const name in responseHeaders){
                if (!Object.hasOwn(responseHeaders, name)) continue;
                const value = responseHeaders[name];
                if (value === undefined) continue;
                if (name === 'connection' || name === 'transfer-encoding') continue;
                // Headers supplied by Next's routing/proxy phases remain on res.
                if (MERGED_RESPONSE_HEADERS.has(name)) {
                    res.appendHeader(name, value);
                } else {
                    res.setHeader(name, value.length === 1 ? value[0] : value);
                }
            }
            response.once('error', (error)=>{
                res.destroy(error);
                done(error);
            });
            res.once('finish', finish);
            response.pipe(res);
        });
        req.pipe(upstream);
    });
}

//# sourceMappingURL=native-route-proxy.js.map