import type { BinaryStreamOf } from './app-render';
import type { Readable } from 'node:stream';
/**
 * Render Flight stream.
 * This is only used for renderToHTML, the Flight response does not need additional wrappers.
 */
export declare function getFlightStream<T>(flightStream: Readable | BinaryStreamOf<T>, debugStream: Readable | ReadableStream<Uint8Array> | undefined, debugEndTime: number | undefined, nonce: string | undefined): Promise<T>;
/**
 * Creates a ReadableStream provides inline script tag chunks for writing hydration
 * data to the client outside the React render itself.
 *
 * @param flightStream The RSC render stream
 * @param nonce optionally a nonce used during this particular render
 * @param formState optionally the formState used with this particular render
 * @returns a ReadableStream without the complete property. This signifies a lazy ReadableStream
 */
export declare function createInlinedDataReadableStream(flightStream: ReadableStream<Uint8Array>, nonce: string | undefined, formState: unknown | null, externalBrowserRuntime?: boolean): ReadableStream<Uint8Array>;
/**
 * The attribute that carries one Flight payload when
 * `experimental.externalBrowserRuntime` is enabled. Kept in sync with the
 * collector in `packages/next/src/client/app-index.tsx`.
 */
export declare const FLIGHT_DATA_ATTRIBUTE = "data-next-flight";
export type FlightMarkup = {
    initial: (formState: unknown | null) => string;
    data: (chunk: string | Uint8Array) => string;
};
/**
 * Builds the HTML that carries the Flight payload to the browser.
 *
 * By default each payload is an inline `<script>` that pushes onto
 * `self.__next_f`, which requires a CSP to allow `unsafe-inline` (or a nonce).
 * With `experimental.externalBrowserRuntime` each payload is instead an inert
 * `<template>` carrying the same JSON in an attribute, collected by
 * `app-index.tsx` and pushed onto the same queue. The payload shape is identical
 * in both modes, so the client-side consumer is unchanged.
 */
export declare function createFlightMarkup(nonce: string | undefined, externalBrowserRuntime: boolean): FlightMarkup;
