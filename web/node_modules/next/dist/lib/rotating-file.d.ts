/**
 * Synchronous diagnostic output. Callers buffer complete records and choose when
 * to rotate, so a file boundary never silently changes their serialization state.
 * Flushed bytes survive process.exit(); this does not fsync against power loss.
 */
export declare class RotatingFile {
    readonly file: string;
    private readonly sizeLimit;
    private fd;
    size: number;
    constructor(file: string, sizeLimit: number);
    wouldExceed(bytes: number): boolean;
    /**
     * Open lazily: opening before dev-server cleanup would leave writes going to
     * an unlinked inode. The mode only applies when opening a new descriptor.
     */
    open(mode?: 'a' | 'w'): number;
    /** Discard the old contents when the size limit is reached. */
    rotate(): void;
    write(data: Buffer, mode?: 'a' | 'w'): void;
    close(): void;
}
