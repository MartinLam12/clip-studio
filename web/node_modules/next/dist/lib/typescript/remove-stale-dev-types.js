"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
Object.defineProperty(exports, "removeStaleDevTypes", {
    enumerable: true,
    get: function() {
        return removeStaleDevTypes;
    }
});
const _fs = require("fs");
const _promises = require("fs/promises");
const _path = /*#__PURE__*/ _interop_require_default(require("path"));
const _log = /*#__PURE__*/ _interop_require_wildcard(require("../../build/output/log"));
function _interop_require_default(obj) {
    return obj && obj.__esModule ? obj : {
        default: obj
    };
}
function _getRequireWildcardCache(nodeInterop) {
    if (typeof WeakMap !== "function") return null;
    var cacheBabelInterop = new WeakMap();
    var cacheNodeInterop = new WeakMap();
    return (_getRequireWildcardCache = function(nodeInterop) {
        return nodeInterop ? cacheNodeInterop : cacheBabelInterop;
    })(nodeInterop);
}
function _interop_require_wildcard(obj, nodeInterop) {
    if (!nodeInterop && obj && obj.__esModule) {
        return obj;
    }
    if (obj === null || typeof obj !== "object" && typeof obj !== "function") {
        return {
            default: obj
        };
    }
    var cache = _getRequireWildcardCache(nodeInterop);
    if (cache && cache.has(obj)) {
        return cache.get(obj);
    }
    var newObj = {
        __proto__: null
    };
    var hasPropertyDescriptor = Object.defineProperty && Object.getOwnPropertyDescriptor;
    for(var key in obj){
        if (key !== "default" && Object.prototype.hasOwnProperty.call(obj, key)) {
            var desc = hasPropertyDescriptor ? Object.getOwnPropertyDescriptor(obj, key) : null;
            if (desc && (desc.get || desc.set)) {
                Object.defineProperty(newObj, key, desc);
            } else {
                newObj[key] = obj[key];
            }
        }
    }
    newObj.default = obj;
    if (cache) {
        cache.set(obj, newObj);
    }
    return newObj;
}
async function removeStaleDevTypes({ distDirRoot }) {
    const devDistDir = _path.default.join(distDirRoot, 'dev');
    const devTypesDir = _path.default.join(devDistDir, 'types');
    if (!(0, _fs.existsSync)(devTypesDir)) {
        return;
    }
    let lockfile;
    try {
        // Lazily required: the lockfile loads the SWC bindings module.
        const { Lockfile } = require('../../build/lockfile');
        // Uses the same lockfile as `next dev` (see `setup-dev-bundler.ts`).
        lockfile = Lockfile.tryAcquire(_path.default.join(devDistDir, 'lock'));
        if (lockfile === undefined) {
            // A running `next dev` server owns these types.
            return;
        }
        await (0, _promises.rm)(devTypesDir, {
            recursive: true,
            force: true
        });
    } catch (err) {
        // Stale dev types only affect type checking, so failing to remove them must
        // not fail the command.
        _log.warn(`Failed to remove stale development types in ${devTypesDir}: ${err instanceof Error ? err.message : String(err)}. This may lead to unexpected type checking errors.`);
    } finally{
        await (lockfile == null ? void 0 : lockfile.unlock());
    }
}

//# sourceMappingURL=remove-stale-dev-types.js.map