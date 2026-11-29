# Mastering and recording

## Audio CD (CD-DA)

Choose 74- or 80-minute capacity, order tracks, set gaps, and optionally edit CD-TEXT. The download is a ZIP containing a shared lossless WAV, CUE, cdrdao TOC, tracklist and manifest. The final capacity is based on decoded and sector-aligned audio. Tracks shorter than four seconds are padded. A zero inter-track gap still allows up to 587 padding frames for CD sector alignment.

The TOC is authoritative for CD-TEXT, using Latin-1 with warnings for substitutions or truncation. Hardware must support reading CD-TEXT to display it. Source files are unchanged.

Extract the files on a Linux workstation with cdrdao and an optical writer. To check and burn, run:

```sh
cdrdao show-toc disc.toc
cdrdao read-test disc.toc
BURN_DEVICE=/dev/sr0
cdrdao write --device "$BURN_DEVICE" disc.toc
```

Choose your actual drive. On Windows, a WAV/CUE-capable burner can use `disc.cue` in its image-writing mode. Software tests validate the TOC and CUE. Physical write, readback, Windows burning and CD-TEXT playback are outside the verified release scope. [cdrdao](https://github.com/cdrdao/cdrdao)

## MP3 data CD

Choose 650 or 700 MiB. The app creates an ISO 9660/Joliet image with files arranged as `Artist/Album/001 - Track.mp3`. Track numbers follow the compilation order. Existing MP3s, including their tags and bitrate, are copied byte-for-byte. Other sources become 320 kbps, 44.1 kHz stereo MP3s. Paths use portable ASCII names, and the build checks the finished ISO size.

Use **Burn disc image** and select the ISO. Some players use short ISO 9660 names, prefer their own folder order, or limit bitrate and folder depth. Player compatibility is untested.

## Cassette

Choose C60, C90, or C120 for 30, 45, or 60 minutes per side. **Balance sides** picks the valid track boundary with the closest running times. **Fill Side A first** puts as much as fits onto the first side, then continues on Side B. Both preserve order and keep songs whole. The final split uses decoded PCM lengths. Side B can be empty.

Toggle three-second gaps between songs and optional track normalization. Normalization uses FFmpeg with a −18 LUFS target and a −1.5 dBTP true-peak target. The ZIP contains continuous `Side-A.wav` and `Side-B.wav` at 44.1 kHz, 16-bit stereo, plus a manifest listing the track split. Extract and play each side to your recorder. Leave headroom for tape or deck speed variation. Physical cassette recording is untested.
