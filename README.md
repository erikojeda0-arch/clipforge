# ClipForge

Your own Opus Clip that runs on your PC. No monthly fee and no minute cap.

Drop in a VOD and it:
1. Transcribes it on your GPU with Whisper, with word-level timing
2. Has Claude read the transcript and pick the best moments, scored on Hook, Flow, Value and Trend out of 100
3. Cuts each clip to 9:16 with the right layout for the content
4. Burns in animated word-by-word captions, a hook title, and evens out the volume
5. Posts to YouTube Shorts, TikTok and Instagram Reels if you connect them

## Start it

**Windows:** double-click **Start ClipForge (Windows)**. The first time it installs Python, FFmpeg and the rest by itself,
then puts a ClipForge icon on your desktop.

**Mac:** right-click **Start ClipForge (Mac)** and choose Open (only the first time). Needs Homebrew from brew.sh.
Transcription runs on the CPU on Macs, so it's fine for clips and short videos. Do long VODs on a PC with an NVIDIA GPU.

ClipForge opens in your browser. Keep the black window (Windows) or Terminal window (Mac) open while you use it.
See HOW TO START.txt for the short version you can hand to someone.

## How it works

1. Drop in a video, pick a recording, or paste a link (YouTube, Twitch VOD, Kick, most sites). Uploads and
   downloads keep going while you set things up.
2. On the setup screen pick the part to clip, layout, captions, hook title and sound fixes. Or pick a preset.
3. Hit Create clips. It transcribes, then Claude (Opus) reads the whole video, cuts it into story beats, and does a
   second "editor's cut" pass that rescores every candidate side by side, re-cuts the edges and writes the titles
   and on-screen hooks. Then it renders the top ones.
4. Open any clip in the live editor: it plays the finished clip (layout, captions, hook, emojis, zooms, callouts)
   on the spot, and every change shows instantly, nothing to re-render while you try things.
5. Hit Export clip when it looks right, then download or post it.

## Profiles

Running more than one channel? Settings → Profiles. Each profile is a channel or brand: the accounts it posts
to (say, the gaming YouTube + gaming TikTok), its own logo, a default preset, standing hashtags and auto-post
spacing. On the setup screen pick the profile and the preset, logo and Auto post accounts follow. The Post
dialog and the planner have one-click profile buttons too.

## Posting and auto posting

Connect as many accounts as you want per platform in Settings: several YouTube channels, several TikToks,
several Instagram pages, each with its own name. Every Post dialog and Auto post lists them individually. Then:

- **Post now**: open a clip, hit Post, pick the platforms.
- **Schedule**: same dialog, set When to "Pick a time". It goes out while ClipForge is running.
- **Auto post**: on the setup screen turn on Auto post, tick the platforms, set how many of the top clips
  and the spacing in hours. As each clip finishes exporting it is slotted into the queue on its own.
- **Scheduled posts** in the sidebar shows the queue on a two-week calendar; change a time right there or cancel.
- **Plan a week** (on that page): pick accounts, days and times, and it fills the slots with your best exported
  clips that haven't been posted yet.

## The cam + title bar look

The "Gaming: cam + title bar" preset makes the classic gaming Reel: your facecam on top, a solid bar with the
clip's title that stays up the whole clip, gameplay underneath. Pick the white bar instead with the
"Facecam + title bar (white)" layout. The bar text is the clip's hook text, so edit it in the Hook tab.
Turn on **Game fit** (setup screen, or Layout & effects in the editor) to keep the whole game frame at full
width under the cam instead of cropping it; a blurred copy fills the space above and below.

## The live editor

Click any clip card. The left side plays the clip exactly as it will export; the right side is the controls:

- **Captions**: pick a style (the strip shows previews, "more" opens all 44, named like Opus), move them top/middle/bottom,
  type words to highlight in color, and edit the **transcript**: click any word to fix its text, hide it from
  the captions, or cut it out of the video; click a pause chip to cut that pause. Cuts show on the timeline.
- **Layout & effects**: switch the layout per clip and flip every effect on or off. When you turn on
  emojis, zooms or callouts, Claude picks the moments in the background and the preview updates.
- **Hook & title**: the big text at the top for the first 3 seconds, with three looks.
- **Trim**: drag the green handles on the bar under the player, or click the bar to scrub. Space plays.
- **Export clip** saves your changes and renders the MP4. "Exported" next to Live shows the last export.

The export is rendered by ffmpeg in full quality; the preview is the same design drawn by your browser,
so tiny things (letter spacing, sound mixing, loudness) can differ a hair from the exported file.

Save your favorite setup as a preset so every video starts that way. "Full send" turns every effect on.

## Captions and effects

- **27 animated caption styles**: hover any tile on the setup screen to watch it, or open "View all styles".
  Word highlights, highlighter sweeps, karaoke fill, chips, stickers, typewriter, handwritten underline,
  bouncing dot, glitch, neon, retro 3D, stacked words, editorial serif and more.
- **AI emojis**: Claude drops matching emojis on key words.
- **Motion graphics**: big animated callouts on key moments, like "+$40K" or "NO WAY".
- **Auto zoom**: punch-ins on punchlines and loud moments.
- **Auto B-roll**: stock cutaways from Pexels. Needs a free key from pexels.com/api, added in Settings.
  On facecam clips the B-roll covers the gameplay half so your cam stays on screen.
- **Transitions**: a quick zoom on every jump cut when "Cut long pauses" is on.
- **Color fix**: more contrast and color, slightly sharper.
- **Sound effects**: whooshes on B-roll, pops on emojis, a ding on callouts and a hit on zooms.

## Sharing with your clipper

1. Send him the ClipForge zip. It works on Windows and Mac.
2. In Settings > Share your setup, click Download setup file and send him clipforge-setup.json.
   It carries your presets, logo, caption look and facecam position. Never your logins or keys.
3. He imports it in his Settings.

For clip picking on his computer, he either signs in to Claude Code there, which uses his Claude plan,
or you give him an Anthropic API key to paste in Settings, which bills you. Without either he can still caption and reframe.

## First run tips

- **Settings > Recording folders**: add your OBS recordings folder so new VODs show up on the home page.
- **Adjust facecam**: on your first gaming VOD, open a project and click Adjust facecam. Drag the green box onto your cam,
  leave "Use this for all my future videos" checked, and save. Your OBS layout doesn't change, so you only do this once.
  Auto detection usually finds it on its own, especially if your cam has a border.
- **Find clips again** re-runs only the AI step in seconds. Add a hint like "rage moments" or "tips and strategy".
- **Auto-render**: in Settings, set "Auto-render best N" to e.g. 5 and every VOD comes out with its top clips already rendered.
- The first video you clip downloads the Whisper model, about 1.6 GB. After that it's cached.

## Layouts

| Layout | Use for |
|---|---|
| Auto | Detects which of the below fits each video |
| Facecam top + gameplay bottom | Streams with a webcam overlay |
| Follow face | IRL streams, moving camera |
| Podcast: cut to speaker | Two or more people talking, cuts to whoever is talking |
| Podcast: two speakers stacked | Both people on screen, one above the other |
| Gameplay fit + blurred background | Voiceover or no cam, keeps the whole screen visible |
| Gameplay center crop | Full-screen gameplay, crops the middle |

Each clip can override the project layout and caption style in its editor.

## Cost

- Transcription, face tracking and rendering run on your PC for free.
- Clip picking through Claude Code uses your Claude plan. Each VOD is a few short requests.
- If you'd rather not touch your plan's limits, switch Settings > AI clip picking to "Anthropic API key".
  That bills per use and comes to cents per hour of video.

## Posting setup

Each platform needs your own free developer app, because that's how their APIs work.

**YouTube Shorts**
1. console.cloud.google.com: new project, enable "YouTube Data API v3"
2. OAuth consent screen: External, add yourself as a test user
3. Credentials: create an OAuth client ID of type "Desktop app", download the JSON
4. Save it as `secrets\youtube_client_secret.json` in this folder, then Settings > YouTube > Connect

Google keeps every upload from a new API project private until the project passes YouTube's API compliance audit,
which you can apply for from the YouTube API docs. Until then, use Download and upload Shorts from the YouTube app.

**TikTok**
1. developers.tiktok.com: create an app, add Login Kit and Content Posting API
2. Redirect URI: `http://localhost:8765/api/auth/tiktok/callback`, scopes `user.info.basic` and `video.upload`
3. Paste the client key and secret in Settings, Save, then Connect

Inbox mode sends the clip to your TikTok app as a notification, and you tap to post. The caption gets copied to your clipboard.
Direct mode only posts privately until TikTok audits your app.

**Instagram Reels** (Instagram Login, no Facebook Page needed)
1. The account has to be a Creator or Business account (Instagram > Settings > Account type)
2. developers.facebook.com: create an app, add the **Instagram** product, open "API setup with Instagram login"
3. Copy the Instagram app ID and app secret into Settings > Instagram, save
4. Under "Set up Instagram business login" add the redirect URI `http://localhost:8765/api/auth/instagram/callback`
5. Under App roles > Roles add each Instagram account as an **Instagram Tester**, then accept the invite inside
   that account (Instagram > Settings > Apps and websites > Tester invites)
6. Settings > Add Instagram account: log in as that account and approve. Repeat for every account.
   Tokens last 60 days and ClipForge refreshes them by itself while you keep using it

## Troubleshooting

- **A link won't download**: the start script updates yt-dlp each time it runs; if a site changed, start the app
  again. Some videos need a sign-in to download; for those, grab the file another way and drop it in.

- **"GPU transcription: off" in Settings on Windows**: delete `.venv` and start ClipForge again. It still works on CPU, just slower.
- **Rendering is slow**: check "GPU video encoding" in Settings says NVENC on. If not, update your NVIDIA driver.
- **Wrong audio in clips**: OBS multi-track recordings. Set `render: audio_track:` in config.yaml (0 = track 1).
- **Run `python -m app.doctor`** from the folder after activating `.venv` for a full check.
- **Setup got stuck halfway**: delete the `.venv` folder and start ClipForge again. It redoes setup.

## Where things are

- `data\projects\<project>\clips\<clip>\clip.mp4`: rendered clips. Or use Download in the app.
- `config.yaml`: all settings
- `secrets\`: your login tokens. Don't share this folder.

Personal use. Fonts are from Google Fonts under the SIL Open Font License and Apache License.
Emoji graphics are from Twemoji, licensed CC-BY 4.0 (assets/emoji/LICENSE-GRAPHICS.txt).
Sound effects are generated by ClipForge itself.
