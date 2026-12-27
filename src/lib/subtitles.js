// Persian and English subtitles of a title. The server says per file what it
// has: the user's tick, or else what the drive scan found beside the video.

import { mapEpisodeFiles } from "@/lib/episodeFiles";

export const LANGUAGES = [
  { code: "fa", short: "FA", name: "Persian" },
  { code: "en", short: "EN", name: "English" },
];

export const SUBTITLE_FILTERS = [
  { value: "none", label: "No subtitle" },
  { value: "no_fa", label: "No Persian" },
  { value: "has_fa", label: "Has Persian" },
  { value: "no_en", label: "No English" },
  { value: "has_en", label: "Has English" },
];

export const hasSubtitle = (files, lang) =>
  files.some((f) => f.subtitles?.[lang]);

// What can be watched: a film's files, or a series' episodes, that are on disk
// (not marked missing). Each unit is the list of files that hold it.
function units(media) {
  const present = (files) => files.filter((f) => !f.missing_since);
  const groups =
    media.type === "series"
      ? [...mapEpisodeFiles(media).byEpisode.values()]
      : [media.files || []];
  return groups.map(present).filter((files) => files.length);
}

/** { fa: { have, total }, en: { have, total } } */
export function titleSubtitles(media) {
  const all = units(media);
  return Object.fromEntries(
    LANGUAGES.map(({ code }) => [
      code,
      {
        have: all.filter((files) => hasSubtitle(files, code)).length,
        total: all.length,
      },
    ]),
  );
}

// A series with one episode lacking it counts as "No": there is one to find.
export function matchesSubtitleFilter(media, value) {
  // "No subtitle": a film, or an episode, with neither language.
  if (value === "none")
    return units(media).some((files) =>
      LANGUAGES.every(({ code }) => !hasSubtitle(files, code)),
    );
  const [want, code] = value.split("_");
  const counts = titleSubtitles(media)[code];
  if (!counts?.total) return false;
  return want === "has"
    ? counts.have === counts.total
    : counts.have < counts.total;
}
