/**
 * The badge is a single dark tray:
 *
 *   [N] [Issues] [Insights] [status or cache text] | [‹ or ×]
 *
 * - The N always opens the DevTools menu.
 * - Issues and Insights are separate colored buttons; each opens the error
 *   overlay on its own tab.
 * - Compiling/Rendering and cache states are plain text, not buttons.
 * - The trailing control belongs to the tray, never to a chip: ‹ collapses the
 *   diagnostics into the N, × dismisses the badge when the idle indicator is
 *   hidden. It is omitted while a temporary status is showing.
 * - Collapsed, the N turns red (issues) or amber (insights only); clicking it
 *   expands the badge again.
 */
export declare function NextLogo({ onTriggerClick, ...buttonProps }: {
    onTriggerClick: () => void;
} & React.ComponentProps<'button'>): import("react").JSX.Element;
