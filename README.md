# AutoClip

Turn a long video into shorter, captioned clips for platforms such as YouTube Shorts, Reels, and TikTok. AutoClip runs on your computer and opens in your web browser. It can transcribe a video, suggest highlights, reframe them, add captions, and export MP4 files.

This repository is [im-Aasif/autoclip](https://github.com/im-Aasif/autoclip), based on the [original AutoClip project by Jad Ghazi](https://github.com/artbyjazi/autoclip). It also includes campaign-aware highlight selection and a manual facecam + gameplay layout. AutoClip is pre-release software, so check the results before publishing.

## Before you start

You need a Windows, macOS, or Linux computer, an internet connection for installation and model downloads, and enough free storage for the software, AI models, source videos, and exported clips. Processing can take a while, especially without a dedicated graphics card. The first run may download additional models.

**Privacy and cost:** Video processing happens on your computer. If you choose a cloud AI provider, transcript text is sent to that provider and its charges and privacy policy apply; video and audio are not sent to that provider for highlight selection. Ollama can run the selection model locally without an API key, but it requires a model download and suitable hardware. YouTube downloads and initial model downloads require internet access.

The guide below starts with Windows, then gives equivalent macOS and Ubuntu instructions. Commands are the lines inside the boxes: copy one line at a time, paste it into the terminal, press **Enter**, and wait until it finishes. Do not copy the ``` marks. If a command reports an error, resolve it before moving on.

## Installation: Windows

These instructions use Windows PowerShell. Open it by pressing the **Windows key**, typing **PowerShell**, and selecting **Windows PowerShell** or **Terminal**. You do not need to be a programmer to use it.

### 1. Install the required tools

Install each item below. Accept the installers' prompts and license terms. If `winget` is not recognized, update or install [App Installer](https://apps.microsoft.com/detail/9nblggh4nns1) from Microsoft Store, or use the linked websites.

1. Install [Git](https://git-scm.com/downloads), which downloads the project:

   ```powershell
   winget install --id Git.Git -e
   ```

2. Install [Python 3.11](https://www.python.org/downloads/). AutoClip supports Python 3.11 and 3.12; Python 3.13 or newer is not supported by this project:

   ```powershell
   winget install --id Python.Python.3.11 -e
   ```

3. Install [Node.js](https://nodejs.org/) (version 20 or newer), which builds the web interface:

   ```powershell
   winget install --id OpenJS.NodeJS.LTS -e
   ```

4. Install the full [FFmpeg](https://ffmpeg.org/) build, which processes video and captions:

   ```powershell
   winget install --id Gyan.FFmpeg -e
   ```

Close PowerShell and open it again so it can find the newly installed tools. Check them:

```powershell
git --version
py -3.11 --version
node --version
npm --version
ffmpeg -version
ffprobe -version
```

Each command should show a version. If one is not recognized, restart your computer and try again. If it still fails, reinstall that tool using its website and enable any option to add it to **PATH**. PATH is the list of locations Windows searches for commands. On Windows, use the full Gyan FFmpeg package, not the Essentials package: captions need its `libass` support.

### 2. Download this repository

In PowerShell, go to the place where you want the project folder. This example uses Documents:

```powershell
cd $HOME\Documents
git clone https://github.com/im-Aasif/autoclip.git
cd autoclip
```

The last command enters the new `autoclip` folder. Keep this folder: you will return to it whenever you start the app. If you downloaded the repository as a ZIP from GitHub instead, extract it first, open PowerShell in the extracted folder, and continue below.

### 3. Install AutoClip

Create a **virtual environment** (a private folder for this project's Python packages), then install the app:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e .
```

The last step can take several minutes and downloads large packages. Leave the window open until the prompt returns. The commands in this guide use the environment's executable directly, so you do not need to activate it or change PowerShell's execution policy.

### 4. Build the web interface

From the `autoclip` folder, run:

```powershell
cd frontend
npm ci
npm run build
cd ..
```

Wait for each command to finish. `cd ..` takes you back to the main project folder; the following commands must be run there.

### 5. Check the installation and start the app

```powershell
.\.venv\Scripts\autoclip.exe doctor
.\.venv\Scripts\autoclip.exe serve
```

`doctor` reports missing requirements and suggests fixes. A warning about an optional GPU or a provider you have not configured does not necessarily mean installation failed. Fix missing FFmpeg or Python requirements before processing a video.

The app should open in your browser. If it does not, visit **http://localhost:8000** on the same computer. Leave PowerShell open while using AutoClip; closing it stops the app. To stop it normally, return to PowerShell and press **Ctrl+C**.

## Installation: macOS or Ubuntu

Open **Terminal** on macOS, or a terminal on Ubuntu. You need Git, Python **3.11 or 3.12**, Node.js **20 or newer** with npm, and FFmpeg with `libass` and `libx264`. Install Python and Node from their official websites if needed. On macOS, you can install Git and the full FFmpeg build with [Homebrew](https://brew.sh/):

```bash
brew install git ffmpeg-full
```

If another FFmpeg installation takes precedence, follow the linking instructions printed by Homebrew. On Ubuntu:

```bash
sudo apt update
sudo apt install git ffmpeg python3.11 python3.11-venv
```

Package availability depends on your Ubuntu release; if Python 3.11 is unavailable, install a supported Python version and its venv support using your distribution's instructions. Check `git --version`, `python3.11 --version`, `node --version`, `npm --version`, `ffmpeg -version`, and `ffprobe -version` before continuing.

```bash
cd ~/Documents
git clone https://github.com/im-Aasif/autoclip.git
cd autoclip
python3.11 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e .
cd frontend
npm ci
npm run build
cd ..
.venv/bin/autoclip doctor
.venv/bin/autoclip serve
```

If using Python 3.12, replace `python3.11` with `python3.12`. Open http://localhost:8000 if your browser does not open automatically. Keep the terminal open; press **Ctrl+C** to stop the app.

## Choose an AI provider

AutoClip needs a language model to select highlights. In the app, open **Settings** and choose one of these options:

- **Ollama (local):** Install [Ollama](https://ollama.com/download), start it, and run `ollama pull qwen3:4b-instruct` in a terminal. In AutoClip Settings, select Ollama as the active provider and set the model to `qwen3:4b-instruct`. Settings save automatically. Keep Ollama running. The model download is several gigabytes and local inference can be slow; smaller models may choose weaker highlights.

- **Cloud provider:** Choose Anthropic, OpenAI, Gemini, or an OpenAI-compatible endpoint in Settings. Add your provider's API key under **Keys**, select the provider, and enter a model name available to your account. Settings save automatically. You must obtain a key from the provider, and usage may cost money. A provider's default model name may need changing if your account cannot access it.

Keys are stored in the operating system's keyring when available. If a keyring is unavailable, AutoClip falls back to a local file and reports that in the app and `doctor`. Never share your API key. The Whisper transcription model is separate from the highlight-selection model.

## Make your first clip

1. Start AutoClip and configure an AI provider as described above.
2. Open **New** in the app. Upload a video file, or paste a YouTube URL for a video you have permission to use.
3. Optionally select a campaign profile. A campaign guides the type and length of highlights; use generic highlights if you do not need one. Manage profiles under **Campaigns**. The included Foltyn example can be edited or archived.
4. Start the job and wait while AutoClip downloads or prepares the source, transcribes it, and finds clips. The first job can take longer while models are downloaded.
5. Open a suggested clip to review it. Adjust the trim, captions, style, or aspect ratio as needed. For gameplay with a facecam, **Facecam + gameplay** lets you draw the two regions and save a split layout for the clip.
6. Export and download the MP4 from the review screen. Watch the exported file before posting: AI picks, captions, framing, and campaign requirements need human review.

Campaign selection uses transcript text; it cannot confirm visual details or automatically verify publishing requirements. See [campaign documentation](docs/CAMPAIGNS.md) for details.

## Starting it again later

You do not need to reinstall everything. Open a terminal, enter the folder where you cloned the repository, and start the server. For the Documents example on Windows:

```powershell
cd $HOME\Documents\autoclip
.\.venv\Scripts\autoclip.exe serve
```

On macOS or Linux:

```bash
cd ~/Documents/autoclip
.venv/bin/autoclip serve
```

Open http://localhost:8000 and leave the terminal running. If you used Ollama, start it too. AutoClip has no login; the default server is intended for use on your own computer.

## Troubleshooting

- **A command is not recognized:** Make sure the tool was installed, close and reopen the terminal, and check its version as shown above. Make sure you are in the `autoclip` folder when running its commands.
- **Python version or installation errors:** Use Python 3.11 or 3.12, then recreate the virtual environment with that version. Do not use Python 3.13 or newer for this project.
- **The page does not open:** Confirm `serve` is still running and visit http://localhost:8000 manually. If port 8000 is already in use, stop the other program using it or see `.venv\Scripts\autoclip.exe serve --help` on Windows (`.venv/bin/autoclip serve --help` on macOS/Linux) for port options.
- **No usable provider or model:** Check the selected provider, model name, and API key in Settings. For Ollama, check that it is running and that `ollama list` includes the model. For a cloud provider, check account access and billing.
- **YouTube download fails:** YouTube may require signed-in browser cookies. In **Settings â†’ Ingest**, choose the browser you are signed into and close that browser before retrying, because its cookie database may be locked. Alternatively, upload a local file you have permission to use.
- **Captions are missing or FFmpeg reports `No such filter: ass`:** Run `doctor` and install a full FFmpeg build with libass, then reopen the terminal.
- **GPU transcription reports missing CUDA libraries:** From the project folder on Windows, run `.\.venv\Scripts\python.exe -m pip install -e ".[gpu]"`, then run `doctor` again. On Linux use `.venv/bin/python -m pip install -e '.[gpu]'`. CPU processing is available but slower.
- **Review playback has no sound:** Use **Test audio** under the player and check your browser and computer volume.

When asking for help, include the error and the output of `doctor`, but remove any private paths or other information you do not want to share. Do not share API keys.

## More information

AutoClip supports four caption styles and multiple export aspect ratios. Optional speaker diarization requires the `[diarization]` extra, a Hugging Face token, and acceptance of the relevant pyannote model licenses. NVIDIA CUDA libraries are available through the `[gpu]` extra. See [architecture](docs/ARCHITECTURE.md), [campaigns](docs/CAMPAIGNS.md), and [contributing](docs/CONTRIBUTING.md) for technical details.

The pipeline has been exercised on real footage, but reframing quality has not been validated against a fixed golden set and highlight quality depends on the source and model. AutoClip exports files; it does not post them to social platforms. Only process material you own or have permission to use.

Licensed under the [MIT License](LICENSE). Bundled fonts have their own SIL Open Font License.
