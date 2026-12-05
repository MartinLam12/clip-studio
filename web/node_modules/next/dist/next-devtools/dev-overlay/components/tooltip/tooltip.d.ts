import { Tooltip as BaseTooltip } from '@base-ui-components/react/tooltip';
import './tooltip.css';
type TooltipDirection = 'top' | 'bottom' | 'left' | 'right';
interface TooltipProps {
    children: React.ReactNode;
    title: string | null;
    open?: React.ComponentProps<typeof BaseTooltip.Root>['open'];
    onOpenChange?: React.ComponentProps<typeof BaseTooltip.Root>['onOpenChange'];
    anchor?: React.ComponentProps<typeof BaseTooltip.Positioner>['anchor'];
    asChild?: boolean;
    direction?: TooltipDirection;
    arrowSize?: number;
    offset?: number;
    className?: string;
    disabled?: boolean;
}
export declare const Tooltip: import("react").ForwardRefExoticComponent<TooltipProps & import("react").RefAttributes<HTMLElement>>;
export {};
