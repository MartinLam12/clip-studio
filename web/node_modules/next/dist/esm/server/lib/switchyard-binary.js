import path from 'path';
import targets from '../switchyard/targets.json';
import { SWITCHYARD_BINARY_ENV } from './switchyard-env';
const HOW_TO_GET_ONE = `Set ${SWITCHYARD_BINARY_ENV} to a switchyard build (\`go build\` in packages/next/src/server/switchyard), or build next with NEXT_BUILD_SWITCHYARD=1, which needs the Go version in that directory's go.mod.`;
export function findSwitchyardBinary(input) {
    if (input.platform === 'win32') {
        return {
            error: `Switchyard is not supported on Windows yet.`
        };
    }
    const override = input.env[SWITCHYARD_BINARY_ENV];
    if (override) {
        return input.exists(override) ? {
            source: 'override',
            path: override
        } : {
            error: `Switchyard: ${SWITCHYARD_BINARY_ENV} points at ${override}, which doesn't exist. ${HOW_TO_GET_ONE}`
        };
    }
    // Go names architectures differently from Node (`x64` is `amd64`).
    const goarch = new Map(Object.entries(targets.goArch)).get(input.arch);
    const isTarget = targets.targets.some((target)=>target.os === input.platform && target.arch === goarch);
    if (!goarch || !isTarget) {
        return {
            error: `No Switchyard binary is available for ${input.platform}/${input.arch}. ${HOW_TO_GET_ONE}`
        };
    }
    const bundled = path.join(__dirname, '..', 'switchyard', targets.binaryName.replace('{os}', input.platform).replace('{arch}', goarch));
    return input.exists(bundled) ? {
        source: 'bundled',
        path: bundled
    } : {
        error: `This build of Next.js is missing the Switchyard binary for ${input.platform}/${input.arch} (expected ${bundled}). ${HOW_TO_GET_ONE}`
    };
}

//# sourceMappingURL=switchyard-binary.js.map