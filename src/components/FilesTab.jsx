import React, { useState } from "react";
import { Check, Copy, FileVideo, Folder, Layers } from "lucide-react";
import { Badge, HardDriveBadge } from "@/components/Badge";
import { SubtitleToggles } from "@/components/Subtitles";
import { extraCopies, keepPlan } from "@/lib/copies";
import { groupFiles } from "@/lib/fileGroups";
import { formatFileSize } from "@/lib/store";
import { useStore } from "@/lib/StoreContext";
import { LANGUAGES } from "@/lib/subtitles";
import { useReadOnly } from "@/lib/useReadOnly";
import { cn } from "@/lib/utils";

export function FilesTab({ media, db }) {
  const groups = groupFiles(media.files || []);
  const copies = extraCopies(media);
  const twice = new Set(
    copies.flatMap((g) => g.versions.flatMap((v) => v.files.map((f) => f.id))),
  );
  return (
    <div className="rounded-xl border border-border bg-card overflow-hidden">
      <div className="px-5 py-4 border-b border-border flex items-center gap-2">
        <FileVideo className="h-4 w-4 text-teal-500" />
        <h3 className="font-semibold text-foreground">Physical Files</h3>
        <span className="ml-auto text-xs text-slate-500 dark:text-slate-400">
          {media.files?.length || 0} file(s)
        </span>
      </div>
      {copies.length > 0 && (
        <p className="border-b border-border bg-violet-50 dark:bg-violet-500/10 px-5 py-2.5 text-sm text-violet-800 dark:text-violet-300">
          Held more than once:{" "}
          {[
            ...new Set(
              copies.map((g) => (g.label === "film" ? "this film" : g.label)),
            ),
          ].join(", ")}
          . Press &quot;Keep this one&quot; on the copy you want; the others are
          marked &quot;To delete&quot;. You delete them yourself, then scan the
          drive.
        </p>
      )}
      {groups.length ? (
        groups.map((group) => (
          <FolderGroup
            key={group.key}
            group={group}
            media={media}
            twice={twice}
            drive={db.hardDrives.find((h) => h.id === group.driveId)}
          />
        ))
      ) : (
        <p className="px-5 py-8 text-sm text-slate-400 text-center">
          No physical files recorded.
        </p>
      )}
    </div>
  );
}

function FolderGroup({ group, media, twice, drive }) {
  const { readOnly } = useReadOnly();
  return (
    <section className="border-b border-border last:border-0">
      <div className="flex items-start gap-3 bg-slate-50 px-5 py-3 dark:bg-slate-800/40">
        <Folder className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
        <div className="min-w-0 flex-1">
          <p className="break-all font-mono text-sm text-foreground">
            {group.folder || "Location not recorded"}
          </p>
          <div className="mt-1 flex flex-wrap items-center gap-2">
            {drive && <HardDriveBadge label={drive.label} id={drive.id} />}
            <span className="text-xs text-slate-400 dark:text-slate-500">
              {readOnly
                ? "Drive connection unknown while offline"
                : drive?.is_connected
                  ? "Drive connected"
                  : "Drive offline"}
            </span>
          </div>
        </div>
        {group.folder && <CopyButton text={group.folder} />}
      </div>
      <ul className="divide-y divide-border">
        {group.files.map(({ file, name }) => (
          <FileRow
            key={file.id}
            file={file}
            name={name}
            media={media}
            twice={twice.has(file.id)}
          />
        ))}
      </ul>
    </section>
  );
}

function FileRow({ file, name, media, twice }) {
  const Icon = file.is_multi_part ? Layers : FileVideo;
  return (
    <li className="flex items-start gap-3 px-5 py-3">
      <Icon
        className={cn(
          "mt-0.5 h-4 w-4 shrink-0",
          file.is_multi_part ? "text-violet-500" : "text-blue-500",
        )}
      />
      <div className="min-w-0 flex-1">
        <p className="break-all font-mono text-sm text-foreground">{name}</p>
        <div className="mt-1 flex flex-wrap items-center gap-2">
          {file.version_tag && <Badge tone="slate">{file.version_tag}</Badge>}
          {file.is_multi_part && (
            <Badge tone="violet">Part {file.part_number}</Badge>
          )}
          {file.missing_since && <Badge tone="rose">Missing</Badge>}
          {file.missing_since && file.hard_drive_id && <Forget file={file} />}
          <PlanControls file={file} media={media} twice={twice} />
          <SubtitleToggles mediaId={media.id} files={[file]} />
          <span className="ml-auto whitespace-nowrap text-xs text-slate-500 dark:text-slate-400">
            {formatFileSize(file.file_size)}
          </span>
        </div>
        {file.subtitle_files?.length > 0 && (
          <ul className="mt-1 space-y-0.5 text-xs text-slate-500 dark:text-slate-400">
            {file.subtitle_files.map((s) => (
              <li key={s.name} className="break-all">
                <span className="font-mono">{s.name}</span>
                {" · "}
                {s.langs
                  .map((code) => LANGUAGES.find((l) => l.code === code)?.name)
                  .join(", ") || "other or unknown language"}
              </li>
            ))}
          </ul>
        )}
      </div>
    </li>
  );
}

const SMALL =
  "rounded-md border border-border px-2 py-0.5 text-xs font-medium text-slate-500";

// What is planned for one file, and the buttons to change it.
function PlanControls({ file, media, twice }) {
  const { db, markFiles } = useStore();
  const { readOnly } = useReadOnly();
  const [error, setError] = useState("");
  const target = db.hardDrives.find((h) => h.id === file.move_to)?.label;

  const mark = async (ids, changes) => {
    setError("");
    try {
      await markFiles(ids, changes);
      return true;
    } catch (err) {
      setError(err.message);
      return false;
    }
  };

  const keep = async () => {
    const plan = keepPlan(media, file.id);
    const names = (files) =>
      files.map((f) => `• ${f.file_path || f.file_name}`).join("\n");
    let text = `Keep:\n${names(plan.keep)}`;
    if (plan.remove.length)
      text += `\n\nMark "To delete":\n${names(plan.remove)}`;
    if (plan.left.length)
      text += `\n\nLeft alone, because they also hold something the kept copy does not:\n${names(plan.left)}`;
    if (!plan.remove.length) return alert(text);
    if (!confirm(`${text}\n\nNothing on the disk changes now.`)) return;
    const kept = plan.keep.filter((f) => f.to_delete).map((f) => f.id);
    if (kept.length && !(await mark(kept, { to_delete: false }))) return;
    await mark(
      plan.remove.map((f) => f.id),
      { to_delete: true },
    );
  };

  return (
    <>
      {file.to_delete && <Badge tone="rose">To delete</Badge>}
      {file.move_to && <Badge tone="amber">Move to {target}</Badge>}
      {!readOnly && (
        <>
          {twice && !file.to_delete && (
            <button
              type="button"
              onClick={keep}
              className={cn(SMALL, "hover:border-teal-400")}
            >
              Keep this one
            </button>
          )}
          {file.move_to && (
            <button
              type="button"
              onClick={() => mark([file.id], { move_to: null })}
              className={cn(SMALL, "hover:border-teal-400")}
            >
              Cancel move
            </button>
          )}
          {(file.to_delete || !file.missing_since) && (
            <button
              type="button"
              onClick={() => mark([file.id], { to_delete: !file.to_delete })}
              className={cn(SMALL, "hover:border-rose-400")}
            >
              {file.to_delete ? "Do not delete" : "Mark to delete"}
            </button>
          )}
        </>
      )}
      {error && <span className="text-xs text-rose-600">{error}</span>}
    </>
  );
}

function Forget({ file }) {
  const { forgetFiles } = useStore();
  const { readOnly } = useReadOnly();
  const [error, setError] = useState("");
  const forget = async () => {
    if (
      !window.confirm(
        "Forget this missing file? The record is deleted from the database. Nothing on the disk changes.",
      )
    )
      return;
    try {
      await forgetFiles(file.hard_drive_id, { files: [Number(file.id)] });
    } catch (err) {
      setError(err.message);
    }
  };
  if (readOnly) return null;
  return (
    <>
      <button
        type="button"
        onClick={forget}
        className="rounded-md border border-border px-2 py-0.5 text-xs font-medium text-slate-500 hover:border-rose-400 hover:text-rose-600"
      >
        Forget
      </button>
      {error && <span className="text-xs text-rose-600">{error}</span>}
    </>
  );
}

// The clipboard API needs "localhost" or HTTPS; the old way covers other
// addresses, such as opening the app by the laptop's network address.
async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext)
    return navigator.clipboard.writeText(text);
  const box = document.createElement("textarea");
  box.value = text;
  box.style.position = "fixed";
  box.style.opacity = "0";
  document.body.appendChild(box);
  box.select();
  const done = document.execCommand("copy");
  box.remove();
  if (!done) throw new Error("copy refused");
}

function CopyButton({ text }) {
  const [state, setState] = useState("");
  const copy = async () => {
    try {
      await copyText(text);
      setState("Copied");
    } catch {
      setState("Copy failed");
    }
    setTimeout(() => setState(""), 2000);
  };
  const Icon = state === "Copied" ? Check : Copy;
  return (
    <button
      type="button"
      onClick={copy}
      className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-border bg-card px-2.5 py-1 text-xs font-medium text-slate-600 hover:border-teal-400 dark:text-slate-300"
    >
      <Icon className="h-3.5 w-3.5" />
      <span aria-live="polite">{state || "Copy path"}</span>
    </button>
  );
}
