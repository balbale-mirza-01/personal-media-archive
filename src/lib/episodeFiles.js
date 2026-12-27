// Which files of a series hold which episode. A file's numbers say what it
// covers (two for a double episode), so this stays right right after a season
// is fetched.

// Matches the backend: a wider range in a file name is a misreading.
const MAX_SPAN = 10;

export function mapEpisodeFiles(media) {
  const byId = new Map();
  const byNumber = new Map(); // "season x episode" -> episode id
  (media.seasons || []).forEach((season) => {
    (season.episodes || []).forEach((e) => {
      const at = { season: season.season_number, number: e.episode_number };
      byId.set(e.id, at);
      byNumber.set(`${at.season}x${at.number}`, e.id);
    });
  });

  const byEpisode = new Map(); // episode id -> files
  const assigned = [];
  const unassigned = [];
  (media.files || []).forEach((file) => {
    const own = byId.get(file.episode_id);
    const season = own ? own.season : file.season_number;
    const first = file.episode_number ?? own?.number ?? null;
    const last = file.last_episode_number;
    const ids = new Set(own ? [file.episode_id] : []);
    // The numbers count unless a different episode was set for the file.
    if (first != null && (!own || own.number === first)) {
      const end =
        last != null && last > first && last < first + MAX_SPAN ? last : first;
      for (let n = first; n <= end; n++) {
        const id = byNumber.get(`${season}x${n}`);
        if (id) ids.add(id);
      }
    }
    ids.forEach((id) =>
      byEpisode.set(id, [...(byEpisode.get(id) || []), file]),
    );
    (ids.size ? assigned : unassigned).push(file);
  });
  return { byEpisode, assigned, unassigned };
}

export const isOnDisk = (files) => !!files?.some((f) => !f.missing_since);
