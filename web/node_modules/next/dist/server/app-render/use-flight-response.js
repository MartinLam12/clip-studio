"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
0 && (module.exports = {
    FLIGHT_DATA_ATTRIBUTE: null,
    createFlightMarkup: null,
    createInlinedDataReadableStream: null,
    getFlightStream: null
});
function _export(target, all) {
    for(var name in all)Object.defineProperty(target, name, {
        enumerable: true,
        get: all[name]
    });
}
_export(exports, {
    FLIGHT_DATA_ATTRIBUTE: function() {
        return FLIGHT_DATA_ATTRIBUTE;
    },
    createFlightMarkup: function() {
        return createFlightMarkup;
    },
    createInlinedDataReadableStream: function() {
        return createInlinedDataReadableStream;
    },
    getFlightStream: function() {
        return getFlightStream;
    }
});
const _htmlescape = require("../../shared/lib/htmlescape");
const _workunitasyncstorageexternal = require("./work-unit-async-storage.external");
const _invarianterror = require("../../shared/lib/invariant-error");
const _manifestssingleton = require("./manifests-singleton");
const isEdgeRuntime = process.env.NEXT_RUNTIME === 'edge';
const INLINE_FLIGHT_PAYLOAD_BOOTSTRAP = 0;
const INLINE_FLIGHT_PAYLOAD_DATA = 1;
const INLINE_FLIGHT_PAYLOAD_FORM_STATE = 2;
const INLINE_FLIGHT_PAYLOAD_BINARY = 3;
const flightResponses = new WeakMap();
const encoder = new TextEncoder();
const findSourceMapURL = process.env.NODE_ENV !== 'production' ? require('../lib/source-maps').findSourceMapURLDEV : undefined;
function getFlightStream(flightStream, debugStream, debugEndTime, nonce) {
    const response = flightResponses.get(flightStream);
    if (response) {
        return response;
    }
    const { moduleLoading, edgeSSRModuleMapping, ssrModuleMapping } = (0, _manifestssingleton.getClientReferenceManifest)();
    let newResponse;
    if (flightStream instanceof ReadableStream) {
        // The types of flightStream and debugStream should match.
        if (debugStream && !(debugStream instanceof ReadableStream)) {
            throw new _invarianterror.InvariantError('Expected debug stream to be a ReadableStream');
        }
        // react-server-dom-webpack/client.edge must not be hoisted for require cache clearing to work correctly
        const { createFromReadableStream } = // eslint-disable-next-line import/no-extraneous-dependencies
        require('react-server-dom-webpack/client');
        newResponse = createFromReadableStream(flightStream, {
            findSourceMapURL,
            serverConsumerManifest: {
                moduleLoading,
                moduleMap: isEdgeRuntime ? edgeSSRModuleMapping : ssrModuleMapping,
                serverModuleMap: null
            },
            nonce,
            debugChannel: debugStream ? {
                readable: debugStream
            } : undefined,
            endTime: debugEndTime
        });
    } else {
        if (process.env.NEXT_RUNTIME === 'edge') {
            throw new _invarianterror.InvariantError('getFlightStream should always receive a ReadableStream when using the edge runtime');
        } else {
            const { Readable } = require('node:stream');
            // Convert debug stream to Readable if it's a ReadableStream.
            // When __NEXT_USE_NODE_STREAMS is enabled, the debug channel produces
            // Node Readables natively. Otherwise, it produces web ReadableStreams.
            let nodeDebugStream;
            if (debugStream) {
                if (debugStream instanceof Readable) {
                    nodeDebugStream = debugStream;
                } else {
                    nodeDebugStream = Readable.fromWeb(debugStream);
                }
            }
            // react-server-dom-webpack/client.edge must not be hoisted for require cache clearing to work correctly
            const { createFromNodeStream } = // eslint-disable-next-line import/no-extraneous-dependencies
            require('react-server-dom-webpack/client');
            newResponse = createFromNodeStream(flightStream, {
                moduleLoading,
                moduleMap: isEdgeRuntime ? edgeSSRModuleMapping : ssrModuleMapping,
                serverModuleMap: null
            }, {
                findSourceMapURL,
                nonce,
                debugChannel: nodeDebugStream,
                endTime: debugEndTime
            });
        }
    }
    // Edge pages are never prerendered so they necessarily cannot have a workUnitStore type
    // that requires the nextTick behavior. This is why it is safe to access a node only API here
    if (process.env.NEXT_RUNTIME !== 'edge') {
        const workUnitStore = _workunitasyncstorageexternal.workUnitAsyncStorage.getStore();
        if (!workUnitStore) {
            throw new _invarianterror.InvariantError('Expected workUnitAsyncStorage to have a store.');
        }
        switch(workUnitStore.type){
            case 'prerender-client':
            case 'validation-client':
                const responseOnNextTick = new Promise((resolve)=>{
                    process.nextTick(()=>{
                        resolve(newResponse);
                    });
                });
                flightResponses.set(flightStream, responseOnNextTick);
                return responseOnNextTick;
            case 'prerender':
            case 'prerender-runtime':
            case 'prerender-legacy':
            case 'request':
            case 'cache':
            case 'private-cache':
            case 'unstable-cache':
            case 'build-time-generator':
                break;
            default:
                workUnitStore;
        }
    }
    flightResponses.set(flightStream, newResponse);
    return newResponse;
}
function createInlinedDataReadableStream(flightStream, nonce, formState, externalBrowserRuntime = false) {
    const markup = createFlightMarkup(nonce, externalBrowserRuntime);
    const flightReader = flightStream.getReader();
    const decoder = new TextDecoder('utf-8', {
        fatal: true
    });
    const readable = new ReadableStream({
        type: 'bytes',
        start (controller) {
            try {
                writeInitialInstructions(controller, markup, formState);
            } catch (error) {
                // during encoding or enqueueing forward the error downstream
                controller.error(error);
            }
        },
        async pull (controller) {
            try {
                const { done, value } = await flightReader.read();
                if (value) {
                    try {
                        const decodedString = decoder.decode(value, {
                            stream: !done
                        });
                        // The chunk cannot be decoded as valid UTF-8 string as it might
                        // have arbitrary binary data.
                        writeFlightDataInstruction(controller, markup, decodedString);
                    } catch  {
                        // The chunk cannot be decoded as valid UTF-8 string.
                        writeFlightDataInstruction(controller, markup, value);
                    }
                }
                if (done) {
                    controller.close();
                }
            } catch (error) {
                // There was a problem in the upstream reader or during decoding or enqueuing
                // forward the error downstream
                controller.error(error);
            }
        }
    });
    return readable;
}
function writeInitialInstructions(controller, markup, formState) {
    controller.enqueue(encoder.encode(markup.initial(formState)));
}
function writeFlightDataInstruction(controller, markup, chunk) {
    controller.enqueue(encoder.encode(markup.data(chunk)));
}
const FLIGHT_DATA_ATTRIBUTE = 'data-next-flight';
function encodeBinaryChunk(chunk) {
    // The chunk cannot be embedded as a UTF-8 string, so inline it as base64.
    // Credits to Devon Govett (devongovett) for the technique.
    // https://github.com/devongovett/rsc-html-stream
    return typeof Buffer !== 'undefined' ? Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength).toString('base64') : btoa(String.fromCodePoint(...chunk));
}
function createFlightMarkup(nonce, externalBrowserRuntime) {
    const startScriptTag = nonce ? `<script nonce="${(0, _htmlescape.htmlEscapeAttributeString)(nonce)}">` : '<script>';
    if (externalBrowserRuntime) {
        const template = (payload)=>`<template ${FLIGHT_DATA_ATTRIBUTE}="${(0, _htmlescape.htmlEscapeAttributeString)(JSON.stringify(payload))}"></template>`;
        return {
            initial (formState) {
                let html = template([
                    INLINE_FLIGHT_PAYLOAD_BOOTSTRAP
                ]);
                if (formState != null) {
                    html += template([
                        INLINE_FLIGHT_PAYLOAD_FORM_STATE,
                        formState
                    ]);
                }
                return html;
            },
            data (chunk) {
                return typeof chunk === 'string' ? template([
                    INLINE_FLIGHT_PAYLOAD_DATA,
                    chunk
                ]) : template([
                    INLINE_FLIGHT_PAYLOAD_BINARY,
                    encodeBinaryChunk(chunk)
                ]);
            }
        };
    }
    return {
        initial (formState) {
            let scriptContents = `(self.__next_f=self.__next_f||[]).push(${(0, _htmlescape.htmlEscapeJsonString)(JSON.stringify([
                INLINE_FLIGHT_PAYLOAD_BOOTSTRAP
            ]))})`;
            if (formState != null) {
                scriptContents += `;self.__next_f.push(${(0, _htmlescape.htmlEscapeJsonString)(JSON.stringify([
                    INLINE_FLIGHT_PAYLOAD_FORM_STATE,
                    formState
                ]))})`;
            }
            return `${startScriptTag}${scriptContents}</script>`;
        },
        data (chunk) {
            const htmlInlinedData = (0, _htmlescape.htmlEscapeJsonString)(JSON.stringify(typeof chunk === 'string' ? [
                INLINE_FLIGHT_PAYLOAD_DATA,
                chunk
            ] : [
                INLINE_FLIGHT_PAYLOAD_BINARY,
                encodeBinaryChunk(chunk)
            ]));
            return `${startScriptTag}self.__next_f.push(${htmlInlinedData})</script>`;
        }
    };
}

//# sourceMappingURL=use-flight-response.js.map