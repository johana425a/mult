// DeepSteam 2026-12-22 (ADR 0021): record graded classroom quiz answers.
import { NextRequest, NextResponse } from 'next/server';
import { isValidClassroomId, readClassroom } from '@/lib/server/classroom-storage';
import {
  buildEvidence,
  EvidenceRejected,
  forwardEvidence,
  parseSubmission,
} from '@/lib/server/deepsteam-quiz-evidence';

export async function POST(req: NextRequest) {
  let submission;
  try {
    submission = parseSubmission(await req.json());
  } catch {
    return NextResponse.json({ recorded: false, reason: 'invalid_report' }, { status: 422 });
  }
  if (!isValidClassroomId(submission.classroomId)) {
    return NextResponse.json({ recorded: false, reason: 'invalid_classroom' }, { status: 422 });
  }
  const classroom = await readClassroom(submission.classroomId).catch(() => null);
  // A classroom that is not saved here (a preview or a deleted lesson) has
  // nowhere to record to. Say so, so the browser stops resending it.
  if (!classroom) return NextResponse.json({ recorded: false, reason: 'unknown_classroom' });
  let report;
  try {
    report = buildEvidence(classroom, submission);
  } catch (error) {
    if (error instanceof EvidenceRejected) {
      return NextResponse.json({ recorded: false, reason: error.message }, { status: 422 });
    }
    throw error;
  }
  if (!report.answers.length) return NextResponse.json({ recorded: false, reason: 'no_answers' });
  const outcome = await forwardEvidence(report);
  if (outcome === 'unavailable') {
    return NextResponse.json({ recorded: false, reason: 'retry_later' }, { status: 503 });
  }
  if (outcome === 'rejected') {
    return NextResponse.json({ recorded: false, reason: 'rejected' }, { status: 422 });
  }
  return NextResponse.json({ recorded: outcome === 'recorded', reason: outcome });
}
