import type { OriginalStackFrame } from '../../../../shared/stack-frame';
interface CallStackProps {
    frames: readonly OriginalStackFrame[];
}
export declare function ErrorOverlayCallStack({ frames }: CallStackProps): import("react").JSX.Element;
export {};
