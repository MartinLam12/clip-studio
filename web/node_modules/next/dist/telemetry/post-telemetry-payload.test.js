"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
const _http = require("http");
const _posttelemetrypayload = require("./post-telemetry-payload");
const _storage = require("./storage");
// Keep identifiers and metadata local while exercising the real delivery path.
jest.mock('next/dist/compiled/conf', ()=>jest.fn().mockImplementation(()=>({
            get: jest.fn((_key, fallback)=>fallback),
            set: jest.fn()
        })));
jest.mock('./project-id', ()=>({
        getRawProjectId: async ()=>'test-project'
    }));
jest.mock('./anonymous-meta', ()=>({
        getAnonymousMeta: async ()=>({})
    }));
describe('postNextTelemetryPayload', ()=>{
    let originalFetch;
    beforeEach(()=>{
        originalFetch = global.fetch;
    });
    afterEach(()=>{
        global.fetch = originalFetch;
    });
    it('sends telemetry payload successfully', async ()=>{
        const mockFetch = jest.fn().mockResolvedValue({
            ok: true
        });
        global.fetch = mockFetch;
        const payload = {
            meta: {
                version: '1.0'
            },
            context: {
                anonymousId: 'test-id',
                projectId: 'test-project',
                sessionId: 'test-session'
            },
            events: [
                {
                    eventName: 'test-event',
                    fields: {
                        foo: 'bar'
                    }
                }
            ]
        };
        await (0, _posttelemetrypayload.postNextTelemetryPayload)(payload);
        expect(mockFetch).toHaveBeenCalledWith('https://telemetry.nextjs.org/api/v1/record', {
            method: 'POST',
            body: JSON.stringify(payload),
            headers: {
                'content-type': 'application/json'
            },
            signal: expect.any(AbortSignal)
        });
    });
    it('bypasses only the Next.js patched fetch wrapper', async ()=>{
        const originFetch = jest.fn(async (_input)=>new Response(null, {
                status: 204
            }));
        const patchedFetch = jest.fn((input, init)=>originFetch(input, init));
        Object.assign(patchedFetch, {
            __nextPatched: true,
            _nextOriginalFetch: originFetch
        });
        global.fetch = patchedFetch;
        const payload = {
            meta: {},
            context: {
                anonymousId: 'test-id',
                projectId: 'test-project',
                sessionId: 'test-session'
            },
            events: []
        };
        await (0, _posttelemetrypayload.postNextTelemetryPayload)(payload);
        expect(patchedFetch).not.toHaveBeenCalled();
        expect(originFetch).toHaveBeenCalledTimes(1);
        await global.fetch('https://telemetry.nextjs.org/api/v1/record');
        expect(patchedFetch).toHaveBeenCalledTimes(1);
        expect(originFetch).toHaveBeenCalledTimes(2);
    });
    it('does not trust an unbranded _nextOriginalFetch property', async ()=>{
        const unrelatedOriginalFetch = jest.fn(async ()=>new Response(null, {
                status: 204
            }));
        const customFetch = jest.fn(async (_input)=>new Response(null, {
                status: 204
            }));
        Object.assign(customFetch, {
            _nextOriginalFetch: unrelatedOriginalFetch
        });
        global.fetch = customFetch;
        await (0, _posttelemetrypayload.postNextTelemetryPayload)({
            meta: {},
            context: {
                anonymousId: 'test-id',
                projectId: 'test-project',
                sessionId: 'test-session'
            },
            events: []
        });
        expect(customFetch).toHaveBeenCalledTimes(1);
        expect(unrelatedOriginalFetch).not.toHaveBeenCalled();
    });
    it('does not trust a non-callable _nextOriginalFetch property', async ()=>{
        const customFetch = jest.fn(async (_input)=>new Response(null, {
                status: 204
            }));
        Object.assign(customFetch, {
            __nextPatched: true,
            _nextOriginalFetch: 'not a function'
        });
        global.fetch = customFetch;
        await (0, _posttelemetrypayload.postNextTelemetryPayload)({
            meta: {},
            context: {
                anonymousId: 'test-id',
                projectId: 'test-project',
                sessionId: 'test-session'
            },
            events: []
        });
        expect(customFetch).toHaveBeenCalledTimes(1);
    });
    it('retries on failure', async ()=>{
        const mockFetch = jest.fn().mockRejectedValueOnce(new Error('Network error')).mockResolvedValueOnce({
            ok: true
        });
        global.fetch = mockFetch;
        const payload = {
            meta: {},
            context: {
                anonymousId: 'test-id',
                projectId: 'test-project',
                sessionId: 'test-session'
            },
            events: []
        };
        await (0, _posttelemetrypayload.postNextTelemetryPayload)(payload);
        expect(mockFetch).toHaveBeenCalledTimes(2);
    });
    it('swallows errors after retries exhausted', async ()=>{
        const mockFetch = jest.fn().mockRejectedValue(new Error('Network error'));
        global.fetch = mockFetch;
        const payload = {
            meta: {},
            context: {
                anonymousId: 'test-id',
                projectId: 'test-project',
                sessionId: 'test-session'
            },
            events: []
        };
        // Should not throw
        await (0, _posttelemetrypayload.postNextTelemetryPayload)(payload);
        expect(mockFetch).toHaveBeenCalledTimes(2) // Initial try + 1 retry
        ;
    });
});
describe('Telemetry delivery', ()=>{
    const originalEnv = process.env;
    let originalFetch;
    beforeEach(()=>{
        originalFetch = global.fetch;
        process.env = {
            ...originalEnv
        };
        delete process.env.NEXT_TELEMETRY_DISABLED;
        delete process.env.NEXT_TELEMETRY_DEBUG;
    });
    afterEach(()=>{
        global.fetch = originalFetch;
        process.env = originalEnv;
    });
    it('delivers recorded telemetry over HTTP', async ()=>{
        const requests = [];
        const server = (0, _http.createServer)((request, response)=>{
            let body = '';
            request.on('data', (chunk)=>{
                body += chunk;
            });
            request.on('end', ()=>{
                requests.push({
                    method: request.method,
                    contentType: request.headers['content-type'],
                    body
                });
                response.writeHead(204);
                response.end();
            });
        });
        await new Promise((resolve, reject)=>{
            server.once('error', reject);
            server.listen(0, '127.0.0.1', resolve);
        });
        try {
            // Redirect only the destination; native fetch still validates and sends.
            const address = server.address();
            const mockFetch = jest.fn((_input, init)=>originalFetch('http://127.0.0.1:' + address.port, init));
            global.fetch = mockFetch;
            const telemetry = new _storage.Telemetry({
                distDir: '.next',
                skipNotify: true
            });
            const event = {
                eventName: 'test-event',
                payload: {
                    foo: 'bar'
                }
            };
            telemetry.record(event);
            await telemetry.flush();
            expect(requests).toHaveLength(1);
            expect(requests[0]).toMatchObject({
                method: 'POST',
                contentType: 'application/json'
            });
            expect(JSON.parse(requests[0].body).events).toEqual([
                {
                    eventName: event.eventName,
                    fields: event.payload
                }
            ]);
            expect(mockFetch).toHaveBeenCalledTimes(1);
            expect(mockFetch).toHaveBeenCalledWith('https://telemetry.nextjs.org/api/v1/record', expect.objectContaining({
                signal: expect.any(AbortSignal)
            }));
        } finally{
            server.closeAllConnections();
            await new Promise((resolve, reject)=>{
                server.close((error)=>{
                    if (error) {
                        reject(error);
                        return;
                    }
                    resolve();
                });
            });
        }
    });
});

//# sourceMappingURL=post-telemetry-payload.test.js.map