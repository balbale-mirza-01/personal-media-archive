// A title's files by the folder that holds them, so a long path is shown once.

const byName = (a, b) =>
  a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });

// Windows paths use "\", others "/". A name typed by hand may have neither.
function splitPath(path) {
  const cut = Math.max(path.lastIndexOf("\\"), path.lastIndexOf("/"));
  return { folder: path.slice(0, Math.max(cut, 0)), name: path.slice(cut + 1) };
}

/** [{ key, folder, driveId, files: [{ file, name }] }], in path order. */
export function groupFiles(files) {
  const groups = new Map();
  for (const file of files) {
    const { folder, name } = splitPath(file.file_path || "");
    const key = `${file.hard_drive_id} ${folder}`;
    if (!groups.has(key))
      groups.set(key, {
        key,
        folder,
        driveId: file.hard_drive_id,
        files: [],
      });
    groups.get(key).files.push({ file, name: name || file.file_name });
  }
  const sorted = [...groups.values()].sort(
    (a, b) =>
      byName(a.folder, b.folder) || byName(`${a.driveId}`, `${b.driveId}`),
  );
  sorted.forEach((g) => g.files.sort((a, b) => byName(a.name, b.name)));
  return sorted;
}
