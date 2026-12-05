"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
0 && (module.exports = {
    captureOriginalEnv: null,
    restoreOriginalEnv: null
});
function _export(target, all) {
    for(var name in all)Object.defineProperty(target, name, {
        enumerable: true,
        get: all[name]
    });
}
_export(exports, {
    captureOriginalEnv: function() {
        return captureOriginalEnv;
    },
    restoreOriginalEnv: function() {
        return restoreOriginalEnv;
    }
});
const _env = require("@next/env");
let originalEnv;
// Settings read from next.config or .env after startup that still apply to
// the upgrade and the agent: telemetry opt-outs and debug mode, and package
// manager release-age cutoffs (see release-age.ts). Only settings that make
// the upgrade more restrictive are kept. Other package manager settings, such
// as the registry or release-age exclusions, would let a .env file change
// what the upgrade downloads and runs.
const TOOLING_POLICY_KEYS = new Set([
    'next_telemetry_disabled',
    'next_telemetry_debug',
    'npm_config_before',
    'npm_config_min_release_age',
    'npm_config_minimum_release_age',
    'pnpm_config_minimum_release_age',
    'yarn_npm_minimal_age_gate'
]);
function isToolingPolicy(key) {
    return TOOLING_POLICY_KEYS.has(key.toLowerCase());
}
function captureOriginalEnv() {
    originalEnv = {
        ...process.env
    };
}
function restoreOriginalEnv() {
    if (!originalEnv) {
        return;
    }
    const env = process.env;
    const restored = {
        ...originalEnv
    };
    for (const key of Object.keys(env)){
        if (env[key] !== undefined && isToolingPolicy(key)) {
            restored[key] = env[key];
        }
    }
    for (const key of Object.keys(env)){
        if (restored[key] === undefined) {
            delete env[key];
        }
    }
    Object.assign(env, restored);
    // Keep initialEnv in sync, so a later loadEnvConfig or resetEnv in this
    // process does not bring the Next.js defaults back.
    if (_env.initialEnv) {
        const changes = {
            ...restored
        };
        for (const key of Object.keys(_env.initialEnv)){
            if (!(key in restored)) {
                changes[key] = undefined;
            }
        }
        (0, _env.updateInitialEnv)(changes);
    }
}

//# sourceMappingURL=original-env.js.map