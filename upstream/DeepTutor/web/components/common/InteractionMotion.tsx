"use client";

import { useEffect } from "react";
import { startInteractionMotion } from "@/shared/ui/interaction-motion";

/** Runs the app-wide `data-anim` motion (shared/ui/interaction-motion.ts). */
export default function InteractionMotion() {
  useEffect(() => startInteractionMotion(), []);
  return null;
}
