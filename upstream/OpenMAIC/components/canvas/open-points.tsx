'use client';

import { useMemo } from 'react';
import { TriangleAlert } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { useI18n } from '@/lib/hooks/use-i18n';
import { useStageStore } from '@/lib/store';

/** DeepSteam (ADR 0059): what the reading of the finished lesson could not settle on this page. */
export function OpenPoints() {
  const { t } = useI18n();
  const fidelity = useStageStore((state) => state.stage?.sourceFidelity);
  const sceneId = useStageStore((state) => state.currentSceneId);
  const notes = useMemo(() => fidelity?.version === 2 && ['open_points', 'unchecked'].includes(fidelity.status)
    ? fidelity.openPoints.filter((point) => point.sceneId === sceneId).map((point) => point.note) : [], [fidelity, sceneId]);
  if (!notes.length) return null;
  const label = t('playerControls.openPoints', { count: notes.length });
  return (
    <Popover key={sceneId}>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={label}
          className="ml-1 flex h-6 items-center gap-1 rounded-md bg-amber-500/10 px-2 text-[11px] font-medium text-amber-700 transition-colors hover:bg-amber-500/20 dark:text-amber-300"
        >
          <TriangleAlert className="h-3.5 w-3.5" />
          <span className="whitespace-nowrap">{label}</span>
        </button>
      </PopoverTrigger>
      <PopoverContent side="top" align="start" className="w-80 text-sm leading-relaxed">
        <p className="font-medium">{t('playerControls.openPointsHint')}</p>
        <ul className="mt-2 list-disc space-y-1 pl-4">
          {notes.map((note) => <li key={note}>{note}</li>)}
        </ul>
      </PopoverContent>
    </Popover>
  );
}
