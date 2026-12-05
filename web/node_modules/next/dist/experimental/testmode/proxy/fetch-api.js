"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
Object.defineProperty(exports, "handleFetch", {
    enumerable: true,
    get: function() {
        return handleFetch;
    }
});
const _types = require("./types");
function buildRequest(req) {
    const { request: proxyRequest } = req;
    const { url, headers, body, ...options } = proxyRequest;
    return new Request(url, {
        ...options,
        headers: new Headers(headers),
        body: body ? Buffer.from(body, 'base64') : null
    });
}
/**
 * Serializes a handler result, normalizing compression headers on fetched
 * responses. Constructed responses are forwarded as supplied, including
 * compressed bodies. Handlers that replace a fetched body must also update
 * its headers.
 */ async function buildResponse(response) {
    if (!response) {
        return _types.UNHANDLED;
    }
    if (response === 'abort') {
        return _types.ABORT;
    }
    if (response === 'continue') {
        return _types.CONTINUE;
    }
    const { status, body } = response;
    const headers = new Headers(response.headers);
    const contentEncoding = headers.get('content-encoding');
    // Fetch responses (including clones) have a URL; constructed mocks do not.
    // Normalize only encodings fetch decodes, preserving unknown encodings and
    // bodyless responses such as HEAD, whose headers describe the representation.
    if (response.url && body && contentEncoding && contentEncoding.toLowerCase().split(',').every((coding)=>[
            'gzip',
            'x-gzip',
            'deflate',
            'br'
        ].includes(coding.trim()))) {
        headers.delete('content-encoding');
        headers.delete('content-length');
    }
    return {
        api: 'fetch',
        response: {
            status,
            headers: Array.from(headers),
            body: body ? Buffer.from(await response.arrayBuffer()).toString('base64') : null
        }
    };
}
async function handleFetch(req, onFetch) {
    const { testData } = req;
    const request = buildRequest(req);
    const response = await onFetch(testData, request);
    return buildResponse(response);
}

//# sourceMappingURL=fetch-api.js.map