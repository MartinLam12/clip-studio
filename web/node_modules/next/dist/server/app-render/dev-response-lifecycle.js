"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
Object.defineProperty(exports, "createDevResponseLifecycle", {
    enumerable: true,
    get: function() {
        return createDevResponseLifecycle;
    }
});
const _helpers = require("../base-http/helpers");
const _waitforresponse = require("./wait-for-response");
const _nextrequest = require("../web/spec-extension/adapters/next-request");
function createDevResponseLifecycle(res) {
    if (!(0, _helpers.isNodeNextResponse)(res)) {
        return null;
    }
    return {
        getCloseSignal () {
            return (0, _nextrequest.signalFromNodeResponse)(res.originalResponse);
        },
        waitForFinish () {
            return (0, _waitforresponse.waitForResponseToFinish)(res.originalResponse);
        },
        isFinished () {
            return res.originalResponse.writableFinished;
        }
    };
}

//# sourceMappingURL=dev-response-lifecycle.js.map