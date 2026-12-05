import type { AgentUpgradeHandoffMethod } from '../../telemetry/events/agent-upgrade';
type UpgradeHarness = {
    name: 'codex' | 'claude';
    path: string;
};
type UpgradePrompt = string | ((useWorktree: boolean | null) => string);
export declare function getHarnessDisplayName(name: UpgradeHarness['name']): string;
export declare function handoffUpgrade(prompt: UpgradePrompt, directory: string, onHandoff: ((method: AgentUpgradeHandoffMethod, selectedAgentProduct: string | null) => void) | null): Promise<'handed_off' | 'cancelled' | 'failed'>;
export {};
