import type { DevToolsIndicatorPosition } from '../../shared';
import './indicator-visibility-notice.css';
/**
 * Brief confirmation shown where the badge was after it is hidden. It matches
 * the badge's dark style, says how to get the indicator back, and offers a
 * one-click Undo. It disappears after 5 seconds (paused while hovered or
 * focused).
 */
export declare function IndicatorVisibilityNotice({ shortcut, position, onUndo, onDismiss, }: {
    shortcut: string | null;
    position: DevToolsIndicatorPosition;
    onUndo: () => void;
    onDismiss: () => void;
}): import("react").JSX.Element;
