name: Nexus Phase 2 Auto-Video Studio

on:
  workflow_dispatch:
    inputs:
      branch:
        description: "Experiment Branch (A = 15-25s Hook, B = 30-45s Explainer)"
        required: true
        default: "A"
        type: choice
        options:
          - A
          - B
      topic:
        description: "Optional custom topic (leave blank for AI viral pick)"
        required: false
        default: ""
        type: string
      lang:
        description: "Voiceover language"
        required: true
        default: "hinglish"
        type: choice
        options:
          - hinglish
          - english
  schedule:
    - cron: "0 3 * * *"

permissions:
  contents: write

jobs:
  render-and-deliver:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up Python 3.11
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Install FFmpeg & Viral Fonts
        run: |
          sudo apt-get update -qq
          sudo apt-get install -y -qq ffmpeg fontconfig fonts-dejavu-core
          mkdir -p ~/.local/share/fonts
          curl -sSL -o ~/.local/share/fonts/Montserrat-ExtraBold.ttf "https://github.com/JulietaUla/Montserrat/raw/master/fonts/ttf/Montserrat-ExtraBold.ttf" || true
          fc-cache -fv > /dev/null

      - name: Install Python Dependencies
        run: pip install -q edge-tts pillow numpy

      - name: Pick Branch & Render Majestic 9:16 Video
        env:
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
          TELEGRAM_BOT_TOKEN: ${{ secrets.TELEGRAM_BOT_TOKEN }}
          TELEGRAM_CHAT_ID: ${{ secrets.TELEGRAM_CHAT_ID }}
          PEXELS_API_KEY: ${{ secrets.PEXELS_API_KEY }}
        run: |
          BRANCH="${{ github.event.inputs.branch }}"
          if [ -z "$BRANCH" ]; then
            DAY_NUM=$(date +%j)
            if [ $((10#$DAY_NUM % 2)) -eq 0 ]; then BRANCH="A"; else BRANCH="B"; fi
          fi
          LANG="${{ github.event.inputs.lang || 'hinglish' }}"
          TOPIC="${{ github.event.inputs.topic }}"
          python3 phase2_studio.py --branch "$BRANCH" --lang "$LANG" --topic "$TOPIC" --output "nexus_phase2_latest.mp4"

      - name: Upload Video Artifact
        uses: actions/upload-artifact@v4
        with:
          name: nexus-phase2-video
          path: nexus_phase2_latest.mp4
          retention-days: 7

      - name: Commit Deterministic PHASE2_LOG.csv
        run: |
          git config user.name "Nexus Phase 2 Bot"
          git config user.email "nexus-bot@users.noreply.github.com"
          git pull --rebase --autostash
          git add PHASE2_LOG.csv
          git diff --staged --quiet || git commit -m "chore(phase2): log rendered draft"
          git push
