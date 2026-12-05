"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
0 && (module.exports = {
    createTurbopackBootstrapStream: null,
    createTurbopackBootstrapStreamForPage: null,
    getTurbopackBootstrap: null
});
function _export(target, all) {
    for(var name in all)Object.defineProperty(target, name, {
        enumerable: true,
        get: all[name]
    });
}
_export(exports, {
    createTurbopackBootstrapStream: function() {
        return createTurbopackBootstrapStream;
    },
    createTurbopackBootstrapStreamForPage: function() {
        return createTurbopackBootstrapStreamForPage;
    },
    getTurbopackBootstrap: function() {
        return getTurbopackBootstrap;
    }
});
const _htmlescape = require("../../shared/lib/htmlescape");
const _getpagefiles = require("../get-page-files");
const _nodewebstreamshelper = require("../stream-utils/node-web-streams-helper");
function getTurbopackBootstrap(buildManifest, pages, externalBrowserRuntime) {
    if (!buildManifest.pagesChunkGroupBootstrapParams || !buildManifest.chunkLoadingGlobal) {
        return undefined;
    }
    if (externalBrowserRuntime) {
        const params = pages.map((page)=>buildManifest.pagesChunkGroupBootstrapParams[page]).filter(Boolean);
        return params.length > 0 ? {
            data: JSON.stringify(params)
        } : undefined;
    }
    const scriptContent = (0, _getpagefiles.getTurbopackChunkGroupBootstrap)(buildManifest.pagesChunkGroupBootstrapParams, buildManifest.chunkLoadingGlobal, pages);
    return scriptContent ? {
        scriptContent
    } : undefined;
}
function createTurbopackBootstrapStream(bootstrap, nonce) {
    if (bootstrap.data !== undefined) {
        return (0, _nodewebstreamshelper.streamFromString)(`<template data-next-turbopack="${(0, _htmlescape.htmlEscapeAttributeString)(bootstrap.data)}"></template>`);
    }
    const startScriptTag = nonce ? `<script nonce="${(0, _htmlescape.htmlEscapeAttributeString)(nonce)}">` : '<script>';
    return (0, _nodewebstreamshelper.streamFromString)(`${startScriptTag}${(0, _htmlescape.htmlEscapeJsonString)(bootstrap.scriptContent)}</script>`);
}
function createTurbopackBootstrapStreamForPage(buildManifest, page, nonce, externalBrowserRuntime) {
    const bootstrap = getTurbopackBootstrap(buildManifest, [
        page
    ], externalBrowserRuntime);
    return bootstrap ? createTurbopackBootstrapStream(bootstrap, nonce) : undefined;
}

//# sourceMappingURL=turbopack-bootstrap-script.js.map