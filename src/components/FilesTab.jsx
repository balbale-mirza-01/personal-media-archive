import React, { useState } from "react";
import { Check, Copy, FileVideo, Folder, Layers } from "lucide-react";
import { Badge, HardDriveBadge } from "@/components/Badge";
import { SubtitleToggles } from "@/components/Subtitles";
import { groupFiles } from "@/lib/fileGroups";
import { formatFileSize } from "@/lib/store";
import { useStore } from "@/lib/StoreContext";
import { LANGUAGES } from "@/lib/subtitles";
import { useReadOnly } from "@/lib/useReadOnly";
import { cn } from "@/lib/utils";

export function FilesTab({ media, db }) {
  const groups = groupFiles(media.files || []);
  return (
    <div className="rounded-xl border border-border bg-card overflow-hidden">
      <div className="px-5 py-4 border-b border-border flex items-center gap-2">
        <FileVideo className="h-4 w-4 text-teal-500" />
        <h3 className="font-semibold text-foreground">Physical Files</h3>
        <span className="ml-auto text-xs text-slate-500 dark:text-slate-400">
          {media.files?.length || 0} file(s)
        </span>
      </div>
      {groups.length ? (
        groups.map((group) => (
          <FolderGroup
            key={group.key}
            group={group}
            mediaId={media.id}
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

function FolderGroup({ group, mediaId, drive }) {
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
          <FileRow key={file.id} file={file} name={name} mediaId={mediaId} />
        ))}
      </ul>
    </section>
  );
}

function FileRow({ file, name, mediaId }) {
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
          <SubtitleToggles mediaId={mediaId} files={[file]} />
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
