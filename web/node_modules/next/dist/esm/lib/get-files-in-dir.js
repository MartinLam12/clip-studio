import { join } from 'path';
import fs from 'fs/promises';
export async function getFilesInDir(path) {
    const dir = await fs.opendir(path);
    const results = new Set();
    for await (const file of dir){
        let resolvedFile = file;
        if (file.isSymbolicLink()) {
            try {
                resolvedFile = await fs.stat(join(path, file.name));
            } catch (err) {
                // A dangling symlink (its target does not exist) can't be a file we
                // are looking for, so skip it instead of failing.
                if (err.code === 'ENOENT') continue;
                throw err;
            }
        }
        if (resolvedFile.isFile()) {
            results.add(file.name);
        }
    }
    return results;
}

//# sourceMappingURL=get-files-in-dir.js.map