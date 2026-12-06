import os
import re
from google import genai


def get_client() -> genai.Client:
    raw_key = os.environ.get("GEMINI_API_KEY") or ""
    api_key = raw_key.strip().strip('"').strip("'")
    if not api_key:
        raise ValueError(
            "GEMINI_API_KEY environment variable is not set. "
            "Set it before running game_builder.py."
        )
    return genai.Client(api_key=api_key)


client = get_client()


def design_game(concept: str) -> str:
    print("[1/3] Designing game architecture and mechanics...")

    prompt = f"""
    You are an expert game designer. Expand the following game idea into a concise,
    technically feasible Game Design Document (GDD) for a single-file 2D Python Pygame project.

    Game Idea: {concept}

    Specify:
1. Core gameplay loop and objective.
2. Player controls (keyboard/mouse).
3. Entities (player, enemies, obstacles, collectibles) and how they look using simple shapes (rectangles, circles, polygons) and colors.
4. Scoring system, win/loss conditions, and game-over/restart flow.
5. Screen resolution (e.g., 800x600) and frame rate (60 FPS).

    Keep it focused so all mechanics can be cleanly coded without external image or audio assets.
    """

    response = client.models.generate_content(
        model="gemini-3.8-flash",
        contents=prompt,
    )
    return response.text


def write_game_code(gdd: str) -> str:
    print("[2/3] Writing Python/Pygame source code...")

    prompt = f"""
    You are a senior Python game developer. Write a complete, bug-free, single-file
    Pygame implementation based strictly on the Game Design Document below.

    Game Design Document:
    {gdd}

    CRITICAL REQUIREMENTS:
- Use ONLY standard Python libraries and `pygame`.
- Do NOT load external files (no .png, .wav, .mp3, or custom .ttf files—use `pygame.font.SysFont(None, 36)` for text).
- Draw all graphics using `pygame.draw` functions.
- Include a clean game loop, delta-time or fixed 60 FPS clock, score display, and a "Press R to Restart" feature on Game Over.
- Output ONLY valid Python code inside a ```python code block. No extra commentary.
    """

    response = client.models.generate_content(
        model="gemini-3.8-flash",
        contents=prompt,
    )

    match = re.search(r"```python\n(.*?)```", response.text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return response.text.strip()


def build_game(concept: str, output_filename: str = "generated_game.py"):
    gdd = design_game(concept)
    code = write_game_code(gdd)

    print(f"[3/3] Saving game to {output_filename}...")
    with open(output_filename, "w", encoding="utf-8") as f:
        f.write(code)

    print(f"\nDone! Run your game with: python {output_filename}")


if __name__ == "__main__":
    user_idea = input("Describe the game you want to build: ")
    build_game(user_idea)