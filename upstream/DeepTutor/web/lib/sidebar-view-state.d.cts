import type * as React from 'react';
export declare const ACCOUNT_SCOPE: 'account';
export type RetainedScope = 'account' | { workspaceId: string };
export function read<T>(key: string, scope?: RetainedScope): T | undefined;
export function has(key: string, scope?: RetainedScope): boolean;
export function clear(): void;
export function useRetained<T>(react: typeof React, key: string, initial: T, scope?: RetainedScope): [T, React.Dispatch<React.SetStateAction<T>>];
