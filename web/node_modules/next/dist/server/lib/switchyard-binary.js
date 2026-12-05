"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
Object.defineProperty(exports, "findSwitchyardBinary", {
    enumerable: true,
    get: function() {
        return findSwitchyardBinary;
    }
});
const _path = /*#__PURE__*/ _interop_require_default(require("path"));
const _targetsjson = /*#__PURE__*/ _interop_require_default(require("../switchyard/targets.json"));
const _switchyardenv = require("./switchyard-env");
function _interop_require_default(obj) {
    return obj && obj.__esModule ? obj : {
        default: obj
    };
}
const HOW_TO_GET_ONE = `Set ${_switchyardenv.SWITCHYARD_BINARY_ENV} to a switchyard build (\`go build\` in packages/next/src/server/switchyard), or build next with NEXT_BUILD_SWITCHYARD=1, which needs the Go version in that directory's go.mod.`;
function findSwitchyardBinary(input) {
    if (input.platform === 'win32') {
        return {
            error: `Switchyard is not supported on Windows yet.`
        };
    }
    const override = input.env[_switchyardenv.SWITCHYARD_BINARY_ENV];
    if (override) {
        return input.exists(override) ? {
            source: 'override',
            path: override
        } : {
            error: `Switchyard: ${_switchyardenv.SWITCHYARD_BINARY_ENV} points at ${override}, which doesn't exist. ${HOW_TO_GET_ONE}`
        };
    }
    // Go names architectures differently from Node (`x64` is `amd64`).
    const goarch = new Map(Object.entries(_targetsjson.default.goArch)).get(input.arch);
    const isTarget = _targetsjson.default.targets.some((target)=>target.os === input.platform && target.arch === goarch);
    if (!goarch || !isTarget) {
        return {
            error: `No Switchyard binary is available for ${input.platform}/${input.arch}. ${HOW_TO_GET_ONE}`
        };
    }
    const bundled = _path.default.join(__dirname, '..', 'switchyard', _targetsjson.default.binaryName.replace('{os}', input.platform).replace('{arch}', goarch));
    return input.exists(bundled) ? {
        source: 'bundled',
        path: bundled
    } : {
        error: `This build of Next.js is missing the Switchyard binary for ${input.platform}/${input.arch} (expected ${bundled}). ${HOW_TO_GET_ONE}`
    };
}

//# sourceMappingURL=switchyard-binary.js.map