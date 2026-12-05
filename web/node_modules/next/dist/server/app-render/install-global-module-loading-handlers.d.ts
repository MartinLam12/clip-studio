import type { AppPageModule } from '../route-modules/app-page/module';
/**
 * Keep these closures in their own scope so the globals only retain the loader
 * and cacheComponents, rather than request-specific rendering data.
 */
export declare function installGlobalModuleLoadingHandlers(ComponentMod: AppPageModule, cacheComponents: boolean): void;
