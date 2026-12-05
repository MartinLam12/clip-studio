import type { webpack } from 'next/dist/compiled/webpack/webpack';
export type InstrumentationInjectLoaderOptions = {
    modules: string[];
};
declare const NextInstrumentationInjectLoader: webpack.LoaderDefinitionFunction<InstrumentationInjectLoaderOptions>;
export default NextInstrumentationInjectLoader;
