import React from "react";
import { Badge } from "@/components/Badge";
import { doomedFiles, extraCopies, movingFiles } from "@/lib/copies";
import { useStore } from "@/lib/StoreContext";

/** What is planned for a title's files, and whether it is held twice. */
export function PlanBadges({ media }) {
  const { db } = useStore();
  const moving = movingFiles(media);
  const targets = [...new Set(moving.map((f) => f.move_to))].map(
    (id) => db.hardDrives.find((h) => h.id === id)?.label || "?",
  );
  const doomed = doomedFiles(media).length;
  return (
    <>
      {extraCopies(media).length > 0 && (
        <Badge tone="violet">Extra copies</Badge>
      )}
      {moving.length > 0 && (
        <Badge tone="amber">Move to {targets.join(", ")}</Badge>
      )}
      {doomed > 0 && <Badge tone="rose">{doomed} to delete</Badge>}
    </>
  );
}
