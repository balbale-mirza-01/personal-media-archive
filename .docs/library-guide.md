# Library user guide

The **Library** page connects the catalog to the files on your hard drives. Its
four tabs are used from left to right: **Drives**, **Scan**, **Queue**,
**Rename**.

## Before you start

- The backend must be running. Without it the Library page only lists drives.
- A drive needs a folder that contains `Movies` and `Series` (or one of them).
- Each title is one folder under `Movies` or `Series`. One video lying directly
  in either of them also counts as a title.
- Back up `backend\db.sqlite3` before a large change.

```
<your folder>\
  Movies\
    Heat (1995)\Heat.1995.1080p.mkv
    Dune.2021.720p.mkv
  Series\
    Severance\Season 1\Severance.S01E01.mkv
```

## 1. Drives

1. Press **Add drive**.
2. Choose the disk, then open the folder that holds `Movies` and `Series`.
3. Give it a label such as `HDD1` and press **Add drive**.

A drive is recognised by its disk serial number, so a new drive letter does not
matter. **Check connections** looks again after you plug a drive in or out.
**Change folder** points an existing drive at another folder. **Remove** (bin
icon) deletes the drive record only; nothing on the disk changes.

## 2. Scan

1. Choose a drive and press **Scan drive**. Scanning only reads the disk.
2. Tick the folders you want (or **Tick all shown**) and press **Add**.

| Filter | Shows |
|---|---|
| New | folders or files not in the database yet |
| Already added | folders with files already recorded |
| Missing | recorded files that are no longer on the drive |
| Problems | folders with a note to read |

Video types are `.mkv`, `.mp4` and `.avi`. Samples, trailers, extras folders,
archives and other video types are listed under **files skipped**.

Scan again after you add, move or delete files yourself.

On **Scan** and **Queue**, the title after "Linked to" opens in a new browser tab, so
your list stays as it is.

### Missing files

- **Renamed inside its folder:** the scan recognises it by its exact size and
  keeps its title, episode and subtitle ticks. If two files could be meant,
  nothing is paired.
- **Moved and renamed:** the new folder shows "In library, will be linked". Tick
  it and press **Add**.
- **Changed, such as an audio track removed:** keep the same name and folder and
  it stays the same file. For a series episode under a new name, the scan asks
  whether it is the one that went missing.
- The list shows files that went missing since the previous scan. Older ones are
  under the **Missing** filter.
- **Forget** (here or on the title's **Physical Files** tab) deletes the record
  of a missing file, or of all of them on a drive. Nothing on the disk changes.

### Extra copies and planned actions

The app never moves or deletes a file on a disk. You plan it here, do it
yourself, and a scan updates the records.

- **Find extra copies:** in Catalog, set **Copies** to *Has extra copies*. A
  film in parts counts as one copy. A series is listed when an episode is held
  more than once.
- **Keep one:** on the title's **Physical Files** tab press **Keep this one**.
  Read the list it shows before you confirm: parts are recognised from names
  such as `cd1`, `disc2` or `part 1`. **Mark to delete** works on one file.
- **Move:** **Move** on a title page, or in the **Select** bar, marks the files
  for another drive. Choose the drive they are on to cancel.
- **Do it:** **Planned actions** downloads a CSV of the marked files with full
  paths. Delete or move them yourself, keeping file names.
- **Scan:** a scan of the target drive finds a moved file by name and size and
  moves its record. A scan of the old drive removes the record of a file you
  deleted. It keeps the record if a file of the same name or size is still on
  that drive, or part of the drive cannot be read.
- If you copied instead of moving, delete the old copy, or a later scan of the
  old drive will show it as new.

## 3. Queue

Each added folder must be matched to an IMDb title.

1. **Match folders** searches IMDb for each waiting folder. No token is needed.
   You can press **Stop** and continue later; finished folders are saved.
2. Under **Needs review**, press **Use this** on the right title. If none is
   right, paste its IMDb id or address and press **Set id**.
3. Open **IMDb connection**, paste your own token and press Test.
4. **Fetch details** downloads title details for the number of titles in
   **Batch size**. A title already in the database is linked at once, without
   fetching.

| Button | What it does |
|---|---|
| Ignore / Restore | leaves a folder out of matching, or brings it back |
| Search again | clears the choice and returns the folder to Waiting |
| Refresh | fetches a linked title again; your rating, notes, tags and watch status stay |
| Unlink | separates the folder from its title; the title stays in the catalog |

If IMDb blocks a request, add a fresh token and fetch again. The rest stays in
the queue.

A folder name that contains an IMDb id (`tt0113277`) is matched exactly.

## 4. Rename and merge

This is the only part that changes the disk. **Stop seeding the folders in any
torrent client first.**

1. Choose a drive and press **Preview**. Only linked folders are listed.
2. Read each row: the new name, the files that move, and any warning. A
   **Blocked** row says why.
3. Tick the rows you want and press **Apply to**.

The standard name is `Title (Year) [MPA,rating,genres] ttid`. Series folders get
season folders `S01`, `S02` and so on. A row marked **Merge** joins several
folders of one title into one. **Also update rating and genres in standard
names** renames folders that are already standard when those values changed.

**History** lists every change. **Undo** on a batch puts its folders and files
back, with the drive connected. If a newer batch changed the same folder, undo
that one first.

## Seeing the result

- **Drive page** (click a drive's label): every folder on the drive, its title,
  and whether it was missing at the last scan. Search or filter the list.
- **Title page, Physical Files**: files grouped by folder, with **Copy path**.
- **Series page**: which episodes are on disk. Files without an episode can be
  assigned by hand.

## Catalog

### Availability

Worked out from the file records; you do not set it. It is separate from your
watch status.

| Badge | Meaning |
|---|---|
| Available | the film has a file |
| 12/12 episodes (green) | every counted episode has a file |
| 12/26 episodes (amber) | some episodes have a file |
| Not available | no file recorded |
| Files missing | files are recorded, but the last scan did not find them |

A file on a drive that is not plugged in still counts. Episodes that air later,
IMDb's "episode 0" and specials (season 0) are not counted; an episode with no
air date is. A film in parts needs every part. Until
all seasons are fetched, the total is IMDb's episode count, or `?` if unknown.

The **Availability** filter narrows the list. **Procurement list** downloads a
CSV of the shown titles that are not complete. It can name missing episodes only
for seasons whose episode list was fetched.

### Filters

**Year or range** takes `2025` or `2020-2026`; a series uses its first year.
**IMDb rating ≥** and **IMDb votes ≥** (`100000` or `100k`) leave out titles
without a value.

### Fetch details

**Fetch details** (title page, or **Select** then **Fetch details**) gets a
title's IMDb details. It needs a token. IMDb's title, year and synopsis replace
yours; your rating, notes, tags and watch status stay. A title without an IMDb
id asks which title it is; several at once skips those.

### Watchlists

On the **Watchlist** page, **New list** makes a list; open a list to rename or
delete it. A title can be on several. Deleting a list keeps its titles in the
catalog. Watched titles are hidden unless **Show watched** is ticked. In an
import file, the **Watchlists** column takes names separated by `;`.

**Add from text** (or the box in **New list**) takes one title or IMDb id per
line. The catalog is searched first, then IMDb, with no token. Check each row,
then add. A line not in the catalog becomes a new title without details; use
**Fetch details** later. In Catalog, **Select** then **Add to watchlist** adds
several titles.

### People

**Persons & Crew** can be sorted by name or by number of titles.

## Subtitles

The scan finds Persian (FA) and English (EN) subtitle files kept beside a
video. Subtitle tracks built into a video are not read. Click **FA** or **EN**
on a file or episode to correct it; **auto** returns to what the scan found. In
Catalog, the **Subtitle** filter can also show titles with neither.

## Offline

When the backend is stopped, the app shows the copy saved in the browser, which
is read-only. Drive pages still list their folders as of the last copy. Whether
a drive is connected is unknown, and scanning, matching, renaming and merging
are disabled.

## Known limits

- One folder is one title. A folder holding several films needs them split by
  hand.
- Poster images come from IMDb, so they need internet.

## Catalog Import

**Catalog > Import** reads Excel, CSV or pasted rows. It saves every column you
map, including genres and tags. It does not add files; use **Scan** for that.

- **Update existing** overwrites stored values with the cells that are filled in.
  An empty cell never erases anything.
- A cell that cannot be used (such as a rating of `8,5`) is skipped and listed
  after the import. The rest of the row is saved.
- A row without an IMDb id gets a stand-in such as `local-12`, shown as "No IMDb
  id". Add the real id with **Edit**, or import the row again with it, using
  **Update existing**. Renaming and fetching need the real id.
- **Settings > Export CSV** writes a file that Import reads back. Its three file
  columns are for reading only.
