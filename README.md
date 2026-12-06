# AI Game Builder

A two-step CLI tool that turns a text prompt into a Game Design Document (GDD) and generates a runnable single-file 2D Pygame script using the Google GenAI SDK.

## Installation

```bash
pip install google-genai pygame
```

## Configuration

Set `GEMINI_API_KEY` in your environment before running:

```cmd
REM Windows Command Prompt
set GEMINI_API_KEY=your-api-key-here
```

```powershell
# PowerShell
$env:GEMINI_API_KEY="your-api-key-here"
```

```bash
# macOS / Linux
export GEMINI_API_KEY="your-api-key-here"
```

## Usage

```bash
python game_builder.py
```

Enter a game concept when prompted. The script writes the output to `generated_game.py`, which you can then run with:

```bash
python generated_game.py
```