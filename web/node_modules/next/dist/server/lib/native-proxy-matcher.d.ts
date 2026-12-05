import type { getMiddlewareRouteMatcher, MiddlewareRouteMatch } from '../../shared/lib/router/utils/middleware-route-matcher';
import { DecodeError } from '../../shared/lib/utils';
export declare class InvalidGoProxyRequestError extends DecodeError {
    constructor();
}
export declare function getGoProxyMatcher(matchers: Parameters<typeof getMiddlewareRouteMatcher>[0]): MiddlewareRouteMatch;
