"""Create a small practice "drive" of fake media files, to try the scanner.

Usage:  python backend/scripts/make_test_tree.py D:\\scan-test

The files are tiny and hold no video. Register the folder you name here as a
drive on the Library page (it must be on a connected disk).
"""
import sys
from pathlib import Path

FILES = [
    "Movies/The Matrix (1999) tt0133093/The.Matrix.1999.1080p.BluRay.x264-GRP.mkv",
    "Movies/The Matrix (1999) tt0133093/The.Matrix.1999.1080p.BluRay.x264-GRP.srt",
    "Movies/Inception.2010.720p.DTS.x264-XYZ/Inception.2010.720p.DTS.x264-XYZ.mp4",
    "Movies/Inception.2010.720p.DTS.x264-XYZ/inception-sample.mkv",
    "Movies/Old Film (1960)/Old.Film.1960.DVDRip.avi",
    "Movies/Old Film (1960)/Extras/Interview.mkv",
    "Movies/Two Versions (2020)/Two.Versions.2020.Theatrical.mkv",
    "Movies/Two Versions (2020)/Two.Versions.2020.Extended.mkv",
    "Movies/Loose.Film.2005.BluRay.mkv",
    "Movies/notes.txt",
    "Series/Breaking Bad (2008-2013)/S01/Breaking.Bad.S01E01.1080p.mkv",
    "Series/Breaking Bad (2008-2013)/S01/Breaking.Bad.S01E02.1080p.mkv",
    "Series/The.West.Wing.S01.720p.BluRay.x264-GRP/The.West.Wing.S01E01.720p.mkv",
    "Series/The.West.Wing.S01.720p.BluRay.x264-GRP/The.West.Wing.S01E02E03.720p.mkv",
    "Series/Some Show (2024- )/Season 2/some-show-s2-e1.mp4",
    "Series/Subtitles Only/Subtitles.S01E01.srt",
    "Series/The.Loose.Show.S01E05.1080p.mkv",
    "Series/pack.zip",
]


def main(target):
    root = Path(target)
    if root.exists() and any(root.iterdir()):
        raise SystemExit(f"{root} is not empty. Choose a new folder.")
    for number, name in enumerate(FILES, start=1):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * (1000 + number))  # sizes differ, as real files do
    print(f"Created {len(FILES)} files under {root}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
