# TV playlist for Google TV

A categorized IPTV playlist (`tv.m3u`) with a checker that keeps only the channels that really play.

> **The `tv.m3u` in this zip has not been tested yet.** It lists 670 candidate channels. Run the checker (step 1) to turn it into an active-only list. Expect the numbers below to drop.

| Group | Channels | Group | Channels |
|---|---|---|---|
| Bangladeshi | 57 | Documentary | 55 |
| Kolkata Bangla | 40 | English Movies | 74 |
| Indian | 90 | Sports | 62 |
| Indian News | 135 | Music | 41 |
| News | 41 | Islamic | 18 |
| Cartoon | 57 | | |

## Setup

### 1. Test the channels from home
Use a PC on the same internet as your TV, with Python 3.9 or newer. Unzip, open a terminal in the `tv-playlist` folder and run:

    python3 build.py

It tests about 1,800 streams and keeps one working stream per channel. When it finishes, the folder has:

- `tv.m3u`: the active-only playlist
- `home_results.json`: what worked on your internet
- `report.csv`: the result for every stream

### 2. Put it on GitHub
1. Create a **public** repository called `tv`. IPTV apps can't read a private one.
2. Upload everything inside the `tv-playlist` folder, including the `.github` folder and `home_results.json`. If `.github` is hidden on your PC, turn on "show hidden files" first.

### 3. Add it to your IPTV app
Enter this address, with your GitHub username in place of `YOUR_NAME`:

    https://raw.githubusercontent.com/tnibir/tv/main/tv.m3u

### 4. Start the nightly check
In the repository, open **Actions > Update tv.m3u > Run workflow**. After that it runs by itself every night at about 3:17 am Dhaka time.

If the run fails when saving the list, go to **Settings > Actions > General > Workflow permissions**, choose **Read and write permissions**, and run it again.

## Once a month
Run `python build.py` at home again, then upload the new `tv.m3u` and `home_results.json`.

GitHub's servers are abroad, so they can misjudge channels that only play in certain countries. Your home test takes priority for 30 days: streams that failed at home are skipped, and streams that worked are kept unless they are clearly gone.

## What counts as active
The checker opens each stream, downloads real video data and confirms that new video keeps arriving. Missing, frozen, DRM-locked and recorded streams are dropped. If fewer than 20 channels work, it assumes a network problem and leaves `tv.m3u` as it was.

## Sources and filters
- **Main sources:** [iptv-org/iptv](https://github.com/iptv-org/iptv) and [Free-TV/IPTV](https://github.com/Free-TV/IPTV).
- **Bangladeshi channels only:** [saeidrahmanbd/BDIX-IPTV](https://github.com/saeidrahmanbd/BDIX-IPTV), [time2shine/Rokon-IPTV](https://github.com/time2shine/Rokon-IPTV), [justjibon/NAZ-IPTV](https://github.com/justjibon/NAZ-IPTV) and, as a backup, [Shadmanislam/bdiptv](https://github.com/Shadmanislam/bdiptv), last updated in 2022.
- **Pay channels:** unofficial streams of channels like HBO, Star, Sony and Cartoon Network are filtered out. English Movies and Cartoon are mostly free services such as Pluto TV, and some may not play in Bangladesh.
- **Private links:** links containing someone else's login or session are skipped.

To change what gets in, edit `PAY`, `SKIP` and `classify` in `build.py`.
