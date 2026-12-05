import type { NextConfigComplete } from '../server/config-shared';
import type { ExportPathEntry } from './types';
export declare function hasCustomExportOutput(config: NextConfigComplete): boolean;
export declare function getBuildDistDir(config: NextConfigComplete): string;
export declare function getExportPathPageKey({ page, path, }: Pick<ExportPathEntry, 'page' | 'path'>): string;
