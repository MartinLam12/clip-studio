/**
 * Environment variables of the experimental Switchyard
 * (src/server/lib/switchyard.ts). The CI workflows and taskfile.js, which
 * can't import this, spell them out.
 */ /** `1` makes `next start` run behind switchyard. */ "use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
0 && (module.exports = {
    BUILD_SWITCHYARD_ENV: null,
    SWITCHYARD_BINARY_ENV: null,
    SWITCHYARD_ENV: null,
    SWITCHYARD_TOKEN_ENV: null
});
function _export(target, all) {
    for(var name in all)Object.defineProperty(target, name, {
        enumerable: true,
        get: all[name]
    });
}
_export(exports, {
    BUILD_SWITCHYARD_ENV: function() {
        return BUILD_SWITCHYARD_ENV;
    },
    SWITCHYARD_BINARY_ENV: function() {
        return SWITCHYARD_BINARY_ENV;
    },
    SWITCHYARD_ENV: function() {
        return SWITCHYARD_ENV;
    },
    SWITCHYARD_TOKEN_ENV: function() {
        return SWITCHYARD_TOKEN_ENV;
    }
});
const SWITCHYARD_ENV = '__NEXT_EXPERIMENTAL_SWITCHYARD';
const SWITCHYARD_BINARY_ENV = '__NEXT_EXPERIMENTAL_SWITCHYARD_BINARY';
const BUILD_SWITCHYARD_ENV = 'NEXT_BUILD_SWITCHYARD';
const SWITCHYARD_TOKEN_ENV = '__NEXT_PRIVATE_SWITCHYARD_TOKEN';

//# sourceMappingURL=switchyard-env.js.map