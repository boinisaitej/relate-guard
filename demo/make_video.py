"""Render the demo video from REAL command output.

Every scene runs the actual command against store/code_impact.rl, captures its
(colored) output, and draws it as terminal frames with a caption bar.

    pip install -r demo/requirements.txt
    python demo/make_video.py              # -> demo/relate-guard-demo.mp4, with a male voice-over
    python demo/make_video.py --no-voice   # silent

The voice-over uses Microsoft's neural text-to-speech through `edge-tts` (needs network;
the narration text below is all it sends). Voice: $RELATE_GUARD_VOICE, default en-US-AndrewNeural.
Clips are cached in .cache/tts/. Each scene is held until its narration has finished.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

import imageio.v2 as imageio
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "demo" / "relate-guard-demo.mp4"
VOICE = None if "--no-voice" in sys.argv else os.environ.get("RELATE_GUARD_VOICE", "en-US-AndrewNeural")
TTS_CACHE = ROOT / ".cache" / "tts"
GAP_S = 0.8   # silence after each narration line before the next scene

NARRATION = {
    "intro": "relate-guard. Air-traffic control for AI coding agents, built on one single-file Relate graph.",
    "fails": "A checkout test is off by one cent. The newest commit touched payments, so a simple search would start there.",
    "triage": "Triage walks the graph from the failing test, through every function it calls, to the commits that "
              "touched that code. The tax rounding commit ranks first. The newest commit is ruled out, because no "
              "path connects it to the test. And this test was written for a past incident: one forty-two.",
    "similar": "From the symptom alone, a vector index finds that past incident. Graph hops add how it was fixed, and "
               "show that its code changed again two days ago. That is a regression.",
    "hook": "Now an agent tries to edit tax dot py. A Claude Code hook asks the graph first, and blocks the first edit "
            "with a briefing: what depends on it, the past incident, the tests to run, and who should review.",
    "collide": "A second agent edits discounts dot py, a different file, so git would merge it cleanly. The graph "
               "knows discounts depends on tax, and that four tests could break. It warns the agent before they collide.",
    "claims": "Every session and claim lives in the same file, so any agent or CI job can see who is working where.",
    "race": "Eight agents claim the same file at the same instant. Relate's transactions serialize them. Exactly one "
            "wins, and no update is lost.",
    "viz": "Here is the picture: each agent, the modules it claims, and why they collide.",
    "requests": "This is not a toy. On the real requests repository, incidents are mined from the git history, and a "
                "symptom finds the right revert.",
    "backtest": "But does the risk score actually work? We replayed nearly two thousand real commits, scoring each one "
                "with only what was known before it. Reviewing the riskiest fifth catches about twice as many future "
                "reverts as random review.",
    "paraphrase": "Bug reports rarely use the incident's own words. Plain word matching gets four of twelve. With a "
                  "small local neural model, the graph matches ten of twelve.",
    "loop": "Finally, the loop closes. The fix is applied, exactly the five tests the graph selected pass, and the new "
            "incident is recorded in one transaction. Next time, the graph remembers.",
    "outro": "relate-guard. One local file, and every agent sees what its change will hit, before it hits. "
             "The code is on GitHub.",
}
W, H, FPS = 1920, 1080, 15
TOP, BOTTOM = 96, 150               # title bar / caption bar heights
PAD_X, LINE_H, FONT_PX = 48, 29, 22

BG, FG, DIM = (13, 17, 23), (230, 237, 243), (125, 133, 144)
BAR, ACCENT = (22, 27, 34), (88, 166, 255)
ANSI = {"31": (255, 123, 114), "32": (126, 231, 135), "33": (227, 179, 65), "34": (121, 192, 255),
        "35": (210, 168, 255), "36": (86, 212, 221)}


def font(names, size):
    for n in names:
        for d in ("C:/Windows/Fonts", "/usr/share/fonts/truetype/dejavu", "/System/Library/Fonts", "/Library/Fonts"):
            p = Path(d) / n
            if p.exists():
                return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


MONO = font(["consola.ttf", "DejaVuSansMono.ttf", "Menlo.ttc"], FONT_PX)
MONO_B = font(["consolab.ttf", "DejaVuSansMono-Bold.ttf", "Menlo.ttc"], FONT_PX)
SANS = font(["segoeui.ttf", "DejaVuSans.ttf", "Helvetica.ttc"], 30)
SANS_B = font(["segoeuib.ttf", "DejaVuSans-Bold.ttf", "Helvetica.ttc"], 34)
BIG = font(["segoeuib.ttf", "DejaVuSans-Bold.ttf", "Helvetica.ttc"], 84)
MID = font(["segoeui.ttf", "DejaVuSans.ttf", "Helvetica.ttc"], 40)
CHAR_W = MONO.getlength("M")
COLS = int((W - 2 * PAD_X) // CHAR_W)
ROWS = (H - TOP - BOTTOM - 30) // LINE_H


# ----------------------------------------------------------------- ANSI -> spans


def parse_ansi(line: str):
    """-> list of (text, color, bold)."""
    spans, color, bold, pos = [], FG, False, 0
    for m in re.finditer(r"\x1b\[([\d;]*)m", line):
        if m.start() > pos:
            spans.append((line[pos:m.start()], color, bold))
        for code in (m.group(1) or "0").split(";"):
            if code in ("0", ""):
                color, bold = FG, False
            elif code == "1":
                bold = True
            elif code == "2":
                color = DIM
            elif code in ANSI:
                color = ANSI[code]
        pos = m.end()
    if pos < len(line):
        spans.append((line[pos:], color, bold))
    return spans


def wrap_spans(spans):
    """Hard-wrap a styled line at COLS columns."""
    lines, cur, n = [], [], 0
    for text, color, bold in spans:
        while text:
            room = COLS - n
            if room <= 0:
                lines.append(cur)
                cur, n = [], 0
                room = COLS
            part, text = text[:room], text[room:]
            cur.append((part, color, bold))
            n += len(part)
    lines.append(cur)
    return lines


# ------------------------------------------------------------------- drawing


def base(title: str, caption: str, step: str):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, TOP], fill=BAR)
    for i, col in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        d.ellipse([PAD_X + i * 30, 36, PAD_X + i * 30 + 18, 54], fill=col)
    d.text((PAD_X + 110, 26), title, font=SANS_B, fill=FG)
    if step:
        d.text((W - PAD_X - SANS.getlength(step), 30), step, font=SANS, fill=DIM)
    d.rectangle([0, H - BOTTOM, W, H], fill=BAR)
    d.rectangle([0, H - BOTTOM, 8, H], fill=ACCENT)
    y = H - BOTTOM + 24
    for ln in textwrap.wrap(caption, 105)[:3]:
        d.text((PAD_X, y), ln, font=SANS, fill=FG)
        y += 40
    return img, d


def draw_terminal(d, lines):
    y = TOP + 20
    for spans in lines[-ROWS:]:
        x = PAD_X
        for text, color, bold in spans:
            d.text((x, y), text, font=MONO_B if bold else MONO, fill=color)
            x += CHAR_W * len(text)
        y += LINE_H


class Video:
    def __init__(self, path):
        self.w = imageio.get_writer(str(path), fps=FPS, codec="libx264", quality=7,
                                    pixelformat="yuv420p", macro_block_size=8)
        self.frames = 0
        self.last, self.cues, self._open = None, [], None

    def narrate(self, key):
        """Start a scene's narration; the scene is held until it has been spoken."""
        self._end_cue()
        if VOICE:
            clip, seconds = tts(NARRATION[key])
            self._open = (self.frames, clip, seconds)

    def _end_cue(self):
        if self._open:
            start, clip, seconds = self._open
            short = int((seconds + GAP_S) * FPS) - (self.frames - start)
            if short > 0 and self.last is not None:
                self.add(self.last, short)
            self.cues.append((start / FPS, clip))
            self._open = None

    def add(self, img, n=1):
        self.last = img
        arr = np.asarray(img)
        for _ in range(n):
            self.w.append_data(arr)
        self.frames += n

    def close(self):
        self._end_cue()
        self.w.close()


# ------------------------------------------------------------------ voice-over

FFMPEG = __import__("imageio_ffmpeg").get_ffmpeg_exe()
SR = 24000


def tts(text: str):
    """-> (wav path, seconds). Cached by voice + text."""
    import hashlib
    import wave
    TTS_CACHE.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(f"{VOICE}|{text}".encode()).hexdigest()[:16]
    wav = TTS_CACHE / f"{key}.wav"
    if not wav.exists():
        import asyncio
        import edge_tts
        mp3 = TTS_CACHE / f"{key}.mp3"
        asyncio.run(edge_tts.Communicate(text, VOICE).save(str(mp3)))
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(mp3), "-ac", "1", "-ar", str(SR), str(wav)],
                       check=True)
        mp3.unlink()
    with wave.open(str(wav)) as w:
        return wav, w.getnframes() / w.getframerate()


def mux(silent: Path, cues, seconds: float, out: Path):
    """Lay each narration clip at its scene's start time and add the track to the video."""
    import wave
    track = np.zeros(int(seconds * SR) + SR, dtype=np.int16)
    for start, clip in cues:
        with wave.open(str(clip)) as w:
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        i = int(start * SR) + int(0.25 * SR)   # a beat after the cut
        track[i:i + len(pcm)] = pcm[: len(track) - i]
    voice = silent.with_suffix(".wav")
    with wave.open(str(voice), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(track.tobytes())
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(silent), "-i", str(voice), "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "128k", "-shortest", str(out)], check=True)
    voice.unlink()


# -------------------------------------------------------------------- scenes


def run(cmd: list[str], stdin: str | None = None, cwd=ROOT) -> str:
    env = {**os.environ, "FORCE_COLOR": "1", "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
    p = subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True, text=True, encoding="utf-8", env=env)
    return (p.stdout + p.stderr).rstrip("\n")


def terminal_scene(v: Video, title, caption, step, shown_cmd, output, hold=6.0, history=None):
    """Type `shown_cmd`, reveal `output` line by line, then hold."""
    history = list(history or [])
    prompt = [("$ ", ANSI["32"], True)]
    for i in range(0, len(shown_cmd) + 1, 2):
        img, d = base(title, caption, step)
        draw_terminal(d, history + [prompt + [(shown_cmd[:i] + "▌", FG, True)]])
        v.add(img)
    lines = history + [prompt + [(shown_cmd, FG, True)]]
    out_lines = [w for raw in output.split("\n") for w in wrap_spans(parse_ansi(raw))]
    for i in range(0, len(out_lines), 3):
        img, d = base(title, caption, step)
        draw_terminal(d, lines + out_lines[: i + 3])
        v.add(img)
    img, d = base(title, caption, step)
    draw_terminal(d, lines + out_lines)
    v.add(img, int(hold * FPS))
    return lines + out_lines


def card(v: Video, heading, sub, bullets, seconds):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 14, H], fill=ACCENT)
    d.text((140, 200), heading, font=BIG, fill=FG)
    d.text((140, 320), sub, font=MID, fill=ACCENT)
    y = 430
    for b in bullets:
        d.text((140, y), b, font=SANS, fill=FG if not b.startswith("  ") else DIM)
        y += 52
    v.add(img, int(seconds * FPS))


def image_scene(v: Video, title, caption, step, shot: Path, seconds):
    if not shot.exists():
        return
    img, d = base(title, caption, step)
    pic = Image.open(shot).convert("RGB")
    pic.thumbnail((W - 2 * PAD_X, H - TOP - BOTTOM - 20))
    img.paste(pic, ((W - pic.width) // 2, TOP + 10))
    v.add(img, int(seconds * FPS))


def hook_text(raw: str) -> str:
    dec = json.loads(raw)["hookSpecificOutput"]
    return "\n".join([f"\x1b[1m\x1b[31mpermissionDecision: {dec['permissionDecision']}\x1b[0m",
                      "\x1b[2mpermissionDecisionReason (what Claude reads):\x1b[0m"] + dec["permissionDecisionReason"].split("\n"))


def main():
    py = sys.executable
    rg = [py, "-m", "relate_guard"]
    if VOICE:
        try:
            import edge_tts  # noqa: F401
        except ImportError:
            sys.exit("the voice-over needs edge-tts: pip install -r demo/requirements.txt (or pass --no-voice)")
    silent = OUT.with_name(OUT.stem + ".silent.mp4") if VOICE else OUT
    v = Video(silent)
    test = "test_order_total_rounds_tax_once"

    v.narrate("intro")
    card(v, "relate-guard", "Air-traffic control for coding agents, on one Relate file",
         ["1  prove which recent commits can and CANNOT explain a failing test",
          "2  detect a returning incident: vector index + graph hops",
          "3  stop the agent before a risky edit, with the blast radius it would cause",
          "4  coordinate parallel agents: transactional claims, blast-radius collisions",
          "5  close the loop: fix, verify the blast radius, record the incident",
          "  backtested on 1,982 real psf/requests commits · Claude Code hooks · embedded · offline"], 6)

    out = run([py, "-m", "pytest", "examples/shopfront", "-q", "--tb=line", "-p", "no:cacheprovider"])
    v.narrate("fails")
    terminal_scene(v, "A test fails", "A checkout test is off by one cent. The newest commit touched payments; "
                   "a flat 'what changed lately?' search would start there.",
                   "real output", "python -m pytest examples/shopfront -q --tb=line", out, hold=3)

    out = run(rg + ["triage", test])
    out = out.split("\nIf you fix")[0]
    v.narrate("triage")
    terminal_scene(v, "1 · Prove which commits can, and cannot, cause it",
                   "Test -COVERS-> Function -CALLS*-> Function <-DEFINES- Module -TOUCHED_BY-> Commit. e41c9d2 ranks first; "
                   "the newest commit is RULED OUT (no path). INC-142: this test was written for it.",
                   "multi-hop Cypher", f"python -m relate_guard triage {test}", out, hold=8)

    sym = "checkout total is one cent lower than the invoice"
    out = run(rg + ["similar", sym, "--k", "1"])
    v.narrate("similar")
    terminal_scene(v, "2 · A returning incident", "A Relate VECTOR INDEX finds the closest past incident; graph hops add its "
                   "fix, its regression test, and what changed there since: e41c9d2, two days ago.",
                   "vector + graph", f'python -m relate_guard similar "{sym}" --k 1', out, hold=6)

    # Two Claude Code sessions in separate worktrees sharing ONE store (scratch copy).
    with tempfile.TemporaryDirectory() as tmp:
        store = Path(tmp) / "shared.rl"
        shutil.copy(ROOT / "store" / "code_impact.rl", store)
        env_store = {"RELATE_GUARD_STORE": str(store)}

        def hook(ev):
            p = subprocess.run(rg + ["hook"], cwd=ROOT, input=json.dumps(ev), capture_output=True, text=True,
                               encoding="utf-8", env={**os.environ, **env_store})
            return p.stdout.strip()

        a = {"session_id": "A", "cwd": "/worktrees/fix-rounding"}
        b = {"session_id": "B", "cwd": "/worktrees/promo-codes"}
        hook({**a, "hook_event_name": "UserPromptSubmit", "prompt": "Fix the failing checkout total test"})
        hook({**b, "hook_event_name": "UserPromptSubmit", "prompt": "Add a BLACKFRIDAY30 promo code"})
        edit = lambda s, f: {**s, "hook_event_name": "PreToolUse", "tool_name": "Edit",
                             "tool_input": {"file_path": f"{s['cwd']}/examples/shopfront/{f}"}}
        first = hook(edit(a, "shop/pricing/tax.py"))
        v.narrate("hook")
        terminal_scene(v, "3 · Stopped before a risky edit (Claude Code PreToolUse hook)",
                       "Agent A tries to Edit tax.py. The hook queries Relate and denies the FIRST edit with a briefing: "
                       "dependents, endpoints, INC-142, tests to run, reviewers. The retry is allowed.",
                       "hook on Edit", "claude[fix-rounding] › Edit(shop/pricing/tax.py)", hook_text(first), hold=7)
        hook(edit(a, "shop/pricing/tax.py"))
        second = hook(edit(b, "shop/pricing/discounts.py"))
        v.narrate("collide")
        terminal_scene(v, "4 · Two agents, different files, same blast radius",
                       "Agent B edits discounts.py, which git would merge cleanly. The graph sees discounts.py -> tax.py "
                       "and 4 tests both edits can break, and warns B once, inside its own hook.",
                       "multi-agent", "claude[promo-codes] › Edit(shop/pricing/discounts.py)", hook_text(second), hold=7)
        out = run(rg + ["--store", str(store), "agents"])
        v.narrate("claims")
        terminal_scene(v, "4 · Live claims in the shared graph",
                       "Every session and claim is in the same .rl file: AgentSession -CLAIMS-> Module. Any agent or CI "
                       "job can ask who is working where, and why it collides.",
                       "shared state", "python -m relate_guard agents", out, hold=5)

    out = run([py, "demo/race.py"])
    v.narrate("race")
    terminal_scene(v, "4 · Safe under real concurrency",
                   "8 agent processes claim tax.py at the same moment. Relate's single-writer lock + one transaction "
                   "per claim: exactly one is clear, each later one sees every earlier claim. No lost update.",
                   "transactions", "python demo/race.py", out, hold=5)

    v.narrate("viz")
    image_scene(v, "4 · See it: who claims what, and why it collides",
                "python -m relate_guard viz agents → agents (yellow) → claimed modules → DEPENDS_ON and the shared "
                "tests' call chains (relate.viz + neo4j-viz).", "graph view", ROOT / "docs" / "agents-graph.png", 5)

    out = run(rg + ["--store", "store/requests.rl", "similar", "proxy url without a scheme breaks requests",
                    "--k", "1", "--days", "365"])
    v.narrate("requests")
    terminal_scene(v, "Real repository: psf/requests, 4,696 commits",
                   "Incidents mined from the real history (reverts, regression fixes) with GitHub links. A symptom finds "
                   "the revert of 'Proxy urls should have explicit schemes'.",
                   "store/requests.rl", 'python -m relate_guard --store store/requests.rl similar "proxy url without a scheme"',
                   out, hold=6)

    out = run(rg + ["--store", "store/requests.rl", "backtest"]).split("The reverted commits")[0].rsplit("\n", 1)[0]
    v.narrate("backtest")
    terminal_scene(v, "5 · Does the score work? Replay the real history",
                   "Each of 1,982 psf/requests commits is scored with only what was known BEFORE it. Reviewing the "
                   "riskiest 20% catches 38% of the commits later reverted: about 2x random, and better than commit size.",
                   "backtest", "python -m relate_guard --store store/requests.rl backtest", out, hold=8)

    try:
        import fastembed  # noqa: F401  (scene needs the neural column to make its point)
        out = run([py, "demo/eval_similarity.py"])
        v.narrate("paraphrase")
        terminal_scene(v, "6 · Symptoms in users' own words",
                       "12 bug reports that share no key words with their incident. Offline hash embedder: 4/12. "
                       "Seeded with --embedder bge-small (local ONNX model): 10/12. The store records which one it uses.",
                       "vector index", "python demo/eval_similarity.py", out, hold=7)
    except ImportError:
        print("fastembed not installed: skipping the embedder scene")

    out = run([py, "demo/fix_loop.py"])
    out = out[out.index("[4]"):] if "[4]" in out else out
    v.narrate("loop")
    terminal_scene(v, "7 · Close the loop: fix, verify, remember",
                   "The fix INC-142 prescribes, then exactly the 5 tests the graph says reach tax.py. INC-150 is written "
                   "in one transaction, and the next symptom search finds it. (--claude: Claude Code writes the fix.)",
                   "scratch copy", "python demo/fix_loop.py", out, hold=8)

    v.narrate("outro")
    card(v, "Try it", "pip install -r requirements.txt · python -m relate_guard triage test_order_total_rounds_tax_once",
         ["store/code_impact.rl · store/requests.rl     persistent single-file Relate stores",
          "queries/*.cypher                          multi-hop, vector and collision queries",
          ".claude/settings.json                     hooks: register, guard + claim, release",
          "python demo/race.py                       8 concurrent agents, exactly 1 clean claim",
          "python demo/fix_loop.py [--claude]        failing test -> fix -> verified -> remembered",
          "relate_guard backtest                     score vs real reverts, point in time",
          "python -m relate_guard seed --repo <your repo> --git     index your own code"], 6)
    v.close()
    if VOICE:
        mux(silent, v.cues, v.frames / FPS, OUT)
        silent.unlink()
    print(f"wrote {OUT}  ({v.frames / FPS:.0f}s, {OUT.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
