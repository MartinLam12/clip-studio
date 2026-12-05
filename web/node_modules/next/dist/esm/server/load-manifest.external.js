import { join } from 'path';
import { readFileSync } from 'fs';
import { compileFunction } from 'vm';
import { deepFreeze } from '../shared/lib/deep-freeze';
const sharedCache = new Map();
export function loadManifest(path, shouldCache = true, cache = sharedCache, skipParse = false, handleMissing) {
    if (shouldCache && cache.has(path)) {
        return cache.get(path);
    }
    let manifest;
    if (handleMissing) {
        try {
            manifest = readFileSync(/* turbopackIgnore: true */ path, 'utf8');
        } catch (err) {
            let result = undefined;
            cache.set(path, result);
            return result;
        }
    } else {
        manifest = readFileSync(/* turbopackIgnore: true */ path, 'utf8');
    }
    if (!skipParse) {
        manifest = JSON.parse(manifest);
        // Freeze the manifest so it cannot be modified if we're caching it.
        if (shouldCache) {
            manifest = deepFreeze(manifest);
        }
    }
    if (shouldCache) {
        cache.set(path, manifest);
    }
    return manifest;
}
export function evalManifest(path, shouldCache = true, cache = sharedCache, handleMissing) {
    if (shouldCache && cache.has(path)) {
        return cache.get(path);
    }
    let content;
    if (handleMissing) {
        try {
            content = readFileSync(/* turbopackIgnore: true */ path, 'utf8');
        } catch (err) {
            let result = undefined;
            cache.set(path, result);
            return result;
        }
    } else {
        content = readFileSync(/* turbopackIgnore: true */ path, 'utf8');
    }
    if (content.length === 0) {
        throw new Error('Manifest file is empty');
    }
    // Manifest scripts register themselves on `globalThis` (e.g.
    // `globalThis.__RSC_MANIFEST[page] = ...`). Run the script as the body of a
    // function whose `globalThis` and `process` parameters shadow the real ones,
    // so it writes to `manifestGlobal` instead of the process global.
    //
    // A new V8 context per manifest (`runInNewContext`) would be slower to create
    // and, since the manifest's objects belong to that context's realm, a cached
    // manifest would keep the whole context alive (~145 KB each).
    let manifestGlobal = {};
    compileFunction(content, [
        'globalThis',
        'process'
    ], {
        filename: path
    })(manifestGlobal, {
        env: {
            NEXT_DEPLOYMENT_ID: process.env.NEXT_DEPLOYMENT_ID
        }
    });
    // Freeze the manifest so it cannot be modified if we're caching it.
    if (shouldCache) {
        manifestGlobal = deepFreeze(manifestGlobal);
        cache.set(path, manifestGlobal);
    }
    return manifestGlobal;
}
export function evalManifestFromRelativePath({ projectDir, distDir, manifest, shouldCache, cache, handleMissing }) {
    const manifestPath = join(/* turbopackIgnore: true */ projectDir, distDir, manifest);
    return evalManifest(manifestPath, shouldCache, cache, handleMissing);
}
export function loadManifestFromRelativePath({ projectDir, distDir, manifest, shouldCache, cache, skipParse, handleMissing }) {
    const manifestPath = join(/* turbopackIgnore: true */ projectDir, distDir, manifest);
    return loadManifest(manifestPath, shouldCache, cache, skipParse, handleMissing);
}
export function clearManifestCache(path, cache = sharedCache) {
    return cache.delete(path);
}

//# sourceMappingURL=load-manifest.external.js.map