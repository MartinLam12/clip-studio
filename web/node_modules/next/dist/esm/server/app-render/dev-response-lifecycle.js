import { isNodeNextResponse } from '../base-http/helpers';
import { waitForResponseToFinish } from './wait-for-response';
import { signalFromNodeResponse } from '../web/spec-extension/adapters/next-request';
/** Bind capabilities without observing the response or registering listeners yet. */ export function createDevResponseLifecycle(res) {
    if (!isNodeNextResponse(res)) {
        return null;
    }
    return {
        getCloseSignal () {
            return signalFromNodeResponse(res.originalResponse);
        },
        waitForFinish () {
            return waitForResponseToFinish(res.originalResponse);
        },
        isFinished () {
            return res.originalResponse.writableFinished;
        }
    };
}

//# sourceMappingURL=dev-response-lifecycle.js.map